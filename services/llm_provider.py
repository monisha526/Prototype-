"""Secure backend LLM provider integration (OpenAI, Gemini, Anthropic).

Rules:
- Loads project-root .env automatically at import time (override=False so env vars and tests win).
- API keys are read strictly from environment / .env (never hardcoded, logged, or sent to frontend).
- Gemini uses the official `x-goog-api-key` header (never `?key=` query params) and omits deprecated
  sampling parameters (`temperature`, `top_p`, `top_k`) on Gemini 3.x / 4.x models.
- Surfaces actual redacted HTTP error status, Google error status/reason, provider message, and
  actionable troubleshooting tips (never swallows HTTP 400 bodies).
- Includes live connection verification (`verify_llm_connection`).
- Validates structured JSON extraction with Pydantic (LLMStructuredOutput) and honest fallback.
- Never labels rule-based output as genuine LLM output.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx
from pydantic import ValidationError

from schemas import LLMStructuredOutput
from services.env_loader import (
    ENV_FILE,
    PROJECT_ROOT,
    inspect_env_file_safely,
    is_placeholder_value,
    load_project_env,
    strip_env_value,
)

# No-op when main.py already ran load_project_env(); ensures standalone imports also load <root>/.env once.
load_project_env()

DEFAULT_MODELS = {
    "openai": "gpt-4o-mini",
    "gemini": "gemini-3.6-flash",
    "anthropic": "claude-3-5-sonnet-latest",
}

RETIRED_GEMINI_MODELS = {
    "gemini-2.0-flash": "Shut down June 1, 2026 — switch to gemini-3.5-flash-lite or gemini-3.8-flash.",
    "gemini-2.0-flash-lite": "Shut down — switch to gemini-3.5-flash-lite.",
    "gemini-1.5-flash": "Shut down — switch to gemini-3.5-flash-lite.",
    "gemini-1.5-pro": "Shut down — switch to gemini-3.8-flash.",
}

DEPRECATED_GEMINI_MODELS = {
    "gemini-2.5-flash": "Deprecated Dec 1, 2026 (auto-routed to gemini-3.5-flash-lite). Update GEMINI_MODEL.",
    "gemini-2.5-pro": "Deprecated Dec 1, 2026 (auto-routed to gemini-3.8-flash). Update GEMINI_MODEL.",
    "gemini-3.5-flash": "Deprecated (auto-routed to gemini-3.6-flash). Update GEMINI_MODEL.",
}

SYSTEM_PROMPT = (
    "You are BriefReady, a careful project-requirement analyst. "
    "Extract ONLY requirements grounded in the client text. Every 'evidence_quote' MUST be an exact "
    "verbatim substring copied from the client text (or null when status='missing'). "
    "CRITICAL NEGATION RULE: If a client explicitly says they do NOT need/want a feature "
    "(e.g., \"I don't need login\", \"no admin dashboard\", \"without payments\", \"skip video\"), "
    "NEVER mark it as 'confirmed' or 'missing'. Place it in 'excluded_items' instead with the verbatim quote. "
    "Detect vague statements, missing requirements, and contradictions. "
    "Return strictly valid JSON matching this schema:\n"
    "{\n"
    '  "requirements": [{"item": str, "status": "confirmed"|"unclear"|"conflict"|"missing", '
    '"evidence_quote": str|null, "reason": str, "clarification_needed": str, "category": str}],\n'
    '  "excluded_items": [{"item": str, "evidence_quote": str, "reason": str, "category": str}],\n'
    '  "intent": {"likely_goal": str, "client_references": [str], "unspecified_details": [str]},\n'
    '  "extra_questions": [str]\n'
    "}"
)

_SECRET_PATTERNS = [
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"AQ\.[0-9A-Za-z_\-.]{12,}"),
    re.compile(r"sk-[0-9A-Za-z_\-]{16,}"),
    re.compile(r"([?&]key=)[^&\s\"']+"),
]

_SAFE_MODEL_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_SAFE_API_VERSION_RE = re.compile(r"^v1(?:beta|alpha)?$")


def _clean_env(name: str) -> str:
    """Read an env var and strip whitespace, trailing CR/LF, and matching surrounding quotes."""
    return strip_env_value(os.getenv(name))


def _clean_api_key(name: str) -> str:
    """Return stripped API key, or empty string if unset or an obvious template placeholder."""
    val = _clean_env(name)
    if not val or is_placeholder_value(val):
        return ""
    return val


def redact_secrets(text: str, extra_secrets: Tuple[str, ...] = ()) -> str:
    """Ensure API keys never leak into error messages, logs, or API responses."""
    out = str(text or "")
    candidates = [
        _clean_env("OPENAI_API_KEY"),
        _clean_env("GEMINI_API_KEY"),
        _clean_env("GOOGLE_API_KEY"),
        _clean_env("ANTHROPIC_API_KEY"),
        *extra_secrets,
    ]
    for secret in candidates:
        if secret and len(secret) >= 6:
            out = out.replace(secret, "[REDACTED]")
    for pat in _SECRET_PATTERNS:
        if pat.groups == 1:
            out = pat.sub(r"\1[REDACTED]", out)
        else:
            out = pat.sub("[REDACTED]", out)
    return out


def _normalize_gemini_model(raw_model: str) -> str:
    """Strip quotes, whitespace, and optional leading `models/` prefix from Gemini model IDs."""
    cleaned = strip_env_value(raw_model)
    if cleaned.startswith("models/"):
        cleaned = cleaned[len("models/"):].strip()
    return cleaned or DEFAULT_MODELS["gemini"]


def get_gemini_api_version() -> str:
    """Return validated Gemini REST API version (defaults to v1beta)."""
    ver = _clean_env("GEMINI_API_VERSION") or "v1beta"
    return ver if _SAFE_API_VERSION_RE.match(ver) else "v1beta"


def get_configured_model(provider: str) -> str:
    if provider == "openai":
        return _clean_env("OPENAI_MODEL") or DEFAULT_MODELS["openai"]
    if provider == "gemini":
        return _normalize_gemini_model(_clean_env("GEMINI_MODEL") or DEFAULT_MODELS["gemini"])
    if provider == "anthropic":
        return _clean_env("ANTHROPIC_MODEL") or DEFAULT_MODELS["anthropic"]
    return ""


def _get_gemini_key_with_source() -> Tuple[str, Optional[str]]:
    """Prefer GEMINI_API_KEY over GOOGLE_API_KEY so a stale GOOGLE_API_KEY cannot hijack it."""
    gem = _clean_api_key("GEMINI_API_KEY")
    if gem:
        return gem, "GEMINI_API_KEY"
    goog = _clean_api_key("GOOGLE_API_KEY")
    if goog:
        return goog, "GOOGLE_API_KEY"
    return "", None


def detect_configured_provider() -> Tuple[Optional[str], Optional[str]]:
    """Return (provider_name, api_key) based on env vars / LLM_PROVIDER setting.

    If LLM_PROVIDER is explicitly set to a valid provider whose key is missing or a placeholder,
    returns (None, None) instead of silently routing to a different provider.
    """
    preferred = _clean_env("LLM_PROVIDER").lower()
    gemini_key, _ = _get_gemini_key_with_source()
    keys = {
        "openai": _clean_api_key("OPENAI_API_KEY"),
        "gemini": gemini_key,
        "anthropic": _clean_api_key("ANTHROPIC_API_KEY"),
    }
    if preferred in keys:
        return (preferred, keys[preferred]) if keys[preferred] else (None, None)
    for name in ("openai", "gemini", "anthropic"):
        if keys[name]:
            return name, keys[name]
    return None, None


def _get_model_lifecycle_warning(provider: Optional[str], model: Optional[str]) -> Optional[str]:
    if provider != "gemini" or not model:
        return None
    if model in RETIRED_GEMINI_MODELS:
        return f"Model '{model}': {RETIRED_GEMINI_MODELS[model]}"
    if model in DEPRECATED_GEMINI_MODELS:
        return f"Model '{model}': {DEPRECATED_GEMINI_MODELS[model]}"
    return None


def _supports_custom_temperature(model: str) -> bool:
    """Gemini 3.5+ / 3.6+ / 3.8+ / 4+ / helium deprecate temperature, top_p, and top_k."""
    low = (model or "").lower()
    if low.startswith(("gemini-3", "gemini-4", "gemini-helium")):
        return False
    return True


def get_provider_status() -> Dict[str, Any]:
    """Return safe, key-redacted configuration status and `.env` diagnostics for all LLM providers."""
    provider, key = detect_configured_provider()
    model = get_configured_model(provider) if provider else None
    gemini_key, gemini_key_source = _get_gemini_key_with_source()
    available = {
        "openai": bool(_clean_api_key("OPENAI_API_KEY")),
        "gemini": bool(gemini_key),
        "anthropic": bool(_clean_api_key("ANTHROPIC_API_KEY")),
    }
    preferred = _clean_env("LLM_PROVIDER").lower() or None
    env_diag = inspect_env_file_safely()
    env_diag["gemini_model"] = get_configured_model("gemini")
    env_diag["gemini_api_version"] = get_gemini_api_version()

    warnings: List[str] = list(env_diag["warnings"])
    if preferred and preferred not in available:
        warnings.append(f"LLM_PROVIDER='{preferred}' is unrecognized (use openai, gemini, or anthropic).")
    elif preferred and not available.get(preferred):
        key_var = f"{preferred.upper()}_API_KEY"
        if env_diag["runtime_key_status"].get(key_var) == "placeholder":
            warnings.append(f"LLM_PROVIDER='{preferred}' is set, but {key_var} contains a placeholder value.")
        else:
            warnings.append(f"LLM_PROVIDER='{preferred}' is set, but {key_var} is missing or empty.")
    lifecycle_warn = _get_model_lifecycle_warning(provider, model)
    if lifecycle_warn:
        warnings.append(lifecycle_warn)
    # Deduplicate warnings while preserving order
    env_diag["warnings"] = list(dict.fromkeys(warnings))

    return {
        "configured": bool(provider and key),
        "active_provider": provider if (provider and key) else None,
        "active_model": model if (provider and key) else None,
        "preferred_provider": preferred,
        "api_version": get_gemini_api_version() if provider == "gemini" else None,
        "gemini_key_source": gemini_key_source,
        "dotenv_found": env_diag["dotenv_exists"],
        "providers_present": available,
        "warnings": env_diag["warnings"],
        "diagnostics": env_diag,
        "mode": f"llm:{provider}" if (provider and key) else "heuristic_fallback",
        "mode_label": (
            f"Live LLM Connected ({provider} / {model})"
            if (provider and key)
            else "No LLM API key configured — running transparent Rule-Based Fallback (never labelled as AI)"
        ),
    }


def _extract_provider_error_body(resp: httpx.Response) -> Tuple[str, str, str]:
    """Return (provider_message, error_status, error_reason) from Google/OpenAI/Anthropic error JSON."""
    provider_msg = ""
    error_status = ""
    error_reason = ""
    try:
        body = resp.json()
        if isinstance(body, dict):
            err = body.get("error")
            if isinstance(err, dict):
                provider_msg = str(err.get("message") or "").strip()
                error_status = str(err.get("status") or err.get("type") or err.get("code") or "").strip()
                details = err.get("details")
                if isinstance(details, list):
                    for d in details:
                        if isinstance(d, dict) and d.get("reason"):
                            error_reason = str(d["reason"]).strip()
                            break
            elif isinstance(err, str):
                provider_msg = err.strip()
            elif body.get("message"):
                provider_msg = str(body["message"]).strip()
    except Exception:
        provider_msg = (resp.text or "").strip()

    provider_msg = re.sub(r"\s+", " ", provider_msg)[:320]
    return provider_msg, error_status, error_reason


def _build_troubleshooting_tip(
    provider: str,
    http_status: Optional[int],
    provider_msg: str,
    error_status: str,
    error_reason: str,
) -> str:
    """Provide concrete, provider-specific troubleshooting steps for the error."""
    model = get_configured_model(provider)
    low_msg = provider_msg.lower()
    low_reason = error_reason.upper()

    if provider == "gemini":
        lifecycle = _get_model_lifecycle_warning("gemini", model)
        if http_status == 400:
            if low_reason == "API_KEY_INVALID" or "api key" in low_msg:
                return (
                    "Check GEMINI_API_KEY in .env: remove quotes/spaces, ensure the key is active in Google AI Studio "
                    "(new keys start with 'AQ.' and work with x-goog-api-key), and verify Generative Language API is enabled "
                    "in its Google Cloud project. Also check that no stale GOOGLE_API_KEY is set."
                )
            if error_status == "FAILED_PRECONDITION" or "location is not supported" in low_msg or "billing" in low_msg:
                return (
                    "Your Google Cloud project billing tier or region does not allow this Gemini API request. "
                    "Enable billing or switch to a supported region in Google AI Studio."
                )
            if "temperature" in low_msg or "top_p" in low_msg or "top_k" in low_msg:
                return "This Gemini model deprecates sampling parameters (temperature/top_p/top_k). Restart server with the updated backend."
            if "model" in low_msg or "prefill" in low_msg or "role" in low_msg:
                tip = "Check GEMINI_MODEL (recommended: gemini-3.5-flash-lite) and ensure conversation history ends with a user turn."
                return f"{lifecycle} {tip}".strip() if lifecycle else tip
            tip = (
                f"Verify GEMINI_MODEL='{model}' and GEMINI_API_VERSION='{get_gemini_api_version()}' in .env "
                "(recommended: gemini-3.5-flash-lite on v1beta)."
            )
            return f"{lifecycle} {tip}".strip() if lifecycle else tip
        if http_status in (401, 403):
            if "leaked" in low_msg or "blocked" in low_msg:
                return "This API key was reported leaked or blocked. Create a fresh key in Google AI Studio and update .env."
            if low_reason == "ACCESS_TOKEN_TYPE_UNSUPPORTED":
                return "Send the Gemini key via the x-goog-api-key header only (never Authorization: Bearer)."
            return "Verify GEMINI_API_KEY permissions, API restrictions, and that Generative Language API is enabled."
        if http_status == 404:
            return (
                f"Model '{model}' was not found on Gemini API '{get_gemini_api_version()}'. "
                "Update GEMINI_MODEL in .env to a current model such as 'gemini-3.5-flash-lite' or 'gemini-3.8-flash' "
                "(without the 'models/' prefix)."
            )
        if http_status == 429:
            return "Gemini rate limit or quota exceeded. Wait briefly, check AI Studio rate limits, or enable billing."

    if http_status in (401, 403):
        return f"Verify your {provider.upper()}_API_KEY in .env (no extra quotes or trailing spaces) and account access."
    if http_status == 404:
        return f"Update {provider.upper()}_MODEL in .env (currently '{model}') to a currently supported model name."
    if http_status == 429:
        return f"Check {provider} billing/quota limits or retry after a short delay."
    if http_status and http_status >= 500:
        return f"The {provider} service is temporarily overloaded. Retry shortly or switch to Rule-Based Fallback."
    return f"Verify network connectivity and {provider.upper()} settings in .env."


def parse_llm_error_details(provider: str, exc: Exception, api_key: str = "") -> Dict[str, Any]:
    """Return structured, redacted error diagnostics for API responses and logs."""
    extra = (api_key,) if api_key else ()
    if isinstance(exc, httpx.TimeoutException):
        msg = f"The {provider} API timed out."
        return {
            "http_status": None,
            "error_status": "TIMEOUT",
            "error_reason": "TIMEOUT",
            "provider_message": msg,
            "troubleshooting": "Check your internet connection or try again in a few moments.",
            "formatted": f"{msg} Check your internet connection or try again.",
        }

    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        raw_msg, err_status, err_reason = _extract_provider_error_body(exc.response)
        safe_msg = redact_secrets(raw_msg, extra)
        tip = _build_troubleshooting_tip(provider, code, safe_msg, err_status, err_reason)
        meta_parts = [f"HTTP {code}"]
        if err_status:
            meta_parts.append(err_status)
        if err_reason and err_reason != err_status:
            meta_parts.append(err_reason)
        meta = " / ".join(meta_parts)
        detail = f"{safe_msg}" if safe_msg else "No error details returned by provider."
        formatted = f"{provider} API error ({meta}): {detail} — {tip}"
        return {
            "http_status": code,
            "error_status": err_status or None,
            "error_reason": err_reason or None,
            "provider_message": safe_msg or None,
            "troubleshooting": tip,
            "formatted": formatted,
        }

    if isinstance(exc, httpx.RequestError):
        cls_name = exc.__class__.__name__
        safe_err = redact_secrets(str(exc), extra)[:200]
        msg = f"Could not reach {provider} API ({cls_name}: {safe_err})."
        return {
            "http_status": None,
            "error_status": "NETWORK_ERROR",
            "error_reason": cls_name,
            "provider_message": msg,
            "troubleshooting": "Check internet access, firewall/proxy settings, and DNS resolution.",
            "formatted": f"{msg} Check network connectivity.",
        }

    safe_err = redact_secrets(str(exc), extra)[:240]
    return {
        "http_status": None,
        "error_status": exc.__class__.__name__,
        "error_reason": None,
        "provider_message": safe_err,
        "troubleshooting": _build_troubleshooting_tip(provider, None, safe_err, "", ""),
        "formatted": f"{provider} error: {safe_err}",
    }


def classify_llm_error(provider: str, exc: Exception, api_key: str = "") -> str:
    """Convert raw HTTP/network exceptions into clear, redacted user-facing error messages."""
    return parse_llm_error_details(provider, exc, api_key=api_key)["formatted"]


def _extract_json_object(raw: str) -> str:
    """Strip markdown code fences if a model wraps JSON in ```json ... ```."""
    cleaned = (raw or "").strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
    if fence:
        return fence.group(1).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        return cleaned[start:end + 1]
    return cleaned


def build_gemini_payload(
    model: str,
    system_prompt: str,
    messages: List[Dict[str, str]],
    temperature: Optional[float] = 0.25,
    max_tokens: int = 1536,
    json_mode: bool = False,
) -> Dict[str, Any]:
    """Build a valid Gemini REST `generateContent` JSON payload.

    Enforces current Gemini 3.5+ / 3.6+ / 3.8+ / 4 rules:
    - Filters out empty text parts.
    - Ensures alternating turns starting with `user` and never ending with a prefilled `model` turn.
    - Omits deprecated sampling params (`temperature`, `top_p`, `top_k`) on Gemini 3+/4+/helium models.
    """
    normalized: List[Dict[str, Any]] = []
    extra_sys_parts: List[str] = []

    for m in messages:
        text = str(m.get("content") or "").strip()
        if not text:
            continue
        raw_role = str(m.get("role") or "user").lower()
        if raw_role == "system":
            extra_sys_parts.append(text)
            continue
        role = "model" if raw_role in ("assistant", "model") else "user"
        if not normalized and role == "model":
            # Gemini generateContent expects the conversation to begin with a user turn.
            continue
        if normalized and normalized[-1]["role"] == role:
            normalized[-1]["parts"][0]["text"] += f"\n\n{text}"
        else:
            normalized.append({"role": role, "parts": [{"text": text}]})

    if not normalized:
        raise ValueError("Cannot send an empty prompt to Gemini.")
    if normalized[-1]["role"] == "model":
        raise ValueError(
            "Gemini API does not support prefilled model turns; the last message must have role 'user'."
        )

    gen_cfg: Dict[str, Any] = {"maxOutputTokens": max(256, int(max_tokens))}
    if temperature is not None and _supports_custom_temperature(model):
        gen_cfg["temperature"] = temperature
    if json_mode:
        gen_cfg["responseMimeType"] = "application/json"

    sys_text = "\n\n".join(p for p in [str(system_prompt or "").strip(), *extra_sys_parts] if p)
    payload: Dict[str, Any] = {
        "contents": normalized,
        "generationConfig": gen_cfg,
    }
    if sys_text:
        payload["systemInstruction"] = {"parts": [{"text": sys_text}]}
    return payload


def extract_gemini_text(data: Dict[str, Any]) -> str:
    """Safely extract non-thought text from a Gemini `generateContent` response."""
    if not isinstance(data, dict):
        raise ValueError("Gemini returned an unexpected non-JSON response.")

    candidates = data.get("candidates") or []
    if not candidates:
        fb = data.get("promptFeedback") or {}
        block = fb.get("blockReason")
        if block:
            raise ValueError(f"Gemini blocked this prompt (blockReason={block}).")
        raise ValueError("Gemini returned no response candidates.")

    first = candidates[0] if isinstance(candidates[0], dict) else {}
    content = first.get("content") or {}
    parts = content.get("parts") or []
    text_chunks: List[str] = []
    for part in parts:
        if not isinstance(part, dict):
            continue
        if part.get("thought"):
            continue
        txt = part.get("text")
        if isinstance(txt, str) and txt:
            text_chunks.append(txt)

    reply = "".join(text_chunks).strip()
    # A reply cut off at the token limit is incomplete: report it instead of parsing half a JSON object.
    if reply and first.get("finishReason") == "MAX_TOKENS" and reply.startswith(("{", "```")):
        raise ValueError("Gemini response was truncated (finishReason=MAX_TOKENS).")
    if reply:
        return reply

    finish = first.get("finishReason")
    if finish == "MAX_TOKENS":
        raise ValueError(
            "Gemini stopped early (finishReason=MAX_TOKENS) before producing text (thinking tokens exhausted budget)."
        )
    if finish:
        raise ValueError(f"Gemini returned empty text (finishReason={finish}).")
    raise ValueError("Gemini returned an empty response with no text parts.")


def call_llm_chat(
    provider: str,
    api_key: str,
    system_prompt: str,
    messages: List[Dict[str, str]],
    temperature: float = 0.25,
    max_tokens: int = 1536,
    timeout_s: float = 25.0,
    json_mode: bool = False,
) -> str:
    """Call OpenAI, Gemini, or Anthropic Messages/Chat API securely via httpx."""
    clean_key = (api_key or "").strip()
    if len(clean_key) >= 2 and clean_key[0] == clean_key[-1] and clean_key[0] in ('"', "'"):
        clean_key = clean_key[1:-1].strip()
    model = get_configured_model(provider)

    with httpx.Client(timeout=timeout_s) as client:
        if provider == "openai":
            payload: Dict[str, Any] = {
                "model": model,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "messages": [{"role": "system", "content": system_prompt}, *messages],
            }
            if json_mode:
                payload["response_format"] = {"type": "json_object"}
            resp = client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {clean_key}", "Content-Type": "application/json"},
                json=payload,
            )
            resp.raise_for_status()
            return resp.json()["choices"][0]["message"]["content"].strip()

        if provider == "gemini":
            if not _SAFE_MODEL_RE.match(model):
                raise ValueError(
                    f"Invalid GEMINI_MODEL '{model}'. Use only letters, digits, '.', '-', '_' (no spaces or slashes)."
                )
            api_version = get_gemini_api_version()
            url = f"https://generativelanguage.googleapis.com/{api_version}/models/{model}:generateContent"
            gem_payload = build_gemini_payload(
                model=model,
                system_prompt=system_prompt,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                json_mode=json_mode,
            )
            resp = client.post(
                url,
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": clean_key,
                },
                json=gem_payload,
            )
            resp.raise_for_status()
            return extract_gemini_text(resp.json())

        if provider == "anthropic":
            resp = client.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": clean_key,
                    "anthropic-version": "2023-06-01",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model,
                    "max_tokens": max_tokens,
                    "temperature": temperature,
                    "system": system_prompt,
                    "messages": messages,
                },
            )
            resp.raise_for_status()
            return resp.json()["content"][0]["text"].strip()

    raise ValueError(f"Unsupported LLM provider: {provider}")


def _call_provider_http(provider: str, api_key: str, user_prompt: str, timeout_s: float = 60.0) -> str:
    """Structured JSON extraction wrapper used by analyzer.py (kept backward compatible)."""
    return call_llm_chat(
        provider=provider,
        api_key=api_key,
        system_prompt=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_prompt}],
        temperature=0.1,
        max_tokens=8192,
        timeout_s=timeout_s,
        json_mode=True,
    )


def verify_llm_connection(
    transport_fn: Optional[Callable[..., str]] = None,
) -> Dict[str, Any]:
    """Perform a live lightweight health ping against the actual configured LLM provider."""
    status = get_provider_status()
    diag = status["diagnostics"]
    preferred = status["preferred_provider"]
    provider, api_key = detect_configured_provider()
    if not provider or not api_key:
        if preferred in ("openai", "gemini", "anthropic"):
            key_var = f"{preferred.upper()}_API_KEY"
            if diag["runtime_key_status"].get(key_var) == "placeholder":
                err_reason = "PLACEHOLDER_API_KEY"
                msg = f"LLM_PROVIDER is set to '{preferred}', but {key_var} still contains a placeholder value."
                tip = f"Replace {key_var} in '{diag['dotenv_path']}' with your real API key (no quotes or spaces), then restart uvicorn."
            elif key_var in diag["unloaded_keys"]:
                err_reason = "RESTART_REQUIRED"
                msg = f"Found {key_var} in '.env', but the running server has not loaded it yet."
                tip = "Stop uvicorn (CTRL+C) and restart it so '.env' loads before AI services initialize."
            else:
                err_reason = "MISSING_API_KEY"
                msg = f"LLM_PROVIDER is set to '{preferred}', but {key_var} is missing or empty."
                tip = (
                    f"Set {key_var}=<your-real-key> in '{diag['dotenv_path']}' (no quotes or spaces), then restart uvicorn."
                )
        elif not diag["dotenv_exists"] and diag["dotenv_txt_detected"]:
            err_reason = "DOTENV_TXT_EXTENSION"
            msg = "No '.env' file found — detected '.env.txt' in the project root instead."
            tip = "Rename '.env.txt' to '.env' in the project root folder and restart uvicorn."
        elif diag["unloaded_keys"]:
            err_reason = "RESTART_REQUIRED"
            msg = f"Found {', '.join(diag['unloaded_keys'])} in '.env', but the running server has not loaded it yet."
            tip = "Stop uvicorn (CTRL+C) and restart it so '.env' loads at startup."
        else:
            err_reason = "NO_API_KEY_CONFIGURED"
            msg = (
                "No LLM API key is configured. Add OPENAI_API_KEY, GEMINI_API_KEY, or "
                "ANTHROPIC_API_KEY to .env and restart the server. Running in Rule-Based Fallback Mode."
            )
            tip = (
                f"Create '.env' at '{diag['dotenv_path']}' (copy from .env.example), set LLM_PROVIDER=gemini "
                "and GEMINI_API_KEY=<your-real-key> (no quotes or spaces), then restart uvicorn."
            )

        return {
            "ok": False,
            "configured": False,
            "provider": None,
            "preferred_provider": preferred,
            "model": diag["gemini_model"] if preferred == "gemini" else None,
            "api_version": diag["gemini_api_version"] if preferred == "gemini" else None,
            "http_status": None,
            "error_status": "NOT_CONFIGURED",
            "error_reason": err_reason,
            "diagnostics": diag,
            "troubleshooting": tip,
            "message": msg,
        }

    model = get_configured_model(provider)
    api_version = get_gemini_api_version() if provider == "gemini" else None
    lifecycle_warn = _get_model_lifecycle_warning(provider, model)

    try:
        if transport_fn:
            reply = transport_fn(provider, api_key, "Reply with the single word OK.")
        else:
            reply = call_llm_chat(
                provider=provider,
                api_key=api_key,
                system_prompt="You are a connectivity check. Reply strictly with OK.",
                messages=[{"role": "user", "content": "ping"}],
                temperature=0.0,
                max_tokens=256,
                timeout_s=15.0,
            )
        msg = f"Connected successfully to {provider} ({model})."
        if lifecycle_warn:
            msg = f"{msg} Warning: {lifecycle_warn}"
        return {
            "ok": True,
            "configured": True,
            "provider": provider,
            "preferred_provider": preferred,
            "model": model,
            "api_version": api_version,
            "http_status": 200,
            "error_status": None,
            "error_reason": None,
            "diagnostics": diag,
            "troubleshooting": lifecycle_warn,
            "sample_reply": redact_secrets((reply or "").strip(), (api_key,))[:40],
            "message": msg,
        }
    except Exception as exc:
        details = parse_llm_error_details(provider, exc, api_key=api_key)
        return {
            "ok": False,
            "configured": True,
            "provider": provider,
            "preferred_provider": preferred,
            "model": model,
            "api_version": api_version,
            "http_status": details["http_status"],
            "error_status": details["error_status"],
            "error_reason": details["error_reason"],
            "provider_message": details["provider_message"],
            "diagnostics": diag,
            "troubleshooting": details["troubleshooting"],
            "message": details["formatted"],
        }


def run_llm_extraction(
    client_text: str,
    transport_fn: Optional[Callable[[str, str, str], str]] = None,
) -> Tuple[Optional[LLMStructuredOutput], Optional[str], Optional[str]]:
    """Attempt structured LLM extraction with Pydantic validation and 1 retry for schema/transient errors."""
    provider, api_key = detect_configured_provider()
    if not provider or not api_key:
        return None, None, None

    caller = transport_fn or _call_provider_http
    last_error = ""
    for attempt in range(2):
        prompt = f"Client request:\n\"\"\"\n{client_text}\n\"\"\""
        if attempt == 1:
            prompt += (
                f"\n\nYour previous response failed JSON/schema validation ({last_error}). "
                "Reply with ONLY valid JSON matching the exact schema."
            )
        try:
            raw_text = caller(provider, api_key, prompt)
            json_str = _extract_json_object(raw_text)
            parsed = json.loads(json_str)
            validated = LLMStructuredOutput.model_validate(parsed)
            return validated, provider, None
        except httpx.HTTPStatusError as exc:
            last_error = classify_llm_error(provider, exc, api_key=api_key)
            # Do not retry client errors (bad key, bad payload, deprecated model, not found).
            if exc.response.status_code in (400, 401, 402, 403, 404):
                break
        except (json.JSONDecodeError, ValidationError, KeyError, IndexError, ValueError, httpx.HTTPError) as exc:
            last_error = (
                classify_llm_error(provider, exc, api_key=api_key)
                if isinstance(exc, httpx.HTTPError)
                else redact_secrets(str(exc), (api_key,))[:220]
            )
            if isinstance(exc, ValueError) and ("prefilled model" in str(exc).lower() or "invalid gemini_model" in str(exc).lower()):
                break

    return (
        None,
        provider,
        f"LLM ({provider}) failed ({last_error}). Fell back to transparent Rule-Based Fallback Mode.",
    )
