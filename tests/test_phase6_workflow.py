"""Phase 6 tests: End-to-end Client <-> Freelancer Draft, Split, Review, Q&A, Re-Split, Approval & Final Response workflow."""

from fastapi.testclient import TestClient

from main import app
from services.database import init_db

client = TestClient(app)


def _login(email: str, password: str, role: str) -> str:
    r = client.post(
        "/api/auth/login",
        json={"email": email, "password": password, "expected_role": role},
    )
    assert r.status_code == 200
    return r.json()["token"]


def test_complete_client_freelancer_approval_workflow(tmp_path, monkeypatch):
    monkeypatch.setenv("BRIEFREADY_DB_PATH", str(tmp_path / "wf.db"))
    monkeypatch.setenv("BRIEFREADY_DEMO_MODE", "1")
    init_db()

    user_tok = _login("user@briefready.demo", "User@1234", "user")
    client_tok = _login("client@briefready.demo", "Client@1234", "client")

    u_hdr = {"X-Session-Token": user_tok}
    c_hdr = {"X-Session-Token": client_tok}

    # Anonymous rejected
    assert TestClient(app).get("/api/workflow").status_code == 401

    # 1. Client saves project details as a private Draft
    d1 = client.post(
        "/api/workflow/drafts",
        headers=c_hdr,
        json={
            "project_name": "Salon Booking Portal",
            "details_text": "We want a nice booking website like UrbanCompany with login and Razorpay payment.",
            "budget_hint": "₹25,000",
            "timeline_hint": "15 days",
            "freelancer_email": "user@briefready.demo",
        },
    )
    assert d1.status_code == 200
    wf = d1.json()
    wf_id = wf["id"]
    assert wf["status"] == "draft"

    # Freelancer must NOT see unsubmitted private client draft
    u_dash_early = client.get("/api/workflow", headers=u_hdr).json()
    assert all(x["id"] != wf_id for x in u_dash_early["workflows"])

    # Client updates the Draft before submitting
    d2 = client.post(
        "/api/workflow/drafts",
        headers=c_hdr,
        json={
            "workflow_id": wf_id,
            "project_name": "Salon Booking Portal v1",
            "details_text": "We want a nice booking website like UrbanCompany with login, Razorpay payment, and admin dashboard.",
            "budget_hint": "₹25,000",
            "timeline_hint": "15 days",
            "freelancer_email": "user@briefready.demo",
        },
    )
    assert d2.status_code == 200
    assert d2.json()["project_name"] == "Salon Booking Portal v1"

    # 2. Client submits Draft -> auto-split into Confirmed & Unconfirmed + alert Freelancer
    sub = client.post(f"/api/workflow/drafts/{wf_id}/submit", headers=c_hdr)
    assert sub.status_code == 200
    wf_sub = sub.json()
    assert wf_sub["status"] == "awaiting_freelancer"
    assert wf_sub["round_number"] == 1
    assert len(wf_sub["confirmed_items"]) >= 1
    assert len(wf_sub["unconfirmed_items"]) >= 1

    # Freelancer receives unread notification
    u_dash = client.get("/api/workflow", headers=u_hdr).json()
    assert u_dash["unread_count"] >= 1
    assert any(x["id"] == wf_id for x in u_dash["workflows"])

    # Role guard: Client cannot submit freelancer review
    assert client.post(
        f"/api/workflow/{wf_id}/freelancer-review",
        headers=c_hdr,
        json={"overall_opinion": "nope", "items": []},
    ).status_code == 403

    # 3. Freelancer adds suggestion/opinion + sends Unconfirmed questions to Client
    unconf = wf_sub["unconfirmed_items"]
    feedback = [
        {
            "item_id": it["id"],
            "bucket": "unconfirmed",
            "suggestion": "Keep Phase 1 focused on core booking first.",
            "question": f"Please confirm exact scope for {it['item']}?",
        }
        for it in unconf
    ]
    rev = client.post(
        f"/api/workflow/{wf_id}/freelancer-review",
        headers=u_hdr,
        json={
            "overall_opinion": "Great idea — recommend confirming hosting, revisions, and payment refund rules before kickoff.",
            "items": feedback,
        },
    )
    assert rev.status_code == 200
    wf_rev = rev.json()
    assert wf_rev["status"] == "questions_sent"
    assert "confirming hosting" in wf_rev["freelancer_opinion"]

    # Client receives unread notification with questions
    c_dash = client.get("/api/workflow", headers=c_hdr).json()
    assert c_dash["unread_count"] >= 1

    # 4. Client responds -> one concrete answer moves to Confirmed, one vague reply stays Unconfirmed!
    answers = []
    for idx, it in enumerate(wf_rev["unconfirmed_items"]):
        if idx == 0:
            answers.append({"item_id": it["id"], "answer": "Confirmed: 2 rounds of design revisions included and Vercel hosting."})
        else:
            answers.append({"item_id": it["id"], "answer": "maybe later"})
    resp = client.post(
        f"/api/workflow/{wf_id}/client-respond",
        headers=c_hdr,
        json={"answers": answers, "extra_notes": ""},
    )
    assert resp.status_code == 200
    wf_resplit = resp.json()
    assert wf_resplit["status"] == "awaiting_approval"
    assert wf_resplit["round_number"] == 2
    first_item_id = unconf[0]["id"]
    assert any(x["id"] == first_item_id for x in wf_resplit["confirmed_items"])
    if len(unconf) > 1:
        assert any(x["id"] == unconf[1]["id"] for x in wf_resplit["unconfirmed_items"])

    # Role guard: Client cannot self-approve
    assert client.post(
        f"/api/workflow/{wf_id}/approve",
        headers=c_hdr,
        json={"closing_note": "self approve"},
    ).status_code == 403

    # 5. User (Freelancer) approves final split -> delivers Final Response to BOTH User & Client!
    appr = client.post(
        f"/api/workflow/{wf_id}/approve",
        headers=u_hdr,
        json={"closing_note": "Approved! Starting Phase 1 on Monday.", "overrides": []},
    )
    assert appr.status_code == 200
    wf_final = appr.json()
    assert wf_final["status"] == "approved"
    assert wf_final["approved_at"] is not None
    assert "FINAL APPROVED BRIEF RESPONSE" in wf_final["final_response_text"]
    assert "Approved! Starting Phase 1 on Monday." in wf_final["final_response_text"]
    assert len(wf_final["history_log"]) >= 5

    # Both User and Client received the final delivery notification!
    u_notifs = client.get("/api/workflow", headers=u_hdr).json()["notifications"]
    c_notifs = client.get("/api/workflow", headers=c_hdr).json()["notifications"]
    assert any("Final response delivered" in n["title"] for n in u_notifs)
    assert any("Approved final brief" in n["title"] for n in c_notifs)

    # Mark read works
    mr = client.post("/api/workflow/notifications/read", headers=u_hdr)
    assert mr.status_code == 200
    assert mr.json()["marked_read"] >= 1
    assert client.get("/api/workflow", headers=u_hdr).json()["unread_count"] == 0
