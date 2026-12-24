"""Secure file upload storage for project documents, deliverables, and chat attachments.

Security controls:
- Strict allowlist of file extensions (.txt, .pdf, .docx, .png, .jpg, .jpeg, .webp, .zip, .csv)
- Size limit (10 MB)
- Random UUID stored filename (never trusts user-supplied path)
- Path-traversal guard on download (`resolve().relative_to(UPLOAD_DIR.resolve())`)
- Records metadata in SQLite `uploaded_files` table
"""

from __future__ import annotations

import os
import re
import uuid
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from services.database import _connect, _utc_now, init_db

MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB
ALLOWED_EXTENSIONS = {".txt", ".pdf", ".docx", ".png", ".jpg", ".jpeg", ".webp", ".zip", ".csv"}
DEFAULT_UPLOAD_DIR = Path(__file__).parent.parent / "uploads"


class UploadError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def get_upload_dir() -> Path:
    env_dir = (os.getenv("BRIEFREADY_UPLOAD_DIR") or "").strip()
    target = Path(env_dir) if env_dir else DEFAULT_UPLOAD_DIR
    target.mkdir(parents=True, exist_ok=True)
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


def save_uploaded_file(
    filename: str,
    content: bytes,
    owner_id: str,
    context_type: str = "project",
    context_id: str = "",
) -> Dict[str, Any]:
    """Validate and persist an uploaded file securely on disk + SQLite metadata."""
    init_db()
    if not content:
        raise UploadError(400, "Uploaded file is empty.")
    if len(content) > MAX_UPLOAD_BYTES:
        raise UploadError(413, "File exceeds maximum allowed size of 10 MB.")

    display_name = _safe_display_name(filename)
    ext = Path(display_name).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        allowed_str = ", ".join(sorted(ALLOWED_EXTENSIONS))
        raise UploadError(400, f"Unsupported file type '{ext}'. Allowed: {allowed_str}")

    _validate_magic_bytes(ext, content)

    file_id = f"fil_{uuid.uuid4().hex[:12]}"
    stored_name = f"{file_id}{ext}"
    upload_dir = get_upload_dir()
    dest = (upload_dir / stored_name).resolve()
    dest.relative_to(upload_dir.resolve())  # guarantees no path traversal
    dest.write_bytes(content)

    now = _utc_now()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO uploaded_files (
                id, owner_id, context_type, context_id, original_name, stored_name,
                file_ext, size_bytes, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (file_id, owner_id, context_type, context_id, display_name, stored_name, ext, len(content), now),
        )
        conn.commit()

    return {
        "id": file_id,
        "original_name": display_name,
        "file_ext": ext,
        "size_bytes": len(content),
        "download_url": f"/api/files/{file_id}",
        "created_at": now,
    }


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

        # Project attachment or deliverable on a marketplace project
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

        # Check if attached as a milestone deliverable the user participates in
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

        # Conversation attachment where user is participant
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

        # Legacy briefready project / workflow attachment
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
    """Return (resolved_path, original_name) or None if missing."""
    init_db()
    with _connect() as conn:
        row = conn.execute(
            "SELECT stored_name, original_name FROM uploaded_files WHERE id = ?",
            (file_id,),
        ).fetchone()
    if not row:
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
