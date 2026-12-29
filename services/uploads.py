"""Secure, persistent file upload storage for project documents, deliverables, and chat attachments.

Supported storage backends (auto-selected safely for local dev & Vercel serverless):
- `vercel_blob` : Persistent external Vercel Blob storage (when `BLOB_READ_WRITE_TOKEN` is set).
                  Downloads are proxied through `/api/files/{file_id}` behind auth checks.
- `postgres`    : Persistent ACID binary storage in PostgreSQL `uploaded_file_blobs` table
                  (auto-selected when running on Neon PostgreSQL without `BLOB_READ_WRITE_TOKEN`).
                  Metadata and file bytes commit atomically in a single transaction.
- `local`       : Local disk directory (`BRIEFREADY_UPLOAD_DIR` or `./uploads`) for local dev & tests.
                  Refused automatically on Vercel unless explicitly overridden outside read-only paths.

Security controls:
- Strict allowlist of file extensions (.txt, .pdf, .docx, .png, .jpg, .jpeg, .webp, .zip, .csv)
- Size limit (default 10 MB; override via `BRIEFREADY_MAX_UPLOAD_BYTES`)
- Magic-byte validation for binary formats
- Random UUID stored filename (never trusts user-supplied path)
- Path-traversal guard on local disk (`resolve().relative_to(upload_dir.resolve())`)
- Never exposes credentials, tokens, stack traces, or filesystem paths to clients
"""

from __future__ import annotations

import logging
import os
import re
import uuid
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import quote

import httpx

from services.database import _connect, _utc_now, get_db_backend, init_db

logger = logging.getLogger(__name__)

DEFAULT_MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB
ALLOWED_EXTENSIONS = {".txt", ".pdf", ".docx", ".png", ".jpg", ".jpeg", ".webp", ".zip", ".csv"}
DEFAULT_UPLOAD_DIR = Path(__file__).parent.parent / "uploads"
VERCEL_BLOB_API_BASE = "https://blob.vercel-storage.com"
VERCEL_BLOB_API_VERSION = "7"

_MIME_TYPES = {
    ".txt": "text/plain; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".zip": "application/zip",
}


class UploadError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def get_max_upload_bytes() -> int:
    raw = (os.getenv("BRIEFREADY_MAX_UPLOAD_BYTES") or "").strip()
    if not raw:
        return DEFAULT_MAX_UPLOAD_BYTES
    try:
        return max(1024, int(raw))
    except ValueError:
        return DEFAULT_MAX_UPLOAD_BYTES


MAX_UPLOAD_BYTES = DEFAULT_MAX_UPLOAD_BYTES


def guess_content_type(ext: str) -> str:
    return _MIME_TYPES.get((ext or "").lower(), "application/octet-stream")


def _is_vercel_runtime() -> bool:
    return bool((os.getenv("VERCEL") or "").strip() or (os.getenv("VERCEL_ENV") or "").strip())


def _is_production_env() -> bool:
    return (os.getenv("BRIEFREADY_ENV") or "").strip().lower() == "production"


def _get_blob_token() -> str:
    return (os.getenv("BLOB_READ_WRITE_TOKEN") or "").strip()


def get_storage_backend() -> str:
    """Resolve the active file storage backend without falling back to ephemeral /tmp on Vercel."""
    forced = (os.getenv("BRIEFREADY_STORAGE_BACKEND") or "").strip().lower()
    if forced:
        if forced not in ("local", "postgres", "vercel_blob"):
            raise UploadError(
                503,
                "File storage backend configuration is invalid on this server.",
            )
        if forced == "vercel_blob" and not _get_blob_token():
            raise UploadError(
                503,
                "Persistent file storage is not configured. Missing BLOB_READ_WRITE_TOKEN.",
            )
        if forced == "postgres" and get_db_backend() != "postgresql":
            raise UploadError(
                503,
                "Persistent PostgreSQL file storage is selected, but DATABASE_URL is not configured.",
            )
        if forced == "local" and _is_vercel_runtime():
            raise UploadError(
                503,
                "Local filesystem storage is unavailable on Vercel serverless. Configure BLOB_READ_WRITE_TOKEN or DATABASE_URL.",
            )
        return forced

    if _get_blob_token():
        return "vercel_blob"
    if get_db_backend() == "postgresql":
        return "postgres"
    if _is_vercel_runtime():
        raise UploadError(
            503,
            "Persistent file storage is not configured on this server. Configure BLOB_READ_WRITE_TOKEN or DATABASE_URL.",
        )
    if _is_production_env() and not (os.getenv("BRIEFREADY_UPLOAD_DIR") or "").strip():
        raise UploadError(
            503,
            "Persistent file storage is not configured for production. Configure BLOB_READ_WRITE_TOKEN, DATABASE_URL, or BRIEFREADY_UPLOAD_DIR.",
        )
    return "local"


def get_storage_info() -> Dict[str, Any]:
    """Return non-secret storage diagnostics for /api/health."""
    try:
        backend = get_storage_backend()
        return {"storage_backend": backend, "storage_configured": True}
    except UploadError:
        return {"storage_backend": "unconfigured", "storage_configured": False}


def get_upload_dir() -> Path:
    """Return and ensure the local upload directory (local backend only)."""
    env_dir = (os.getenv("BRIEFREADY_UPLOAD_DIR") or "").strip()
    target = Path(env_dir) if env_dir else DEFAULT_UPLOAD_DIR
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.exception("Failed to create upload directory (%s)", type(exc).__name__)
        raise UploadError(
            503,
            "File storage directory is not writable on this server.",
        ) from exc
    return target


def _safe_display_name(raw_name: str) -> str:
    base = Path(raw_name or "file").name
    clean = re.sub(r"[^A-Za-z0-9._\- ]+", "_", base).strip()
    return clean[:120] or "attachment"


def _validate_magic_bytes(ext: str, content: bytes) -> None:
    if ext == ".pdf" and not content.startswith(b"%PDF"):
        raise UploadError(400, "Invalid PDF file signature.")
    if ext in (".docx", ".zip") and not content.startswith(b"PK"):
        raise UploadError(400, f"Invalid {ext.upper()} archive signature.")
    if ext == ".png" and not content.startswith(b"\x89PNG"):
        raise UploadError(400, "Invalid PNG image signature.")
    if ext in (".jpg", ".jpeg") and not content.startswith(b"\xff\xd8"):
        raise UploadError(400, "Invalid JPEG image signature.")


# ---------- Vercel Blob REST Helpers (zero extra SDK dependency) ----------

def _put_vercel_blob(stored_name: str, content: bytes, content_type: str) -> str:
    token = _get_blob_token()
    if not token:
        raise UploadError(503, "Persistent file storage is not configured. Missing BLOB_READ_WRITE_TOKEN.")
    pathname = quote(f"briefready/{stored_name}", safe="/")
    url = f"{VERCEL_BLOB_API_BASE}/{pathname}"
    headers = {
        "authorization": f"Bearer {token}",
        "x-api-version": VERCEL_BLOB_API_VERSION,
        "x-content-type": content_type,
        "x-add-random-suffix": "1",
    }
    try:
        with httpx.Client(timeout=30.0) as client:
            resp = client.put(url, content=content, headers=headers)
    except httpx.HTTPError as exc:
        logger.exception("Vercel Blob upload network error (%s)", type(exc).__name__)
        raise UploadError(502, "Failed to upload file to external storage. Please try again.") from exc
    if resp.status_code >= 400:
        logger.error("Vercel Blob upload failed with HTTP %s", resp.status_code)
        raise UploadError(502, "External file storage rejected the upload.")
    try:
        blob_url = str(resp.json().get("url") or "").strip()
    except Exception as exc:
        raise UploadError(502, "External file storage returned an unexpected response.") from exc
    if not blob_url:
        raise UploadError(502, "External file storage did not return a file location.")
    return blob_url


def _get_vercel_blob(blob_url: str) -> bytes:
    token = _get_blob_token()
    headers = {"authorization": f"Bearer {token}"} if token else {}
    try:
        with httpx.Client(timeout=30.0, follow_redirects=True) as client:
            resp = client.get(blob_url, headers=headers)
    except httpx.HTTPError as exc:
        logger.exception("Vercel Blob download network error (%s)", type(exc).__name__)
        raise UploadError(502, "Failed to retrieve file from external storage.") from exc
    if resp.status_code == 404:
        raise UploadError(404, "File not found in external storage.")
    if resp.status_code >= 400:
        logger.error("Vercel Blob download failed with HTTP %s", resp.status_code)
        raise UploadError(502, "Failed to retrieve file from external storage.")
    return resp.content


def _delete_vercel_blob_quiet(blob_url: str) -> None:
    token = _get_blob_token()
    if not token or not blob_url:
        return
    try:
        with httpx.Client(timeout=10.0) as client:
            client.post(
                f"{VERCEL_BLOB_API_BASE}/delete",
                json={"urls": [blob_url]},
                headers={
                    "authorization": f"Bearer {token}",
                    "x-api-version": VERCEL_BLOB_API_VERSION,
                },
            )
    except Exception:
        logger.warning("Best-effort cleanup failed for Vercel Blob object.")


# ---------- Local Disk Helpers ----------

def _write_local_file(stored_name: str, content: bytes) -> Path:
    upload_dir = get_upload_dir()
    dest = (upload_dir / stored_name).resolve()
    try:
        dest.relative_to(upload_dir.resolve())
    except ValueError as exc:
        raise UploadError(400, "Invalid upload filename.") from exc
    try:
        dest.write_bytes(content)
    except OSError as exc:
        logger.exception("Failed to write uploaded file to disk (%s)", type(exc).__name__)
        raise UploadError(503, "File storage is not writable on this server.") from exc
    return dest


def _delete_local_file_quiet(stored_name: str) -> None:
    if not stored_name:
        return
    try:
        upload_dir = get_upload_dir().resolve()
        target = (upload_dir / stored_name).resolve()
        target.relative_to(upload_dir)
        if target.exists():
            target.unlink()
    except Exception:
        logger.warning("Best-effort cleanup failed for local upload object.")


# ---------- Public Upload / Download / Delete API ----------

def save_uploaded_file(
    filename: str,
    content: bytes,
    owner_id: str,
    context_type: str = "project",
    context_id: str = "",
) -> Dict[str, Any]:
    """Validate and persist an uploaded file securely via the configured storage backend."""
    init_db()
    if not content:
        raise UploadError(400, "Uploaded file is empty.")
    max_bytes = get_max_upload_bytes()
    if len(content) > max_bytes:
        mb = max_bytes / (1024 * 1024)
        raise UploadError(413, f"File exceeds maximum allowed size of {mb:g} MB.")

    display_name = _safe_display_name(filename)
    ext = Path(display_name).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        allowed_str = ", ".join(sorted(ALLOWED_EXTENSIONS))
        raise UploadError(400, f"Unsupported file type '{ext}'. Allowed: {allowed_str}")

    _validate_magic_bytes(ext, content)

    backend = get_storage_backend()
    file_id = f"fil_{uuid.uuid4().hex[:12]}"
    stored_name = f"{file_id}{ext}"
    content_type = guess_content_type(ext)
    now = _utc_now()

    if backend == "postgres":
        try:
            with _connect() as conn:
                conn.execute(
                    """
                    INSERT INTO uploaded_files (
                        id, owner_id, context_type, context_id, original_name, stored_name,
                        file_ext, size_bytes, storage_backend, storage_key, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'postgres', ?, ?)
                    """,
                    (file_id, owner_id, context_type, context_id, display_name, stored_name, ext, len(content), file_id, now),
                )
                conn.execute(
                    """
                    INSERT INTO uploaded_file_blobs (file_id, content_type, data, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (file_id, content_type, content, now),
                )
                conn.commit()
        except UploadError:
            raise
        except Exception as exc:
            logger.exception("Failed to save uploaded file in PostgreSQL (%s)", type(exc).__name__)
            raise UploadError(500, "Failed to persist uploaded file.") from exc
    elif backend == "vercel_blob":
        blob_url = _put_vercel_blob(stored_name, content, content_type)
        try:
            with _connect() as conn:
                conn.execute(
                    """
                    INSERT INTO uploaded_files (
                        id, owner_id, context_type, context_id, original_name, stored_name,
                        file_ext, size_bytes, storage_backend, storage_key, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'vercel_blob', ?, ?)
                    """,
                    (file_id, owner_id, context_type, context_id, display_name, stored_name, ext, len(content), blob_url, now),
                )
                conn.commit()
        except Exception as exc:
            _delete_vercel_blob_quiet(blob_url)
            logger.exception("Failed to record Vercel Blob upload metadata (%s)", type(exc).__name__)
            raise UploadError(500, "Failed to save uploaded file metadata.") from exc
    else:
        _write_local_file(stored_name, content)
        try:
            with _connect() as conn:
                conn.execute(
                    """
                    INSERT INTO uploaded_files (
                        id, owner_id, context_type, context_id, original_name, stored_name,
                        file_ext, size_bytes, storage_backend, storage_key, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'local', ?, ?)
                    """,
                    (file_id, owner_id, context_type, context_id, display_name, stored_name, ext, len(content), stored_name, now),
                )
                conn.commit()
        except Exception as exc:
            _delete_local_file_quiet(stored_name)
            logger.exception("Failed to record local upload metadata (%s)", type(exc).__name__)
            raise UploadError(500, "Failed to save uploaded file metadata.") from exc

    return {
        "id": file_id,
        "original_name": display_name,
        "file_ext": ext,
        "size_bytes": len(content),
        "download_url": f"/api/files/{file_id}",
        "created_at": now,
    }


def delete_uploaded_file(file_id: str) -> None:
    """Best-effort cleanup of an uploaded file record and its stored payload."""
    if not file_id:
        return
    try:
        init_db()
        with _connect() as conn:
            row = conn.execute(
                "SELECT stored_name, COALESCE(storage_backend, 'local') AS storage_backend, storage_key FROM uploaded_files WHERE id = ?",
                (file_id,),
            ).fetchone()
            if not row:
                return
            conn.execute("DELETE FROM uploaded_files WHERE id = ?", (file_id,))
            conn.commit()
        backend = (row["storage_backend"] or "local").lower()
        if backend == "vercel_blob" and row["storage_key"]:
            _delete_vercel_blob_quiet(row["storage_key"])
        elif backend == "local":
            _delete_local_file_quiet(row["stored_name"])
    except Exception:
        logger.warning("Best-effort cleanup failed for uploaded file %s.", file_id)


def get_file_record(file_id: str) -> Optional[Dict[str, Any]]:
    init_db()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM uploaded_files WHERE id = ?", (file_id,)).fetchone()
    return dict(row) if row else None


def can_access_file(file_id: str, user) -> bool:
    """Authorize download/attach strictly for uploader, assigned/hired participant, or admin."""
    if not user or not file_id:
        return False
    if user.role == "admin":
        return True
    init_db()
    with _connect() as conn:
        f = conn.execute("SELECT * FROM uploaded_files WHERE id = ?", (file_id,)).fetchone()
        if not f:
            return False
        if f["owner_id"] == user.id:
            return True

        ctx_type = (f["context_type"] or "").lower()
        ctx_id = (f["context_id"] or "").strip()

        if ctx_type in ("project", "marketplace", "milestone") and ctx_id:
            mp = conn.execute(
                "SELECT client_id, hired_freelancer_id FROM marketplace_projects WHERE id = ?",
                (ctx_id,),
            ).fetchone()
            if mp and (mp["client_id"] == user.id or mp["hired_freelancer_id"] == user.id):
                return True
            if ctx_type == "milestone":
                ms = conn.execute(
                    """
                    SELECT mp.client_id, mp.hired_freelancer_id
                    FROM milestones m JOIN marketplace_projects mp ON mp.id = m.project_id
                    WHERE m.id = ?
                    """,
                    (ctx_id,),
                ).fetchone()
                if ms and (ms["client_id"] == user.id or ms["hired_freelancer_id"] == user.id):
                    return True

        ms_ref = conn.execute(
            """
            SELECT mp.client_id, mp.hired_freelancer_id
            FROM milestones m JOIN marketplace_projects mp ON mp.id = m.project_id
            WHERE m.deliverable_file_id = ?
            """,
            (file_id,),
        ).fetchall()
        for ms in ms_ref:
            if ms["client_id"] == user.id or ms["hired_freelancer_id"] == user.id:
                return True

        if ctx_type in ("conversation", "chat", "message") and ctx_id:
            conv = conn.execute(
                "SELECT client_id, freelancer_id FROM conversations WHERE id = ?",
                (ctx_id,),
            ).fetchone()
            if conv and (conv["client_id"] == user.id or conv["freelancer_id"] == user.id):
                return True

        msg_refs = conn.execute(
            """
            SELECT c.client_id, c.freelancer_id
            FROM chat_messages m JOIN conversations c ON c.id = m.conversation_id
            WHERE m.attachment_file_id = ?
            """,
            (file_id,),
        ).fetchall()
        for c in msg_refs:
            if c["client_id"] == user.id or c["freelancer_id"] == user.id:
                return True

        if ctx_type == "workflow" and ctx_id:
            wf = conn.execute(
                "SELECT client_id, client_email, freelancer_email FROM client_workflows WHERE id = ?",
                (ctx_id,),
            ).fetchone()
            if wf:
                if wf["client_id"] == user.id or (wf["client_email"] or "").lower() == user.email.lower():
                    return True
                if (wf["freelancer_email"] or "").lower() == user.email.lower():
                    return True

        return False


def can_upload_to_context(context_type: str, context_id: str, user) -> bool:
    """Ensure users cannot attach uploads to another person's project, conversation, or workflow."""
    if not user:
        return False
    if user.role == "admin" or not context_id:
        return True
    ctx_type = (context_type or "").lower()
    init_db()
    with _connect() as conn:
        if ctx_type in ("project", "marketplace"):
            mp = conn.execute(
                "SELECT client_id, hired_freelancer_id FROM marketplace_projects WHERE id = ?",
                (context_id,),
            ).fetchone()
            if not mp:
                return False
            return mp["client_id"] == user.id or mp["hired_freelancer_id"] == user.id
        if ctx_type == "milestone":
            ms = conn.execute(
                """
                SELECT mp.client_id, mp.hired_freelancer_id
                FROM milestones m JOIN marketplace_projects mp ON mp.id = m.project_id
                WHERE m.id = ?
                """,
                (context_id,),
            ).fetchone()
            if not ms:
                return False
            return ms["client_id"] == user.id or ms["hired_freelancer_id"] == user.id
        if ctx_type in ("conversation", "chat", "message"):
            c = conn.execute(
                "SELECT client_id, freelancer_id FROM conversations WHERE id = ?",
                (context_id,),
            ).fetchone()
            if not c:
                return False
            return c["client_id"] == user.id or c["freelancer_id"] == user.id
        if ctx_type == "workflow":
            wf = conn.execute(
                "SELECT client_id, client_email, freelancer_email FROM client_workflows WHERE id = ?",
                (context_id,),
            ).fetchone()
            if not wf:
                return False
            return (
                wf["client_id"] == user.id
                or (wf["client_email"] or "").lower() == user.email.lower()
                or (wf["freelancer_email"] or "").lower() == user.email.lower()
            )
    return False


def resolve_uploaded_file(file_id: str) -> Optional[Tuple[Path, str]]:
    """Return (resolved_path, original_name) for local-disk uploads, or None if missing/non-local."""
    init_db()
    with _connect() as conn:
        row = conn.execute(
            "SELECT stored_name, original_name, COALESCE(storage_backend, 'local') AS storage_backend FROM uploaded_files WHERE id = ?",
            (file_id,),
        ).fetchone()
    if not row or (row["storage_backend"] or "local").lower() != "local":
        return None
    upload_dir = get_upload_dir().resolve()
    target = (upload_dir / row["stored_name"]).resolve()
    try:
        target.relative_to(upload_dir)
    except ValueError:
        return None
    if not target.exists():
        return None
    return target, row["original_name"]


def read_uploaded_file(file_id: str) -> Optional[Tuple[bytes, str, str]]:
    """Return (bytes, original_name, content_type) across all backends, or None if missing."""
    init_db()
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT stored_name, original_name, file_ext,
                   COALESCE(storage_backend, 'local') AS storage_backend,
                   storage_key
            FROM uploaded_files
            WHERE id = ?
            """,
            (file_id,),
        ).fetchone()
        if not row:
            return None
        backend = (row["storage_backend"] or "local").lower()
        orig_name = row["original_name"]
        content_type = guess_content_type(row["file_ext"])

        if backend == "postgres":
            blob_row = conn.execute(
                "SELECT data, content_type FROM uploaded_file_blobs WHERE file_id = ?",
                (file_id,),
            ).fetchone()
            if not blob_row:
                return None
            raw = blob_row["data"]
            return bytes(raw), orig_name, blob_row["content_type"] or content_type

    if backend == "vercel_blob":
        blob_url = (row["storage_key"] or "").strip()
        if not blob_url:
            return None
        return _get_vercel_blob(blob_url), orig_name, content_type

    # Default / legacy local disk backend
    found = resolve_uploaded_file(file_id)
    if not found:
        return None
    path, name = found
    try:
        return path.read_bytes(), name, content_type
    except OSError as exc:
        logger.exception("Failed to read local uploaded file (%s)", type(exc).__name__)
        raise UploadError(500, "Failed to read stored file.") from exc
