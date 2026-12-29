"""Milestones & Razorpay Test Mode (plus Stripe Test Mode) payment service.

Security & honesty controls:
- Strictly rejects live payment keys (rzp_live_*, sk_live_*). Test/sandbox keys ONLY.
- Never simulates fake real money transfers or falsely claims escrow protection.
- Enforces strict ownership checks on reading, creating, delivering, reviewing, and paying milestones.
- Verifies deliverable file attachment ownership via `can_access_file`.
- Marks a milestone `paid_sandbox` ONLY after constant-time HMAC-SHA256 verification of either:
  1. Razorpay Checkout callback (`order_id|payment_id` signed with `RAZORPAY_KEY_SECRET`), OR
  2. Razorpay Webhook (`raw_body` signed with `RAZORPAY_WEBHOOK_SECRET`), idempotently.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import uuid
from typing import Any, Dict, List, Optional

import httpx

from schemas import UserProfile
from services.database import _connect, _utc_now, init_db
from services.marketplace import MarketplaceError, _notify


def _clean_secret(name: str) -> str:
    val = (os.getenv(name) or "").strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
        val = val[1:-1].strip()
    return val


def get_payment_gateway_status() -> Dict[str, Any]:
    rzp_id = _clean_secret("RAZORPAY_KEY_ID")
    rzp_sec = _clean_secret("RAZORPAY_KEY_SECRET")
    rzp_wh = _clean_secret("RAZORPAY_WEBHOOK_SECRET")
    stripe_sec = _clean_secret("STRIPE_SECRET_KEY")

    live_rejected = bool(
        (rzp_id and rzp_id.startswith("rzp_live_"))
        or (stripe_sec and stripe_sec.startswith("sk_live_"))
    )
    rzp_ok = bool(rzp_id and rzp_sec and rzp_id.startswith("rzp_test_"))
    stripe_ok = bool(stripe_sec and stripe_sec.startswith("sk_test_"))

    return {
        "razorpay_sandbox_configured": rzp_ok,
        "razorpay_webhook_configured": bool(rzp_wh),
        "stripe_sandbox_configured": stripe_ok,
        "live_keys_rejected": live_rejected,
        "active_gateway": "razorpay_sandbox" if rzp_ok else ("stripe_sandbox" if stripe_ok else None),
        "note": (
            "LIVE payment keys are disabled in this build. Sandbox/test mode only — no real funds are moved and no escrow custody is claimed."
            if live_rejected
            else "Sandbox/test mode only — no real funds are moved and no escrow custody is claimed."
        ),
    }


def _row_to_milestone(row) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "title": row["title"],
        "description": row["description"],
        "amount": row["amount"],
        "currency": row["currency"],
        "due_date": row["due_date"],
        "status": row["status"],
        "deliverable_note": row["deliverable_note"],
        "deliverable_file_id": row["deliverable_file_id"],
        "client_feedback": row["client_feedback"],
        "payment_tx_id": row["payment_tx_id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def create_milestone(project_id: str, user: UserProfile, payload: Dict[str, Any]) -> Dict[str, Any]:
    init_db()
    title = str(payload.get("title") or "").strip()
    amount = float(payload.get("amount") or 0)
    if len(title) < 2:
        raise MarketplaceError(400, "Milestone title is required.")
    if amount <= 0:
        raise MarketplaceError(400, "Milestone amount must be greater than zero.")
    with _connect() as conn:
        proj = conn.execute("SELECT * FROM marketplace_projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            raise MarketplaceError(404, "Project not found.")
        if user.role != "admin" and proj["client_id"] != user.id:
            raise MarketplaceError(403, "Only the project client can create milestones.")
        mid = f"ms_{uuid.uuid4().hex[:10]}"
        now = _utc_now()
        conn.execute(
            """
            INSERT INTO milestones (
                id, project_id, title, description, amount, currency, due_date,
                status, deliverable_note, client_feedback, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', '', '', ?, ?)
            """,
            (
                mid, project_id, title,
                str(payload.get("description") or "").strip(),
                amount,
                str(payload.get("currency") or proj["currency"]).upper(),
                str(payload.get("due_date") or "").strip(),
                now, now,
            ),
        )
        if proj["hired_freelancer_id"]:
            _notify(conn, proj["hired_freelancer_id"], "milestone", f"New milestone: {title}", f"Amount: {proj['currency']} {amount:,.0f}", "freelancer", project_id)
        conn.commit()
        row = conn.execute("SELECT * FROM milestones WHERE id = ?", (mid,)).fetchone()
        return _row_to_milestone(row)


def list_milestones(project_id: str, viewer: Optional[UserProfile] = None) -> List[Dict[str, Any]]:
    init_db()
    if not viewer:
        raise MarketplaceError(401, "Authentication required to view milestones.")
    with _connect() as conn:
        proj = conn.execute(
            "SELECT client_id, hired_freelancer_id FROM marketplace_projects WHERE id = ?",
            (project_id,),
        ).fetchone()
        if not proj:
            raise MarketplaceError(404, "Project not found.")
        if viewer.role != "admin" and proj["client_id"] != viewer.id and proj["hired_freelancer_id"] != viewer.id:
            raise MarketplaceError(403, "Only the project client, hired freelancer, or admin can view milestones.")
        rows = conn.execute(
            "SELECT * FROM milestones WHERE project_id = ? ORDER BY created_at ASC",
            (project_id,),
        ).fetchall()
    return [_row_to_milestone(r) for r in rows]


def submit_milestone_deliverable(
    milestone_id: str,
    user: UserProfile,
    deliverable_note: str,
    file_id: Optional[str] = None,
) -> Dict[str, Any]:
    init_db()
    clean_note = (deliverable_note or "").strip()
    if len(clean_note) < 5:
        raise MarketplaceError(400, "Please describe what you are delivering (at least 5 characters).")
    clean_file_id = (file_id or "").strip() or None
    if clean_file_id:
        from services.uploads import can_access_file

        if not can_access_file(clean_file_id, user):
            raise MarketplaceError(403, "You do not have permission to attach this deliverable file.")

    with _connect() as conn:
        row = conn.execute(
            """
            SELECT m.*, mp.client_id, mp.hired_freelancer_id, mp.title AS project_title
            FROM milestones m JOIN marketplace_projects mp ON mp.id = m.project_id
            WHERE m.id = ?
            """,
            (milestone_id,),
        ).fetchone()
        if not row:
            raise MarketplaceError(404, "Milestone not found.")
        if user.role != "admin" and row["hired_freelancer_id"] != user.id:
            raise MarketplaceError(403, "Only the hired freelancer can submit deliverables for this milestone.")
        now = _utc_now()
        conn.execute(
            """
            UPDATE milestones
            SET status = 'submitted', deliverable_note = ?, deliverable_file_id = COALESCE(?, deliverable_file_id), updated_at = ?
            WHERE id = ?
            """,
            (clean_note, clean_file_id, now, milestone_id),
        )
        _notify(conn, row["client_id"], "milestone", f"Deliverable submitted: {row['title']}", f"{user.full_name} submitted work on {row['project_title']}. Review & approve or request revision.", "client", row["project_id"])
        conn.commit()
        updated = conn.execute("SELECT * FROM milestones WHERE id = ?", (milestone_id,)).fetchone()
        return _row_to_milestone(updated)


def review_milestone(milestone_id: str, user: UserProfile, decision: str, feedback: str = "") -> Dict[str, Any]:
    init_db()
    if decision not in ("approved", "revision_requested"):
        raise MarketplaceError(400, "Decision must be 'approved' or 'revision_requested'.")
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT m.*, mp.client_id, mp.hired_freelancer_id, mp.title AS project_title
            FROM milestones m JOIN marketplace_projects mp ON mp.id = m.project_id
            WHERE m.id = ?
            """,
            (milestone_id,),
        ).fetchone()
        if not row:
            raise MarketplaceError(404, "Milestone not found.")
        if user.role != "admin" and row["client_id"] != user.id:
            raise MarketplaceError(403, "Only the project client can approve or request revisions.")
        if row["status"] == "paid_sandbox":
            raise MarketplaceError(400, "Verified paid milestones cannot be reverted to revision.")
        now = _utc_now()
        conn.execute(
            "UPDATE milestones SET status = ?, client_feedback = ?, updated_at = ? WHERE id = ?",
            (decision, (feedback or "").strip(), now, milestone_id),
        )
        if row["hired_freelancer_id"]:
            msg = f"Client {'approved' if decision == 'approved' else 'requested revision on'} milestone '{row['title']}'."
            _notify(conn, row["hired_freelancer_id"], "milestone", f"Milestone {decision.replace('_', ' ')}", msg, "freelancer", row["project_id"])
        conn.commit()
        updated = conn.execute("SELECT * FROM milestones WHERE id = ?", (milestone_id,)).fetchone()
        return _row_to_milestone(updated)


def compute_razorpay_checkout_signature(order_id: str, payment_id: str, secret: str) -> str:
    payload = f"{order_id}|{payment_id}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()


def compute_razorpay_webhook_signature(raw_body: bytes, webhook_secret: str) -> str:
    return hmac.new(webhook_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()


def initiate_sandbox_payment(milestone_id: str, user: UserProfile) -> Dict[str, Any]:
    """Create a real Test Mode order on Razorpay/Stripe, or honestly report missing/rejected keys."""
    init_db()
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT m.*, mp.client_id, mp.hired_freelancer_id, mp.title AS project_title
            FROM milestones m JOIN marketplace_projects mp ON mp.id = m.project_id
            WHERE m.id = ?
            """,
            (milestone_id,),
        ).fetchone()
        if not row:
            raise MarketplaceError(404, "Milestone not found.")
        if user.role != "admin" and row["client_id"] != user.id:
            raise MarketplaceError(403, "Only the project client can initiate milestone payment.")
        if not row["hired_freelancer_id"]:
            raise MarketplaceError(400, "Hire a freelancer before initiating milestone payment.")
        if row["status"] == "paid_sandbox":
            raise MarketplaceError(409, "This milestone already has a verified test payment.")

        gw_status = get_payment_gateway_status()
        if gw_status["live_keys_rejected"] and not gw_status["active_gateway"]:
            raise MarketplaceError(400, "Live payment keys (rzp_live_*/sk_live_*) are rejected. Configure Test Mode keys only (rzp_test_*/sk_test_*).")

        tx_id = f"tx_{uuid.uuid4().hex[:10]}"
        now = _utc_now()
        gateway = gw_status["active_gateway"] or "unconfigured"
        gateway_order_id: Optional[str] = None
        tx_status = "requires_gateway_key"
        checkout_key_id: Optional[str] = None
        amount_paise = int(round(float(row["amount"]) * 100))
        note = (
            "No Razorpay Test (rzp_test_*) or Stripe Test (sk_test_*) API key is configured in .env. "
            "No payment was executed and no escrow protection is claimed. Add sandbox keys to test real sandbox orders."
        )
        ms_status = "requires_gateway"

        if gateway == "razorpay_sandbox":
            rzp_id = _clean_secret("RAZORPAY_KEY_ID")
            rzp_sec = _clean_secret("RAZORPAY_KEY_SECRET")
            if not rzp_id.startswith("rzp_test_"):
                raise MarketplaceError(400, "Only Razorpay Test Mode keys (rzp_test_*) are allowed.")
            try:
                with httpx.Client(timeout=15.0) as client:
                    r = client.post(
                        "https://api.razorpay.com/v1/orders",
                        auth=(rzp_id, rzp_sec),
                        json={
                            "amount": amount_paise,
                            "currency": row["currency"],
                            "receipt": tx_id,
                            "notes": {"milestone_id": milestone_id, "project": row["project_title"]},
                        },
                    )
                    r.raise_for_status()
                    gateway_order_id = r.json().get("id")
                    if not gateway_order_id:
                        raise ValueError("Razorpay response missing order id.")
                    tx_status = "sandbox_order_created"
                    # NEVER mark paid here — wait for verified checkout signature or verified webhook!
                    ms_status = row["status"]
                    checkout_key_id = rzp_id  # public test key only; secret is NEVER returned!
                    note = f"Razorpay TEST order created ({gateway_order_id}). Complete checkout & verify signature to mark paid."
            except Exception as exc:
                tx_status = "failed"
                ms_status = row["status"]
                note = f"Razorpay sandbox API error: {str(exc)[:180]}"

        elif gateway == "stripe_sandbox":
            stripe_sec = _clean_secret("STRIPE_SECRET_KEY")
            if not stripe_sec.startswith("sk_test_"):
                raise MarketplaceError(400, "Only Stripe Test Mode keys (sk_test_*) are allowed.")
            try:
                with httpx.Client(timeout=15.0) as client:
                    r = client.post(
                        "https://api.stripe.com/v1/payment_intents",
                        headers={"Authorization": f"Bearer {stripe_sec}"},
                        data={
                            "amount": amount_paise,
                            "currency": row["currency"].lower(),
                            "description": f"BriefReady Sandbox: {row['title']}",
                            "metadata[milestone_id]": milestone_id,
                        },
                    )
                    r.raise_for_status()
                    gateway_order_id = r.json().get("id")
                    tx_status = "sandbox_order_created"
                    ms_status = row["status"]
                    note = f"Stripe TEST PaymentIntent created ({gateway_order_id}). No real funds charged."
            except Exception as exc:
                tx_status = "failed"
                ms_status = row["status"]
                note = f"Stripe test API error: {str(exc)[:180]}"

        conn.execute(
            """
            INSERT INTO payment_transactions (
                id, milestone_id, project_id, payer_id, payee_id, amount, currency,
                gateway, gateway_order_id, gateway_payment_id, status, note, created_at, verified_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, NULL)
            """,
            (
                tx_id, milestone_id, row["project_id"], row["client_id"], row["hired_freelancer_id"],
                float(row["amount"]), row["currency"], gateway, gateway_order_id, tx_status, note, now,
            ),
        )
        conn.execute(
            "UPDATE milestones SET payment_tx_id = ?, status = ?, updated_at = ? WHERE id = ?",
            (tx_id, ms_status, now, milestone_id),
        )
        conn.commit()
        tx_row = dict(conn.execute("SELECT * FROM payment_transactions WHERE id = ?", (tx_id,)).fetchone())
        if checkout_key_id and gateway_order_id:
            tx_row["checkout"] = {
                "provider": "razorpay_test",
                "key_id": checkout_key_id,
                "order_id": gateway_order_id,
                "amount": amount_paise,
                "currency": row["currency"],
                "name": "BriefReady (Test Mode)",
                "description": row["title"],
            }
        return tx_row


def verify_razorpay_checkout_payment(
    user: UserProfile,
    tx_id: str,
    razorpay_order_id: str,
    razorpay_payment_id: str,
    razorpay_signature: str,
) -> Dict[str, Any]:
    """Server-side constant-time HMAC-SHA256 verification before marking a milestone paid_sandbox."""
    init_db()
    rzp_id = _clean_secret("RAZORPAY_KEY_ID")
    rzp_sec = _clean_secret("RAZORPAY_KEY_SECRET")
    if not rzp_id.startswith("rzp_test_") or not rzp_sec:
        raise MarketplaceError(400, "Razorpay Test Mode keys (rzp_test_*) are not configured.")

    with _connect() as conn:
        tx = conn.execute("SELECT * FROM payment_transactions WHERE id = ?", (tx_id,)).fetchone()
        if not tx:
            raise MarketplaceError(404, "Payment transaction not found.")
        if user.role != "admin" and tx["payer_id"] != user.id:
            raise MarketplaceError(403, "Only the payer or admin can verify this payment transaction.")
        if tx["gateway"] != "razorpay_sandbox":
            raise MarketplaceError(400, "Transaction is not a Razorpay sandbox payment.")
        if tx["status"] == "sandbox_verified":
            return {"verified": True, "already_verified": True, "transaction": dict(tx)}
        if not tx["gateway_order_id"] or tx["gateway_order_id"] != razorpay_order_id:
            raise MarketplaceError(400, "Order ID does not match the recorded transaction.")

        expected_sig = compute_razorpay_checkout_signature(razorpay_order_id, razorpay_payment_id, rzp_sec)
        if not hmac.compare_digest(expected_sig, (razorpay_signature or "").strip().lower()):
            raise MarketplaceError(400, "Invalid Razorpay payment signature. Milestone was NOT marked paid.")

        now = _utc_now()
        conn.execute(
            """
            UPDATE payment_transactions
            SET status = 'sandbox_verified',
                gateway_payment_id = ?,
                note = 'Verified via server-side Razorpay Test Mode HMAC-SHA256 signature.',
                verified_at = ?
            WHERE id = ?
            """,
            (razorpay_payment_id, now, tx_id),
        )
        conn.execute(
            "UPDATE milestones SET status = 'paid_sandbox', payment_tx_id = ?, updated_at = ? WHERE id = ?",
            (tx_id, now, tx["milestone_id"]),
        )
        _notify(
            conn,
            tx["payee_id"],
            "payment",
            "Milestone paid (Test Mode verified)",
            f"Razorpay Test Mode payment {razorpay_payment_id} was cryptographically verified.",
            "freelancer",
            tx["project_id"],
        )
        conn.commit()
        updated_tx = dict(conn.execute("SELECT * FROM payment_transactions WHERE id = ?", (tx_id,)).fetchone())
        updated_ms = _row_to_milestone(conn.execute("SELECT * FROM milestones WHERE id = ?", (tx["milestone_id"],)).fetchone())
    return {"verified": True, "transaction": updated_tx, "milestone": updated_ms}


def handle_razorpay_webhook(raw_body: bytes, signature_header: str, event_id: str = "") -> Dict[str, Any]:
    """Verify raw Razorpay webhook signature (`X-Razorpay-Signature`) and process events idempotently."""
    init_db()
    wh_secret = _clean_secret("RAZORPAY_WEBHOOK_SECRET")
    if not wh_secret:
        raise MarketplaceError(503, "RAZORPAY_WEBHOOK_SECRET is not configured.")
    if not signature_header:
        raise MarketplaceError(400, "Missing X-Razorpay-Signature header.")

    expected = compute_razorpay_webhook_signature(raw_body, wh_secret)
    if not hmac.compare_digest(expected, signature_header.strip().lower()):
        raise MarketplaceError(400, "Invalid webhook signature.")

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception as exc:
        raise MarketplaceError(400, f"Malformed webhook JSON: {exc}") from exc

    event_type = str(payload.get("event") or "").strip()
    dedupe_id = (event_id or "").strip() or hashlib.sha256(raw_body).hexdigest()
    now = _utc_now()

    with _connect() as conn:
        seen = conn.execute("SELECT event_id FROM webhook_events WHERE event_id = ?", (dedupe_id,)).fetchone()
        if seen:
            return {"ok": True, "duplicate": True, "event_id": dedupe_id}

        pay_entity = (((payload.get("payload") or {}).get("payment") or {}).get("entity") or {})
        ord_entity = (((payload.get("payload") or {}).get("order") or {}).get("entity") or {})
        order_id = str(pay_entity.get("order_id") or ord_entity.get("id") or "").strip()
        payment_id = str(pay_entity.get("id") or "").strip() or None
        paid_amount = pay_entity.get("amount")

        updated_tx_id: Optional[str] = None
        if order_id and event_type in ("payment.captured", "order.paid"):
            tx = conn.execute(
                "SELECT * FROM payment_transactions WHERE gateway_order_id = ? AND gateway = 'razorpay_sandbox'",
                (order_id,),
            ).fetchone()
            if tx:
                expected_paise = int(round(float(tx["amount"]) * 100))
                if paid_amount is not None and int(paid_amount) != expected_paise:
                    raise MarketplaceError(400, "Webhook payment amount mismatch.")
                if tx["status"] != "sandbox_verified":
                    conn.execute(
                        """
                        UPDATE payment_transactions
                        SET status = 'sandbox_verified',
                            gateway_payment_id = COALESCE(?, gateway_payment_id),
                            note = ?,
                            verified_at = ?
                        WHERE id = ?
                        """,
                        (payment_id, f"Verified via Razorpay webhook ({event_type}).", now, tx["id"]),
                    )
                    conn.execute(
                        "UPDATE milestones SET status = 'paid_sandbox', payment_tx_id = ?, updated_at = ? WHERE id = ?",
                        (tx["id"], now, tx["milestone_id"]),
                    )
                    _notify(
                        conn,
                        tx["payee_id"],
                        "payment",
                        "Milestone paid (Webhook verified)",
                        f"Razorpay Test Mode webhook confirmed payment {payment_id or order_id}.",
                        "freelancer",
                        tx["project_id"],
                    )
                updated_tx_id = tx["id"]
        elif order_id and event_type == "payment.failed":
            tx = conn.execute(
                "SELECT * FROM payment_transactions WHERE gateway_order_id = ? AND gateway = 'razorpay_sandbox'",
                (order_id,),
            ).fetchone()
            if tx and tx["status"] != "sandbox_verified":
                conn.execute(
                    "UPDATE payment_transactions SET status = 'failed', note = ? WHERE id = ?",
                    ("Payment failed per verified Razorpay webhook.", tx["id"]),
                )
                updated_tx_id = tx["id"]

        ev_cur = conn.execute(
            """
            INSERT INTO webhook_events (event_id, gateway, event_type, processed_at)
            VALUES (?, 'razorpay', ?, ?)
            ON CONFLICT(event_id) DO NOTHING
            """,
            (dedupe_id, event_type or "unknown", now),
        )
        if ev_cur.rowcount == 0:
            conn.rollback()
            return {"ok": True, "duplicate": True, "event_id": dedupe_id}
        conn.commit()

    return {"ok": True, "duplicate": False, "event_type": event_type, "transaction_id": updated_tx_id}


def list_transactions_for_user(user: UserProfile) -> List[Dict[str, Any]]:
    init_db()
    with _connect() as conn:
        if user.role == "admin":
            rows = conn.execute(
                """
                SELECT tx.*, m.title AS milestone_title, mp.title AS project_title
                FROM payment_transactions tx
                JOIN milestones m ON m.id = tx.milestone_id
                JOIN marketplace_projects mp ON mp.id = tx.project_id
                ORDER BY tx.created_at DESC
                """
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT tx.*, m.title AS milestone_title, mp.title AS project_title
                FROM payment_transactions tx
                JOIN milestones m ON m.id = tx.milestone_id
                JOIN marketplace_projects mp ON mp.id = tx.project_id
                WHERE tx.payer_id = ? OR tx.payee_id = ?
                ORDER BY tx.created_at DESC
                """,
                (user.id, user.id),
            ).fetchall()
    return [dict(r) for r in rows]
