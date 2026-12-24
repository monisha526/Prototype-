"""Phase 8 tests: Gemini API HTTP 400 root-cause fixes, header auth, payload rules, error parsing & redaction."""

from __future__ import annotations

import json
from typing import Any, Dict, List

import httpx
import pytest
from fastapi.testclient import TestClient

from main import app
from services import llm_provider
from services.ai_assistant import (
    draft_marketplace_message,
    generate_followup_questions,
    run_assistant_chat,
)
from services.analyzer import analyze_brief
from services.database import init_db

client = TestClient(app)


def _clear_llm_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "LLM_PROVIDER",
        "OPENAI_API_KEY",
        "OPENAI_MODEL",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "GEMINI_MODEL",
        "GEMINI_API_VERSION",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_MODEL",
    ):
        monkeypatch.delenv(var, raising=False)


_REAL_HTTPX_CLIENT = httpx.Client


def _mock_httpx_client(monkeypatch: pytest.MonkeyPatch, handler):
    """Monkeypatch httpx.Client to route calls through httpx.MockTransport while capturing requests."""
    captured: List[httpx.Request] = []

    def _factory(*args, **kwargs):
        def _wrapped(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return handler(request)

        kwargs["transport"] = httpx.MockTransport(_wrapped)
        return _REAL_HTTPX_CLIENT(*args, **kwargs)

    monkeypatch.setattr(llm_provider.httpx, "Client", _factory)
    return captured


def test_env_sanitization_default_model_and_key_priority(monkeypatch):
    _clear_llm_env(monkeypatch)
    assert llm_provider.get_configured_model("gemini") == "gemini-3.5-flash-lite"

    monkeypatch.setenv("LLM_PROVIDER", ' "gemini" ')
    monkeypatch.setenv("GEMINI_API_KEY", '  "AQ.TestFakeKey1234567890"  ')
    monkeypatch.setenv("GOOGLE_API_KEY", "AIzaOldStaleKeyShouldLose1234567890")
    monkeypatch.setenv("GEMINI_MODEL", ' "models/gemini-3.6-flash" ')
    monkeypatch.setenv("GEMINI_API_VERSION", "v1beta")

    provider, key = llm_provider.detect_configured_provider()
    assert provider == "gemini"
    assert key == "AQ.TestFakeKey1234567890"
    assert llm_provider.get_configured_model("gemini") == "gemini-3.6-flash"

    status = llm_provider.get_provider_status()
    assert status["configured"] is True
    assert status["active_provider"] == "gemini"
    assert status["active_model"] == "gemini-3.6-flash"
    assert status["gemini_key_source"] == "GEMINI_API_KEY"
    # Never expose key values in status payload
    assert "AQ.TestFakeKey" not in json.dumps(status)
    assert "AIzaOldStaleKey" not in json.dumps(status)

    # Retired model emits explicit lifecycle warning
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.0-flash")
    st_old = llm_provider.get_provider_status()
    assert any("Shut down" in w for w in st_old["warnings"])


def test_gemini_request_uses_header_auth_and_omits_deprecated_params(monkeypatch):
    _clear_llm_env(monkeypatch)
    secret = "AQ.FakeGeminiAuthKey_9876543210"
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", secret)
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.5-flash-lite")

    captured = _mock_httpx_client(
        monkeypatch,
        lambda req: httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"thought": True, "text": "internal thinking..."},
                                {"text": "OK"},
                            ]
                        },
                        "finishReason": "STOP",
                    }
                ]
            },
        ),
    )

    result = llm_provider.verify_llm_connection()
    assert result["ok"] is True
    assert result["provider"] == "gemini"
    assert result["model"] == "gemini-3.5-flash-lite"
    assert result["sample_reply"] == "OK"
    assert len(captured) == 1

    req = captured[0]
    assert str(req.url) == (
        "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent"
    )
    assert "key=" not in str(req.url)
    assert req.headers.get("x-goog-api-key") == secret
    assert "authorization" not in {k.lower() for k in req.headers.keys()}

    body = json.loads(req.content.decode("utf-8"))
    gen_cfg = body["generationConfig"]
    assert "temperature" not in gen_cfg
    assert "top_p" not in gen_cfg
    assert "top_k" not in gen_cfg
    assert gen_cfg["maxOutputTokens"] >= 256
    assert body["contents"][-1]["role"] == "user"


def test_gemini_payload_turn_validation_and_legacy_temperature():
    # Drops leading model turn, merges consecutive user turns, omits temp on 3.5+
    payload = llm_provider.build_gemini_payload(
        model="gemini-3.5-flash-lite",
        system_prompt="Sys",
        messages=[
            {"role": "assistant", "content": "ignored leading greeting"},
            {"role": "user", "content": "first"},
            {"role": "user", "content": "second"},
            {"role": "assistant", "content": "reply"},
            {"role": "user", "content": "follow-up"},
            {"role": "user", "content": "   "},
        ],
        temperature=0.3,
        max_tokens=100,
        json_mode=True,
    )
    assert [c["role"] for c in payload["contents"]] == ["user", "model", "user"]
    assert "first" in payload["contents"][0]["parts"][0]["text"]
    assert "second" in payload["contents"][0]["parts"][0]["text"]
    assert payload["generationConfig"]["maxOutputTokens"] == 256
    assert payload["generationConfig"]["responseMimeType"] == "application/json"
    assert "temperature" not in payload["generationConfig"]

    # Rejects trailing prefilled model turn locally
    with pytest.raises(ValueError, match="prefilled model"):
        llm_provider.build_gemini_payload(
            model="gemini-3.5-flash-lite",
            system_prompt="Sys",
            messages=[
                {"role": "user", "content": "hello"},
                {"role": "assistant", "content": "prefilled"},
            ],
        )

    # Legacy 2.x model retains temperature
    old_payload = llm_provider.build_gemini_payload(
        model="gemini-2.5-flash",
        system_prompt="Sys",
        messages=[{"role": "user", "content": "hi"}],
        temperature=0.2,
    )
    assert old_payload["generationConfig"]["temperature"] == 0.2


def test_gemini_error_400_401_404_429_parsing_and_secret_redaction(monkeypatch, auth_headers):
    hdrs = auth_headers(client, email="gemini_err@briefready.test", role="user", db_name="gem_err.db")
    _clear_llm_env(monkeypatch)
    fake_key = "AQ.SuperSecretDoNotLeak_12345678"
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", fake_key)
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.5-flash-lite")

    cases = [
        (
            400,
            {
                "error": {
                    "code": 400,
                    "message": f"API key not valid ({fake_key}). Please pass a valid API key.",
                    "status": "INVALID_ARGUMENT",
                    "details": [{"reason": "API_KEY_INVALID"}],
                }
            },
            "API_KEY_INVALID",
            "GEMINI_API_KEY",
        ),
        (
            400,
            {
                "error": {
                    "code": 400,
                    "message": "User location is not supported for the API use.",
                    "status": "FAILED_PRECONDITION",
                }
            },
            "FAILED_PRECONDITION",
            "region",
        ),
        (
            403,
            {
                "error": {
                    "code": 403,
                    "message": "Your API key was reported as leaked. Please use another API key.",
                    "status": "PERMISSION_DENIED",
                }
            },
            "PERMISSION_DENIED",
            "fresh key",
        ),
        (
            404,
            {
                "error": {
                    "code": 404,
                    "message": "models/bad-model is not found for API version v1beta",
                    "status": "NOT_FOUND",
                }
            },
            "NOT_FOUND",
            "gemini-3.5-flash-lite",
        ),
        (
            429,
            {
                "error": {
                    "code": 429,
                    "message": "You exceeded your current quota.",
                    "status": "RESOURCE_EXHAUSTED",
                }
            },
            "RESOURCE_EXHAUSTED",
            "quota",
        ),
    ]

    for status_code, body, expected_token, expected_tip in cases:
        captured = _mock_httpx_client(
            monkeypatch,
            lambda req, sc=status_code, b=body: httpx.Response(sc, json=b),
        )
        res = client.post("/api/ai/verify", headers=hdrs)
        assert res.status_code == 200
        data = res.json()
        assert data["ok"] is False
        assert data["http_status"] == status_code
        assert expected_token in data["message"]
        assert expected_tip.lower() in data["troubleshooting"].lower()
        assert fake_key not in json.dumps(data)
        assert len(captured) == 1

    # Also verify run_llm_extraction does NOT retry HTTP 400
    captured_extract = _mock_httpx_client(
        monkeypatch,
        lambda req: httpx.Response(
            400,
            json={"error": {"code": 400, "message": "Invalid argument: bad key", "status": "INVALID_ARGUMENT"}},
        ),
    )
    out, prov, warn = llm_provider.run_llm_extraction("Build a website with login and payment.")
    assert out is None
    assert prov == "gemini"
    assert warn and "HTTP 400" in warn and "Invalid argument" in warn
    assert fake_key not in warn
    assert len(captured_extract) == 1


def test_gemini_empty_candidates_and_max_tokens_handled():
    with pytest.raises(ValueError, match="blockReason=SAFETY"):
        llm_provider.extract_gemini_text({"candidates": [], "promptFeedback": {"blockReason": "SAFETY"}})

    with pytest.raises(ValueError, match="MAX_TOKENS"):
        llm_provider.extract_gemini_text(
            {"candidates": [{"content": {"parts": [{"thought": True, "text": "thinking"}]}, "finishReason": "MAX_TOKENS"}]}
        )


def test_end_to_end_gemini_analysis_assistant_followup_and_draft(tmp_path, monkeypatch):
    _clear_llm_env(monkeypatch)
    monkeypatch.setenv("BRIEFREADY_DB_PATH", str(tmp_path / "gem_e2e.db"))
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "AQ.MockedEndToEndKey_123456")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    init_db()

    source_text = (
        "Need a simple clinic booking website with doctor login, Razorpay payments, and WhatsApp reminders. "
        "Budget is ₹40,000. Launch in 14 days."
    )
    llm_json = {
        "requirements": [
            {
                "item": "Razorpay payments",
                "status": "confirmed",
                "evidence_quote": "Razorpay payments",
                "reason": "Explicitly requested by the client.",
                "clarification_needed": "Confirm sandbox vs live KYC.",
                "category": "integration",
            },
            {
                "item": "Fabricated claim",
                "status": "confirmed",
                "evidence_quote": "not in the client text at all",
                "reason": "Model hallucinated this quote.",
                "clarification_needed": "Verify directly with client.",
                "category": "functional",
            },
        ],
        "intent": {
            "likely_goal": "Clinic appointment booking platform",
            "client_references": [],
            "unspecified_details": ["Admin dashboard roles"],
        },
        "extra_questions": ["Should patients receive SMS fallback?"],
    }

    def _router(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        # Verify x-goog-api-key header & no temperature on every request
        assert req.headers.get("x-goog-api-key") == "AQ.MockedEndToEndKey_123456"
        assert "temperature" not in body["generationConfig"]
        if body["generationConfig"].get("responseMimeType") == "application/json":
            prompt_txt = body["contents"][-1]["parts"][0]["text"]
            if "Generate 5 sharp" in prompt_txt:
                txt = json.dumps(
                    {
                        "questions": [
                            {
                                "priority": "high",
                                "topic": "Reminders",
                                "question": "Do you need WhatsApp Business API approval already handled?",
                                "why_needed": "Impacts launch timeline.",
                            }
                        ]
                    }
                )
            else:
                txt = f"```json\n{json.dumps(llm_json)}\n```"
        else:
            txt = "Here is a real-format Gemini response."
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": txt}]}, "finishReason": "STOP"}]})

    _mock_httpx_client(monkeypatch, _router)

    # 1. /api/health reports model & api version honestly
    h = client.get("/api/health").json()
    assert h["llm_configured"] is True
    assert h["llm_provider"] == "gemini"
    assert h["llm_model"] == "gemini-3.5-flash-lite"
    assert h["llm_api_version"] == "v1beta"

    # 2. Brief analysis runs Pydantic validation AND independent verbatim quote verification
    analysis = analyze_brief(source_text, "Clinic Booking")
    assert analysis.analysis_mode == "llm:gemini"
    assert analysis.llm_warning is None
    by_item = {r.item: r for r in analysis.requirements}
    assert by_item["Razorpay payments"].status == "confirmed"
    assert by_item["Razorpay payments"].verified_quote is True
    # Hallucinated quote is ALWAYS downgraded to unclear!
    assert by_item["Fabricated claim"].status == "unclear"
    assert by_item["Fabricated claim"].verified_quote is False

    # 3. AI Assistant chat
    chat_res = run_assistant_chat(
        user_message="Summarize this clinic brief",
        user_key="u-gem",
        role_context="freelancer",
        analysis_snapshot=analysis.model_dump(),
    )
    assert chat_res.is_llm_response is True
    assert chat_res.engine == "llm:gemini"
    assert "Gemini response" in chat_res.reply

    # 4. Follow-up questions
    fu = generate_followup_questions(source_text, "Clinic Booking", [])
    assert fu["is_llm_response"] is True
    assert fu["engine"] == "llm:gemini"
    assert len(fu["questions"]) == 1

    # 5. Message drafting
    dr = draft_marketplace_message("Client asked about launch.", "Confirm timeline", role="freelancer")
    assert dr["is_llm_response"] is True
    assert dr["engine"] == "llm:gemini"


def test_secret_redaction_helper():
    raw = "Error calling https://example.com?key=AIzaSyAbCdEfGhIjKlMnOpQrStUvWxYz123456 with AQ.1234567890abcdef"
    red = llm_provider.redact_secrets(raw)
    assert "AIzaSy" not in red
    assert "AQ.123456" not in red
    assert "[REDACTED]" in red
