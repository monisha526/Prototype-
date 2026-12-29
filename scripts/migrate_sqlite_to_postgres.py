"""Safe, idempotent SQLite -> PostgreSQL one-time migration CLI for BriefReady.

Safety guarantees:
- NEVER runs automatically at app startup.
- Requires explicit `--confirm-migrate` to write data (use `--dry-run` first to preview).
- Reads target URL from `DATABASE_URL_UNPOOLED` (preferred for migrations) or `DATABASE_URL`
  (never prints or logs URLs, hostnames, usernames, or passwords).
- Initializes PostgreSQL schema safely inside an advisory-locked transaction.
- Copies all 22 tables in strict FK order inside a single transaction (all-or-nothing rollback on error).
- Uses `ON CONFLICT DO NOTHING` so existing production rows, passwords, and admin accounts
  are NEVER overwritten or deleted.
- Resets PostgreSQL BIGSERIAL sequences to `MAX(id)` after copying.
- Prints a complete source-vs-target row count verification report.

Usage:
    python scripts/migrate_sqlite_to_postgres.py --source path/to/briefready.db --dry-run
    python scripts/migrate_sqlite_to_postgres.py --source path/to/briefready.db --confirm-migrate
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services.env_loader import load_project_env  # noqa: E402

load_project_env()

from services.database import (  # noqa: E402
    MIGRATION_TABLE_ORDER,
    SERIAL_ID_TABLES,
    _connect_pg_direct,
    init_postgres_schema,
    normalize_postgres_url,
)


def _resolve_target_dsn() -> str:
    raw = (
        (os.getenv("DATABASE_URL_UNPOOLED") or "").strip()
        or (os.getenv("DATABASE_URL") or "").strip()
        or (os.getenv("POSTGRES_URL") or "").strip()
    )
    if not raw:
        raise SystemExit(
            "ERROR: Set DATABASE_URL_UNPOOLED (preferred) or DATABASE_URL in your environment before migrating."
        )
    return normalize_postgres_url(raw)


def _read_sqlite_counts(conn: sqlite3.Connection) -> Dict[str, int]:
    existing_tables = {
        r[0]
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    counts: Dict[str, int] = {}
    for table in MIGRATION_TABLE_ORDER:
        if table in existing_tables:
            counts[table] = int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
        else:
            counts[table] = 0
    return counts


def _pg_table_columns(pg_conn, table: str) -> List[str]:
    rows = pg_conn.execute(
        """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = ?
        ORDER BY ordinal_position
        """,
        (table,),
    ).fetchall()
    return [r["column_name"] for r in rows]


def _migrate_table(
    sq_conn: sqlite3.Connection,
    pg_conn,
    table: str,
    existing_sqlite_tables: set[str],
) -> Tuple[int, int]:
    if table not in existing_sqlite_tables:
        return 0, 0
    sq_cols = [r[1] for r in sq_conn.execute(f'PRAGMA table_info("{table}")').fetchall()]
    pg_cols = set(_pg_table_columns(pg_conn, table))
    shared_cols = [c for c in sq_cols if c in pg_cols]
    if not shared_cols:
        return 0, 0

    quoted_cols = ", ".join(f'"{c}"' for c in shared_cols)
    placeholders = ", ".join("?" for _ in shared_cols)
    rows = sq_conn.execute(f'SELECT {quoted_cols} FROM "{table}"').fetchall()
    if not rows:
        return 0, 0

    payload = [tuple(r[c] for c in shared_cols) for r in rows]
    insert_sql = (
        f'INSERT INTO "{table}" ({quoted_cols}) VALUES ({placeholders}) '
        "ON CONFLICT DO NOTHING"
    )
    inserted = 0
    for row_vals in payload:
        cur = pg_conn.execute(insert_sql, row_vals)
        if cur.rowcount > 0:
            inserted += cur.rowcount
    return len(payload), inserted


def migrate(source_path: Path, *, dry_run: bool, confirm_migrate: bool, target_dsn: Optional[str] = None) -> Dict[str, Dict[str, int]]:
    if not source_path.exists():
        raise SystemExit(f"ERROR: Source SQLite file not found: {source_path}")
    if not dry_run and not confirm_migrate:
        raise SystemExit(
            "REFUSING TO WRITE: Pass --dry-run to preview counts, or --confirm-migrate to execute."
        )

    sq_conn = sqlite3.connect(str(source_path))
    sq_conn.row_factory = sqlite3.Row
    try:
        existing_sqlite_tables = {
            r[0]
            for r in sq_conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        source_counts = _read_sqlite_counts(sq_conn)
        if dry_run:
            print("=== DRY RUN: SQLite source row counts (no writes performed) ===")
            for table in MIGRATION_TABLE_ORDER:
                print(f"  {table:26s}: {source_counts[table]}")
            return {t: {"source": source_counts[t], "inserted": 0} for t in MIGRATION_TABLE_ORDER}

        dsn = normalize_postgres_url(target_dsn) if target_dsn else _resolve_target_dsn()
        print("Initializing PostgreSQL schema (idempotent, advisory-locked)...")
        init_postgres_schema(dsn)

        report: Dict[str, Dict[str, int]] = {}
        with _connect_pg_direct(dsn) as pg_conn:
            for table in MIGRATION_TABLE_ORDER:
                src_n, ins_n = _migrate_table(sq_conn, pg_conn, table, existing_sqlite_tables)
                tgt_n = int(pg_conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
                report[table] = {"source": src_n, "inserted": ins_n, "target_total": tgt_n}

            # Reset BIGSERIAL sequences so future inserts never collide with migrated IDs
            for table in SERIAL_ID_TABLES:
                pg_conn.execute(
                    f"""
                    SELECT setval(
                        pg_get_serial_sequence('{table}', 'id'),
                        COALESCE((SELECT MAX(id) FROM "{table}"), 1),
                        (SELECT COUNT(*) > 0 FROM "{table}")
                    )
                    """
                )
            pg_conn.commit()

        print("=== MIGRATION COMPLETE (existing rows preserved via ON CONFLICT DO NOTHING) ===")
        for table in MIGRATION_TABLE_ORDER:
            r = report[table]
            print(
                f"  {table:26s}: source={r['source']:5d}  inserted={r['inserted']:5d}  target_total={r['target_total']:5d}"
            )
        return report
    finally:
        sq_conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Safe one-time BriefReady SQLite -> PostgreSQL migration CLI")
    parser.add_argument("--source", required=True, help="Path to source SQLite database file (e.g. backup.db)")
    parser.add_argument("--dry-run", action="store_true", help="Inspect SQLite row counts without writing to PostgreSQL")
    parser.add_argument(
        "--confirm-migrate",
        action="store_true",
        help="Explicit confirmation required to write data to PostgreSQL (never overwrites existing rows)",
    )
    args = parser.parse_args()
    migrate(Path(args.source), dry_run=bool(args.dry_run), confirm_migrate=bool(args.confirm_migrate))


if __name__ == "__main__":
    main()
