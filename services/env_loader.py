"""Centralized single-load .env bootstrap and safe (secret-free) configuration diagnostics.

Rules:
- Resolves PROJECT_ROOT from this file's location (never depends on terminal CWD).
- Loads .env exactly once using `utf-8-sig` (strips Windows Notepad UTF-8 BOM automatically).
- `override=False` ensures explicit shell environment variables and pytest monkeypatches win.
- Diagnostics NEVER read, return, log, or print API key values, prefixes, or lengths.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from dotenv import dotenv_values, load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = PROJECT_ROOT / ".env"
ENV_TXT_FILE = PROJECT_ROOT / ".env.txt"

KNOWN_ENV_KEYS = (
    "LLM_PROVIDER",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "GEMINI_MODEL",
    "GEMINI_API_VERSION",
    "OPENAI_API_KEY",
    "OPENAI_MODEL",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_MODEL",
)

API_KEY_NAMES = ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY")

SUSPICIOUS_KEY_MAP = {
    "GEMINI_KEY": "GEMINI_API_KEY",
    "GEMINI_API": "GEMINI_API_KEY",
    "GOOGLE_GEMINI_API_KEY": "GEMINI_API_KEY",
    "GOOGLE_GEMINI_KEY": "GEMINI_API_KEY",
    "GEMENI_API_KEY": "GEMINI_API_KEY",
    "GEMNI_API_KEY": "GEMINI_API_KEY",
    "GEMINI_TOKEN": "GEMINI_API_KEY",
    "API_KEY": "GEMINI_API_KEY (or OPENAI_API_KEY / ANTHROPIC_API_KEY)",
    "LLM_KEY": "GEMINI_API_KEY (or OPENAI_API_KEY / ANTHROPIC_API_KEY)",
    "LLM_API_KEY": "GEMINI_API_KEY (or OPENAI_API_KEY / ANTHROPIC_API_KEY)",
    "PROVIDER": "LLM_PROVIDER",
    "AI_PROVIDER": "LLM_PROVIDER",
    "MODEL": "GEMINI_MODEL",
}

_ENV_LOADED = False
_ENV_LOAD_RESULT: Optional[bool] = None

_PLACEHOLDER_MARKERS = (
    "your_actual",
    "your_api_key",
    "your-api-key",
    "your_gemini",
    "your_key",
    "paste_key",
    "paste_your",
    "replace_with",
    "enter_your",
    "put_your",
    "changeme",
    "<your",
    "example_key",
)


def strip_env_value(raw: Optional[str]) -> str:
    """Strip whitespace and matching surrounding single/double quotes."""
    val = (raw or "").strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
        val = val[1:-1].strip()
    return val


def is_placeholder_value(raw: Optional[str]) -> bool:
    """Detect common template placeholders so they are never treated as real API keys."""
    val = strip_env_value(raw).lower()
    if not val:
        return False
    if val in ("xxx", "xxxx", "todo", "none", "null", "test", "yourkey"):
        return True
    if val.startswith("<") and val.endswith(">"):
        return True
    return any(marker in val for marker in _PLACEHOLDER_MARKERS)


def load_project_env() -> bool:
    """Load `<project-root>/.env` once with UTF-8 BOM tolerance (`override=False`)."""
    global _ENV_LOADED, _ENV_LOAD_RESULT
    if _ENV_LOADED:
        return bool(_ENV_LOAD_RESULT)
    _ENV_LOADED = True
    if ENV_FILE.is_file():
        _ENV_LOAD_RESULT = bool(load_dotenv(dotenv_path=ENV_FILE, override=False, encoding="utf-8-sig"))
    else:
        _ENV_LOAD_RESULT = False
    return bool(_ENV_LOAD_RESULT)


def is_env_loaded() -> bool:
    return _ENV_LOADED


def _classify_raw_value(raw: Optional[str], is_secret_key: bool) -> str:
    if raw is None:
        return "missing"
    cleaned = strip_env_value(raw)
    if not cleaned:
        return "empty"
    if is_secret_key and is_placeholder_value(cleaned):
        return "placeholder"
    return "present"


def inspect_env_file_safely(env_path: Optional[Path] = None) -> Dict[str, Any]:
    """Return safe, secret-free diagnostics comparing `.env` on disk with `os.environ`."""
    target = env_path or ENV_FILE
    txt_sibling = target.parent / ".env.txt"
    exists = target.is_file()
    txt_detected = txt_sibling.is_file()
    bom_detected = False
    file_vals: Dict[str, Optional[str]] = {}
    suspicious_keys: Dict[str, str] = {}

    if exists:
        try:
            raw_bytes = target.read_bytes()
            bom_detected = raw_bytes.startswith(b"\xef\xbb\xbf")
        except OSError:
            bom_detected = False
        try:
            parsed = dotenv_values(dotenv_path=target, encoding="utf-8-sig")
            for k, v in parsed.items():
                if not k:
                    continue
                clean_k = k.lstrip("\ufeff").strip()
                file_vals[clean_k] = v
                upper_k = clean_k.upper()
                if upper_k in SUSPICIOUS_KEY_MAP and upper_k not in KNOWN_ENV_KEYS:
                    suspicious_keys[clean_k] = SUSPICIOUS_KEY_MAP[upper_k]
        except OSError:
            pass

    file_key_status: Dict[str, str] = {}
    runtime_key_status: Dict[str, str] = {}
    unloaded_keys: List[str] = []
    placeholder_keys: List[str] = []

    for name in KNOWN_ENV_KEYS:
        is_secret = name in API_KEY_NAMES
        f_status = _classify_raw_value(file_vals.get(name) if name in file_vals else None, is_secret)
        r_status = _classify_raw_value(os.getenv(name), is_secret)
        file_key_status[name] = f_status
        runtime_key_status[name] = r_status
        if f_status == "present" and r_status in ("missing", "empty"):
            unloaded_keys.append(name)
        if r_status == "placeholder" or (r_status in ("missing", "empty") and f_status == "placeholder"):
            placeholder_keys.append(name)

    warnings: List[str] = []
    is_serverless = bool((os.getenv("VERCEL") or "").strip() or (os.getenv("VERCEL_ENV") or "").strip())
    if not exists and not is_serverless:
        if txt_detected:
            warnings.append(
                f"Found '{txt_sibling.name}' instead of '.env' in the project root! "
                "Windows Notepad likely added '.txt' — rename it to '.env' and restart uvicorn."
            )
        else:
            warnings.append(
                f"No '.env' file found at '{target}'. Copy '.env.example' to '.env' in that folder and restart uvicorn."
            )
    if bom_detected:
        warnings.append(
            "Detected a UTF-8 BOM marker at the start of '.env' (safe-handled on load, "
            "though saving as plain UTF-8 without BOM is recommended)."
        )
    if suspicious_keys:
        pairs = ", ".join(f"'{bad}' -> use '{good}'" for bad, good in suspicious_keys.items())
        warnings.append(f"Possible misspelled variable name(s) in '.env': {pairs}.")
    if unloaded_keys:
        warnings.append(
            f"Found value(s) in '.env' not loaded in the running server process ({', '.join(unloaded_keys)}). "
            "Stop and restart uvicorn so changes take effect."
        )
    if placeholder_keys:
        warnings.append(
            f"Placeholder value detected for {', '.join(placeholder_keys)}. Replace it with your real API key."
        )

    return {
        "project_root": str(target.parent),
        "dotenv_path": str(target),
        "dotenv_exists": exists,
        "dotenv_txt_detected": txt_detected,
        "dotenv_bom_detected": bom_detected,
        "env_loaded_at_startup": _ENV_LOADED,
        "file_key_status": file_key_status,
        "runtime_key_status": runtime_key_status,
        "gemini_api_key_detected": runtime_key_status["GEMINI_API_KEY"] == "present"
        or runtime_key_status["GOOGLE_API_KEY"] == "present",
        "openai_api_key_detected": runtime_key_status["OPENAI_API_KEY"] == "present",
        "anthropic_api_key_detected": runtime_key_status["ANTHROPIC_API_KEY"] == "present",
        "suspicious_keys": suspicious_keys,
        "unloaded_keys": unloaded_keys,
        "placeholder_keys": placeholder_keys,
        "warnings": warnings,
    }
