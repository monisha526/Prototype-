"""Phase 4 tests: failure scenarios, SQLite persistence + cascade delete, bearer auth, LLM retry/fallback."""

import json
import os

from fastapi.testclient import TestClient

from main import app
from services.analyzer import analyze_brief
from services.database import count_child_rows, init_db

client = TestClient(app)


def test_failure_scenarios_worded_as_possibilities():
    text = (
        "Need a simple e-commerce website like Amazon with login, Razorpay payment, "
        "delivery tracking and admin dashboard. Complete within 10 days. Budget ₹15,000."
    )
    res = analyze_brief(text, "Risk Scenarios Test")
    assert len(res.failure_scenarios) >= 3
    for fs in res.failure_scenarios:
        assert fs.cause
        assert fs.impact
        assert fs.preventive_action
        assert "not a prediction" in fs.phrasing_note.lower()


def test_sqlite_persistence_decisions_versions_and_cascade_delete(tmp_path, monkeypatch, auth_headers):
    db_file = tmp_path / "test_briefready.db"
    hdrs = auth_headers(client, email="sqlite@briefready.test", role="user", db_name=db_file.name)

    # Save analysis
    r_create = client.post(
        "/api/analyze",
        headers=hdrs,
        json={
            "text": "We need a dental clinic booking web app with login, Razorpay payment and admin dashboard. Timeline: 6 weeks. Budget $4,500 USD.",
            "project_name": "Clinic SQLite Test",
            "save_project": True,
        },
    )
    assert r_create.status_code == 200
    body = r_create.json()
    pid = body["project_id"]
    assert pid and pid.startswith("prj_")
    initial_score = body["score"]

    # List projects
    r_list = client.get("/api/projects", headers=hdrs)
    assert r_list.status_code == 200
    assert any(p["id"] == pid for p in r_list.json())

    # Update decision -> readiness updates and reply is saved
    qid = body["questions"][0]["id"]
    r_dec = client.patch(
        f"/api/projects/{pid}/decisions",
        headers=hdrs,
        json={"question_id": qid, "status": "answered", "client_reply": "Confirmed: 2 rounds of revisions included."},
    )
    assert r_dec.status_code == 200
    updated_detail = r_dec.json()
    assert updated_detail["decisions"][qid]["status"] == "answered"
    assert "2 rounds" in updated_detail["decisions"][qid]["client_reply"]
    assert updated_detail["analysis"]["readiness"]["score"] >= initial_score

    # Update recommendation preference (kept separate from confirmed scope)
    rec_id = body["recommendations"][0]["id"]
    r_rec = client.patch(
        f"/api/projects/{pid}/recommendations",
        headers=hdrs,
        json={"rec_id": rec_id, "decision": "accept"},
    )
    assert r_rec.status_code == 200
    rec = next(r for r in r_rec.json()["analysis"]["recommendations"] if r["id"] == rec_id)
    assert rec["decision"] == "accept"
    assert rec["confirmed_scope"] is False

    # Save new brief version
    r_ver = client.post(
        f"/api/projects/{pid}/brief-versions",
        headers=hdrs,
        json={"content": "# Updated brief v2\n- Added revision cap.", "note": "Client agreed"},
    )
    assert r_ver.status_code == 200
    assert r_ver.json()["version_number"] == 2

    # Ensure child rows exist before delete
    counts_before = count_child_rows(pid)
    assert counts_before["requirements"] > 0
    assert counts_before["decisions"] > 0
    assert counts_before["brief_versions"] == 2

    # Delete project and confirm CASCADE deleted child rows
    r_del = client.delete(f"/api/projects/{pid}", headers=hdrs)
    assert r_del.status_code == 200
    assert r_del.json()["deleted"] is True

    counts_after = count_child_rows(pid)
    assert counts_after == {"requirements": 0, "decisions": 0, "brief_versions": 0}


def test_bearer_token_guard(monkeypatch, auth_headers):
    monkeypatch.setenv("BRIEFREADY_API_TOKEN", "secret-demo-token")
    hdrs = auth_headers(client, email="bearer@briefready.test", role="user", db_name="bearer.db")

    # Health stays open and reports auth_required=True
    h = client.get("/api/health")
    assert h.status_code == 200
    assert h.json()["auth_required"] is True

    # Missing bearer token rejected even with valid session
    r_no_auth = client.post(
        "/api/analyze",
        headers=hdrs,
        json={"text": "We need a website with login and Razorpay payment."},
    )
    assert r_no_auth.status_code == 401

    # Wrong bearer token rejected
    r_bad = client.post(
        "/api/analyze",
        headers={**hdrs, "Authorization": "Bearer wrong-token"},
        json={"text": "We need a website with login and Razorpay payment."},
    )
    assert r_bad.status_code == 401

    # Valid bearer token WITHOUT session token/cookie still rejected (mandatory login default)
    r_no_sess = TestClient(app).post(
        "/api/analyze",
        headers={"Authorization": "Bearer secret-demo-token"},
        json={"text": "We need a website with login and Razorpay payment."},
    )
    assert r_no_sess.status_code == 401

    # Correct bearer token + valid session token allowed
    r_ok = client.post(
        "/api/analyze",
        headers={**hdrs, "Authorization": "Bearer secret-demo-token"},
        json={"text": "We need a website with login and Razorpay payment."},
    )
    assert r_ok.status_code == 200


def test_llm_retry_fallback_and_quote_verification(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "test-fake-key-never-called-live")

    text = "We need a web app with login, Razorpay payment and admin dashboard. Budget is ₹50,000."

    # Case 1: invalid JSON twice -> retries once (2 calls total), then falls back cleanly
    calls = {"count": 0}

    def bad_transport(_provider, _key, _prompt):
        calls["count"] += 1
        return "not valid json at all {"

    res_fallback = analyze_brief(text, "LLM Fallback", llm_transport_fn=bad_transport)
    assert calls["count"] == 2
    assert res_fallback.analysis_mode == "heuristic_fallback"
    assert res_fallback.llm_warning is not None

    # Case 2: valid JSON on retry 2, including one fabricated quote -> fabricated quote downgraded!
    calls2 = {"count": 0}

    def retry_then_valid_transport(_provider, _key, _prompt):
        calls2["count"] += 1
        if calls2["count"] == 1:
            return '{"requirements": "wrong-type"}'
        return json.dumps({
            "requirements": [
                {
                    "item": "Login",
                    "status": "confirmed",
                    "evidence_quote": "login",
                    "reason": "Stated in brief.",
                    "clarification_needed": "Confirm auth type.",
                    "category": "functional",
                },
                {
                    "item": "AI Chatbot",
                    "status": "confirmed",
                    "evidence_quote": "Build a GPT-5 autonomous chatbot",
                    "reason": "Hallucinated by model.",
                    "clarification_needed": "Confirm if requested.",
                    "category": "functional",
                },
            ],
            "intent": {
                "likely_goal": "Launch a web app with admin and payment.",
                "client_references": [],
                "unspecified_details": ["Refund policy missing."],
            },
        })

    res_llm = analyze_brief(text, "LLM Retry OK", llm_transport_fn=retry_then_valid_transport)
    assert calls2["count"] == 2
    assert res_llm.analysis_mode == "llm:openai"
    by_item = {r.item: r for r in res_llm.requirements}
    assert by_item["Login"].status == "confirmed"
    assert by_item["Login"].verified_quote is True
    # Hallucinated quote MUST be downgraded from confirmed!
    assert by_item["AI Chatbot"].status == "unclear"
    assert by_item["AI Chatbot"].verified_quote is False
