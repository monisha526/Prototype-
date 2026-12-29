"""Shared pytest configuration and auth helpers."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import services.env_loader as env_loader
import services.llm_provider as llm_provider
from services.database import init_db
from services.rate_limit import rate_limiter

_ISOLATED_ENV_VARS = (
    "LLM_PROVIDER",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "GEMINI_MODEL",
    "GEMINI_API_VERSION",
    "OPENAI_API_KEY",
    "OPENAI_MODEL",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_MODEL",
    "BRIEFREADY_API_TOKEN",
    "BRIEFREADY_DEMO_MODE",
    "DATABASE_URL",
    "DATABASE_URL_UNPOOLED",
    "POSTGRES_URL",
    "BRIEFREADY_DB_BACKEND",
    "BLOB_READ_WRITE_TOKEN",
    "BRIEFREADY_STORAGE_BACKEND",
    "BRIEFREADY_UPLOAD_DIR",
    "VERCEL",
    "VERCEL_ENV",
)


@pytest.fixture(autouse=True)
def _reset_rate_limits():
    """Keep tests isolated from sliding-window rate-limit state."""
    rate_limiter.reset()
    yield
    rate_limiter.reset()


@pytest.fixture(autouse=True)
def _isolate_runtime_env(tmp_path, monkeypatch):
    """Prevent a developer's real .env file or shell API keys from contaminating tests."""
    for var in _ISOLATED_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    isolated_env_file = tmp_path / ".env.__test_isolated__"
    isolated_env_txt = tmp_path / ".env.txt.__test_isolated__"
    monkeypatch.setattr(env_loader, "ENV_FILE", isolated_env_file)
    monkeypatch.setattr(env_loader, "ENV_TXT_FILE", isolated_env_txt)
    if hasattr(llm_provider, "ENV_FILE"):
        monkeypatch.setattr(llm_provider, "ENV_FILE", isolated_env_file)
    yield


@pytest.fixture()
def auth_headers(tmp_path, monkeypatch):
    """Initialize an isolated SQLite DB and register a test user, returning session headers."""
    def _make(
        client: TestClient,
        email: str = "tester@briefready.test",
        role: str = "user",
        full_name: str = "Test User",
        password: str = "StrongPass@123",
        db_name: str = "test_auth.db",
    ) -> dict[str, str]:
        monkeypatch.setenv("BRIEFREADY_DB_PATH", str(tmp_path / db_name))
        init_db()
        res = client.post(
            "/api/auth/register",
            json={"full_name": full_name, "email": email, "password": password, "role": role},
        )
        assert res.status_code == 200, res.text
        return {"X-Session-Token": res.json()["token"]}

    return _make
