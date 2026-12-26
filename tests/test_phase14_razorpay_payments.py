"""Phase 14 tests: Razorpay Test Mode security, lifecycle, duplicate/replay protection,
failed/cancelled attempts, legacy DB migration, and frontend UI label checks.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
import subprocess
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

import services.payments as payments_svc
from main import app
from services.database import _connect, init_db
from services.rate_limit import rate_limiter

client = TestClient(app)
ROOT = Path(__file__).resolve().parent.parent


def _setup_db(tmp_path, monkeypatch, filename: str = "p14_rzp.db"):
    client.cookies.clear()
    rate_limiter.reset()
    monkeypatch.setenv("BRIEFREADY_DB_PATH", str(tmp_path / filename))
    monkeypatch.setenv("BRIEFREADY_UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.delenv("BRIEFREADY_DEMO_MODE", raising=False)
    monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)
    monkeypatch.delenv("RAZORPAY_KEY_ID", raising=False)
    monkeypatch.delenv("RAZORPAY_KEY_SECRET", raising=False)
    monkeypatch.delenv("RAZORPAY_WEBHOOK_SECRET", raising=False)
    init_db()


def _register(name: str, email: str, role: str, password: str = "StrongPass@123"):
    r = client.post(
        "/api/auth/register",
        json={"full_name": name, "email": email, "password": password, "role": role},
    )
    assert r.status_code == 200, r.text
    client.cookies.clear()
    data = r.json()
    return data["user"], {"X-Session-Token": data["token"]}


def _setup_hired_milestone(c_hdr, f_hdr, amount: float = 2500.0, currency: str = "INR"):
    proj = client.post(
        "/api/marketplace/projects",
        headers=c_hdr,
        json={
            "title": "Razorpay Milestone App",
            "category": "Web Development",
            "skills": ["fastapi", "razorpay"],
            "description": "Milestone payment verification project in Razorpay test mode.",
            "budget_min": 2000,
            "budget_max": 10000,
            "currency": currency,
            "publish": True,
        },
    ).json()
    pr = client.post(
        f"/api/marketplace/projects/{proj['id']}/proposals",
        headers=f_hdr,
        json={
            "cover_letter": "Ready to deliver this project with milestone checkpoints.",
            "quote_amount": amount,
            "delivery_days": 10,
            "currency": currency,
        },
    ).json()
    assert client.patch(f"/api/proposals/{pr['id']}", headers=c_hdr, json={"status": "hired"}).status_code == 200
    ms = client.post(
        f"/api/marketplace/projects/{proj['id']}/milestones",
        headers=c_hdr,
        json={"title": "Phase 1 Delivery", "amount": amount, "currency": currency},
    ).json()
    return proj, ms


def _mock_razorpay_orders(monkeypatch, order_ids: list[str], captured_requests: list[dict]):
    seq = iter(order_ids)
    real_client = httpx.Client

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        captured_requests.append({"url": str(req.url), "body": body})
        oid = next(seq)
        return httpx.Response(
            200,
            json={"id": oid, "amount": body["amount"], "currency": body["currency"]},
        )

    monkeypatch.setattr(
        payments_svc.httpx,
        "Client",
        lambda *a, **kw: real_client(*a, transport=httpx.MockTransport(handler), **kw),
    )


def test_server_amount_only_and_secret_never_exposed(tmp_path, monkeypatch):
    _setup_db(tmp_path, monkeypatch, "p14_amt.db")
    _, c_hdr = _register("Alice Client", "alice14@test.com", "client")
    _, f_hdr = _register("Bob Freelancer", "bob14@test.com", "freelancer")
    proj, ms = _setup_hired_milestone(c_hdr, f_hdr, amount=2500.50, currency="INR")

    test_secret = "rzp_test_sec_SUPER_PRIVATE_999"
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_key123456")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", test_secret)

    captured: list[dict] = []
    _mock_razorpay_orders(monkeypatch, ["order_ServerAmt001"], captured)

    # Attempt to tamper amount from browser — server MUST ignore it and use 2500.50 INR (250050 paise).
    r = client.post(
        f"/api/milestones/{ms['id']}/pay-sandbox",
        headers=c_hdr,
        json={"amount": 1, "currency": "USD"},
    )
    assert r.status_code == 200, r.text
    tx = r.json()
    assert len(captured) == 1
    assert captured[0]["body"]["amount"] == 250050
    assert captured[0]["body"]["currency"] == "INR"
    assert tx["amount"] == 2500.50
    assert tx["currency"] == "INR"
    assert tx["checkout"]["amount"] == 250050
    assert tx["checkout"]["key_id"] == "rzp_test_key123456"
    assert "Test mode - no real money" in tx["checkout"]["name"]
    assert test_secret not in json.dumps(tx)


def test_live_keys_and_placeholders_rejected(tmp_path, monkeypatch):
    _setup_db(tmp_path, monkeypatch, "p14_keys.db")
    _, c_hdr = _register("Alice Client", "alicek@test.com", "client")
    _, f_hdr = _register("Bob Freelancer", "bobk@test.com", "freelancer")
    _, ms = _setup_hired_milestone(c_hdr, f_hdr, amount=1000)

    # Reject rzp_live_* even if Stripe test key is also configured
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_live_ShouldBlock123")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", "live_secret_value")
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_OtherGateway123")
    gw = client.get("/api/payments/status", headers=c_hdr).json()
    assert gw["live_keys_rejected"] is True
    assert gw["razorpay_sandbox_configured"] is False
    assert client.post(f"/api/milestones/{ms['id']}/pay-sandbox", headers=c_hdr).status_code == 400
    assert client.post(
        "/api/payments/razorpay/verify",
        headers=c_hdr,
        json={
            "tx_id": "tx_dummy123",
            "razorpay_order_id": "order_1234",
            "razorpay_payment_id": "pay_1234",
            "razorpay_signature": "a" * 32,
        },
    ).status_code == 400

    # Placeholder secret treated as unconfigured (no bogus HTTP request)
    monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_validprefix")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", "your_actual_secret")
    gw2 = client.get("/api/payments/status", headers=c_hdr).json()
    assert gw2["razorpay_sandbox_configured"] is False
    res = client.post(f"/api/milestones/{ms['id']}/pay-sandbox", headers=c_hdr).json()
    assert res["status"] == "requires_gateway_key"
    assert "RAZORPAY_KEY_SECRET" in res["note"]
    assert "your_actual_secret" not in res["note"]


def test_razorpay_api_error_is_failed_and_masks_secret(tmp_path, monkeypatch):
    _setup_db(tmp_path, monkeypatch, "p14_apierr.db")
    _, c_hdr = _register("Alice Client", "aliceerr@test.com", "client")
    _, f_hdr = _register("Bob Freelancer", "boberr@test.com", "freelancer")
    proj, ms = _setup_hired_milestone(c_hdr, f_hdr, amount=1500)

    test_secret = "SECRET_MUST_NOT_LEAK_777"
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_errcheck")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", test_secret)

    real_client = httpx.Client
    monkeypatch.setattr(
        payments_svc.httpx,
        "Client",
        lambda *a, **kw: real_client(
            *a,
            transport=httpx.MockTransport(
                lambda req: httpx.Response(
                    401,
                    json={"error": {"description": f"Auth failed with {test_secret}"}},
                )
            ),
            **kw,
        ),
    )

    tx = client.post(f"/api/milestones/{ms['id']}/pay-sandbox", headers=c_hdr).json()
    assert tx["status"] == "failed"
    assert "HTTP 401" in tx["note"]
    assert test_secret not in json.dumps(tx)
    assert client.get(f"/api/marketplace/projects/{proj['id']}/milestones", headers=c_hdr).json()[0]["status"] == "pending"


def test_invalid_signature_wrong_user_and_duplicate_payment_protection(tmp_path, monkeypatch):
    _setup_db(tmp_path, monkeypatch, "p14_sec.db")
    _, c_hdr = _register("Alice Payer", "alice_sec@test.com", "client")
    _, f_hdr = _register("Bob Payee", "bob_sec@test.com", "freelancer")
    _, other_c_hdr = _register("Eve Client", "eve_sec@test.com", "client")
    _, other_f_hdr = _register("Mallory Freelancer", "mallory_sec@test.com", "freelancer")
    proj, ms = _setup_hired_milestone(c_hdr, f_hdr, amount=3000)

    test_secret = "rzp_test_hmac_secret_2026"
    wh_secret = "rzp_wh_secret_2026"
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_sec123456")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", test_secret)
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", wh_secret)

    captured: list[dict] = []
    _mock_razorpay_orders(monkeypatch, ["order_First111", "order_Second222"], captured)

    # Wrong users cannot initiate payment
    assert client.post(f"/api/milestones/{ms['id']}/pay-sandbox").status_code == 401
    assert client.post(f"/api/milestones/{ms['id']}/pay-sandbox", headers=f_hdr).status_code == 403
    assert client.post(f"/api/milestones/{ms['id']}/pay-sandbox", headers=other_c_hdr).status_code == 403

    # Create two orders for the same milestone (e.g., user opened two tabs before paying)
    tx1 = client.post(f"/api/milestones/{ms['id']}/pay-sandbox", headers=c_hdr).json()
    tx2 = client.post(f"/api/milestones/{ms['id']}/pay-sandbox", headers=c_hdr).json()
    assert tx1["gateway_order_id"] == "order_First111"
    assert tx2["gateway_order_id"] == "order_Second222"

    # Non-participants cannot see project transactions
    assert client.get(f"/api/marketplace/projects/{proj['id']}", headers=other_c_hdr).json()["transactions"] == []
    assert client.get(f"/api/marketplace/projects/{proj['id']}", headers=other_f_hdr).json()["transactions"] == []
    assert len(client.get(f"/api/marketplace/projects/{proj['id']}", headers=c_hdr).json()["transactions"]) == 2
    assert client.get("/api/payments/transactions", headers=other_c_hdr).json() == []

    # Invalid signature & mismatched order ID rejected (400)
    bad_sig_payload = {
        "tx_id": tx1["id"],
        "razorpay_order_id": "order_First111",
        "razorpay_payment_id": "pay_Good111",
        "razorpay_signature": "0" * 64,
    }
    assert client.post("/api/payments/razorpay/verify", headers=c_hdr, json=bad_sig_payload).status_code == 400
    good_sig_wrong_order = payments_svc.compute_razorpay_checkout_signature("order_Second222", "pay_Good111", test_secret)
    assert client.post(
        "/api/payments/razorpay/verify",
        headers=c_hdr,
        json={**bad_sig_payload, "razorpay_order_id": "order_Second222", "razorpay_signature": good_sig_wrong_order},
    ).status_code == 400

    # Wrong user cannot verify or alter attempt status
    valid_sig_1 = payments_svc.compute_razorpay_checkout_signature("order_First111", "pay_Good111", test_secret)
    valid_payload_1 = {**bad_sig_payload, "razorpay_signature": valid_sig_1}
    assert client.post("/api/payments/razorpay/verify", json=valid_payload_1).status_code == 401
    assert client.post("/api/payments/razorpay/verify", headers=f_hdr, json=valid_payload_1).status_code == 403
    assert client.post("/api/payments/razorpay/verify", headers=other_c_hdr, json=valid_payload_1).status_code == 403
    assert client.post(
        "/api/payments/razorpay/attempt-status",
        headers=other_c_hdr,
        json={"tx_id": tx1["id"], "razorpay_order_id": "order_First111", "outcome": "cancelled"},
    ).status_code == 403
    assert client.post(
        "/api/payments/razorpay/attempt-status",
        headers=f_hdr,
        json={"tx_id": tx1["id"], "razorpay_order_id": "order_First111", "outcome": "failed"},
    ).status_code == 403

    # Milestone is still unpaid
    assert client.get(f"/api/marketplace/projects/{proj['id']}/milestones", headers=c_hdr).json()[0]["status"] == "pending"

    # Valid verification succeeds and marks milestone paid_sandbox
    v_ok = client.post("/api/payments/razorpay/verify", headers=c_hdr, json=valid_payload_1)
    assert v_ok.status_code == 200
    assert v_ok.json()["verified"] is True
    assert v_ok.json()["milestone"]["status"] == "paid_sandbox"

    # Count freelancer payment notifications (must remain exactly 1 after duplicate retries!)
    notif_count_before = len([
        n for n in client.get("/api/notifications", headers=f_hdr).json()["notifications"]
        if n["category"] == "payment"
    ])
    assert notif_count_before == 1

    # Duplicate verify with same order/payment/signature is idempotent (no double notification)
    v_dup = client.post("/api/payments/razorpay/verify", headers=c_hdr, json=valid_payload_1)
    assert v_dup.status_code == 200
    assert v_dup.json()["verified"] is True
    assert v_dup.json()["already_verified"] is True
    assert v_dup.json()["milestone"]["status"] == "paid_sandbox"
    notif_count_after = len([
        n for n in client.get("/api/notifications", headers=f_hdr).json()["notifications"]
        if n["category"] == "payment"
    ])
    assert notif_count_after == 1

    # Invalid signature MUST still be rejected even on an already-verified transaction
    assert client.post("/api/payments/razorpay/verify", headers=c_hdr, json=bad_sig_payload).status_code == 400

    # Different payment_id on already-verified tx1 -> 409
    other_pay_sig = payments_svc.compute_razorpay_checkout_signature("order_First111", "pay_Other999", test_secret)
    assert client.post(
        "/api/payments/razorpay/verify",
        headers=c_hdr,
        json={**valid_payload_1, "razorpay_payment_id": "pay_Other999", "razorpay_signature": other_pay_sig},
    ).status_code == 409

    # New pay-sandbox attempt on already paid_sandbox milestone -> 409
    assert client.post(f"/api/milestones/{ms['id']}/pay-sandbox", headers=c_hdr).status_code == 409

    # Verifying second order (tx2) for the SAME already-paid milestone -> 409 (no overwrite!)
    valid_sig_2 = payments_svc.compute_razorpay_checkout_signature("order_Second222", "pay_Second222", test_secret)
    assert client.post(
        "/api/payments/razorpay/verify",
        headers=c_hdr,
        json={
            "tx_id": tx2["id"],
            "razorpay_order_id": "order_Second222",
            "razorpay_payment_id": "pay_Second222",
            "razorpay_signature": valid_sig_2,
        },
    ).status_code == 409

    # Replaying pay_Good111 against tx2 -> 409
    replay_sig = payments_svc.compute_razorpay_checkout_signature("order_Second222", "pay_Good111", test_secret)
    assert client.post(
        "/api/payments/razorpay/verify",
        headers=c_hdr,
        json={
            "tx_id": tx2["id"],
            "razorpay_order_id": "order_Second222",
            "razorpay_payment_id": "pay_Good111",
            "razorpay_signature": replay_sig,
        },
    ).status_code == 409

    # Attempt-status cannot downgrade a verified transaction
    downgrade = client.post(
        "/api/payments/razorpay/attempt-status",
        headers=c_hdr,
        json={"tx_id": tx1["id"], "razorpay_order_id": "order_First111", "outcome": "cancelled"},
    ).json()
    assert downgrade["updated"] is False
    assert downgrade["already_verified"] is True
    assert client.get(f"/api/marketplace/projects/{proj['id']}/milestones", headers=c_hdr).json()[0]["payment_tx_id"] == tx1["id"]

    # Webhook for tx2 must NOT overwrite milestone.payment_tx_id when tx1 already paid it
    wh_body = json.dumps({
        "event": "payment.captured",
        "payload": {"payment": {"entity": {"id": "pay_Wh222", "order_id": "order_Second222", "amount": 300000, "currency": "INR"}}},
    }).encode("utf-8")
    wh_sig = hmac.new(wh_secret.encode("utf-8"), wh_body, hashlib.sha256).hexdigest()
    w_res = client.post(
        "/api/payments/razorpay/webhook",
        content=wh_body,
        headers={"X-Razorpay-Signature": wh_sig, "X-Razorpay-Event-Id": "evt_dup_ms"},
    )
    assert w_res.status_code == 200
    assert client.get(f"/api/marketplace/projects/{proj['id']}/milestones", headers=c_hdr).json()[0]["payment_tx_id"] == tx1["id"]


def test_failed_and_cancelled_checkout_attempts_and_retry_verify(tmp_path, monkeypatch):
    _setup_db(tmp_path, monkeypatch, "p14_failcancel.db")
    _, c_hdr = _register("Alice Client", "alicefc@test.com", "client")
    _, f_hdr = _register("Bob Freelancer", "bobfc@test.com", "freelancer")
    proj, ms = _setup_hired_milestone(c_hdr, f_hdr, amount=1200, currency="INR")

    test_secret = "rzp_test_fc_secret_456"
    wh_secret = "rzp_test_fc_wh_456"
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_fc123456")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", test_secret)
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", wh_secret)

    captured: list[dict] = []
    _mock_razorpay_orders(monkeypatch, ["order_Cancel1", "order_Fail2"], captured)

    # 1. Cancelled attempt keeps milestone pending and records status=cancelled
    tx1 = client.post(f"/api/milestones/{ms['id']}/pay-sandbox", headers=c_hdr).json()
    c_res = client.post(
        "/api/payments/razorpay/attempt-status",
        headers=c_hdr,
        json={"tx_id": tx1["id"], "razorpay_order_id": "order_Cancel1", "outcome": "cancelled", "reason": "Closed modal"},
    )
    assert c_res.status_code == 200
    assert c_res.json()["transaction"]["status"] == "cancelled"
    assert client.get(f"/api/marketplace/projects/{proj['id']}/milestones", headers=c_hdr).json()[0]["status"] == "pending"

    # 2. Failed attempt keeps milestone pending and records status=failed (secret masked if present)
    tx2 = client.post(f"/api/milestones/{ms['id']}/pay-sandbox", headers=c_hdr).json()
    f_res = client.post(
        "/api/payments/razorpay/attempt-status",
        headers=c_hdr,
        json={
            "tx_id": tx2["id"],
            "razorpay_order_id": "order_Fail2",
            "outcome": "failed",
            "reason": f"Card declined {test_secret}",
        },
    )
    assert f_res.status_code == 200
    assert f_res.json()["transaction"]["status"] == "failed"
    assert test_secret not in json.dumps(f_res.json())
    assert client.get(f"/api/marketplace/projects/{proj['id']}/milestones", headers=c_hdr).json()[0]["status"] == "pending"

    # 3. Webhook currency mismatch rejected (400)
    bad_curr_body = json.dumps({
        "event": "payment.captured",
        "payload": {"payment": {"entity": {"id": "pay_BadCurr", "order_id": "order_Fail2", "amount": 120000, "currency": "USD"}}},
    }).encode("utf-8")
    bad_curr_sig = hmac.new(wh_secret.encode("utf-8"), bad_curr_body, hashlib.sha256).hexdigest()
    assert client.post(
        "/api/payments/razorpay/webhook",
        content=bad_curr_body,
        headers={"X-Razorpay-Signature": bad_curr_sig, "X-Razorpay-Event-Id": "evt_bad_curr"},
    ).status_code == 400

    # 4. Retry succeeds inside same Razorpay order -> upgrades failed tx2 to sandbox_verified!
    retry_sig = payments_svc.compute_razorpay_checkout_signature("order_Fail2", "pay_RetryOK", test_secret)
    v_retry = client.post(
        "/api/payments/razorpay/verify",
        headers=c_hdr,
        json={
            "tx_id": tx2["id"],
            "razorpay_order_id": "order_Fail2",
            "razorpay_payment_id": "pay_RetryOK",
            "razorpay_signature": retry_sig,
        },
    )
    assert v_retry.status_code == 200
    assert v_retry.json()["transaction"]["status"] == "sandbox_verified"
    assert v_retry.json()["milestone"]["status"] == "paid_sandbox"


def test_legacy_payment_transactions_table_migrates_for_cancelled_status(tmp_path, monkeypatch):
    db_file = tmp_path / "legacy_pay.db"
    conn = sqlite3.connect(str(db_file))
    conn.executescript(
        """
        CREATE TABLE milestones (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            amount REAL NOT NULL,
            currency TEXT NOT NULL DEFAULT 'INR',
            due_date TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL,
            deliverable_note TEXT NOT NULL DEFAULT '',
            deliverable_file_id TEXT,
            client_feedback TEXT NOT NULL DEFAULT '',
            payment_tx_id TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE payment_transactions (
            id TEXT PRIMARY KEY,
            milestone_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            payer_id TEXT NOT NULL,
            payee_id TEXT NOT NULL,
            amount REAL NOT NULL,
            currency TEXT NOT NULL DEFAULT 'INR',
            gateway TEXT NOT NULL,
            gateway_order_id TEXT,
            status TEXT NOT NULL CHECK(status IN (
                'requires_gateway_key', 'sandbox_order_created', 'sandbox_verified', 'failed', 'refunded'
            )),
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (milestone_id) REFERENCES milestones(id) ON DELETE CASCADE
        );
        INSERT INTO milestones (id, project_id, title, amount, status, created_at, updated_at)
            VALUES ('ms_leg', 'mp_leg', 'Legacy MS', 500, 'pending', '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00');
        INSERT INTO payment_transactions (id, milestone_id, project_id, payer_id, payee_id, amount, gateway, status, created_at)
            VALUES ('tx_leg', 'ms_leg', 'mp_leg', 'c1', 'f1', 500, 'razorpay_sandbox', 'failed', '2026-01-01T00:00:00+00:00');
        """
    )
    conn.commit()
    conn.close()

    monkeypatch.setenv("BRIEFREADY_DB_PATH", str(db_file))
    monkeypatch.delenv("BRIEFREADY_DEMO_MODE", raising=False)
    init_db()

    with _connect() as c:
        row = c.execute("SELECT id, status FROM payment_transactions WHERE id='tx_leg'").fetchone()
        assert row["status"] == "failed"
        c.execute("UPDATE payment_transactions SET status = 'cancelled' WHERE id = 'tx_leg'")
        c.commit()
        assert c.execute("SELECT status FROM payment_transactions WHERE id='tx_leg'").fetchone()["status"] == "cancelled"


def test_frontend_payment_labels_handlers_and_js_syntax():
    subprocess.run(["node", "--check", str(ROOT / "static" / "marketplace.js")], check=True)
    html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "static" / "marketplace.js").read_text(encoding="utf-8")

    assert "Test mode - no real money" in html
    assert "marketplace.js?v=3.4" in html
    assert "Test mode - no real money" in js
    assert "ondismiss" in js
    assert "payment.failed" in js
    assert "/api/payments/razorpay/attempt-status" in js
    assert "/api/payments/razorpay/verify" in js
    assert "RAZORPAY_KEY_SECRET" not in js
    assert "RAZORPAY_WEBHOOK_SECRET" not in js
    assert "RAZORPAY_KEY_SECRET" not in html
