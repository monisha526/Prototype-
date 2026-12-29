"""Phase 13 tests: Dual SQLite / Neon PostgreSQL support, session persistence, concurrency, and migration."""

from __future__ import annotations

import os
import sqlite3
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from main import app
from scripts.migrate_sqlite_to_postgres import migrate
from services.auth import create_admin_account, hash_password, seed_demo_accounts
from services.database import (
    _DbRow,
    _connect,
    _translate_qmarks_to_pg,
    count_child_rows,
    delete_project,
    get_db_backend,
    get_db_backend_info,
    init_db,
    insert_returning_id,
    normalize_postgres_url,
    reset_db_cache,
    save_assistant_message,
    save_brief_version,
    save_project_analysis,
)
from services.analyzer import analyze_brief

client = TestClient(app)


# ---------- Unit Tests (always run, no external Postgres required) ----------

def test_backend_selection_and_secret_safety(tmp_path, monkeypatch):
    # Default falls back to sqlite
    assert get_db_backend() == "sqlite"
    info = get_db_backend_info()
    assert info["backend"] == "sqlite"

    # DATABASE_URL switches automatically to postgresql
    fake_secret = "SuperSecretPass99"
    fake_url = f"postgres://appuser:{fake_secret}@ep-cool-pooler.us-east-2.aws.neon.tech/neondb"
    monkeypatch.setenv("DATABASE_URL", fake_url)
    assert get_db_backend() == "postgresql"
    pg_info = get_db_backend_info()
    assert pg_info["backend"] == "postgresql"
    assert pg_info["pooled"] is True
    assert fake_secret not in str(pg_info)
    assert "appuser" not in str(pg_info)
    assert "neon.tech" not in str(pg_info)

    # /api/health reports backend safely without leaking secrets
    h = client.get("/api/health")
    assert h.status_code == 200
    body = h.json()
    assert body["db_backend"] == "postgresql"
    assert body["db_pooled"] is True
    assert fake_secret not in h.text
    assert "neon.tech" not in h.text

    # Explicit BRIEFREADY_DB_PATH keeps local dev / pytest safely on SQLite
    monkeypatch.setenv("BRIEFREADY_DB_PATH", str(tmp_path / "override.db"))
    assert get_db_backend() == "sqlite"

    # Forced postgres requires DATABASE_URL
    monkeypatch.delenv("BRIEFREADY_DB_PATH", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("BRIEFREADY_DB_BACKEND", "postgresql")
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        get_db_backend()

    # Forced sqlite always picks sqlite
    monkeypatch.setenv("BRIEFREADY_DB_BACKEND", "sqlite")
    monkeypatch.setenv("DATABASE_URL", fake_url)
    assert get_db_backend() == "sqlite"


def test_normalize_postgres_url_ssl_and_scheme():
    remote = normalize_postgres_url("postgres://u:p@ep-abc-pooler.neon.tech/db")
    assert remote.startswith("postgresql://u:p@ep-abc-pooler.neon.tech/db")
    assert "sslmode=require" in remote

    already = normalize_postgres_url("postgresql://u:p@ep-abc.neon.tech/db?sslmode=verify-full")
    assert already.count("sslmode=") == 1
    assert "sslmode=verify-full" in already

    local = normalize_postgres_url("postgresql://u:p@127.0.0.1:5432/testdb")
    assert "sslmode=" not in local


def test_sql_placeholder_translation_and_db_row():
    sql = (
        "SELECT id, 'what?' AS q, \"col?name\" FROM t -- ignore?\n"
        "/* also ? here */ WHERE a = ? AND b = ? AND note LIKE '100% ok''?'"
    )
    out = _translate_qmarks_to_pg(sql, has_params=True)
    assert "'what?'" in out
    assert '"col?name"' in out
    assert "-- ignore?" in out
    assert "/* also ? here */" in out
    assert "WHERE a = %s AND b = %s" in out
    assert "'100%% ok''?'" in out

    row = _DbRow(["id", "email", "role"], [42, "a@b.com", "client"])
    assert row["id"] == 42
    assert row[0] == 42
    assert row[1] == "a@b.com"
    assert "email" in row.keys()
    assert dict(row) == {"id": 42, "email": "a@b.com", "role": "client"}


def test_demo_seeding_idempotent_and_preserves_existing_passwords_and_admin(tmp_path, monkeypatch):
    monkeypatch.setenv("BRIEFREADY_DB_PATH", str(tmp_path / "seed_safe.db"))
    monkeypatch.setenv("BRIEFREADY_DEMO_MODE", "1")
    init_db()

    # Custom password change on existing demo user + admin account creation
    custom_hash = hash_password("CustomOwnerPass@99")
    with _connect() as conn:
        conn.execute("UPDATE users SET password_hash = ? WHERE email = ?", (custom_hash, "user@briefready.demo"))
        conn.commit()
    admin = create_admin_account("Site Admin", "admin@briefready.org", "VeryStrongAdmin@2026")

    # Re-run seeding multiple times
    seed_demo_accounts()
    seed_demo_accounts()

    with _connect() as conn:
        u_row = conn.execute("SELECT password_hash, role FROM users WHERE email = ?", ("user@briefready.demo",)).fetchone()
        a_row = conn.execute("SELECT id, role FROM users WHERE email = ?", ("admin@briefready.org",)).fetchone()
    assert u_row["password_hash"] == custom_hash
    assert a_row["id"] == admin.id
    assert a_row["role"] == "admin"


def test_insert_returning_id_on_sqlite(tmp_path, monkeypatch):
    monkeypatch.setenv("BRIEFREADY_DB_PATH", str(tmp_path / "ret.db"))
    init_db()
    with _connect() as conn:
        id1 = insert_returning_id(
            conn,
            "INSERT INTO assistant_messages (user_key, project_scope, role, content, created_at) VALUES (?, ?, ?, ?, ?)",
            ("u1", "global", "user", "hello", "2026-01-01T00:00:00+00:00"),
        )
        id2 = insert_returning_id(
            conn,
            "INSERT INTO assistant_messages (user_key, project_scope, role, content, created_at) VALUES (?, ?, ?, ?, ?)",
            ("u1", "global", "assistant", "hi", "2026-01-01T00:00:01+00:00"),
        )
        conn.commit()
    assert id1 >= 1
    assert id2 > id1


def test_migration_script_dry_run_and_confirmation_guard(tmp_path):
    db_file = tmp_path / "src.db"
    conn = sqlite3.connect(str(db_file))
    conn.execute(
        "CREATE TABLE users (id TEXT PRIMARY KEY, email TEXT UNIQUE, full_name TEXT, role TEXT, password_hash TEXT, is_suspended INTEGER, email_verified INTEGER, email_verified_at TEXT, created_at TEXT)"
    )
    conn.execute("INSERT INTO users VALUES ('u1','a@b.com','A','client','h',0,1,NULL,'2026-01-01T00:00:00+00:00')")
    conn.commit()
    conn.close()

    # Refuses to write without --confirm-migrate
    with pytest.raises(SystemExit, match="REFUSING TO WRITE"):
        migrate(db_file, dry_run=False, confirm_migrate=False)

    # Dry run reports counts without touching PostgreSQL
    res = migrate(db_file, dry_run=True, confirm_migrate=False)
    assert res["users"]["source"] == 1
    assert res["users"]["inserted"] == 0


# ---------- Live PostgreSQL Integration Tests (skipped unless BRIEFREADY_TEST_DATABASE_URL is set) ----------

PG_TEST_URL = (os.getenv("BRIEFREADY_TEST_DATABASE_URL") or "").strip()


@pytest.fixture()
def pg_env(monkeypatch):
    if not PG_TEST_URL:
        pytest.skip("Set BRIEFREADY_TEST_DATABASE_URL to run live PostgreSQL integration tests.")
    reset_db_cache()
    monkeypatch.delenv("BRIEFREADY_DB_PATH", raising=False)
    monkeypatch.setenv("BRIEFREADY_DB_BACKEND", "postgresql")
    monkeypatch.setenv("DATABASE_URL", PG_TEST_URL)
    monkeypatch.setenv("DATABASE_URL_UNPOOLED", PG_TEST_URL)
    monkeypatch.setenv("BRIEFREADY_DEMO_MODE", "1")
    init_db()
    yield PG_TEST_URL
    reset_db_cache()


def test_pg_auth_session_persistence_across_serverless_instances(pg_env):
    email = f"pguser_{uuid.uuid4().hex[:8]}@example.com"
    r_reg = client.post(
        "/api/auth/register",
        json={"full_name": "PG Tester", "email": email, "password": "Password@123", "role": "user"},
    )
    assert r_reg.status_code == 200, r_reg.text
    token = r_reg.json()["token"]

    # Simulate cold start / completely different Vercel serverless instance
    reset_db_cache()

    r_me = client.get("/api/auth/me", headers={"X-Session-Token": token})
    assert r_me.status_code == 200, r_me.text
    assert r_me.json()["email"] == email
    assert r_me.json()["role"] == "user"

    # Role mismatch check stays strictly enforced
    r_mismatch = client.post(
        "/api/auth/login",
        json={"email": email, "password": "Password@123", "expected_role": "client"},
    )
    assert r_mismatch.status_code == 403

    # Health reports postgresql safely
    h = client.get("/api/health").json()
    assert h["db_backend"] == "postgresql"

    # Expired session is purged and returns 401
    past = (datetime.now(timezone.utc) - timedelta(minutes=5)).replace(microsecond=0).isoformat()
    with _connect() as conn:
        conn.execute("UPDATE sessions SET expires_at = ? WHERE token = ?", (past, token))
        conn.commit()
    reset_db_cache()
    r_exp = client.get("/api/auth/me", headers={"X-Session-Token": token})
    assert r_exp.status_code == 401
    assert "expired" in r_exp.json()["detail"].lower()


def test_pg_concurrent_logins_and_duplicate_registrations(pg_env):
    email = f"pgconc_{uuid.uuid4().hex[:8]}@example.com"

    def try_register(_i):
        c = TestClient(app)
        return c.post(
            "/api/auth/register",
            json={"full_name": "Concurrent User", "email": email, "password": "Password@123", "role": "freelancer"},
        ).status_code

    with ThreadPoolExecutor(max_workers=6) as ex:
        statuses = list(ex.map(try_register, range(6)))
    assert statuses.count(200) == 1, f"Expected exactly one 200, got {statuses}"
    assert all(s in (200, 409) for s in statuses), f"Unexpected status in {statuses}"

    def try_login(_i):
        c = TestClient(app)
        r = c.post(
            "/api/auth/login",
            json={"email": email, "password": "Password@123", "expected_role": "freelancer"},
        )
        assert r.status_code == 200, r.text
        return r.json()["token"]

    with ThreadPoolExecutor(max_workers=6) as ex:
        tokens = list(ex.map(try_login, range(6)))
    assert len(set(tokens)) == 6
    for tok in tokens:
        assert client.get("/api/auth/me", headers={"X-Session-Token": tok}).status_code == 200


def test_pg_full_persistence_and_migration_script(pg_env, tmp_path):
    # 1. Projects, brief versions (RETURNING id), assistant messages (RETURNING id), cascade delete
    analysis = analyze_brief(
        "Build a clinic appointment website with login, Razorpay payment, and admin dashboard. Budget Rs. 50,000 in 4 weeks.",
        project_name="PG Clinic Test",
    )
    user_email = f"pgowner_{uuid.uuid4().hex[:8]}@example.com"
    r_owner = client.post(
        "/api/auth/register",
        json={"full_name": "Owner PG", "email": user_email, "password": "Password@123", "role": "user"},
    )
    assert r_owner.status_code == 200
    owner_id = r_owner.json()["user"]["id"]
    owner_tok = r_owner.json()["token"]
    saved = save_project_analysis(analysis, owner_id=owner_id, client_email="client@briefready.demo")
    assert saved.project_id
    ver = save_brief_version(saved.project_id, "# Updated Brief", "v2 edit")
    assert ver is not None and ver.id >= 1 and ver.version_number == 2
    msg = save_assistant_message(owner_id, saved.project_id, "user", "What are the conflicts?")
    assert msg.id >= 1
    assert delete_project(saved.project_id) is True
    assert all(v == 0 for v in count_child_rows(saved.project_id).values())

    # 2. Marketplace, proposals (atomic duplicate), chat messages (RETURNING id), reviews, admin dashboard
    c_tok = client.post(
        "/api/auth/login",
        json={"email": "client@briefready.demo", "password": "Client@1234", "expected_role": "client"},
    ).json()["token"]
    f_tok = client.post(
        "/api/auth/login",
        json={"email": "freelancer@briefready.demo", "password": "Free@1234", "expected_role": "freelancer"},
    ).json()["token"]
    pr_res = client.post(
        "/api/marketplace/projects",
        headers={"X-Session-Token": c_tok},
        json={
            "title": "PG Marketplace Test Project",
            "category": "Web Development",
            "skills": ["python", "fastapi"],
            "description": "Need a clean booking website with login, payment gateway, and admin dashboard in 20 days.",
            "budget_min": 20000,
            "budget_max": 40000,
            "currency": "INR",
            "timeline_days": 20,
            "publish": True,
            "run_ai": False,
        },
    )
    assert pr_res.status_code == 200, pr_res.text
    mp_id = pr_res.json()["id"]

    prop1 = client.post(
        f"/api/marketplace/projects/{mp_id}/proposals",
        headers={"X-Session-Token": f_tok},
        json={"cover_letter": "I can build this cleanly with tests.", "quote_amount": 30000, "currency": "INR", "delivery_days": 18},
    )
    assert prop1.status_code == 200, prop1.text
    prop2 = client.post(
        f"/api/marketplace/projects/{mp_id}/proposals",
        headers={"X-Session-Token": f_tok},
        json={"cover_letter": "Duplicate attempt with sufficient length to reach DB check.", "quote_amount": 25000, "currency": "INR", "delivery_days": 15},
    )
    assert prop2.status_code == 409

    # Admin dashboard UNION ALL query executes cleanly on PostgreSQL
    adm_email = f"pgadm_{uuid.uuid4().hex[:8]}@briefready.org"
    create_admin_account("PG Admin", adm_email, "VeryStrongAdmin@2026")
    adm_tok = client.post(
        "/api/auth/login",
        json={"email": adm_email, "password": "VeryStrongAdmin@2026", "expected_role": "admin"},
    ).json()["token"]
    ad_res = client.get("/api/admin/dashboard", headers={"X-Session-Token": adm_tok})
    assert ad_res.status_code == 200, ad_res.text
    assert ad_res.json()["analytics"]["total_users"] >= 4

    # 3. Migration script copies SQLite rows idempotently WITHOUT overwriting existing admin or user passwords
    mig_suffix = uuid.uuid4().hex[:8]
    mig_uid = f"usr_mig_{mig_suffix}"
    mig_email = f"migrated_{mig_suffix}@example.com"
    src_db = tmp_path / "legacy_copy.db"
    env_bak = os.environ.copy()
    try:
        os.environ["BRIEFREADY_DB_PATH"] = str(src_db)
        os.environ["BRIEFREADY_DB_BACKEND"] = "sqlite"
        init_db()
        with _connect() as sconn:
            sconn.execute(
                "INSERT INTO users (id, email, full_name, role, password_hash, is_suspended, email_verified, email_verified_at, created_at) "
                "VALUES (?, ?, ?, ?, ?, 0, 1, ?, ?)",
                (mig_uid, mig_email, "Migrated User", "client", hash_password("MigPass@123"), "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00"),
            )
            # Attempted overwrite of existing admin email must be ignored
            sconn.execute(
                "INSERT INTO users (id, email, full_name, role, password_hash, is_suspended, email_verified, email_verified_at, created_at) "
                "VALUES (?, ?, ?, ?, ?, 0, 1, ?, ?)",
                (f"usr_fake_adm_{mig_suffix}", adm_email, "Fake Admin", "client", hash_password("WrongPass@123"), "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00"),
            )
            sconn.commit()
    finally:
        os.environ.clear()
        os.environ.update(env_bak)

    report1 = migrate(src_db, dry_run=False, confirm_migrate=True, target_dsn=pg_env)
    assert report1["users"]["inserted"] >= 1
    report2 = migrate(src_db, dry_run=False, confirm_migrate=True, target_dsn=pg_env)
    assert report2["users"]["inserted"] == 0
    assert client.post(
        "/api/auth/login",
        json={"email": mig_email, "password": "MigPass@123", "expected_role": "client"},
    ).status_code == 200
    # Existing admin password and role were NOT overwritten
    assert client.post(
        "/api/auth/login",
        json={"email": adm_email, "password": "VeryStrongAdmin@2026", "expected_role": "admin"},
    ).status_code == 200
    assert owner_tok  # keep lint clean
