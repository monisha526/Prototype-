"""Phase 7 E2E tests: BriefReady v3 AI-Powered Freelance Marketplace."""

from fastapi.testclient import TestClient

from main import app
from services.database import init_db
from services.fallback_engine import _split_feature_list_items

client = TestClient(app)


def test_currency_comma_split_bug_is_fixed():
    items = _split_feature_list_items("Budget: ₹30,000, login, Razorpay payment")
    assert any("₹30,000" in it for it in items)
    assert "login" in items


def test_ai_diagnostics_followups_and_message_draft(tmp_path, monkeypatch, auth_headers):
    monkeypatch.setenv("BRIEFREADY_DB_PATH", str(tmp_path / "ai_v3.db"))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    hdrs = auth_headers(client, email="aiv3@briefready.test", role="user", db_name="ai_v3.db")

    st = client.get("/api/ai/status", headers=hdrs)
    assert st.status_code == 200
    assert st.json()["configured"] is False
    assert "never labelled as AI" in st.json()["mode_label"]

    vf = client.post("/api/ai/verify", headers=hdrs)
    assert vf.status_code == 200
    assert vf.json()["ok"] is False

    fu = client.post(
        "/api/ai/follow-up-questions",
        headers=hdrs,
        json={
            "project_name": "Salon App",
            "source_text": "We need a booking website with login and Razorpay payment. Budget ₹30,000.",
            "previous_qa": [{"question": "Which payment gateway?", "answer": "Razorpay with UPI"}],
        },
    )
    assert fu.status_code == 200
    assert fu.json()["is_llm_response"] is False
    assert len(fu.json()["questions"]) >= 1


def test_complete_marketplace_client_freelancer_ws_milestones_reviews_admin(tmp_path, monkeypatch):
    monkeypatch.setenv("BRIEFREADY_DB_PATH", str(tmp_path / "mp_e2e.db"))
    monkeypatch.setenv("BRIEFREADY_UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.delenv("RAZORPAY_KEY_ID", raising=False)
    monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)
    init_db()

    # 1. Register Client & Freelancer
    c_reg = client.post("/api/auth/register", json={
        "full_name": "Anita Client", "email": "anita@client.test", "password": "Password1!", "role": "client"
    })
    assert c_reg.status_code == 200
    c_tok = c_reg.json()["token"]
    c_id = c_reg.json()["user"]["id"]
    c_hdr = {"X-Session-Token": c_tok}

    f_reg = client.post("/api/auth/register", json={
        "full_name": "Vikram Dev", "email": "vikram@free.test", "password": "Password1!", "role": "freelancer"
    })
    assert f_reg.status_code == 200
    f_tok = f_reg.json()["token"]
    f_id = f_reg.json()["user"]["id"]
    f_hdr = {"X-Session-Token": f_tok}

    # 2. Freelancer creates rich profile
    prof = client.put(
        "/api/freelancers/me/profile",
        headers=f_hdr,
        json={
            "headline": "Senior FastAPI & React Engineer",
            "category": "Web Development",
            "skills": ["react", "fastapi", "razorpay", "postgresql"],
            "experience_years": 6,
            "hourly_rate": 1100,
            "availability": "available",
            "bio": "Builds reliable SaaS and e-commerce apps.",
            "portfolio": [{"title": "Clinic Booking SaaS", "summary": "FastAPI + Razorpay booking", "url": "https://example.com"}],
            "certificates": [{"title": "AWS Developer", "issuer": "Amazon", "year": "2025"}],
        },
    )
    assert prof.status_code == 200
    assert "razorpay" in prof.json()["skills"]

    # 3. Client creates & publishes project with AI analysis
    mp = client.post(
        "/api/marketplace/projects",
        headers=c_hdr,
        json={
            "title": "Clinic Booking Platform",
            "category": "Web Development",
            "skills": ["react", "fastapi", "razorpay"],
            "budget_min": 30000,
            "budget_max": 60000,
            "currency": "INR",
            "timeline_days": 21,
            "description": "Need a clinic appointment booking web app with login, Razorpay payment and admin dashboard. Timeline 3 weeks.",
            "publish": True,
            "run_ai_analysis": True,
        },
    )
    assert mp.status_code == 200
    pid = mp.json()["id"]
    assert mp.json()["status"] == "open"
    assert mp.json()["analysis"] is not None

    # Secure file upload (valid .txt allowed, .exe rejected)
    bad_up = client.post(
        f"/api/marketplace/projects/{pid}/attachments",
        headers=c_hdr,
        files={"file": ("malware.exe", b"MZbad", "application/octet-stream")},
    )
    assert bad_up.status_code == 400
    good_up = client.post(
        f"/api/marketplace/projects/{pid}/attachments",
        headers=c_hdr,
        files={"file": ("requirements.txt", b"Booking slots + Razorpay GST", "text/plain")},
    )
    assert good_up.status_code == 200
    assert len(good_up.json()["attachments"]) == 1

    # 4. Explainable AI Matching recommends Vikram with reasons (owner/participant only)
    assert TestClient(app).get(f"/api/marketplace/projects/{pid}/matches").status_code == 401
    matches = client.get(f"/api/marketplace/projects/{pid}/matches", headers=c_hdr)
    assert matches.status_code == 200
    vik = next(m for m in matches.json() if m["freelancer"]["user_id"] == f_id)
    assert vik["match_score"] >= 70
    assert any("razorpay" in r.lower() for r in vik["reasons"])

    # 5. Freelancer browses & submits proposal
    browsed = client.get("/api/marketplace/projects?q=Clinic&skill=razorpay")
    assert browsed.status_code == 200
    assert any(p["id"] == pid for p in browsed.json())

    prop = client.post(
        f"/api/marketplace/projects/{pid}/proposals",
        headers=f_hdr,
        json={
            "quote_amount": 45000,
            "delivery_days": 18,
            "currency": "INR",
            "cover_letter": "I built a similar Clinic Booking SaaS with FastAPI, React and Razorpay. Ready to start!",
        },
    )
    assert prop.status_code == 200
    pr_id = prop.json()["id"]

    # 6. Client shortlists & hires freelancer (auto-creates WebSocket conversation!)
    hire = client.patch(f"/api/proposals/{pr_id}", headers=c_hdr, json={"status": "hired"})
    assert hire.status_code == 200
    assert hire.json()["status"] == "in_progress"
    assert hire.json()["hired_freelancer_id"] == f_id

    convs = client.get("/api/conversations", headers=c_hdr).json()
    conv = next(c for c in convs if c["project_id"] == pid)
    conv_id = conv["id"]

    # 7. Real-time WebSocket message + AI message drafting
    draft = client.post(
        "/api/ai/draft-message",
        headers=f_hdr,
        json={"context": "Kickoff", "goal": "Confirm milestone 1 start date"},
    )
    assert draft.status_code == 200
    assert draft.json()["draft"]

    with client.websocket_connect(f"/ws/chat/{conv_id}?token={f_tok}") as ws:
        ws.send_json({"body": "Hello Anita! Excited to start Milestone 1."})
        evt = ws.receive_json()
        assert evt["type"] == "message"
        assert "Milestone 1" in evt["message"]["body"]

    # 8. Milestones, deliverable submission, client approval & honest sandbox payment check
    ms = client.post(
        f"/api/marketplace/projects/{pid}/milestones",
        headers=c_hdr,
        json={"title": "UI & Auth", "description": "Login + slots UI", "amount": 20000, "currency": "INR", "due_date": "2027-01-10"},
    )
    assert ms.status_code == 200
    mid = ms.json()["id"]

    deliv = client.post(
        f"/api/milestones/{mid}/deliver",
        headers=f_hdr,
        json={"deliverable_note": "Delivered staging link with login and slot booking UI."},
    )
    assert deliv.status_code == 200
    assert deliv.json()["status"] == "submitted"

    appr = client.post(
        f"/api/milestones/{mid}/review",
        headers=c_hdr,
        json={"decision": "approved", "feedback": "Looks clean!"},
    )
    assert appr.status_code == 200
    assert appr.json()["status"] == "approved"

    # Without sandbox keys, MUST NOT fake a real payment!
    tx = client.post(f"/api/milestones/{mid}/pay-sandbox", headers=c_hdr)
    assert tx.status_code == 200
    assert tx.json()["status"] == "requires_gateway_key"
    assert "no escrow" in tx.json()["note"].lower()

    # 9. Complete project & bidirectional Reviews
    done = client.patch(f"/api/marketplace/projects/{pid}/status", headers=c_hdr, json={"status": "completed"})
    assert done.status_code == 200
    assert done.json()["status"] == "completed"

    assert client.post(f"/api/marketplace/projects/{pid}/reviews", headers=c_hdr, json={"rating": 5, "comment": "Super clear and fast!"}).status_code == 200
    assert client.post(f"/api/marketplace/projects/{pid}/reviews", headers=f_hdr, json={"rating": 5, "comment": "Great client!"}).status_code == 200

    f_after = client.get(f"/api/freelancers/{f_id}").json()
    assert f_after["rating_avg"] == 5.0
    assert f_after["completed_count"] == 1

    # 10. Report & Admin Moderation
    rep = client.post("/api/reports", headers=c_hdr, json={"target_type": "project", "target_id": pid, "reason": "Test dispute"}).json()
    assert client.get("/api/admin/dashboard", headers=c_hdr).status_code == 403

    from services.auth import create_admin_account
    create_admin_account("Test Admin", "admin@mp.test", "AdminSuper@2026")
    a_tok = client.post("/api/auth/login", json={"email": "admin@mp.test", "password": "AdminSuper@2026", "expected_role": "admin"}).json()["token"]
    a_hdr = {"X-Session-Token": a_tok}
    adm = client.get("/api/admin/dashboard", headers=a_hdr)
    assert adm.status_code == 200
    assert adm.json()["analytics"]["projects_total"] >= 1
    assert client.patch(f"/api/admin/disputes/{rep['id']}", headers=a_hdr, json={"status": "resolved", "admin_note": "Resolved."}).json()["status"] == "resolved"
    assert client.patch(f"/api/admin/users/{f_id}/suspend", headers=a_hdr, json={"suspend": True}).json()["is_suspended"] == 1
    assert client.get("/api/auth/me", headers=f_hdr).status_code == 401
    assert client.patch(f"/api/admin/users/{f_id}/suspend", headers=a_hdr, json={"suspend": False}).json()["is_suspended"] == 0
