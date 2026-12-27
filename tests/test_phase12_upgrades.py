"""Phase 12 tests: Negation guard, full LLM sync, strict clarification workflow, 12-section briefs, PDF exports & role fixes."""

from __future__ import annotations

import io
import json
from pathlib import Path

from docx import Document
from fastapi.testclient import TestClient

from main import app
from services.analyzer import analyze_brief
from services.database import init_db
from services.extractor import extract_document_text
from services.rate_limit import rate_limiter

client = TestClient(app)
ROOT = Path(__file__).resolve().parent.parent


def _register(name: str, email: str, role: str, password: str = "StrongPass@123"):
    r = client.post(
        "/api/auth/register",
        json={"full_name": name, "email": email, "password": password, "role": role},
    )
    assert r.status_code == 200, r.text
    client.cookies.clear()
    return r.json()["user"], {"X-Session-Token": r.json()["token"]}


def _setup_clean_db(tmp_path, monkeypatch, filename: str = "p12.db"):
    client.cookies.clear()
    rate_limiter.reset()
    monkeypatch.setenv("BRIEFREADY_DB_PATH", str(tmp_path / filename))
    monkeypatch.delenv("BRIEFREADY_DEMO_MODE", raising=False)
    init_db()


def test_negation_never_confirms_login_and_captures_exclusions():
    # Exact prompt example: "I don't need login"
    text = (
        "We need a simple bakery website with product catalog and Razorpay payment. "
        "I don't need login. Also skip admin dashboard and no delivery tracking."
    )
    res = analyze_brief(text, "No-Login Bakery")
    confirmed_names = {r.item for r in res.confirmed}
    missing_names = {r.item for r in res.missing}
    excluded_names = {e.item for e in res.excluded_requirements}

    assert "Login & Authentication" not in confirmed_names
    assert "Login & Authentication" not in missing_names
    assert "Login & Authentication" in excluded_names

    assert "Admin Dashboard" not in confirmed_names
    assert "Admin Dashboard" in excluded_names

    assert "Delivery / Order Tracking" not in confirmed_names
    assert "Delivery / Order Tracking" in excluded_names

    # Affirmative requirements still confirmed!
    assert "Product / Course Listing" in confirmed_names
    assert "Payment & Checkout" in confirmed_names

    # Integrations and dependencies must NOT suggest login flows when login is negated
    dep_reqs = {d.requirement for d in res.dependencies}
    int_names = {i.name for i in res.integrations}
    assert "Login & Authentication" not in dep_reqs
    assert not any("Reset Flow" in n for n in int_names)

    # Brief must list excluded item in Section 8 (Out-of-Scope Features)
    assert "## 8. Out-of-Scope Features" in res.brief
    oos_section = res.brief.split("## 8. Out-of-Scope Features")[1].split("## 9.")[0]
    assert "Login & Authentication" in oos_section


def test_trailing_list_and_multilingual_negation():
    cases = [
        "Build a portfolio website. Login is not required and payment is not needed. Budget ₹20,000.",
        "We need a landing page redesign, but no login or admin panel. Timeline: 2 weeks.",
        "Oru simple bakery website venum with cake catalog. Login vendam, payment vendam. Budget ₹15,000.",
        "हमें एक वेबसाइट चाहिए जिसमें उत्पाद लिस्टिंग हो। लॉगिन नहीं चाहिए। बजट ₹20,000।",
        "எங்களுக்கு ஒரு வெப்சைட் வேண்டும். லாகின் வேண்டாம். பட்ஜெட் ₹20,000.",
    ]
    for sample in cases:
        res = analyze_brief(sample, "Negation Case")
        confirmed_names = {r.item for r in res.confirmed}
        assert "Login & Authentication" not in confirmed_names, f"False confirmed login for: {sample}"


def test_word_boundary_matching_avoids_false_positives():
    text = "We need a company website with an author bio page and a public product roadmap. Budget is ₹30,000."
    res = analyze_brief(text, "Boundary Test")
    confirmed_names = {r.item for r in res.confirmed}
    # "author" must NOT match "auth" (Login); "roadmap" must NOT match "map " (Maps)
    assert "Login & Authentication" not in confirmed_names
    assert "Maps & Location" not in confirmed_names


def test_llm_negation_guard_and_full_downstream_sync(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "test-fake-key-p12")

    src = "We need a course catalog website with Razorpay payment. I don't need login."

    def llm_mock(_provider, _key, _prompt):
        return json.dumps({
            "requirements": [
                {
                    "item": "Login & Authentication",
                    "status": "confirmed",
                    "evidence_quote": "login",
                    "reason": "Wrongly confirmed by LLM.",
                    "clarification_needed": "Confirm auth.",
                    "category": "functional",
                },
                {
                    "item": "Course Catalog",
                    "status": "confirmed",
                    "evidence_quote": "course catalog",
                    "reason": "Stated explicitly.",
                    "clarification_needed": "Confirm count.",
                    "category": "functional",
                },
                {
                    "item": "Refund Policy",
                    "status": "missing",
                    "evidence_quote": None,
                    "reason": "Not mentioned.",
                    "clarification_needed": "What is the refund window for courses?",
                    "category": "commercial",
                },
            ],
            "excluded_items": [
                {
                    "item": "Mobile App",
                    "evidence_quote": "I don't need login",
                    "reason": "Explicit exclusion test.",
                    "category": "functional",
                }
            ],
            "extra_questions": [
                "Will course videos require download protection or watermark overlay?"
            ],
        })

    res = analyze_brief(src, "LLM Sync Test", llm_transport_fn=llm_mock)
    assert res.analysis_mode == "llm:openai"
    confirmed_names = {r.item for r in res.confirmed}
    excl_names = {e.item for e in res.excluded_requirements}
    assert "Login & Authentication" not in confirmed_names
    assert "Login & Authentication" in excl_names
    assert "Course Catalog" in confirmed_names

    # Downstream brief and questions MUST reflect LLM output and extra_questions!
    assert "Course Catalog" in res.brief
    assert "download protection" in " ".join(q.question.lower() for q in res.questions)
    assert "download protection" in res.brief.lower()


def test_all_12_sections_in_analysis_brief():
    text = (
        "We need an e-commerce store with product catalog and Razorpay payment. "
        "I don't need login. Budget ₹35,000 within 4 weeks."
    )
    res = analyze_brief(text, "12-Section Brief Test")
    expected_headings = [
        "## 1. Project Overview",
        "## 2. Original Client Requirements",
        "## 3. Confirmed Requirements",
        "## 4. Unclear Requirements",
        "## 5. Unresolved Questions",
        "## 6. Project Scope",
        "## 7. In-Scope Features",
        "## 8. Out-of-Scope Features",
        "## 9. Expected Deliverables",
        "## 10. Technical Requirements",
        "## 11. Clarification History",
        "## 12. Final Approval Status",
    ]
    for h in expected_headings:
        assert h in res.brief, f"Missing heading: {h}"


def test_workflow_vague_answers_verification_history_and_pdf_export(tmp_path, monkeypatch):
    _setup_clean_db(tmp_path, monkeypatch, "wf_p12.db")
    _, c_hdr = _register("Client One", "c1@test.com", "client")
    _, f_hdr = _register("Freelancer One", "f1@test.com", "freelancer")
    _, other_f_hdr = _register("Other Freelancer", "f2@test.com", "freelancer")

    # 1. Client saves & submits brief containing explicit negation ("I don't need login")
    draft = client.post(
        "/api/workflow/drafts",
        headers=c_hdr,
        json={
            "project_name": "Bakery Catalog Site",
            "details_text": "We need a bakery website with cake catalog and Razorpay payment. I don't need login. Make it look nice.",
            "budget_hint": "₹30,000",
            "timeline_hint": "3 weeks",
            "freelancer_email": "f1@test.com",
        },
    ).json()
    wf_id = draft["id"]
    sub = client.post(f"/api/workflow/drafts/{wf_id}/submit", headers=c_hdr).json()
    assert sub["status"] == "awaiting_freelancer"
    assert any(e["item"] == "Login & Authentication" for e in sub["excluded_items"])
    assert all(c["item"] != "Login & Authentication" for c in sub["confirmed_items"])

    # Unauthorized freelancer blocked
    assert client.get(f"/api/workflow/{wf_id}", headers=other_f_hdr).status_code == 403
    assert client.get(f"/api/workflow/{wf_id}/export-pdf", headers=other_f_hdr).status_code == 403

    # 2. Freelancer sends questions
    unconf = sub["unconfirmed_items"]
    assert len(unconf) >= 2
    rev = client.post(
        f"/api/workflow/{wf_id}/freelancer-review",
        headers=f_hdr,
        json={
            "overall_opinion": "Confirm catalog count and revision rounds before kickoff.",
            "items": [{"item_id": it["id"], "bucket": "unconfirmed", "question": f"Specify {it['item']}?"} for it in unconf],
        },
    )
    assert rev.status_code == 200
    assert rev.json()["status"] == "questions_sent"
    assert len(rev.json()["clarification_history"]) >= len(unconf)

    # 3. Client answers: vague answers MUST NOT be auto-confirmed!
    vague_samples = ["yes", "ok", "sure", "depends on budget", "maybe later", "TBD", "standard"]
    answers = []
    for idx, it in enumerate(rev.json()["unconfirmed_items"]):
        if idx == 0:
            answers.append({"item_id": it["id"], "answer": "Include 2 revision rounds and host on Render."})
        else:
            answers.append({"item_id": it["id"], "answer": vague_samples[(idx - 1) % len(vague_samples)]})

    resp = client.post(
        f"/api/workflow/{wf_id}/client-respond",
        headers=c_hdr,
        json={"answers": answers, "extra_notes": ""},
    ).json()
    assert resp["status"] == "awaiting_approval"
    first_id = unconf[0]["id"]
    first_obj = next(x for x in resp["confirmed_items"] if x["id"] == first_id)
    assert first_obj["answer_status"] == "answered"
    assert first_obj["freelancer_verified"] is False  # waits for freelancer verification!

    for u_item in unconf[1:]:
        assert any(x["id"] == u_item["id"] and x["answer_status"] == "needs_clarification" for x in resp["unconfirmed_items"])

    # 4. Freelancer explicitly verifies first item and rejects it back, then excludes second
    assert client.post(
        f"/api/workflow/{wf_id}/verify-item",
        headers=c_hdr,
        json={"item_id": first_id, "action": "verify"},
    ).status_code == 403  # client cannot verify!

    v1 = client.post(
        f"/api/workflow/{wf_id}/verify-item",
        headers=f_hdr,
        json={"item_id": first_id, "action": "verify", "note": "Clear and feasible."},
    ).json()
    v1_item = next(x for x in v1["confirmed_items"] if x["id"] == first_id)
    assert v1_item["freelancer_verified"] is True
    assert v1_item["answer_status"] == "verified"

    second_id = unconf[1]["id"]
    v2 = client.post(
        f"/api/workflow/{wf_id}/verify-item",
        headers=f_hdr,
        json={"item_id": second_id, "action": "exclude", "note": "Deferred to Phase 2."},
    ).json()
    assert any(x["id"] == second_id for x in v2["excluded_items"])

    # 5. Approve -> 12-section final brief + valid PDF export!
    appr = client.post(
        f"/api/workflow/{wf_id}/approve",
        headers=f_hdr,
        json={"closing_note": "Kickoff Monday!", "overrides": []},
    ).json()
    assert appr["status"] == "approved"
    for h in [
        "## 1. Project Overview",
        "## 2. Original Client Requirements",
        "## 3. Confirmed Requirements",
        "## 4. Unclear Requirements",
        "## 5. Unresolved Questions",
        "## 6. Project Scope",
        "## 7. In-Scope Features",
        "## 8. Out-of-Scope Features",
        "## 9. Expected Deliverables",
        "## 10. Technical Requirements",
        "## 11. Clarification History",
        "## 12. Final Approval Status",
    ]:
        assert h in appr["final_response_text"], f"Missing workflow brief section: {h}"

    pdf_r = client.get(f"/api/workflow/{wf_id}/export-pdf", headers=c_hdr)
    assert pdf_r.status_code == 200
    assert pdf_r.headers["content-type"] == "application/pdf"
    assert pdf_r.content.startswith(b"%PDF")
    assert len(pdf_r.content) > 500


def test_project_brief_versions_pdf_export_and_auth(tmp_path, monkeypatch):
    _setup_clean_db(tmp_path, monkeypatch, "pdf_p12.db")
    _, owner_hdr = _register("Owner", "owner@test.com", "freelancer")
    _, stranger_hdr = _register("Stranger", "stranger@test.com", "freelancer")

    created = client.post(
        "/api/analyze",
        headers=owner_hdr,
        json={
            "text": "Need a clinic booking web app with Razorpay payment and admin dashboard. Budget ₹45,000 within 4 weeks.",
            "project_name": "Clinic PDF Test",
            "save_project": True,
        },
    ).json()
    pid = created["project_id"]

    # Create v2 version
    v2 = client.post(
        f"/api/projects/{pid}/brief-versions",
        headers=owner_hdr,
        json={"content": "# Clinic PDF Test\n\n## 1. Project Overview\nUpdated v2 scope with ₹45,000 budget.", "note": "Scope v2"},
    ).json()
    vid = v2["id"]
    assert v2["version_number"] == 2

    # Retrieve specific previous version
    fetched = client.get(f"/api/projects/{pid}/brief-versions/{vid}", headers=owner_hdr)
    assert fetched.status_code == 200
    assert "Updated v2 scope" in fetched.json()["content"]

    # PDF exports return real PDFs with auth enforced
    assert TestClient(app).post("/api/briefs/export-pdf", json={"project_name": "X", "markdown": "hello"}).status_code == 401
    assert client.get(f"/api/projects/{pid}/export-pdf", headers=stranger_hdr).status_code == 403
    assert client.get(f"/api/projects/{pid}/brief-versions/{vid}/export-pdf", headers=stranger_hdr).status_code == 403

    r_pdf = client.get(f"/api/projects/{pid}/export-pdf", headers=owner_hdr)
    assert r_pdf.status_code == 200 and r_pdf.content.startswith(b"%PDF")

    r_vpdf = client.get(f"/api/projects/{pid}/brief-versions/{vid}/export-pdf", headers=owner_hdr)
    assert r_vpdf.status_code == 200 and r_vpdf.content.startswith(b"%PDF")

    r_direct = client.post(
        "/api/briefs/export-pdf",
        headers=owner_hdr,
        json={"project_name": "Direct Export", "markdown": created["brief"]},
    )
    assert r_direct.status_code == 200 and r_direct.content.startswith(b"%PDF")

    # Updating a decision appends clarification history and refreshes stored brief
    qid = created["questions"][0]["id"]
    dec = client.patch(
        f"/api/projects/{pid}/decisions",
        headers=owner_hdr,
        json={"question_id": qid, "status": "answered", "client_reply": "2 rounds of revisions included."},
    ).json()
    assert len(dec["analysis"]["clarification_history"]) >= 1
    assert "2 rounds of revisions included" in dec["analysis"]["brief"]


def test_docx_header_footer_extraction():
    doc = Document()
    doc.sections[0].header.paragraphs[0].text = "ACME Clinic Project Brief Header"
    doc.add_paragraph("We need a patient booking website with Razorpay checkout.")
    buf = io.BytesIO()
    doc.save(buf)
    ftype, extracted = extract_document_text("acme.docx", buf.getvalue())
    assert ftype == "docx"
    assert "ACME Clinic Project Brief Header" in extracted
    assert "Razorpay checkout" in extracted


def test_frontend_role_fixes_static_check():
    wf_js = (ROOT / "static" / "workflow.js").read_text(encoding="utf-8")
    app_js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
    assert "user@briefready.demo" not in wf_js
    assert 'user.role === "freelancer"' in wf_js
    assert 'user.role === "admin"' in wf_js
    assert 'currentUser.role === "freelancer"' in app_js
    assert 'downloadPdfBtn' in app_js


def test_llm_non_canonical_names_still_trigger_guardrails_priorities_intent_and_dedup(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-fake-key-noncanonical")

    src = (
        "Need an e-commerce website like Amazon with product listing and Razorpay payment. "
        "I don't need login. Budget is ₹15,000 within 10 days."
    )

    def _mock_llm(_provider, _key, _prompt):
        return json.dumps({
            "requirements": [
                {
                    "item": "User Login",
                    "status": "confirmed",
                    "evidence_quote": "login",
                    "reason": "Wrongly confirmed by LLM.",
                    "clarification_needed": "Confirm auth method.",
                    "category": "functional",
                },
                {
                    "item": "Razorpay Checkout",
                    "status": "confirmed",
                    "evidence_quote": "Razorpay payment",
                    "reason": "Explicitly requested.",
                    "clarification_needed": "Confirm webhooks.",
                    "category": "functional",
                },
                {
                    "item": "Revisions Policy",
                    "status": "missing",
                    "evidence_quote": None,
                    "reason": "Not stated in brief.",
                    "clarification_needed": "How many revision rounds are included?",
                    "category": "governance",
                },
                {
                    "item": "Hosting Setup",
                    "status": "missing",
                    "evidence_quote": None,
                    "reason": "Not stated in brief.",
                    "clarification_needed": "Who owns hosting and domain?",
                    "category": "operations",
                },
            ],
            "intent": {
                "likely_goal": "Launch an online store.",
                "client_references": ["Amazon"],
                "unspecified_details": ["Shipping carrier details missing."],
            },
            "extra_questions": [],
        })

    res = analyze_brief(src, "Non-Canonical LLM Test", llm_transport_fn=_mock_llm)
    assert res.analysis_mode == "llm:gemini"

    # Bug A: guardrails, scope-creep risks, expectations, failure scenarios, and high-priority Qs work
    guardrail_titles = {g.title for g in res.guardrail_clauses}
    assert "Revision & Change-Request Limit" in guardrail_titles
    assert "Third-Party Costs & Ownership" in guardrail_titles

    sc_titles = {s.title for s in res.scope_creep_risks}
    assert "Unbounded revision cycles" in sc_titles
    assert "Hidden DevOps & post-launch support drift" in sc_titles

    resp_exp = next(e for e in res.expectations if e.dimension == "responsibilities")
    assert "unspecified" in resp_exp.current_state.lower()

    assert any("feedback loop" in fs.title.lower() for fs in res.failure_scenarios)
    assert any(q.topic == "Revisions Policy" and q.priority == "high" for q in res.questions)

    # Bug B: deterministic "like amazon" reference and gap expansion preserved & merged with LLM intent
    assert "like amazon" in res.intent.client_references
    assert "Amazon" not in res.intent.client_references
    assert any("amazon" in u.lower() and "multi-vendor" in u.lower() for u in res.intent.unspecified_details)
    assert "Shipping carrier details missing." in res.intent.unspecified_details

    # Bug C: login exclusion is NOT duplicated as both canonical and LLM label
    login_excls = [e for e in res.excluded_requirements if "login" in e.item.lower()]
    assert len(login_excls) == 1
    assert all("login" not in r.item.lower() for r in res.confirmed)


def test_env_isolation_blocks_project_root_dotenv_leak(monkeypatch):
    from services import env_loader, llm_provider

    # Confirm conftest redirected ENV_FILE away from PROJECT_ROOT/.env
    assert env_loader.ENV_FILE != (env_loader.PROJECT_ROOT / ".env")
    ver_none = llm_provider.verify_llm_connection()
    assert ver_none["error_reason"] == "NO_API_KEY_CONFIGURED"

    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    ver_miss = llm_provider.verify_llm_connection()
    assert ver_miss["error_reason"] == "MISSING_API_KEY"
