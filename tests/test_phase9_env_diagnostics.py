"""Phase 9 tests: Centralized .env loading order, BOM/Notepad/.env.txt detection, placeholders & safe diagnostics."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from main import app
from services import env_loader, llm_provider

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


def test_main_loads_env_before_service_imports():
    main_src = (Path(__file__).resolve().parent.parent / "main.py").read_text(encoding="utf-8")
    load_idx = main_src.index("load_project_env()")
    ai_import_idx = main_src.index("from services.ai_assistant import")
    llm_import_idx = main_src.index("from services.llm_provider import")
    router_import_idx = main_src.index("from routers.marketplace_routes import")
    assert load_idx < ai_import_idx
    assert load_idx < llm_import_idx
    assert load_idx < router_import_idx
    assert "load_dotenv(" not in main_src
    assert env_loader.is_env_loaded() is True


def test_detects_dotenv_txt_bom_misspelled_keys_and_never_leaks_values(tmp_path, monkeypatch):
    _clear_llm_env(monkeypatch)
    secret = "AQ.NeverLeakFromEnvDiagnostics_998877"

    # Case A: Windows Notepad .env.txt trap
    txt_env = tmp_path / ".env.txt"
    txt_env.write_text(f"LLM_PROVIDER=gemini\nGEMINI_API_KEY={secret}\n", encoding="utf-8")
    diag_txt = env_loader.inspect_env_file_safely(tmp_path / ".env")
    assert diag_txt["dotenv_exists"] is False
    assert diag_txt["dotenv_txt_detected"] is True
    assert any(".env.txt" in w for w in diag_txt["warnings"])
    assert secret not in json.dumps(diag_txt)

    # Case B: Real .env with UTF-8 BOM + misspelled key + unloaded key
    txt_env.unlink()
    real_env = tmp_path / ".env"
    real_env.write_bytes(
        b"\xef\xbb\xbf" + f"LLM_PROVIDER=gemini\nGEMINI_KEY={secret}\nGEMINI_API_KEY={secret}\n".encode("utf-8")
    )
    diag = env_loader.inspect_env_file_safely(real_env)
    assert diag["dotenv_exists"] is True
    assert diag["dotenv_bom_detected"] is True
    assert "GEMINI_KEY" in diag["suspicious_keys"]
    assert "GEMINI_API_KEY" in diag["unloaded_keys"]
    assert diag["file_key_status"]["GEMINI_API_KEY"] == "present"
    assert diag["runtime_key_status"]["GEMINI_API_KEY"] == "missing"
    assert secret not in json.dumps(diag)


def test_placeholder_key_and_explicit_provider_are_honestly_reported(monkeypatch, auth_headers):
    hdrs = auth_headers(client, email="envdiag1@briefready.test", role="user", db_name="envdiag1.db")
    _clear_llm_env(monkeypatch)
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "your_actual_google_ai_studio_key")
    # Even if OpenAI key is present, explicit LLM_PROVIDER=gemini must NOT silently switch to OpenAI
    monkeypatch.setenv("OPENAI_API_KEY", "sk-real-looking-other-provider-1234567890")

    provider, key = llm_provider.detect_configured_provider()
    assert provider is None
    assert key is None

    res = client.post("/api/ai/verify", headers=hdrs)
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is False
    assert body["configured"] is False
    assert body["preferred_provider"] == "gemini"
    assert body["error_reason"] == "PLACEHOLDER_API_KEY"
    assert "placeholder" in body["message"].lower()
    assert "your_actual_google_ai_studio_key" not in json.dumps(body)
    assert "sk-real-looking-other-provider" not in json.dumps(body)


def test_explicit_gemini_missing_key_reports_missing_without_switching_provider(monkeypatch, auth_headers):
    hdrs = auth_headers(client, email="envdiag2@briefready.test", role="user", db_name="envdiag2.db")
    _clear_llm_env(monkeypatch)
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-other-provider-test-1234567890")

    st = client.get("/api/ai/status", headers=hdrs).json()
    assert st["configured"] is False
    assert st["active_provider"] is None
    assert st["preferred_provider"] == "gemini"
    assert st["diagnostics"]["gemini_api_key_detected"] is False
    assert any("GEMINI_API_KEY" in w for w in st["warnings"])
    assert "sk-other-provider-test" not in json.dumps(st)

    ver = client.post("/api/ai/verify", headers=hdrs).json()
    assert ver["ok"] is False
    assert ver["configured"] is False
    assert ver["error_reason"] == "MISSING_API_KEY"
    assert "GEMINI_API_KEY" in ver["message"]


def test_utf8_bom_env_file_actually_loads_via_load_dotenv(tmp_path, monkeypatch):
    _clear_llm_env(monkeypatch)
    secret = "AQ.BomLoadedSuccessfully_1234567890"
    env_file = tmp_path / ".env"
    env_file.write_bytes(
        b"\xef\xbb\xbf" + f"LLM_PROVIDER=gemini\nGEMINI_API_KEY={secret}\nGEMINI_MODEL=gemini-3.5-flash-lite\n".encode("utf-8")
    )
    from dotenv import load_dotenv

    assert load_dotenv(dotenv_path=env_file, override=False, encoding="utf-8-sig") is True
    assert llm_provider.detect_configured_provider() == ("gemini", secret)
    assert llm_provider.get_configured_model("gemini") == "gemini-3.5-flash-lite"
    # Clean up process env mutated by load_dotenv
    for k in ("LLM_PROVIDER", "GEMINI_API_KEY", "GEMINI_MODEL"):
        monkeypatch.delenv(k, raising=False)
