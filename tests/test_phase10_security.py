"""Phase 10 security tests: mandatory auth, strict ownership (IDOR), file ACLs, demo-mode off,
rate limiting, PBKDF2 600k upgrade, pypdf>=7.2.0 extraction, email verify/reset, Razorpay verify/webhook,
security headers, and XSS URL sanitization.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import re
import subprocess

import httpx
import pytest
from fastapi.testclient import TestClient

import services.payments as payments_svc
from main import app
from services import auth as auth_svc
from services.database import _connect, init_db
from services.email_service import set_test_outbox
from services.extractor import extract_document_text
from services.rate_limit import rate_limiter

client = TestClient(app)


def _setup_db(tmp_path, monkeypatch, name: str = "sec.db", demo: bool = False):
    client.cookies.clear()
    rate_limiter.reset()
    monkeypatch.setenv("BRIEFREADY_DB_PATH", str(tmp_path / name))
    monkeypatch.setenv("BRIEFREADY_UPLOAD_DIR", str(tmp_path / "uploads"))
    if demo:
        monkeypatch.setenv("BRIEFREADY_DEMO_MODE", "1")
    else:
        monkeypatch.delenv("BRIEFREADY_DEMO_MODE", raising=False)
    init_db()


def _register(name: str, email: str, role: str = "client", password: str = "StrongPass@123"):
    r = client.post(
        "/api/auth/register",
        json={"full_name": name, "email": email, "password": password, "role": role},
    )
    assert r.status_code == 200, r.text
    client.cookies.clear()
    d = r.json()
    return d["user"], {"X-Session-Token": d["token"]}


def test_mandatory_login_by_default_and_public_marketplace_scope(tmp_path, monkeypatch):
    _setup_db(tmp_path, monkeypatch, "auth_default.db", demo=False)

    # Private routes reject anonymous requests with 401 by default (no env flag needed!)
    private_gets = [
        "/api/auth/me",
        "/api/projects",
        "/api/assistant/history",
        "/api/workflow",
        "/api/ai/status",
        "/api/payments/status",
        "/api/payments/transactions",
        "/api/conversations",
        "/api/notifications",
        "/api/files/fil_nonexistent",
        "/api/marketplace/projects/mp_x/matches",
        "/api/marketplace/projects/mp_x/milestones",
        "/api/admin/dashboard",
    ]
    for path in private_gets:
        assert client.get(path).status_code == 401, f"Expected 401 for anonymous GET {path}"

    private_posts = [
        ("/api/analyze", {"text": "Need a website with login and payment gateway. Budget ₹30,000."}),
        ("/api/compare", {"previous_text": "Need login and payment.", "new_text": "Need login, payment, and mobile app."}),
        ("/api/assistant/chat", {"message": "hello"}),
        ("/api/ai/verify", {}),
        ("/api/ai/follow-up-questions", {"source_text": "Need a booking portal with Razorpay and login."}),
        ("/api/ai/draft-message", {"goal": "Confirm deadline"}),
    ]
    for path, body in private_posts:
        assert client.post(path, json=body).status_code == 401, f"Expected 401 for anonymous POST {path}"

    # Anonymous cannot filter ?mine=true or ?hired_me=true
    assert client.get("/api/marketplace/projects?mine=true").status_code == 401
    assert client.get("/api/marketplace/projects?hired_me=true").status_code == 401

    # Public routes remain accessible
    h = client.get("/api/health")
    assert h.status_code == 200
    assert h.json()["require_login"] is True
    assert h.json()["demo_mode"] is False
    # Security headers present
    assert h.headers.get("x-content-type-options") == "nosniff"
    assert h.headers.get("x-frame-options") == "DENY"
    assert "microphone=(self)" in (h.headers.get("permissions-policy") or "")
    assert "content-security-policy" in {k.lower() for k in h.headers.keys()}

    assert client.get("/api/marketplace/categories").status_code == 200
    assert client.get("/api/marketplace/projects").status_code == 200
    assert client.get("/api/freelancers").status_code == 200


def test_ownership_checks_block_unrelated_freelancer_on_projects_and_workflows(tmp_path, monkeypatch):
    _setup_db(tmp_path, monkeypatch, "idor.db", demo=False)

    owner_c, c_hdr = _register("Alice Client", "alice@test.com", "client")
    assigned_f, f1_hdr = _register("Bob Assigned", "bob@test.com", "freelancer")
    evil_f, f2_hdr = _register("Eve Unrelated", "eve@test.com", "freelancer")
    admin_u = auth_svc.create_admin_account("Admin User", "rootadmin@test.com", "AdminSuper@2026")
    adm_login = client.post("/api/auth/login", json={"email": "rootadmin@test.com", "password": "AdminSuper@2026", "expected_role": "admin"}).json()
    client.cookies.clear()
    adm_hdr = {"X-Session-Token": adm_login["token"]}

    # 1. Legacy BriefReady project: Client creates -> Eve MUST NOT read, modify, reassign, or delete!
    p = client.post(
        "/api/analyze",
        headers=c_hdr,
        json={
            "text": "Need an e-commerce store with login, Razorpay payment, and admin dashboard. Budget ₹40,000. Launch in 15 days.",
            "project_name": "Alice Private Brief",
            "save_project": True,
        },
    )
    assert p.status_code == 200
    pid = p.json()["project_id"]

    # Eve cannot see it in list, read, assign, update, or delete
    assert client.get("/api/projects", headers=f2_hdr).json() == []
    assert client.get(f"/api/projects/{pid}", headers=f2_hdr).status_code == 403
    assert client.patch(f"/api/projects/{pid}/assign-client", headers=f2_hdr, json={"client_email": "eve@test.com"}).status_code == 403
    assert client.patch(f"/api/projects/{pid}/decisions", headers=f2_hdr, json={"question_id": "q-1", "status": "answered", "client_reply": "hack"}).status_code == 403
    assert client.delete(f"/api/projects/{pid}", headers=f2_hdr).status_code == 403
    # Anonymous also blocked
    assert client.get(f"/api/projects/{pid}").status_code == 401
    assert client.delete(f"/api/projects/{pid}").status_code == 401
    # Owner & Admin succeed
    assert client.get(f"/api/projects/{pid}", headers=c_hdr).status_code == 200
    assert client.get(f"/api/projects/{pid}", headers=adm_hdr).status_code == 200

    # 2. Client Workflow private draft: Eve AND even assigned Bob cannot read draft before submit!
    wf = client.post(
        "/api/workflow/drafts",
        headers=c_hdr,
        json={
            "project_name": "Alice Secret Draft",
            "details_text": "Confidential mobile banking prototype with login and Razorpay integration.",
            "budget_hint": "₹90,000",
            "timeline_hint": "30 days",
            "freelancer_email": "bob@test.com",
        },
    ).json()
    wf_id = wf["id"]

    assert client.get(f"/api/workflow/{wf_id}").status_code == 401
    assert client.get(f"/api/workflow/{wf_id}", headers=f2_hdr).status_code == 403
    assert client.get(f"/api/workflow/{wf_id}", headers=f1_hdr).status_code == 403
    assert client.delete(f"/api/workflow/{wf_id}", headers=f2_hdr).status_code == 403
    assert client.get(f"/api/workflow/{wf_id}", headers=c_hdr).status_code == 200
    assert client.get(f"/api/workflow/{wf_id}", headers=adm_hdr).status_code == 200

    # Submit draft -> assigned Bob can view & review, unrelated Eve still blocked!
    assert client.post(f"/api/workflow/drafts/{wf_id}/submit", headers=c_hdr).status_code == 200
    assert client.get(f"/api/workflow/{wf_id}", headers=f1_hdr).status_code == 200
    assert client.get(f"/api/workflow/{wf_id}", headers=f2_hdr).status_code == 403
    assert client.post(f"/api/workflow/{wf_id}/freelancer-review", headers=f2_hdr, json={"overall_opinion": "hijack", "items": []}).status_code == 403
    assert client.post(f"/api/workflow/{wf_id}/approve", headers=f2_hdr, json={"closing_note": "hijack"}).status_code == 403
    assert client.delete(f"/api/workflow/{wf_id}", headers=f2_hdr).status_code == 403
    assert client.get("/api/workflow", headers=f2_hdr).json()["workflows"] == []

    # Assigned Bob CAN review
    assert client.post(f"/api/workflow/{wf_id}/freelancer-review", headers=f1_hdr, json={"overall_opinion": "Looks clear!", "items": []}).status_code == 200

    # 3. Marketplace draft, milestones & AI matching hidden from anonymous & Eve
    mp_draft = client.post(
        "/api/marketplace/projects",
        headers=c_hdr,
        json={
            "title": "Secret Draft Store",
            "category": "E-commerce",
            "skills": ["react", "fastapi"],
            "description": "Need a confidential e-commerce portal with Razorpay and admin dashboard.",
            "budget_min": 20000,
            "budget_max": 40000,
            "publish": False,
        },
    ).json()
    mp_id = mp_draft["id"]

    assert client.get("/api/marketplace/projects?status=draft").json() == []
    assert client.get(f"/api/marketplace/projects/{mp_id}").status_code == 401
    assert client.get(f"/api/marketplace/projects/{mp_id}", headers=f2_hdr).status_code == 403
    assert client.get(f"/api/marketplace/projects/{mp_id}/milestones").status_code == 401
    assert client.get(f"/api/marketplace/projects/{mp_id}/milestones", headers=f2_hdr).status_code == 403
    assert client.get(f"/api/marketplace/projects/{mp_id}/matches").status_code == 401
    assert client.get(f"/api/marketplace/projects/{mp_id}/matches", headers=f2_hdr).status_code == 403
    assert client.get(f"/api/marketplace/projects/{mp_id}", headers=c_hdr).status_code == 200
    assert client.get(f"/api/marketplace/projects/{mp_id}/milestones", headers=c_hdr).status_code == 200
    assert client.get(f"/api/marketplace/projects/{mp_id}/matches", headers=c_hdr).status_code == 200

    # Clean up owner delete works on legacy project
    assert client.delete(f"/api/projects/{pid}", headers=c_hdr).status_code == 200


def test_file_download_and_attachment_authorization(tmp_path, monkeypatch):
    _setup_db(tmp_path, monkeypatch, "files.db", demo=False)

    alice, c_hdr = _register("Alice Client", "alice@files.com", "client")
    bob, f1_hdr = _register("Bob Hired", "bob@files.com", "freelancer")
    eve, f2_hdr = _register("Eve Attacker", "eve@files.com", "freelancer")

    proj = client.post(
        "/api/marketplace/projects",
        headers=c_hdr,
        json={
            "title": "File ACL Test Store",
            "category": "Web Development",
            "skills": ["python"],
            "description": "Need a secure web application with document upload and payment support.",
            "budget_min": 15000,
            "budget_max": 30000,
            "publish": True,
        },
    ).json()
    mp_id = proj["id"]

    # Bob submits proposal and gets hired
    pr = client.post(
        f"/api/marketplace/projects/{mp_id}/proposals",
        headers=f1_hdr,
        json={"cover_letter": "I can build this securely with FastAPI and React right away.", "quote_amount": 20000, "delivery_days": 10},
    ).json()
    client.patch(f"/api/proposals/{pr['id']}", headers=c_hdr, json={"status": "hired"})

    # Alice uploads a private project document
    up = client.post(
        f"/api/marketplace/projects/{mp_id}/attachments",
        headers=c_hdr,
        files={"file": ("specs.txt", b"Private client specification", "text/plain")},
    )
    assert up.status_code == 200
    file_id = up.json()["attachments"][0]["id"]

    # Anonymous blocked (401), Eve blocked (403), Alice & hired Bob allowed (200)
    assert client.get(f"/api/files/{file_id}").status_code == 401
    assert client.get(f"/api/files/{file_id}", headers=f2_hdr).status_code == 403
    r_ok = client.get(f"/api/files/{file_id}", headers=f1_hdr)
    assert r_ok.status_code == 200
    assert "attachment" in (r_ok.headers.get("content-disposition") or "").lower()
    assert r_ok.headers.get("x-content-type-options") == "nosniff"
    assert r_ok.content == b"Private client specification"

    # Eve cannot upload into Alice's project
    assert client.post(
        f"/api/files/upload?context_type=project&context_id={mp_id}",
        headers=f2_hdr,
        files={"file": ("bad.txt", b"evil", "text/plain")},
    ).status_code == 403

    # Eve uploads her own private file; Bob cannot attach Eve's file to milestone deliverable or chat!
    eve_up = client.post(
        "/api/files/upload",
        headers=f2_hdr,
        files={"file": ("eve_secret.txt", b"Eve private file", "text/plain")},
    ).json()
    eve_file_id = eve_up["id"]

    ms = client.post(
        f"/api/marketplace/projects/{mp_id}/milestones",
        headers=c_hdr,
        json={"title": "Milestone 1", "amount": 5000},
    ).json()
    assert client.post(
        f"/api/milestones/{ms['id']}/deliver",
        headers=f1_hdr,
        json={"deliverable_note": "Trying to attach someone else's file.", "file_id": eve_file_id},
    ).status_code == 403

    convs = client.get("/api/conversations", headers=f1_hdr).json()
    conv_id = convs[0]["id"]
    assert client.post(
        f"/api/conversations/{conv_id}/messages",
        headers=f1_hdr,
        json={"body": "stolen file", "attachment_file_id": eve_file_id},
    ).status_code == 403


def test_demo_mode_off_by_default_and_no_default_admin(tmp_path, monkeypatch):
    _setup_db(tmp_path, monkeypatch, "nodemo.db", demo=False)

    # Zero demo accounts or default admin exist
    with _connect() as conn:
        count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    assert count == 0
    assert client.post("/api/auth/login", json={"email": "admin@briefready.demo", "password": "Admin@1234"}).status_code == 401
    assert client.get("/api/auth/demo-accounts").status_code == 404

    # CLI helper creates admin with chosen password
    prof = auth_svc.create_admin_account("Owner Admin", "owner@company.org", "MyChosenAdmin#2026")
    assert prof.role == "admin"
    ok = client.post("/api/auth/login", json={"email": "owner@company.org", "password": "MyChosenAdmin#2026", "expected_role": "admin"})
    assert ok.status_code == 200


def test_rate_limiting_login_register_and_ai_routes(tmp_path, monkeypatch):
    _setup_db(tmp_path, monkeypatch, "rl.db", demo=False)
    _user, hdr = _register("RL User", "rl@test.com", "freelancer")

    # Login rate limit triggers 429
    statuses = [
        client.post("/api/auth/login", json={"email": "rl@test.com", "password": "wrong-password"}).status_code
        for _ in range(12)
    ]
    assert 429 in statuses

    rate_limiter.reset()
    # AI route rate limit triggers 429 with Retry-After header
    ai_codes = [client.post("/api/ai/verify", headers=hdr).status_code for _ in range(12)]
    assert 429 in ai_codes
    last = client.post("/api/ai/verify", headers=hdr)
    assert last.status_code == 429
    assert int(last.headers.get("Retry-After", "0")) >= 1


def test_pbkdf2_600k_and_legacy_120k_auto_upgrade(tmp_path, monkeypatch):
    _setup_db(tmp_path, monkeypatch, "pbkdf2.db", demo=False)

    new_hash = auth_svc.hash_password("ModernPass@1")
    assert new_hash.startswith("pbkdf2_sha256$600000$")
    assert auth_svc.verify_password("ModernPass@1", new_hash) is True
    assert auth_svc.password_needs_rehash(new_hash) is False

    # Insert a user with legacy 3-part 120,000-iteration hash
    salt = "legacysalt123456"
    legacy_dk = hashlib.pbkdf2_hmac("sha256", b"OldLegacy@1", salt.encode("utf-8"), 120_000).hex()
    legacy_hash = f"pbkdf2_sha256${salt}${legacy_dk}"
    assert auth_svc.verify_password("OldLegacy@1", legacy_hash) is True
    assert auth_svc.password_needs_rehash(legacy_hash) is True

    with _connect() as conn:
        conn.execute(
            "INSERT INTO users (id, email, full_name, role, password_hash, is_suspended, email_verified, created_at) "
            "VALUES ('usr_legacy', 'legacy@test.com', 'Legacy User', 'client', ?, 0, 1, '2026-01-01T00:00:00+00:00')",
            (legacy_hash,),
        )
        conn.commit()

    # Logging in succeeds AND transparently upgrades stored hash to 600,000 iterations!
    r = client.post("/api/auth/login", json={"email": "legacy@test.com", "password": "OldLegacy@1"})
    assert r.status_code == 200
    with _connect() as conn:
        upgraded = conn.execute("SELECT password_hash FROM users WHERE id='usr_legacy'").fetchone()["password_hash"]
    assert upgraded.startswith("pbkdf2_sha256$600000$")


def test_pypdf_7_2_plus_extraction_works():
    import pypdf

    parts = [int(x) for x in pypdf.__version__.split(".")[:2]]
    assert (parts[0], parts[1]) >= (7, 2), f"Expected pypdf>=7.2, got {pypdf.__version__}"

    # Build a minimal valid 1-page PDF with real selectable text (pure Python)
    stream = b"BT /F1 12 Tf 72 720 Td (BriefReady PDF test with Razorpay payment) Tj ET"
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /Resources << /Font << /F1 4 0 R >> >> /MediaBox [0 0 612 792] /Contents 5 0 R >> endobj\n",
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        f"5 0 obj << /Length {len(stream)} >> stream\n".encode() + stream + b"\nendstream endobj\n",
    ]
    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n")
    offsets = []
    for o in objs:
        offsets.append(buf.tell())
        buf.write(o)
    xref_pos = buf.tell()
    buf.write(f"xref\n0 {len(objs)+1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        buf.write(f"{off:010d} 00000 n \n".encode())
    buf.write(f"trailer << /Size {len(objs)+1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode())

    ft, text = extract_document_text("brief.pdf", buf.getvalue())
    assert ft == "pdf"
    assert "Razorpay payment" in text


def test_email_verification_and_password_reset_flow(tmp_path, monkeypatch):
    _setup_db(tmp_path, monkeypatch, "email_flow.db", demo=False)
    sent = []
    set_test_outbox(lambda msg: sent.append(msg))
    try:
        user, hdr = _register("Email User", "verify@test.com", "client", "OldPass@123")
        assert user["email_verified"] is False
        assert len(sent) == 1 and sent[0]["kind"] == "verify_email"
        tok = re.search(r"Verification token:\s*(\S+)", sent[0]["body"]).group(1)

        # Plaintext token MUST NOT be stored in SQLite!
        with _connect() as conn:
            stored = [r["token_hash"] for r in conn.execute("SELECT token_hash FROM email_tokens").fetchall()]
        assert tok not in stored

        # Verify succeeds once, rejects reuse
        assert client.post("/api/auth/verify-email", json={"token": tok}).status_code == 200
        assert client.get("/api/auth/me", headers=hdr).json()["email_verified"] is True
        assert client.post("/api/auth/verify-email", json={"token": tok}).status_code == 400

        # Forgot password returns identical generic message for unknown vs known email
        r_unknown = client.post("/api/auth/forgot-password", json={"email": "nobody@test.com"})
        r_known = client.post("/api/auth/forgot-password", json={"email": "verify@test.com"})
        assert r_unknown.json()["message"] == r_known.json()["message"]
        reset_tok = re.search(r"Reset token:\s*(\S+)", sent[-1]["body"]).group(1)

        # Reset password succeeds and invalidates existing sessions!
        assert client.post("/api/auth/reset-password", json={"token": reset_tok, "new_password": "NewStrongPassword@9"}).status_code == 200
        assert client.get("/api/auth/me", headers=hdr).status_code == 401
        assert client.post("/api/auth/login", json={"email": "verify@test.com", "password": "OldPass@123"}).status_code == 401
        assert client.post("/api/auth/login", json={"email": "verify@test.com", "password": "NewStrongPassword@9"}).status_code == 200
    finally:
        set_test_outbox(None)


def test_razorpay_test_mode_signature_verification_and_webhook(tmp_path, monkeypatch):
    _setup_db(tmp_path, monkeypatch, "rzp.db", demo=False)
    alice, c_hdr = _register("Alice Payer", "payer@test.com", "client")
    bob, f_hdr = _register("Bob Payee", "payee@test.com", "freelancer")
    eve, e_hdr = _register("Eve Stranger", "stranger@test.com", "client")

    proj = client.post(
        "/api/marketplace/projects",
        headers=c_hdr,
        json={
            "title": "Razorpay Test Project",
            "category": "Web Development",
            "skills": ["fastapi"],
            "description": "Need a Razorpay test checkout integration with milestone verification.",
            "budget_min": 5000,
            "budget_max": 10000,
            "publish": True,
        },
    ).json()
    pr = client.post(
        f"/api/marketplace/projects/{proj['id']}/proposals",
        headers=f_hdr,
        json={"cover_letter": "Experienced with Razorpay test checkout and webhook HMAC verification.", "quote_amount": 8000, "delivery_days": 7},
    ).json()
    client.patch(f"/api/proposals/{pr['id']}", headers=c_hdr, json={"status": "hired"})
    ms = client.post(
        f"/api/marketplace/projects/{proj['id']}/milestones",
        headers=c_hdr,
        json={"title": "Deposit", "amount": 5000},
    ).json()

    # Live key is rejected explicitly
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_live_FAKE_SHOULD_REJECT")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", "sec_live_fake")
    assert client.post(f"/api/milestones/{ms['id']}/pay-sandbox", headers=c_hdr).status_code == 400

    # Configure Razorpay TEST MODE keys & mock Razorpay order API
    test_secret = "test_rzp_secret_12345"
    wh_secret = "test_wh_secret_98765"
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_1234567890")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", test_secret)
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", wh_secret)

    real_client = httpx.Client
    monkeypatch.setattr(
        payments_svc.httpx,
        "Client",
        lambda *a, **kw: real_client(
            *a,
            transport=httpx.MockTransport(
                lambda req: httpx.Response(200, json={"id": "order_TestABC123", "amount": 500000, "currency": "INR"})
            ),
            **kw,
        ),
    )

    tx = client.post(f"/api/milestones/{ms['id']}/pay-sandbox", headers=c_hdr)
    assert tx.status_code == 200
    tx_data = tx.json()
    assert tx_data["status"] == "sandbox_order_created"
    assert tx_data["checkout"]["key_id"] == "rzp_test_1234567890"
    assert test_secret not in json.dumps(tx_data)
    # Milestone MUST NOT be marked paid yet!
    ms_list = client.get(f"/api/marketplace/projects/{proj['id']}/milestones", headers=c_hdr).json()
    assert ms_list[0]["status"] == "pending"

    # Tampered signature rejected; unrelated payer rejected; anonymous rejected
    bad_payload = {
        "tx_id": tx_data["id"],
        "razorpay_order_id": "order_TestABC123",
        "razorpay_payment_id": "pay_TestXYZ999",
        "razorpay_signature": "deadbeef" * 8,
    }
    assert client.post("/api/payments/razorpay/verify", json=bad_payload).status_code == 401
    assert client.post("/api/payments/razorpay/verify", headers=e_hdr, json=bad_payload).status_code == 403
    assert client.post("/api/payments/razorpay/verify", headers=c_hdr, json=bad_payload).status_code == 400
    assert client.get(f"/api/marketplace/projects/{proj['id']}/milestones", headers=c_hdr).json()[0]["status"] == "pending"

    # Valid signature succeeds and marks milestone paid_sandbox
    good_sig = payments_svc.compute_razorpay_checkout_signature("order_TestABC123", "pay_TestXYZ999", test_secret)
    ok = client.post("/api/payments/razorpay/verify", headers=c_hdr, json={**bad_payload, "razorpay_signature": good_sig})
    assert ok.status_code == 200
    assert ok.json()["verified"] is True
    assert client.get(f"/api/marketplace/projects/{proj['id']}/milestones", headers=c_hdr).json()[0]["status"] == "paid_sandbox"

    # Webhook signature check (bad rejected, valid accepted & idempotent)
    wh_body = json.dumps({
        "event": "payment.captured",
        "payload": {"payment": {"entity": {"id": "pay_TestXYZ999", "order_id": "order_TestABC123", "amount": 500000}}},
    }).encode("utf-8")
    assert client.post("/api/payments/razorpay/webhook", content=wh_body, headers={"X-Razorpay-Signature": "bad"}).status_code == 400
    wh_sig = hmac.new(wh_secret.encode("utf-8"), wh_body, hashlib.sha256).hexdigest()
    w1 = client.post("/api/payments/razorpay/webhook", content=wh_body, headers={"X-Razorpay-Signature": wh_sig, "X-Razorpay-Event-Id": "evt_1"})
    assert w1.status_code == 200 and w1.json()["duplicate"] is False
    w2 = client.post("/api/payments/razorpay/webhook", content=wh_body, headers={"X-Razorpay-Signature": wh_sig, "X-Razorpay-Event-Id": "evt_1"})
    assert w2.status_code == 200 and w2.json()["duplicate"] is True


def test_frontend_safe_url_blocks_xss_schemes():
    out = subprocess.check_output(
        [
            "node",
            "-e",
            """
            const fs = require('fs');
            const src = fs.readFileSync('static/app.js', 'utf8');
            const m = src.match(/function safeUrl\\(raw\\)\\s*\\{[\\s\\S]*?\\n\\}/);
            if (!m) throw new Error('safeUrl missing');
            const window = { location: { origin: 'https://briefready.example' } };
            const safeUrl = eval('(' + m[0] + ')');
            const assert = require('assert');
            assert.strictEqual(safeUrl('javascript:alert(1)'), '');
            assert.strictEqual(safeUrl('data:text/html,<script>alert(1)</script>'), '');
            assert.strictEqual(safeUrl('/api/files/fil_abc123'), '/api/files/fil_abc123');
            assert.strictEqual(safeUrl('https://example.com/doc.pdf'), 'https://example.com/doc.pdf');
            console.log('XSS_OK');
            """,
        ],
        text=True,
    )
    assert "XSS_OK" in out
