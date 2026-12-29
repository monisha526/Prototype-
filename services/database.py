"""Dual-backend persistence layer for BriefReady (Neon PostgreSQL + SQLite).

Selection rules (safe defaults for local dev, pytest, and Vercel serverless):
1. BRIEFREADY_DB_BACKEND=sqlite    -> force SQLite (BRIEFREADY_DB_PATH or /tmp/briefready.db)
2. BRIEFREADY_DB_BACKEND=postgres  -> require PostgreSQL URL (DATABASE_URL / POSTGRES_URL)
3. BRIEFREADY_DB_PATH explicitly set -> SQLite at that path (protects tests from ambient .env)
4. DATABASE_URL / POSTGRES_URL set -> Neon / managed PostgreSQL with pooling
5. Fallback                        -> SQLite (logs a warning on Vercel if no DATABASE_URL)

All queries use parameterised SQL, foreign keys with ON DELETE CASCADE, and
never log or expose database URLs, hostnames, usernames, or passwords.
"""

from __future__ import annotations

import atexit
import hashlib
import json
import logging
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from schemas import (
    AnalysisResponse,
    AssistantAction,
    AssistantMessageRecord,
    BriefVersionRecord,
    ProjectDetail,
    ProjectSummary,
    QuestionStatus,
    RecommendationDecision,
    UserProfile,
)

logger = logging.getLogger(__name__)

DEFAULT_DB_PATH = Path("/tmp/briefready.db")
_PG_ADVISORY_LOCK_KEY = 4281937461  # Stable 64-bit key for schema init serialization

# Canonical FK-safe ordering shared by schema checks and scripts/migrate_sqlite_to_postgres.py
MIGRATION_TABLE_ORDER: Tuple[str, ...] = (
    "users",
    "sessions",
    "email_tokens",
    "projects",
    "requirements",
    "decisions",
    "brief_versions",
    "assistant_messages",
    "client_workflows",
    "workflow_notifications",
    "freelancer_profiles",
    "marketplace_projects",
    "proposals",
    "milestones",
    "payment_transactions",
    "webhook_events",
    "conversations",
    "chat_messages",
    "reviews",
    "reports_disputes",
    "uploaded_files",
    "uploaded_file_blobs",
    "platform_notifications",
)

SERIAL_ID_TABLES: Tuple[str, ...] = (
    "requirements",
    "decisions",
    "brief_versions",
    "assistant_messages",
    "workflow_notifications",
    "chat_messages",
    "platform_notifications",
)

_STATE_LOCK = threading.RLock()
_PG_POOLS: Dict[Tuple[int, str], Any] = {}
_INITIALIZED_PG_KEYS: set[Tuple[int, str]] = set()
_WARNED_VERCEL_SQLITE = False


class _DbRow(dict):
    """Row mapping compatible with sqlite3.Row: supports row['col'], row[0], dict(row), and row.keys()."""

    __slots__ = ("_values",)

    def __init__(self, columns: Sequence[str], values: Sequence[Any]) -> None:
        super().__init__(zip(columns, values))
        self._values = tuple(values)

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, (int, slice)):
            return self._values[key]
        return super().__getitem__(key)


def _db_row_factory(cursor: Any):
    desc = cursor.description
    if not desc:
        return lambda values: values
    cols = [d.name for d in desc]

    def _make_row(values: Sequence[Any]) -> _DbRow:
        return _DbRow(cols, values)

    return _make_row


def _fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:24]


def _get_db_path() -> Path:
    env_path = (os.getenv("BRIEFREADY_DB_PATH") or "").strip()
    return Path(env_path) if env_path else DEFAULT_DB_PATH


def normalize_postgres_url(raw_url: str) -> str:
    """Normalize a PostgreSQL DSN safely without altering credentials or logging it.

    - Converts legacy postgres:// scheme to postgresql://
    - Adds sslmode=require for non-loopback hosts when sslmode is not explicitly specified
    """
    cleaned = (raw_url or "").strip()
    if not cleaned:
        return ""
    if cleaned.startswith("postgres://"):
        cleaned = "postgresql://" + cleaned[len("postgres://"):]
    parts = urlsplit(cleaned)
    if parts.scheme not in ("postgresql", "postgres"):
        return cleaned
    host = (parts.hostname or "").strip().lower()
    is_local = host in ("localhost", "127.0.0.1", "::1", "")
    query_pairs = parse_qsl(parts.query, keep_blank_values=True)
    has_sslmode = any(k.lower() == "sslmode" for k, _ in query_pairs)
    if not is_local and not has_sslmode:
        query_pairs.append(("sslmode", "require"))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query_pairs), parts.fragment))


def _get_postgres_urls() -> Tuple[str, str]:
    """Return (runtime_pooled_url, ddl_preferred_url), both normalized."""
    pooled = (os.getenv("DATABASE_URL") or "").strip()
    unpooled = (os.getenv("DATABASE_URL_UNPOOLED") or "").strip()
    alt_pg = (os.getenv("POSTGRES_URL") or "").strip()
    runtime = pooled or alt_pg or unpooled
    ddl = unpooled or pooled or alt_pg
    return normalize_postgres_url(runtime), normalize_postgres_url(ddl)


def get_db_backend() -> str:
    """Determine active database backend: 'postgresql' or 'sqlite'."""
    forced = (os.getenv("BRIEFREADY_DB_BACKEND") or "").strip().lower()
    if forced in ("sqlite", "sqlite3"):
        return "sqlite"
    if forced in ("postgres", "postgresql", "pg"):
        runtime_url, _ = _get_postgres_urls()
        if not runtime_url:
            raise RuntimeError(
                "BRIEFREADY_DB_BACKEND is set to PostgreSQL, but DATABASE_URL is not configured."
            )
        return "postgresql"

    # Explicit SQLite path takes precedence so tests and local overrides never hit production DBs.
    if (os.getenv("BRIEFREADY_DB_PATH") or "").strip():
        return "sqlite"

    runtime_url, _ = _get_postgres_urls()
    if runtime_url:
        return "postgresql"

    return "sqlite"


def get_db_backend_info() -> Dict[str, Any]:
    """Return non-sensitive database backend diagnostics (never exposes URLs or credentials)."""
    backend = get_db_backend()
    if backend == "postgresql":
        pooled_env = bool((os.getenv("DATABASE_URL") or "").strip())
        unpooled_env = bool((os.getenv("DATABASE_URL_UNPOOLED") or "").strip())
        runtime_url, _ = _get_postgres_urls()
        pid = os.getpid()
        fp = _fingerprint(runtime_url)
        with _STATE_LOCK:
            initialized = (pid, fp) in _INITIALIZED_PG_KEYS
        configured_via = (
            "DATABASE_URL"
            if pooled_env
            else ("POSTGRES_URL" if (os.getenv("POSTGRES_URL") or "").strip() else "DATABASE_URL_UNPOOLED")
        )
        return {
            "backend": "postgresql",
            "configured_via": configured_via,
            "pooled": pooled_env,
            "unpooled_ddl_available": unpooled_env,
            "schema_initialized": initialized,
        }
    return {
        "backend": "sqlite",
        "configured_via": "BRIEFREADY_DB_PATH" if (os.getenv("BRIEFREADY_DB_PATH") or "").strip() else "default_tmp_sqlite",
        "pooled": False,
        "unpooled_ddl_available": False,
        "schema_initialized": True,
    }


def is_integrity_error(exc: Exception) -> bool:
    """Return True if exc is a SQLite or PostgreSQL integrity/unique constraint error."""
    if isinstance(exc, sqlite3.IntegrityError):
        return True
    try:
        import psycopg

        if isinstance(exc, psycopg.errors.IntegrityError):
            return True
    except ImportError:
        pass
    return False


def _translate_qmarks_to_pg(sql: str, has_params: bool = True) -> str:
    """Convert SQLite '?' placeholders to psycopg '%s' while ignoring literals and comments.

    Also escapes literal '%' characters outside placeholders when parameters are supplied.
    """
    out: List[str] = []
    i = 0
    n = len(sql)
    in_single = False
    in_double = False
    in_line_comment = False
    in_block_comment = False

    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""

        if in_line_comment:
            out.append(ch)
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue

        if in_block_comment:
            if ch == "*" and nxt == "/":
                out.append("*/")
                i += 2
                in_block_comment = False
            else:
                out.append(ch)
                i += 1
            continue

        if in_single:
            if ch == "'" and nxt == "'":
                out.append("''")
                i += 2
                continue
            if ch == "%":
                out.append("%%" if has_params else "%")
            else:
                out.append(ch)
            if ch == "'":
                in_single = False
            i += 1
            continue

        if in_double:
            if ch == '"' and nxt == '"':
                out.append('""')
                i += 2
                continue
            out.append(ch)
            if ch == '"':
                in_double = False
            i += 1
            continue

        if ch == "-" and nxt == "-":
            out.append("--")
            i += 2
            in_line_comment = True
            continue
        if ch == "/" and nxt == "*":
            out.append("/*")
            i += 2
            in_block_comment = True
            continue
        if ch == "'":
            in_single = True
            out.append(ch)
            i += 1
            continue
        if ch == '"':
            in_double = True
            out.append(ch)
            i += 1
            continue
        if ch == "?":
            out.append("%s")
            i += 1
            continue
        if ch == "%" and has_params:
            out.append("%%")
            i += 1
            continue

        out.append(ch)
        i += 1

    return "".join(out)


class _PgCursor:
    """Thin psycopg cursor wrapper matching sqlite3.Cursor attributes used by BriefReady."""

    def __init__(self, raw_cursor: Any) -> None:
        self._cur = raw_cursor

    @property
    def rowcount(self) -> int:
        return int(self._cur.rowcount) if self._cur.rowcount is not None else -1

    @property
    def description(self) -> Any:
        return self._cur.description

    def fetchone(self) -> Optional[_DbRow]:
        return self._cur.fetchone()

    def fetchall(self) -> List[_DbRow]:
        return self._cur.fetchall()

    def fetchmany(self, size: int = 1) -> List[_DbRow]:
        return self._cur.fetchmany(size)

    def __iter__(self):
        return iter(self._cur)


class _PgConnection:
    """Context-managed psycopg connection wrapper presenting a sqlite3-compatible surface."""

    is_postgres = True

    def __init__(self, pool: Optional[Any], raw_conn: Any, close_direct: bool = False) -> None:
        self._pool = pool
        self._conn = raw_conn
        self._close_direct = close_direct
        self._released = False

    def __enter__(self) -> "_PgConnection":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        try:
            if exc_type is not None:
                try:
                    self._conn.rollback()
                except Exception:
                    pass
            else:
                try:
                    self._conn.commit()
                except Exception:
                    try:
                        self._conn.rollback()
                    except Exception:
                        pass
                    raise
        finally:
            self._release()
        return False

    def _release(self) -> None:
        if self._released:
            return
        self._released = True
        if self._pool is not None and not self._close_direct:
            try:
                self._pool.putconn(self._conn)
                return
            except Exception:
                pass
        try:
            self._conn.close()
        except Exception:
            pass

    def execute(self, sql: str, params: Optional[Sequence[Any]] = None) -> _PgCursor:
        has_params = params is not None and len(params) > 0
        translated = _translate_qmarks_to_pg(sql, has_params=has_params)
        if has_params:
            cur = self._conn.execute(translated, tuple(params))
        else:
            cur = self._conn.execute(translated)
        return _PgCursor(cur)

    def executemany(self, sql: str, seq_of_params: Iterable[Sequence[Any]]) -> _PgCursor:
        rows = [tuple(p) for p in seq_of_params]
        translated = _translate_qmarks_to_pg(sql, has_params=True)
        cur = self._conn.cursor()
        if rows:
            cur.executemany(translated, rows)
        return _PgCursor(cur)

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._release()


def _get_pg_pool(dsn: str) -> Any:
    """Return a serverless-safe, fork-safe psycopg_pool.ConnectionPool for the given DSN."""
    try:
        from psycopg_pool import ConnectionPool
    except ImportError as exc:
        raise RuntimeError(
            "PostgreSQL driver is not installed. Install dependencies with `pip install -r requirements.txt`."
        ) from exc

    key = (os.getpid(), _fingerprint(dsn))
    with _STATE_LOCK:
        pool = _PG_POOLS.get(key)
        if pool is not None:
            return pool

        max_size_raw = (os.getenv("BRIEFREADY_PG_POOL_MAX") or "4").strip()
        try:
            max_size = max(1, min(20, int(max_size_raw)))
        except ValueError:
            max_size = 4

        pool = ConnectionPool(
            conninfo=dsn,
            min_size=0,
            max_size=max_size,
            timeout=15.0,
            max_idle=60.0,
            max_lifetime=300.0,
            check=ConnectionPool.check_connection,
            kwargs={
                "autocommit": False,
                "prepare_threshold": None,  # Required for Neon PgBouncer transaction pooling
                "connect_timeout": 10,
                "row_factory": _db_row_factory,
            },
            open=True,
        )
        _PG_POOLS[key] = pool
        return pool


def _connect_pg_direct(dsn: str) -> _PgConnection:
    """Open a short-lived unpooled PostgreSQL connection (used for DDL and CLI migrations)."""
    import psycopg

    raw_conn = psycopg.connect(
        conninfo=dsn,
        autocommit=False,
        prepare_threshold=None,
        connect_timeout=15,
        row_factory=_db_row_factory,
    )
    return _PgConnection(pool=None, raw_conn=raw_conn, close_direct=True)


def reset_db_cache() -> None:
    """Close pooled PostgreSQL connections and clear schema-init cache (for tests/rotation)."""
    with _STATE_LOCK:
        pools = list(_PG_POOLS.values())
        _PG_POOLS.clear()
        _INITIALIZED_PG_KEYS.clear()
    for pool in pools:
        try:
            pool.close()
        except Exception:
            pass


atexit.register(reset_db_cache)


def _connect() -> Any:
    """Open a database connection for the active backend (PostgreSQL or SQLite)."""
    global _WARNED_VERCEL_SQLITE
    backend = get_db_backend()
    if backend == "postgresql":
        runtime_url, _ = _get_postgres_urls()
        pool = _get_pg_pool(runtime_url)
        raw_conn = pool.getconn()
        return _PgConnection(pool=pool, raw_conn=raw_conn)

    if not _WARNED_VERCEL_SQLITE and (os.getenv("VERCEL") or os.getenv("VERCEL_ENV")):
        logger.warning(
            "Running on Vercel without DATABASE_URL; falling back to ephemeral SQLite (%s). "
            "Sessions will NOT persist across serverless instances.",
            _get_db_path(),
        )
        _WARNED_VERCEL_SQLITE = True

    db_path = _get_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def insert_returning_id(conn: Any, sql: str, params: Sequence[Any]) -> int:
    """Execute an INSERT statement and return its generated integer primary key id.

    Works on both PostgreSQL (BIGSERIAL) and SQLite 3.35+ (AUTOINCREMENT).
    """
    stripped = sql.rstrip().rstrip(";")
    if "returning " not in stripped.lower():
        stripped = f"{stripped} RETURNING id"
    row = conn.execute(stripped, tuple(params)).fetchone()
    if row is None:
        raise RuntimeError("INSERT ... RETURNING id returned no row.")
    return int(row[0])


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


# ---------- SQLite Schema & Safe Legacy Migrations ----------

def _ensure_column(conn: sqlite3.Connection, table: str, column: str, col_def: str) -> None:
    cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_def}")


def _migrate_role_constraints(conn: sqlite3.Connection) -> None:
    """Safely upgrade legacy users/sessions CHECK constraints to include freelancer & admin."""
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='users'").fetchone()
    if row and row["sql"] and "'project_owner'" not in row["sql"]:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
        sus_expr = "COALESCE(is_suspended, 0)" if "is_suspended" in cols else "0"
        ev_expr = "COALESCE(email_verified, 0)" if "email_verified" in cols else "0"
        eva_expr = "email_verified_at" if "email_verified_at" in cols else "NULL"
        conn.execute("PRAGMA foreign_keys = OFF;")
        conn.executescript(
            f"""
            CREATE TABLE users_new (
                id TEXT PRIMARY KEY,
                email TEXT UNIQUE NOT NULL,
                full_name TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user', 'freelancer', 'client', 'project_owner', 'admin')),
                password_hash TEXT NOT NULL,
                is_suspended INTEGER NOT NULL DEFAULT 0,
                email_verified INTEGER NOT NULL DEFAULT 0,
                email_verified_at TEXT,
                created_at TEXT NOT NULL
            );
            INSERT INTO users_new (id, email, full_name, role, password_hash, is_suspended, email_verified, email_verified_at, created_at)
                SELECT id, email, full_name, role, password_hash,
                       {sus_expr}, {ev_expr}, {eva_expr}, created_at FROM users;
            DROP TABLE users;
            ALTER TABLE users_new RENAME TO users;

            CREATE TABLE sessions_new (
                token TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user', 'freelancer', 'client', 'project_owner', 'admin')),
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            INSERT INTO sessions_new (token, user_id, role, created_at, expires_at)
                SELECT token, user_id, role, created_at, expires_at FROM sessions;
            DROP TABLE sessions;
            ALTER TABLE sessions_new RENAME TO sessions;
            """
        )
        conn.execute("PRAGMA foreign_keys = ON;")


def _ensure_marketplace_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS freelancer_profiles (
            user_id TEXT PRIMARY KEY,
            headline TEXT NOT NULL DEFAULT '',
            bio TEXT NOT NULL DEFAULT '',
            category TEXT NOT NULL DEFAULT 'Web Development',
            skills_json TEXT NOT NULL DEFAULT '[]',
            experience_years INTEGER NOT NULL DEFAULT 1,
            hourly_rate REAL NOT NULL DEFAULT 500,
            currency TEXT NOT NULL DEFAULT 'INR',
            availability TEXT NOT NULL DEFAULT 'available',
            portfolio_json TEXT NOT NULL DEFAULT '[]',
            certificates_json TEXT NOT NULL DEFAULT '[]',
            rating_avg REAL NOT NULL DEFAULT 0,
            completed_count INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS marketplace_projects (
            id TEXT PRIMARY KEY,
            client_id TEXT NOT NULL,
            title TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'Web Development',
            skills_json TEXT NOT NULL DEFAULT '[]',
            description TEXT NOT NULL,
            budget_min REAL NOT NULL DEFAULT 0,
            budget_max REAL NOT NULL DEFAULT 0,
            currency TEXT NOT NULL DEFAULT 'INR',
            timeline_days INTEGER NOT NULL DEFAULT 14,
            status TEXT NOT NULL CHECK(status IN ('draft', 'open', 'in_progress', 'completed', 'cancelled')),
            analysis_json TEXT,
            attachments_json TEXT NOT NULL DEFAULT '[]',
            hired_freelancer_id TEXT,
            hired_proposal_id TEXT,
            is_sample INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (client_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS proposals (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            freelancer_id TEXT NOT NULL,
            cover_letter TEXT NOT NULL,
            quote_amount REAL NOT NULL,
            currency TEXT NOT NULL DEFAULT 'INR',
            delivery_days INTEGER NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('submitted', 'shortlisted', 'hired', 'rejected', 'withdrawn')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(project_id, freelancer_id),
            FOREIGN KEY (project_id) REFERENCES marketplace_projects(id) ON DELETE CASCADE,
            FOREIGN KEY (freelancer_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS milestones (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            amount REAL NOT NULL,
            currency TEXT NOT NULL DEFAULT 'INR',
            due_date TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL CHECK(status IN (
                'pending', 'in_progress', 'submitted', 'revision_requested', 'approved', 'paid_sandbox', 'requires_gateway'
            )),
            deliverable_note TEXT NOT NULL DEFAULT '',
            deliverable_file_id TEXT,
            client_feedback TEXT NOT NULL DEFAULT '',
            payment_tx_id TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (project_id) REFERENCES marketplace_projects(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS payment_transactions (
            id TEXT PRIMARY KEY,
            milestone_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            payer_id TEXT NOT NULL,
            payee_id TEXT NOT NULL,
            amount REAL NOT NULL,
            currency TEXT NOT NULL DEFAULT 'INR',
            gateway TEXT NOT NULL,
            gateway_order_id TEXT,
            status TEXT NOT NULL CHECK(status IN (
                'requires_gateway_key', 'sandbox_order_created', 'sandbox_verified', 'failed', 'refunded'
            )),
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (milestone_id) REFERENCES milestones(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS conversations (
            id TEXT PRIMARY KEY,
            project_id TEXT,
            client_id TEXT NOT NULL,
            freelancer_id TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(project_id, client_id, freelancer_id)
        );

        CREATE TABLE IF NOT EXISTS chat_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id TEXT NOT NULL,
            sender_id TEXT NOT NULL,
            body TEXT NOT NULL,
            attachment_file_id TEXT,
            attachment_name TEXT,
            is_read INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS reviews (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            reviewer_id TEXT NOT NULL,
            reviewee_id TEXT NOT NULL,
            reviewer_role TEXT NOT NULL,
            rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
            comment TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE(project_id, reviewer_id),
            FOREIGN KEY (project_id) REFERENCES marketplace_projects(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS reports_disputes (
            id TEXT PRIMARY KEY,
            reporter_id TEXT NOT NULL,
            target_type TEXT NOT NULL CHECK(target_type IN ('project', 'user', 'message', 'milestone')),
            target_id TEXT NOT NULL,
            reason TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL CHECK(status IN ('open', 'investigating', 'resolved', 'dismissed')),
            admin_note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS uploaded_files (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            context_type TEXT NOT NULL,
            context_id TEXT NOT NULL DEFAULT '',
            original_name TEXT NOT NULL,
            stored_name TEXT NOT NULL,
            file_ext TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            storage_backend TEXT NOT NULL DEFAULT 'local',
            storage_key TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS uploaded_file_blobs (
            file_id TEXT PRIMARY KEY,
            content_type TEXT NOT NULL DEFAULT 'application/octet-stream',
            data BLOB NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (file_id) REFERENCES uploaded_files(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS platform_notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'general',
            title TEXT NOT NULL,
            message TEXT NOT NULL,
            link_view TEXT NOT NULL DEFAULT 'marketplace',
            ref_id TEXT,
            is_read INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        """
    )


# ---------- PostgreSQL Schema (Idempotent, Advisory-Locked) ----------

_POSTGRES_DDL_STATEMENTS: Tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY,
        email TEXT UNIQUE NOT NULL,
        full_name TEXT NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('user', 'freelancer', 'client', 'project_owner', 'admin')),
        password_hash TEXT NOT NULL,
        is_suspended INTEGER NOT NULL DEFAULT 0,
        email_verified INTEGER NOT NULL DEFAULT 0,
        email_verified_at TEXT,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS sessions (
        token TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        role TEXT NOT NULL CHECK(role IN ('user', 'freelancer', 'client', 'project_owner', 'admin')),
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS email_tokens (
        token_hash TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        purpose TEXT NOT NULL CHECK(purpose IN ('verify_email', 'reset_password')),
        expires_at TEXT NOT NULL,
        used_at TEXT,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS projects (
        id TEXT PRIMARY KEY,
        project_name TEXT NOT NULL,
        source_text TEXT NOT NULL,
        language_name TEXT NOT NULL,
        readiness_score INTEGER NOT NULL,
        analysis_mode TEXT NOT NULL,
        analysis_json TEXT NOT NULL,
        owner_id TEXT,
        client_email TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS requirements (
        id BIGSERIAL PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        req_id TEXT NOT NULL,
        item TEXT NOT NULL,
        status TEXT NOT NULL,
        evidence_quote TEXT,
        verified_quote INTEGER NOT NULL DEFAULT 0,
        start_offset INTEGER,
        end_offset INTEGER,
        reason TEXT NOT NULL,
        clarification_needed TEXT NOT NULL,
        category TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS decisions (
        id BIGSERIAL PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        question_id TEXT NOT NULL,
        status TEXT NOT NULL,
        client_reply TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL,
        UNIQUE(project_id, question_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS brief_versions (
        id BIGSERIAL PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        version_number INTEGER NOT NULL,
        content TEXT NOT NULL,
        note TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS assistant_messages (
        id BIGSERIAL PRIMARY KEY,
        user_key TEXT NOT NULL,
        project_scope TEXT NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
        content TEXT NOT NULL,
        engine TEXT NOT NULL DEFAULT 'briefready_local_ai',
        language TEXT NOT NULL DEFAULT 'en',
        actions_json TEXT NOT NULL DEFAULT '[]',
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS client_workflows (
        id TEXT PRIMARY KEY,
        project_name TEXT NOT NULL,
        client_id TEXT NOT NULL,
        client_name TEXT NOT NULL,
        client_email TEXT NOT NULL,
        freelancer_email TEXT,
        details_text TEXT NOT NULL DEFAULT '',
        budget_hint TEXT NOT NULL DEFAULT '',
        timeline_hint TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL CHECK(status IN (
            'draft', 'awaiting_freelancer', 'questions_sent', 'awaiting_approval', 'approved'
        )),
        round_number INTEGER NOT NULL DEFAULT 0,
        readiness_score INTEGER NOT NULL DEFAULT 0,
        items_json TEXT NOT NULL DEFAULT '[]',
        freelancer_opinion TEXT NOT NULL DEFAULT '',
        client_extra_notes TEXT NOT NULL DEFAULT '',
        final_response_text TEXT NOT NULL DEFAULT '',
        history_log_json TEXT NOT NULL DEFAULT '[]',
        clarification_history_json TEXT NOT NULL DEFAULT '[]',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        approved_at TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS workflow_notifications (
        id BIGSERIAL PRIMARY KEY,
        workflow_id TEXT NOT NULL REFERENCES client_workflows(id) ON DELETE CASCADE,
        recipient_role TEXT NOT NULL CHECK(recipient_role IN ('user', 'client', 'project_owner', 'freelancer', 'admin')),
        recipient_email TEXT NOT NULL DEFAULT '',
        title TEXT NOT NULL,
        message TEXT NOT NULL,
        is_read INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS freelancer_profiles (
        user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        headline TEXT NOT NULL DEFAULT '',
        bio TEXT NOT NULL DEFAULT '',
        category TEXT NOT NULL DEFAULT 'Web Development',
        skills_json TEXT NOT NULL DEFAULT '[]',
        experience_years INTEGER NOT NULL DEFAULT 1,
        hourly_rate DOUBLE PRECISION NOT NULL DEFAULT 500,
        currency TEXT NOT NULL DEFAULT 'INR',
        availability TEXT NOT NULL DEFAULT 'available',
        portfolio_json TEXT NOT NULL DEFAULT '[]',
        certificates_json TEXT NOT NULL DEFAULT '[]',
        rating_avg DOUBLE PRECISION NOT NULL DEFAULT 0,
        completed_count INTEGER NOT NULL DEFAULT 0,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS marketplace_projects (
        id TEXT PRIMARY KEY,
        client_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        category TEXT NOT NULL DEFAULT 'Web Development',
        skills_json TEXT NOT NULL DEFAULT '[]',
        description TEXT NOT NULL,
        budget_min DOUBLE PRECISION NOT NULL DEFAULT 0,
        budget_max DOUBLE PRECISION NOT NULL DEFAULT 0,
        currency TEXT NOT NULL DEFAULT 'INR',
        timeline_days INTEGER NOT NULL DEFAULT 14,
        status TEXT NOT NULL CHECK(status IN ('draft', 'open', 'in_progress', 'completed', 'cancelled')),
        analysis_json TEXT,
        attachments_json TEXT NOT NULL DEFAULT '[]',
        hired_freelancer_id TEXT,
        hired_proposal_id TEXT,
        is_sample INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS proposals (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES marketplace_projects(id) ON DELETE CASCADE,
        freelancer_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        cover_letter TEXT NOT NULL,
        quote_amount DOUBLE PRECISION NOT NULL,
        currency TEXT NOT NULL DEFAULT 'INR',
        delivery_days INTEGER NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('submitted', 'shortlisted', 'hired', 'rejected', 'withdrawn')),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(project_id, freelancer_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS milestones (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES marketplace_projects(id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        amount DOUBLE PRECISION NOT NULL,
        currency TEXT NOT NULL DEFAULT 'INR',
        due_date TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL CHECK(status IN (
            'pending', 'in_progress', 'submitted', 'revision_requested', 'approved', 'paid_sandbox', 'requires_gateway'
        )),
        deliverable_note TEXT NOT NULL DEFAULT '',
        deliverable_file_id TEXT,
        client_feedback TEXT NOT NULL DEFAULT '',
        payment_tx_id TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS payment_transactions (
        id TEXT PRIMARY KEY,
        milestone_id TEXT NOT NULL REFERENCES milestones(id) ON DELETE CASCADE,
        project_id TEXT NOT NULL,
        payer_id TEXT NOT NULL,
        payee_id TEXT NOT NULL,
        amount DOUBLE PRECISION NOT NULL,
        currency TEXT NOT NULL DEFAULT 'INR',
        gateway TEXT NOT NULL,
        gateway_order_id TEXT,
        gateway_payment_id TEXT,
        status TEXT NOT NULL CHECK(status IN (
            'requires_gateway_key', 'sandbox_order_created', 'sandbox_verified', 'failed', 'refunded'
        )),
        note TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        verified_at TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS webhook_events (
        event_id TEXT PRIMARY KEY,
        gateway TEXT NOT NULL,
        event_type TEXT NOT NULL,
        processed_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS conversations (
        id TEXT PRIMARY KEY,
        project_id TEXT,
        client_id TEXT NOT NULL,
        freelancer_id TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(project_id, client_id, freelancer_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS chat_messages (
        id BIGSERIAL PRIMARY KEY,
        conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        sender_id TEXT NOT NULL,
        body TEXT NOT NULL,
        attachment_file_id TEXT,
        attachment_name TEXT,
        is_read INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS reviews (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES marketplace_projects(id) ON DELETE CASCADE,
        reviewer_id TEXT NOT NULL,
        reviewee_id TEXT NOT NULL,
        reviewer_role TEXT NOT NULL,
        rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
        comment TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        UNIQUE(project_id, reviewer_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS reports_disputes (
        id TEXT PRIMARY KEY,
        reporter_id TEXT NOT NULL,
        target_type TEXT NOT NULL CHECK(target_type IN ('project', 'user', 'message', 'milestone')),
        target_id TEXT NOT NULL,
        reason TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL CHECK(status IN ('open', 'investigating', 'resolved', 'dismissed')),
        admin_note TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS uploaded_files (
        id TEXT PRIMARY KEY,
        owner_id TEXT NOT NULL,
        context_type TEXT NOT NULL,
        context_id TEXT NOT NULL DEFAULT '',
        original_name TEXT NOT NULL,
        stored_name TEXT NOT NULL,
        file_ext TEXT NOT NULL,
        size_bytes INTEGER NOT NULL,
        storage_backend TEXT NOT NULL DEFAULT 'local',
        storage_key TEXT,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS uploaded_file_blobs (
        file_id TEXT PRIMARY KEY REFERENCES uploaded_files(id) ON DELETE CASCADE,
        content_type TEXT NOT NULL DEFAULT 'application/octet-stream',
        data BYTEA NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS platform_notifications (
        id BIGSERIAL PRIMARY KEY,
        user_id TEXT NOT NULL,
        category TEXT NOT NULL DEFAULT 'general',
        title TEXT NOT NULL,
        message TEXT NOT NULL,
        link_view TEXT NOT NULL DEFAULT 'marketplace',
        ref_id TEXT,
        is_read INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    )
    """,
    # Additive migrations for pre-existing PostgreSQL tables
    "ALTER TABLE projects ADD COLUMN IF NOT EXISTS owner_id TEXT",
    "ALTER TABLE projects ADD COLUMN IF NOT EXISTS client_email TEXT",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_suspended INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS email_verified INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS email_verified_at TEXT",
    "ALTER TABLE client_workflows ADD COLUMN IF NOT EXISTS clarification_history_json TEXT NOT NULL DEFAULT '[]'",
    "ALTER TABLE payment_transactions ADD COLUMN IF NOT EXISTS gateway_payment_id TEXT",
    "ALTER TABLE payment_transactions ADD COLUMN IF NOT EXISTS verified_at TEXT",
    "ALTER TABLE uploaded_files ADD COLUMN IF NOT EXISTS storage_backend TEXT NOT NULL DEFAULT 'local'",
    "ALTER TABLE uploaded_files ADD COLUMN IF NOT EXISTS storage_key TEXT",
    # Performance indexes for auth & dashboard hot paths
    "CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_sessions_expires_at ON sessions(expires_at)",
    "CREATE INDEX IF NOT EXISTS idx_email_tokens_user_id ON email_tokens(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_projects_owner_id ON projects(owner_id)",
    "CREATE INDEX IF NOT EXISTS idx_projects_client_email ON projects(lower(COALESCE(client_email, '')))",
    "CREATE INDEX IF NOT EXISTS idx_chat_messages_conv ON chat_messages(conversation_id, id)",
    "CREATE INDEX IF NOT EXISTS idx_wf_notifs_email ON workflow_notifications(lower(recipient_email))",
    "CREATE INDEX IF NOT EXISTS idx_platform_notifs_user ON platform_notifications(user_id, is_read)",
)


def init_postgres_schema(dsn: Optional[str] = None) -> None:
    """Create/upgrade PostgreSQL schema safely inside an advisory-locked transaction."""
    runtime_url, ddl_url = _get_postgres_urls()
    target_dsn = normalize_postgres_url(dsn) if dsn else (ddl_url or runtime_url)
    if not target_dsn:
        raise RuntimeError("PostgreSQL DATABASE_URL is not configured.")
    with _connect_pg_direct(target_dsn) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(?)", (_PG_ADVISORY_LOCK_KEY,))
        for stmt in _POSTGRES_DDL_STATEMENTS:
            conn.execute(stmt)
        conn.commit()


def _init_sqlite_db() -> None:
    with _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                project_name TEXT NOT NULL,
                source_text TEXT NOT NULL,
                language_name TEXT NOT NULL,
                readiness_score INTEGER NOT NULL,
                analysis_mode TEXT NOT NULL,
                analysis_json TEXT NOT NULL,
                owner_id TEXT,
                client_email TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS requirements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT NOT NULL,
                req_id TEXT NOT NULL,
                item TEXT NOT NULL,
                status TEXT NOT NULL,
                evidence_quote TEXT,
                verified_quote INTEGER NOT NULL DEFAULT 0,
                start_offset INTEGER,
                end_offset INTEGER,
                reason TEXT NOT NULL,
                clarification_needed TEXT NOT NULL,
                category TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS decisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT NOT NULL,
                question_id TEXT NOT NULL,
                status TEXT NOT NULL,
                client_reply TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL,
                UNIQUE(project_id, question_id),
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS brief_versions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT NOT NULL,
                version_number INTEGER NOT NULL,
                content TEXT NOT NULL,
                note TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                email TEXT UNIQUE NOT NULL,
                full_name TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user', 'freelancer', 'client', 'project_owner', 'admin')),
                password_hash TEXT NOT NULL,
                is_suspended INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user', 'freelancer', 'client', 'project_owner', 'admin')),
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS assistant_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_key TEXT NOT NULL,
                project_scope TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                content TEXT NOT NULL,
                engine TEXT NOT NULL DEFAULT 'briefready_local_ai',
                language TEXT NOT NULL DEFAULT 'en',
                actions_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS client_workflows (
                id TEXT PRIMARY KEY,
                project_name TEXT NOT NULL,
                client_id TEXT NOT NULL,
                client_name TEXT NOT NULL,
                client_email TEXT NOT NULL,
                freelancer_email TEXT,
                details_text TEXT NOT NULL DEFAULT '',
                budget_hint TEXT NOT NULL DEFAULT '',
                timeline_hint TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL CHECK(status IN (
                    'draft', 'awaiting_freelancer', 'questions_sent', 'awaiting_approval', 'approved'
                )),
                round_number INTEGER NOT NULL DEFAULT 0,
                readiness_score INTEGER NOT NULL DEFAULT 0,
                items_json TEXT NOT NULL DEFAULT '[]',
                freelancer_opinion TEXT NOT NULL DEFAULT '',
                client_extra_notes TEXT NOT NULL DEFAULT '',
                final_response_text TEXT NOT NULL DEFAULT '',
                history_log_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                approved_at TEXT
            );

            CREATE TABLE IF NOT EXISTS workflow_notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workflow_id TEXT NOT NULL,
                recipient_role TEXT NOT NULL CHECK(recipient_role IN ('user', 'client', 'project_owner', 'freelancer', 'admin')),
                recipient_email TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                is_read INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY (workflow_id) REFERENCES client_workflows(id) ON DELETE CASCADE
            );
            """
        )
        _migrate_role_constraints(conn)
        _ensure_column(conn, "projects", "owner_id", "TEXT")
        _ensure_column(conn, "projects", "client_email", "TEXT")
        _ensure_column(conn, "users", "is_suspended", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "users", "email_verified", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "users", "email_verified_at", "TEXT")
        _ensure_column(conn, "client_workflows", "clarification_history_json", "TEXT NOT NULL DEFAULT '[]'")
        _ensure_marketplace_tables(conn)
        _ensure_column(conn, "payment_transactions", "gateway_payment_id", "TEXT")
        _ensure_column(conn, "payment_transactions", "verified_at", "TEXT")
        _ensure_column(conn, "uploaded_files", "storage_backend", "TEXT NOT NULL DEFAULT 'local'")
        _ensure_column(conn, "uploaded_files", "storage_key", "TEXT")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS email_tokens (
                token_hash TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                purpose TEXT NOT NULL CHECK(purpose IN ('verify_email', 'reset_password')),
                expires_at TEXT NOT NULL,
                used_at TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS webhook_events (
                event_id TEXT PRIMARY KEY,
                gateway TEXT NOT NULL,
                event_type TEXT NOT NULL,
                processed_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions(user_id);
            CREATE INDEX IF NOT EXISTS idx_sessions_expires_at ON sessions(expires_at);
            CREATE INDEX IF NOT EXISTS idx_email_tokens_user_id ON email_tokens(user_id);
            CREATE INDEX IF NOT EXISTS idx_projects_owner_id ON projects(owner_id);
            """
        )
        conn.commit()


def init_db() -> None:
    """Create tables if they do not exist and apply safe idempotent migrations."""
    backend = get_db_backend()
    if backend == "postgresql":
        runtime_url, ddl_url = _get_postgres_urls()
        cache_key = (os.getpid(), _fingerprint(runtime_url))
        with _STATE_LOCK:
            if cache_key in _INITIALIZED_PG_KEYS:
                return
            init_postgres_schema(ddl_url or runtime_url)
            _INITIALIZED_PG_KEYS.add(cache_key)
    else:
        _init_sqlite_db()

    # Seed demo accounts + sample marketplace data ONLY when BRIEFREADY_DEMO_MODE=1
    demo_mode = (os.getenv("BRIEFREADY_DEMO_MODE") or "").strip().lower() in ("1", "true", "yes")
    if demo_mode:
        from services.auth import seed_demo_accounts

        seed_demo_accounts()
        try:
            from services.marketplace import seed_marketplace_data

            seed_marketplace_data()
        except ImportError:
            pass


def save_project_analysis(
    analysis: AnalysisResponse,
    owner_id: Optional[str] = None,
    client_email: Optional[str] = None,
) -> AnalysisResponse:
    """Persist an analysis response and return it with assigned project_id."""
    init_db()
    project_id = analysis.project_id or f"prj_{uuid.uuid4().hex[:12]}"
    now = _utc_now()
    stored_analysis = analysis.model_copy(update={"project_id": project_id})
    norm_client = (client_email or "").strip().lower() or None

    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO projects (
                id, project_name, source_text, language_name, readiness_score,
                analysis_mode, analysis_json, owner_id, client_email, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                project_id,
                stored_analysis.project_name,
                stored_analysis.source_text,
                stored_analysis.language.name,
                stored_analysis.score,
                stored_analysis.analysis_mode,
                stored_analysis.model_dump_json(),
                owner_id,
                norm_client,
                now,
                now,
            ),
        )

        for req in stored_analysis.requirements:
            conn.execute(
                """
                INSERT INTO requirements (
                    project_id, req_id, item, status, evidence_quote,
                    verified_quote, start_offset, end_offset,
                    reason, clarification_needed, category
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    req.id,
                    req.item,
                    req.status,
                    req.evidence_quote,
                    1 if req.verified_quote else 0,
                    req.start_offset,
                    req.end_offset,
                    req.reason,
                    req.clarification_needed,
                    req.category,
                ),
            )

        for q in stored_analysis.questions:
            conn.execute(
                """
                INSERT INTO decisions (project_id, question_id, status, client_reply, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (project_id, q.id, q.status, q.client_reply or "", now),
            )

        conn.execute(
            """
            INSERT INTO brief_versions (project_id, version_number, content, note, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (project_id, 1, stored_analysis.brief, "Initial generated brief", now),
        )
        conn.commit()

    return stored_analysis


def list_projects(viewer: Optional[UserProfile] = None) -> List[ProjectSummary]:
    init_db()
    if not viewer:
        return []
    with _connect() as conn:
        if viewer.role == "admin":
            rows = conn.execute(
                """
                SELECT id, project_name, language_name, readiness_score, analysis_mode,
                       analysis_json, owner_id, client_email, created_at, updated_at
                FROM projects
                ORDER BY updated_at DESC
                """
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id, project_name, language_name, readiness_score, analysis_mode,
                       analysis_json, owner_id, client_email, created_at, updated_at
                FROM projects
                WHERE owner_id = ? OR lower(COALESCE(client_email, '')) = ?
                ORDER BY updated_at DESC
                """,
                (viewer.id, viewer.email.lower()),
            ).fetchall()

    summaries: List[ProjectSummary] = []
    for row in rows:
        data = json.loads(row["analysis_json"])
        summaries.append(
            ProjectSummary(
                id=row["id"],
                project_name=row["project_name"],
                language_name=row["language_name"],
                readiness_score=row["readiness_score"],
                analysis_mode=row["analysis_mode"],
                confirmed_count=len(data.get("confirmed", [])),
                unclear_count=len(data.get("unclear", [])),
                conflict_count=len(data.get("conflict", [])),
                missing_count=len(data.get("missing", [])),
                owner_id=row["owner_id"],
                client_email=row["client_email"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )
        )
    return summaries


def get_project(project_id: str) -> Optional[ProjectDetail]:
    init_db()
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT id, project_name, source_text, language_name, readiness_score,
                   analysis_mode, analysis_json, owner_id, client_email, created_at, updated_at
            FROM projects
            WHERE id = ?
            """,
            (project_id,),
        ).fetchone()
        if not row:
            return None

        dec_rows = conn.execute(
            "SELECT question_id, status, client_reply FROM decisions WHERE project_id = ?",
            (project_id,),
        ).fetchall()
        ver_rows = conn.execute(
            """
            SELECT id, project_id, version_number, content, note, created_at
            FROM brief_versions
            WHERE project_id = ?
            ORDER BY version_number DESC
            """,
            (project_id,),
        ).fetchall()

    analysis = AnalysisResponse.model_validate_json(row["analysis_json"])
    decisions: Dict[str, Dict[str, str]] = {
        d["question_id"]: {"status": d["status"], "client_reply": d["client_reply"]}
        for d in dec_rows
    }

    updated_qs = []
    for q in analysis.questions:
        if q.id in decisions:
            updated_qs.append(
                q.model_copy(
                    update={
                        "status": decisions[q.id]["status"],
                        "client_reply": decisions[q.id]["client_reply"],
                    }
                )
            )
        else:
            updated_qs.append(q)
    analysis = analysis.model_copy(update={"questions": updated_qs, "project_id": project_id})

    versions = [
        BriefVersionRecord(
            id=v["id"],
            project_id=v["project_id"],
            version_number=v["version_number"],
            content=v["content"],
            note=v["note"],
            created_at=v["created_at"],
        )
        for v in ver_rows
    ]

    return ProjectDetail(
        id=row["id"],
        project_name=row["project_name"],
        source_text=row["source_text"],
        language_name=row["language_name"],
        readiness_score=row["readiness_score"],
        analysis_mode=row["analysis_mode"],
        analysis=analysis,
        decisions=decisions,
        brief_versions=versions,
        owner_id=row["owner_id"],
        client_email=row["client_email"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def update_decision(
    project_id: str,
    question_id: str,
    status: QuestionStatus,
    client_reply: str,
) -> Optional[ProjectDetail]:
    """Update a decision row, append clarification history, and recalculate readiness & brief."""
    detail = get_project(project_id)
    if detail is None:
        return None

    now = _utc_now()
    from services.brief_builder import build_traceable_brief
    from services.fallback_engine import calculate_readiness

    updated_qs = []
    changed_q = None
    for q in detail.analysis.questions:
        if q.id == question_id:
            nq = q.model_copy(update={"status": status, "client_reply": client_reply})
            updated_qs.append(nq)
            changed_q = nq
        else:
            updated_qs.append(q)

    readiness = calculate_readiness(
        detail.analysis.requirements,
        contradictions_count=len(detail.analysis.contradictions),
        questions=updated_qs,
    )

    history = list(detail.analysis.clarification_history or [])
    if changed_q is not None:
        reply_snip = (client_reply or "").strip() or "(no reply text)"
        history.append({
            "at": now,
            "actor": "Question Tracker",
            "action": f"[{status.upper()}] {changed_q.topic}: {reply_snip[:180]}",
        })

    brief_md = build_traceable_brief(
        project_name=detail.project_name,
        source_text=detail.source_text,
        requirements=detail.analysis.requirements,
        questions=updated_qs,
        budget_effort=detail.analysis.budget_effort,
        language=detail.analysis.language,
        integrations=detail.analysis.integrations,
        dependencies=detail.analysis.dependencies,
        contradictions=detail.analysis.contradictions,
        recommendations=detail.analysis.recommendations,
        guardrail_clauses=detail.analysis.guardrail_clauses,
        excluded_requirements=detail.analysis.excluded_requirements,
        readiness=readiness,
        analysis_mode_label=detail.analysis.analysis_mode_label,
        clarification_history=history,
        approval_status=detail.analysis.approval_status or "Draft — Human Review Required",
    )

    updated_analysis = detail.analysis.model_copy(
        update={
            "questions": updated_qs,
            "readiness": readiness,
            "score": readiness.score,
            "clarification_history": history,
            "brief": brief_md,
            "brief_draft": detail.analysis.brief_draft.model_copy(update={"markdown": brief_md}),
        }
    )

    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO decisions (project_id, question_id, status, client_reply, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(project_id, question_id)
            DO UPDATE SET status = excluded.status,
                          client_reply = excluded.client_reply,
                          updated_at = excluded.updated_at
            """,
            (project_id, question_id, status, client_reply, now),
        )
        conn.execute(
            """
            UPDATE projects
            SET readiness_score = ?, analysis_json = ?, updated_at = ?
            WHERE id = ?
            """,
            (readiness.score, updated_analysis.model_dump_json(), now, project_id),
        )
        conn.commit()

    return get_project(project_id)


def update_recommendation_decision(
    project_id: str,
    rec_id: str,
    decision: RecommendationDecision,
) -> Optional[ProjectDetail]:
    detail = get_project(project_id)
    if detail is None:
        return None

    now = _utc_now()
    from services.brief_builder import build_traceable_brief

    updated_recs = [
        r.model_copy(update={"decision": decision}) if r.id == rec_id else r
        for r in detail.analysis.recommendations
    ]
    brief_md = build_traceable_brief(
        project_name=detail.project_name,
        source_text=detail.source_text,
        requirements=detail.analysis.requirements,
        questions=detail.analysis.questions,
        budget_effort=detail.analysis.budget_effort,
        language=detail.analysis.language,
        integrations=detail.analysis.integrations,
        dependencies=detail.analysis.dependencies,
        contradictions=detail.analysis.contradictions,
        recommendations=updated_recs,
        guardrail_clauses=detail.analysis.guardrail_clauses,
        excluded_requirements=detail.analysis.excluded_requirements,
        readiness=detail.analysis.readiness,
        analysis_mode_label=detail.analysis.analysis_mode_label,
        clarification_history=detail.analysis.clarification_history,
        approval_status=detail.analysis.approval_status or "Draft — Human Review Required",
    )
    updated_analysis = detail.analysis.model_copy(
        update={
            "recommendations": updated_recs,
            "brief": brief_md,
            "brief_draft": detail.analysis.brief_draft.model_copy(update={"markdown": brief_md}),
        }
    )

    with _connect() as conn:
        conn.execute(
            "UPDATE projects SET analysis_json = ?, updated_at = ? WHERE id = ?",
            (updated_analysis.model_dump_json(), now, project_id),
        )
        conn.commit()
    return get_project(project_id)


def get_brief_version(project_id: str, version_id: int) -> Optional[BriefVersionRecord]:
    init_db()
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT id, project_id, version_number, content, note, created_at
            FROM brief_versions
            WHERE project_id = ? AND id = ?
            """,
            (project_id, version_id),
        ).fetchone()
    if not row:
        return None
    return BriefVersionRecord(
        id=row["id"],
        project_id=row["project_id"],
        version_number=row["version_number"],
        content=row["content"],
        note=row["note"],
        created_at=row["created_at"],
    )


def save_brief_version(project_id: str, content: str, note: str) -> Optional[BriefVersionRecord]:
    init_db()
    now = _utc_now()
    with _connect() as conn:
        exists = conn.execute("SELECT id FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not exists:
            return None
        row = conn.execute(
            "SELECT COALESCE(MAX(version_number), 0) AS max_ver FROM brief_versions WHERE project_id = ?",
            (project_id,),
        ).fetchone()
        next_ver = int(row["max_ver"]) + 1
        ver_id = insert_returning_id(
            conn,
            """
            INSERT INTO brief_versions (project_id, version_number, content, note, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (project_id, next_ver, content, note or "Manual edit", now),
        )
        conn.execute(
            "UPDATE projects SET updated_at = ? WHERE id = ?",
            (now, project_id),
        )
        conn.commit()

    return BriefVersionRecord(
        id=ver_id,
        project_id=project_id,
        version_number=next_ver,
        content=content,
        note=note or "Manual edit",
        created_at=now,
    )


def delete_project(project_id: str) -> bool:
    """Delete project and cascade delete requirements, decisions, and brief_versions."""
    init_db()
    with _connect() as conn:
        cur = conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        conn.commit()
        return cur.rowcount > 0


def count_child_rows(project_id: str) -> Dict[str, int]:
    """Helper used in tests to confirm cascade deletes removed child rows."""
    init_db()
    with _connect() as conn:
        return {
            table: conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE project_id = ?", (project_id,)
            ).fetchone()[0]
            for table in ("requirements", "decisions", "brief_versions")
        }


def assign_project_client(project_id: str, client_email: str) -> Optional[ProjectDetail]:
    """Share/assign a project with a specific client email so it appears in their Client Portal."""
    init_db()
    norm_email = (client_email or "").strip().lower() or None
    now = _utc_now()
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE projects SET client_email = ?, updated_at = ? WHERE id = ?",
            (norm_email, now, project_id),
        )
        conn.commit()
        if cur.rowcount == 0:
            return None
    return get_project(project_id)


def save_assistant_message(
    user_key: str,
    project_scope: str,
    role: str,
    content: str,
    engine: str = "briefready_local_ai",
    language: str = "en",
    actions: Optional[List[AssistantAction]] = None,
) -> AssistantMessageRecord:
    init_db()
    now = _utc_now()
    actions_list = actions or []
    actions_json = json.dumps([a.model_dump() for a in actions_list])
    with _connect() as conn:
        msg_id = insert_returning_id(
            conn,
            """
            INSERT INTO assistant_messages (
                user_key, project_scope, role, content, engine, language, actions_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (user_key, project_scope, role, content, engine, language, actions_json, now),
        )
        conn.commit()
    return AssistantMessageRecord(
        id=msg_id,
        role=role,  # type: ignore[arg-type]
        content=content,
        engine=engine,
        language=language,
        actions=actions_list,
        created_at=now,
    )


def get_assistant_history(
    user_key: str,
    project_scope: str,
    limit: int = 40,
) -> List[AssistantMessageRecord]:
    init_db()
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT id, role, content, engine, language, actions_json, created_at
            FROM assistant_messages
            WHERE user_key = ? AND project_scope = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (user_key, project_scope, limit),
        ).fetchall()
    rows = list(reversed(rows))
    out: List[AssistantMessageRecord] = []
    for r in rows:
        try:
            raw_actions = json.loads(r["actions_json"] or "[]")
            actions = [AssistantAction.model_validate(a) for a in raw_actions]
        except Exception:
            actions = []
        out.append(
            AssistantMessageRecord(
                id=r["id"],
                role=r["role"],
                content=r["content"],
                engine=r["engine"],
                language=r["language"],
                actions=actions,
                created_at=r["created_at"],
            )
        )
    return out


def clear_assistant_history(user_key: str, project_scope: str) -> int:
    init_db()
    with _connect() as conn:
        cur = conn.execute(
            "DELETE FROM assistant_messages WHERE user_key = ? AND project_scope = ?",
            (user_key, project_scope),
        )
        conn.commit()
        return cur.rowcount
