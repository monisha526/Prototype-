"""Phase 11 tests: Cookie+Header Auth, Verify AI, Expired Sessions, and Gemini Config Verification."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

import services.llm_provider as llm_provider
from main import app
from schemas import RequirementItem
from services.analyzer import verify_evidence_quotes
from services.auth import SESSION_COOKIE_NAME
from services.database import _connect, init_db

ROOT = Path(__file__).resolve().parent.parent


def _clear_llm_env(monkeypatch):
    for k in (
        "LLM_PROVIDER",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "GEMINI_MODEL",
        "GEMINI_API_VERSION",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
    ):
        monkeypatch.delenv(k, raising=False)


def test_register_login_cookie_session_persists_across_marketplace_and_ai(tmp_path, monkeypatch):
    monkeypatch.setenv("BRIEFREADY_DB_PATH", str(tmp_path / "cookie_auth.db"))
    _clear_llm_env(monkeypatch)
    init_db()

    # Use a dedicated TestClient so cookie jar is completely isolated
    c = TestClient(app)

    # 1. Anonymous Verify AI blocked with 401
    anon_v = c.post("/api/ai/verify")
    assert anon_v.status_code == 401
    assert "sign in" in anon_v.json()["detail"].lower()

    # 2. Register new user -> sets HttpOnly SameSite=Lax cookie AND returns token
    reg = c.post(
        "/api/auth/register",
        json={
            "full_name": "Kavya Tester",
            "email": "kavya@test.example",
            "password": "StrongPassword@123",
            "role": "client",
        },
    )
    assert reg.status_code == 200
    assert reg.json()["token"]
    set_cookie = reg.headers.get("set-cookie", "").lower()
    assert f"{SESSION_COOKIE_NAME}=" in set_cookie
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie

    # 3. Cookie-only (NO X-Session-Token header!) works across Marketplace, Payments, Assistant & Verify AI
    assert c.get("/api/auth/me").status_code == 200
    assert c.get("/api/marketplace/projects?mine=true").status_code == 200
    assert c.get("/api/payments/status").status_code == 200
    assert c.get("/api/assistant/history").status_code == 200
    ai_st = c.get("/api/ai/status")
    assert ai_st.status_code == 200
    assert ai_st.json()["configured"] is False

    ver = c.post("/api/ai/verify")
    assert ver.status_code == 200
    assert ver.json()["ok"] is False
    assert ver.json()["configured"] is False
    assert "rule-based fallback" in ver.json()["message"].lower()

    chat = c.post("/api/assistant/chat", json={"message": "What can you help me with?"})
    assert chat.status_code == 200
    assert chat.json()["is_llm_response"] is False

    # 4. Logout revokes session & clears cookie
    out = c.post("/api/auth/logout")
    assert out.status_code == 200
    assert out.json()["logged_out"] is True
    assert c.post("/api/ai/verify").status_code == 401

    # 5. Sign back in -> cookie works again on Verify AI
    login = c.post(
        "/api/auth/login",
        json={"email": "kavya@test.example", "password": "StrongPassword@123", "expected_role": "client"},
    )
    assert login.status_code == 200
    assert c.post("/api/ai/verify").status_code == 200


def test_expired_session_returns_clear_message_and_deletes_row(tmp_path, monkeypatch):
    monkeypatch.setenv("BRIEFREADY_DB_PATH", str(tmp_path / "expired.db"))
    init_db()
    c = TestClient(app)

    reg = c.post(
        "/api/auth/register",
        json={
            "full_name": "Expired User",
            "email": "exp@test.example",
            "password": "StrongPassword@123",
            "role": "freelancer",
        },
    )
    assert reg.status_code == 200
    tok = reg.json()["token"]

    # Force expiry in SQLite
    with _connect() as conn:
        conn.execute("UPDATE sessions SET expires_at = '2020-01-01T00:00:00+00:00' WHERE token = ?", (tok,))
        conn.commit()

    # Header attempt -> clear expired message
    r1 = c.post("/api/ai/verify", headers={"X-Session-Token": tok})
    assert r1.status_code == 401
    assert "expired" in r1.json()["detail"].lower()

    # Session row was purged
    with _connect() as conn:
        left = conn.execute("SELECT COUNT(*) FROM sessions WHERE token = ?", (tok,)).fetchone()[0]
    assert left == 0

    # Cookie attempt -> also 401 expired
    r2 = c.get("/api/auth/me")
    assert r2.status_code == 401
    assert "expired" in r2.json()["detail"].lower()


def test_missing_gemini_key_and_valid_gemini_connectivity_and_guardrails(tmp_path, monkeypatch):
    monkeypatch.setenv("BRIEFREADY_DB_PATH", str(tmp_path / "gemini_auth.db"))
    _clear_llm_env(monkeypatch)
    init_db()
    c = TestClient(app)

    reg = c.post(
        "/api/auth/register",
        json={
            "full_name": "Gemini User",
            "email": "gem@test.example",
            "password": "StrongPassword@123",
            "role": "user",
        },
    )
    assert reg.status_code == 200

    # 1. Missing GEMINI_API_KEY with explicit LLM_PROVIDER=gemini
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    miss = c.post("/api/ai/verify")
    assert miss.status_code == 200
    mb = miss.json()
    assert mb["ok"] is False
    assert mb["configured"] is False
    assert mb["preferred_provider"] == "gemini"
    assert mb["error_reason"] == "MISSING_API_KEY"
    assert "GEMINI_API_KEY" in mb["message"]

    # 2. Valid Gemini API key (mocked HTTP transport verifying official header & model & no key leak)
    fake_key = "AQ.MockTestGeminiKey_9876543210"
    monkeypatch.setenv("GEMINI_API_KEY", fake_key)
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.8-flash")
    captured = []

    real_client = httpx.Client

    def _mock_handler(req: httpx.Request) -> httpx.Response:
        captured.append({"url": str(req.url), "headers": dict(req.headers)})
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "OK"}]}, "finishReason": "STOP"}]},
        )

    monkeypatch.setattr(
        llm_provider.httpx,
        "Client",
        lambda *a, **kw: real_client(*a, transport=httpx.MockTransport(_mock_handler), **kw),
    )

    ok_res = c.post("/api/ai/verify")
    assert ok_res.status_code == 200
    ob = ok_res.json()
    assert ob["ok"] is True
    assert ob["configured"] is True
    assert ob["provider"] == "gemini"
    assert ob["model"] == "gemini-3.8-flash"
    assert fake_key not in json.dumps(ob)
    assert len(captured) == 1
    assert "gemini-3.8-flash:generateContent" in captured[0]["url"]
    assert "key=" not in captured[0]["url"]
    assert captured[0]["headers"].get("x-goog-api-key") == fake_key

    # 3. HUMAN REVIEW REQUIRED banner and verbatim quote verification remain intact
    html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
    assert "HUMAN REVIEW REQUIRED" in html
    assert 'credentials: "include"' in (ROOT / "static" / "app.js").read_text(encoding="utf-8")
    assert 'credentials: "include"' in (ROOT / "static" / "marketplace.js").read_text(encoding="utf-8")

    reqs = [
        RequirementItem(
            id="r1",
            item="Fabricated Feature",
            status="confirmed",
            evidence_quote="Build a quantum teleportation backend",
            reason="hallucinated",
            clarification_needed="Confirm",
        ),
        RequirementItem(
            id="r2",
            item="Login",
            status="confirmed",
            evidence_quote="login",
            reason="present",
            clarification_needed="Confirm",
        ),
    ]
    verified = verify_evidence_quotes("Need a website with login and Razorpay payment.", reqs)
    assert verified[0].verified_quote is False
    assert verified[0].status == "unclear"
    assert verified[1].verified_quote is True
    assert verified[1].status == "confirmed"
