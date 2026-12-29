"""Real-time messaging service (SQLite persistence + WebSocket ConnectionManager + notifications)."""

from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional, Set

from fastapi import WebSocket

from schemas import UserProfile
from services.database import _connect, _utc_now, init_db, insert_returning_id
from services.marketplace import MarketplaceError, _notify


class ChatConnectionManager:
    """In-memory WebSocket hub per conversation_id (safe for single-process local dev)."""

    def __init__(self) -> None:
        self._rooms: Dict[str, Set[WebSocket]] = {}

    async def connect(self, conversation_id: str, ws: WebSocket) -> None:
        await ws.accept()
        self._rooms.setdefault(conversation_id, set()).add(ws)

    def disconnect(self, conversation_id: str, ws: WebSocket) -> None:
        room = self._rooms.get(conversation_id)
        if room:
            room.discard(ws)
            if not room:
                self._rooms.pop(conversation_id, None)

    async def broadcast(self, conversation_id: str, payload: Dict[str, Any]) -> None:
        dead: List[WebSocket] = []
        for ws in list(self._rooms.get(conversation_id, set())):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(conversation_id, ws)


ws_manager = ChatConnectionManager()


def get_or_create_conversation(
    user: UserProfile,
    other_user_id: str,
    project_id: Optional[str] = None,
) -> Dict[str, Any]:
    init_db()
    if other_user_id == user.id:
        raise MarketplaceError(400, "Cannot start a conversation with yourself.")
    with _connect() as conn:
        other = conn.execute("SELECT id, role, full_name FROM users WHERE id = ?", (other_user_id,)).fetchone()
        if not other:
            raise MarketplaceError(404, "Target user not found.")
        if user.role in ("client", "project_owner"):
            client_id, freelancer_id = user.id, other["id"]
        else:
            client_id, freelancer_id = other["id"], user.id

        proj_key = (project_id or "").strip() or None
        if proj_key:
            proj = conn.execute(
                "SELECT client_id, hired_freelancer_id, status FROM marketplace_projects WHERE id = ?",
                (proj_key,),
            ).fetchone()
            if not proj:
                raise MarketplaceError(404, "Project not found.")
            if user.role != "admin":
                is_proj_client = proj["client_id"] == user.id
                is_hired = proj["hired_freelancer_id"] == user.id
                has_proposal = conn.execute(
                    "SELECT id FROM proposals WHERE project_id = ? AND freelancer_id = ?",
                    (proj_key, user.id),
                ).fetchone()
                if not (is_proj_client or is_hired or has_proposal):
                    raise MarketplaceError(403, "You can only start a conversation on a project you participate in.")
                if is_proj_client:
                    other_valid = proj["hired_freelancer_id"] == other["id"] or conn.execute(
                        "SELECT id FROM proposals WHERE project_id = ? AND freelancer_id = ?",
                        (proj_key, other["id"]),
                    ).fetchone()
                    if not other_valid:
                        raise MarketplaceError(403, "That user is not a participant on this project.")
                else:
                    if other["id"] != proj["client_id"]:
                        raise MarketplaceError(403, "Freelancers can only message the project client.")

        existing = conn.execute(
            "SELECT * FROM conversations WHERE COALESCE(project_id, '') = COALESCE(?, '') AND client_id = ? AND freelancer_id = ?",
            (proj_key, client_id, freelancer_id),
        ).fetchone()
        if existing:
            return dict(existing)

        cid = f"cnv_{uuid.uuid4().hex[:10]}"
        now = _utc_now()
        conn.execute(
            "INSERT INTO conversations (id, project_id, client_id, freelancer_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (cid, proj_key, client_id, freelancer_id, now, now),
        )
        conn.commit()
        return dict(conn.execute("SELECT * FROM conversations WHERE id = ?", (cid,)).fetchone())


def list_conversations_for_user(user: UserProfile) -> List[Dict[str, Any]]:
    init_db()
    with _connect() as conn:
        if user.role == "admin":
            rows = conn.execute(
                """
                SELECT c.*,
                       uc.full_name AS client_name,
                       uf.full_name AS freelancer_name,
                       mp.title AS project_title,
                       (SELECT body FROM chat_messages m WHERE m.conversation_id = c.id ORDER BY m.id DESC LIMIT 1) AS last_message,
                       (SELECT created_at FROM chat_messages m WHERE m.conversation_id = c.id ORDER BY m.id DESC LIMIT 1) AS last_message_at,
                       (SELECT COUNT(*) FROM chat_messages m WHERE m.conversation_id = c.id AND m.sender_id != ? AND m.is_read = 0) AS unread_count
                FROM conversations c
                JOIN users uc ON uc.id = c.client_id
                JOIN users uf ON uf.id = c.freelancer_id
                LEFT JOIN marketplace_projects mp ON mp.id = c.project_id
                ORDER BY c.updated_at DESC
                """,
                (user.id,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT c.*,
                       uc.full_name AS client_name,
                       uf.full_name AS freelancer_name,
                       mp.title AS project_title,
                       (SELECT body FROM chat_messages m WHERE m.conversation_id = c.id ORDER BY m.id DESC LIMIT 1) AS last_message,
                       (SELECT created_at FROM chat_messages m WHERE m.conversation_id = c.id ORDER BY m.id DESC LIMIT 1) AS last_message_at,
                       (SELECT COUNT(*) FROM chat_messages m WHERE m.conversation_id = c.id AND m.sender_id != ? AND m.is_read = 0) AS unread_count
                FROM conversations c
                JOIN users uc ON uc.id = c.client_id
                JOIN users uf ON uf.id = c.freelancer_id
                LEFT JOIN marketplace_projects mp ON mp.id = c.project_id
                WHERE c.client_id = ? OR c.freelancer_id = ?
                ORDER BY c.updated_at DESC
                """,
                (user.id, user.id, user.id),
            ).fetchall()
    return [dict(r) for r in rows]


def can_access_conversation(conversation_id: str, user: UserProfile) -> bool:
    init_db()
    with _connect() as conn:
        row = conn.execute("SELECT client_id, freelancer_id FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
        if not row:
            return False
        return user.role == "admin" or row["client_id"] == user.id or row["freelancer_id"] == user.id


def get_messages(conversation_id: str, user: UserProfile, mark_read: bool = True) -> List[Dict[str, Any]]:
    init_db()
    if not can_access_conversation(conversation_id, user):
        raise MarketplaceError(403, "You do not have access to this conversation.")
    with _connect() as conn:
        if mark_read:
            conn.execute(
                "UPDATE chat_messages SET is_read = 1 WHERE conversation_id = ? AND sender_id != ?",
                (conversation_id, user.id),
            )
            conn.commit()
        rows = conn.execute(
            """
            SELECT m.*, u.full_name AS sender_name, u.role AS sender_role
            FROM chat_messages m
            JOIN users u ON u.id = m.sender_id
            WHERE m.conversation_id = ?
            ORDER BY m.id ASC
            """,
            (conversation_id,),
        ).fetchall()
    return [
        {
            **dict(r),
            "attachment_url": f"/api/files/{r['attachment_file_id']}" if r["attachment_file_id"] else None,
        }
        for r in rows
    ]


def save_message(
    conversation_id: str,
    sender: UserProfile,
    body: str,
    attachment_file_id: Optional[str] = None,
    attachment_name: Optional[str] = None,
) -> Dict[str, Any]:
    init_db()
    if not can_access_conversation(conversation_id, sender):
        raise MarketplaceError(403, "You do not have access to this conversation.")
    clean = (body or "").strip()
    clean_file_id = (attachment_file_id or "").strip() or None
    if not clean and not clean_file_id:
        raise MarketplaceError(400, "Message body or attachment is required.")

    # Verify sender may actually access the file they are attaching (prevents spoofing others' private files!)
    safe_att_name = (attachment_name or "").strip()[:120] or None
    if clean_file_id:
        from services.uploads import can_access_file, get_file_record

        if not can_access_file(clean_file_id, sender):
            raise MarketplaceError(403, "You do not have permission to attach this file.")
        rec = get_file_record(clean_file_id)
        if not rec:
            raise MarketplaceError(404, "Attachment file not found.")
        safe_att_name = rec["original_name"]

    now = _utc_now()
    with _connect() as conn:
        conv = conn.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
        if not conv:
            raise MarketplaceError(404, "Conversation not found.")
        msg_id = insert_returning_id(
            conn,
            """
            INSERT INTO chat_messages (
                conversation_id, sender_id, body, attachment_file_id, attachment_name, is_read, created_at
            ) VALUES (?, ?, ?, ?, ?, 0, ?)
            """,
            (conversation_id, sender.id, clean, clean_file_id, safe_att_name, now),
        )
        conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now, conversation_id))
        recipient = conv["freelancer_id"] if sender.id == conv["client_id"] else conv["client_id"]
        _notify(
            conn,
            recipient,
            "message",
            f"New message from {sender.full_name}",
            (clean[:100] or f"Sent attachment: {safe_att_name}"),
            "messages",
            conversation_id,
        )
        conn.commit()
    return {
        "id": msg_id,
        "conversation_id": conversation_id,
        "sender_id": sender.id,
        "sender_name": sender.full_name,
        "sender_role": sender.role,
        "body": clean,
        "attachment_file_id": clean_file_id,
        "attachment_name": safe_att_name,
        "attachment_url": f"/api/files/{clean_file_id}" if clean_file_id else None,
        "is_read": 0,
        "created_at": now,
    }


def list_platform_notifications(user: UserProfile) -> Dict[str, Any]:
    init_db()
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM platform_notifications WHERE user_id = ? ORDER BY id DESC LIMIT 40",
            (user.id,),
        ).fetchall()
    notifs = [dict(r) for r in rows]
    unread = sum(1 for n in notifs if not n["is_read"])
    return {"notifications": notifs, "unread_count": unread}


def mark_platform_notifications_read(user: UserProfile) -> int:
    init_db()
    with _connect() as conn:
        cur = conn.execute("UPDATE platform_notifications SET is_read = 1 WHERE user_id = ?", (user.id,))
        conn.commit()
        return cur.rowcount
