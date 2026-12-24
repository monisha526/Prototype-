"""Shared pytest configuration and auth helpers."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from services.database import init_db
from services.rate_limit import rate_limiter


@pytest.fixture(autouse=True)
def _reset_rate_limits():
    """Keep tests isolated from sliding-window rate-limit state."""
    rate_limiter.reset()
    yield
    rate_limiter.reset()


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
