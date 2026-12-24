"""Pluggable transactional email service for verification & password reset.

Supports:
- EMAIL_PROVIDER=resend  (HTTP API via RESEND_API_KEY + EMAIL_FROM)
- EMAIL_PROVIDER=smtp    (SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, EMAIL_FROM, SMTP_USE_TLS)
- EMAIL_PROVIDER=disabled (default — honestly reports email delivery is not configured)

Never prints or returns plaintext verification/reset tokens in production HTTP responses.
Tests can attach an in-memory outbox hook via `set_test_outbox()`.
"""

from __future__ import annotations

import os
import smtplib
import ssl
from email.message import EmailMessage
from typing import Any, Callable, Dict, Optional

import httpx

_TEST_OUTBOX: Optional[Callable[[Dict[str, str]], None]] = None


def set_test_outbox(handler: Optional[Callable[[Dict[str, str]], None]]) -> None:
    global _TEST_OUTBOX
    _TEST_OUTBOX = handler


def get_email_provider_status() -> Dict[str, Any]:
    provider = (os.getenv("EMAIL_PROVIDER") or "disabled").strip().lower()
    email_from = (os.getenv("EMAIL_FROM") or "").strip()
    if provider == "resend":
        configured = bool((os.getenv("RESEND_API_KEY") or "").strip() and email_from)
    elif provider == "smtp":
        configured = bool((os.getenv("SMTP_HOST") or "").strip() and email_from)
    else:
        provider = "disabled"
        configured = False
    return {"provider": provider, "configured": configured}


def get_public_base_url() -> str:
    return (os.getenv("BRIEFREADY_PUBLIC_URL") or "http://127.0.0.1:8000").strip().rstrip("/")


def send_email(to_email: str, subject: str, text_body: str, kind: str = "transactional") -> Dict[str, Any]:
    """Send an email through the configured provider without falsely claiming delivery."""
    if _TEST_OUTBOX is not None:
        _TEST_OUTBOX({"to": to_email, "subject": subject, "body": text_body, "kind": kind})
        return {"sent": True, "provider": "test_outbox"}

    status = get_email_provider_status()
    provider = status["provider"]
    if not status["configured"]:
        return {
            "sent": False,
            "provider": provider,
            "reason": "Email provider is not configured. Set EMAIL_PROVIDER (resend or smtp) in .env.",
        }

    email_from = (os.getenv("EMAIL_FROM") or "").strip()
    try:
        if provider == "resend":
            api_key = (os.getenv("RESEND_API_KEY") or "").strip()
            with httpx.Client(timeout=15.0) as client:
                resp = client.post(
                    "https://api.resend.com/emails",
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json={"from": email_from, "to": [to_email], "subject": subject, "text": text_body},
                )
                resp.raise_for_status()
            return {"sent": True, "provider": "resend"}

        if provider == "smtp":
            host = (os.getenv("SMTP_HOST") or "").strip()
            port = int((os.getenv("SMTP_PORT") or "587").strip())
            user = (os.getenv("SMTP_USER") or "").strip()
            password = (os.getenv("SMTP_PASSWORD") or "").strip()
            use_tls = (os.getenv("SMTP_USE_TLS") or "1").strip().lower() in ("1", "true", "yes")

            msg = EmailMessage()
            msg["From"] = email_from
            msg["To"] = to_email
            msg["Subject"] = subject
            msg.set_content(text_body)

            if port == 465:
                ctx = ssl.create_default_context()
                with smtplib.SMTP_SSL(host, port, context=ctx, timeout=15) as server:
                    if user and password:
                        server.login(user, password)
                    server.send_message(msg)
            else:
                with smtplib.SMTP(host, port, timeout=15) as server:
                    if use_tls:
                        server.starttls(context=ssl.create_default_context())
                    if user and password:
                        server.login(user, password)
                    server.send_message(msg)
            return {"sent": True, "provider": "smtp"}
    except Exception as exc:
        return {"sent": False, "provider": provider, "reason": f"Email delivery error: {exc.__class__.__name__}"}

    return {"sent": False, "provider": provider, "reason": "Unsupported email provider."}
