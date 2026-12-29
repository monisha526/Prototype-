"""Phase 15 regression tests: Final production audit fixes (health WS flag, bounded extract, Vercel env sanitization)."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from main import app
from services import env_loader
from services.extractor import MAX_FILE_SIZE_BYTES

client = TestClient(app)


def test_health_reports_websocket_supported_flag(monkeypatch):
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.delenv("VERCEL_ENV", raising=False)
    r_local = client.get("/api/health")
    assert r_local.status_code == 200
    assert r_local.json()["websocket_supported"] is True

    monkeypatch.setenv("VERCEL", "1")
    r_vercel = client.get("/api/health")
    assert r_vercel.status_code == 200
    assert r_vercel.json()["websocket_supported"] is False


def test_env_diagnostics_suppress_local_dotenv_warning_and_paths_on_vercel(tmp_path, monkeypatch, auth_headers):
    hdrs = auth_headers(client, email="auditfix1@briefready.test", role="user", db_name="auditfix1.db")
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "AQ.TestFakeVercelKey_1234567890")

    diag = env_loader.inspect_env_file_safely(tmp_path / ".env")
    assert diag["dotenv_exists"] is False
    assert not any("uvicorn" in w.lower() for w in diag["warnings"])

    st = client.get("/api/ai/status", headers=hdrs)
    assert st.status_code == 200
    body = st.json()
    assert body["configured"] is True
    assert body["active_provider"] == "gemini"
    assert "dotenv_path" not in body["diagnostics"]
    assert "project_root" not in body["diagnostics"]
    assert not any("uvicorn" in w.lower() for w in body["warnings"])
    assert "AQ.TestFakeVercelKey_1234567890" not in json.dumps(body)


def test_extract_endpoint_rejects_oversized_file_with_413(auth_headers):
    hdrs = auth_headers(client, email="auditfix2@briefready.test", role="user", db_name="auditfix2.db")
    oversized = b"a" * (MAX_FILE_SIZE_BYTES + 1024)
    resp = client.post(
        "/api/extract",
        headers=hdrs,
        files={"file": ("huge.txt", oversized, "text/plain")},
    )
    assert resp.status_code == 413
    assert "5 MB" in resp.json()["detail"]
