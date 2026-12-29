"""Reviews, Ratings, Reports/Disputes, and Admin Moderation/Analytics service."""

from __future__ import annotations

import uuid
from typing import Any, Dict, List

from schemas import UserProfile
from services.database import _connect, _utc_now, init_db
from services.marketplace import MarketplaceError, _notify


def create_review(project_id: str, reviewer: UserProfile, rating: int, comment: str = "") -> Dict[str, Any]:
    init_db()
    if rating < 1 or rating > 5:
        raise MarketplaceError(400, "Rating must be between 1 and 5.")
    with _connect() as conn:
        proj = conn.execute("SELECT * FROM marketplace_projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            raise MarketplaceError(404, "Project not found.")
        if proj["client_id"] == reviewer.id:
            reviewee_id = proj["hired_freelancer_id"]
        elif proj["hired_freelancer_id"] == reviewer.id:
            reviewee_id = proj["client_id"]
        else:
            raise MarketplaceError(403, "Only participants on this project can submit a review.")
        if not reviewee_id:
            raise MarketplaceError(400, "No hired freelancer assigned to review yet.")

        rid = f"rev_{uuid.uuid4().hex[:10]}"
        now = _utc_now()
        row = conn.execute(
            """
            INSERT INTO reviews (id, project_id, reviewer_id, reviewee_id, reviewer_role, rating, comment, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(project_id, reviewer_id) DO NOTHING
            RETURNING id
            """,
            (rid, project_id, reviewer.id, reviewee_id, reviewer.role, int(rating), (comment or "").strip()[:1500], now),
        ).fetchone()
        if not row:
            raise MarketplaceError(409, "You have already reviewed this project.")

        avg_row = conn.execute("SELECT AVG(rating) AS avg_r FROM reviews WHERE reviewee_id = ?", (reviewee_id,)).fetchone()
        if avg_row and avg_row["avg_r"] is not None:
            conn.execute(
                "UPDATE freelancer_profiles SET rating_avg = ? WHERE user_id = ?",
                (round(float(avg_row["avg_r"]), 2), reviewee_id),
            )
        _notify(conn, reviewee_id, "review", f"New {rating}-star review!", f"{reviewer.full_name} reviewed you on {proj['title']}.", "marketplace", project_id)
        conn.commit()
        return dict(conn.execute("SELECT * FROM reviews WHERE id = ?", (rid,)).fetchone())


def list_reviews_for_user(user_id: str) -> List[Dict[str, Any]]:
    init_db()
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT r.*, u.full_name AS reviewer_name, mp.title AS project_title
            FROM reviews r
            JOIN users u ON u.id = r.reviewer_id
            JOIN marketplace_projects mp ON mp.id = r.project_id
            WHERE r.reviewee_id = ?
            ORDER BY r.created_at DESC
            """,
            (user_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def create_report_or_dispute(
    reporter: UserProfile,
    target_type: str,
    target_id: str,
    reason: str,
    description: str = "",
) -> Dict[str, Any]:
    init_db()
    if target_type not in ("project", "user", "message", "milestone"):
        raise MarketplaceError(400, "Invalid report target type.")
    if len((reason or "").strip()) < 3:
        raise MarketplaceError(400, "Please enter a brief reason for the report/dispute.")
    did = f"dsp_{uuid.uuid4().hex[:10]}"
    now = _utc_now()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO reports_disputes (
                id, reporter_id, target_type, target_id, reason, description, status, admin_note, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'open', '', ?, ?)
            """,
            (did, reporter.id, target_type, target_id.strip(), reason.strip()[:160], (description or "").strip()[:2000], now, now),
        )
        conn.commit()
        return dict(conn.execute("SELECT * FROM reports_disputes WHERE id = ?", (did,)).fetchone())


def _require_admin(user: UserProfile) -> None:
    if user.role != "admin":
        raise MarketplaceError(403, "Administrator access required.")


def get_admin_dashboard(user: UserProfile) -> Dict[str, Any]:
    init_db()
    _require_admin(user)
    with _connect() as conn:
        counts = {
            "total_users": conn.execute("SELECT COUNT(*) FROM users").fetchone()[0],
            "clients": conn.execute("SELECT COUNT(*) FROM users WHERE role='client'").fetchone()[0],
            "freelancers": conn.execute("SELECT COUNT(*) FROM users WHERE role IN ('freelancer', 'user')").fetchone()[0],
            "projects_total": conn.execute("SELECT COUNT(*) FROM marketplace_projects").fetchone()[0],
            "projects_open": conn.execute("SELECT COUNT(*) FROM marketplace_projects WHERE status='open'").fetchone()[0],
            "projects_active": conn.execute("SELECT COUNT(*) FROM marketplace_projects WHERE status='in_progress'").fetchone()[0],
            "projects_completed": conn.execute("SELECT COUNT(*) FROM marketplace_projects WHERE status='completed'").fetchone()[0],
            "proposals_total": conn.execute("SELECT COUNT(*) FROM proposals").fetchone()[0],
            "workflows_total": conn.execute("SELECT COUNT(*) FROM client_workflows").fetchone()[0],
            "open_disputes": conn.execute("SELECT COUNT(*) FROM reports_disputes WHERE status IN ('open', 'investigating')").fetchone()[0],
            "total_messages": conn.execute("SELECT COUNT(*) FROM chat_messages").fetchone()[0],
            "total_reviews": conn.execute("SELECT COUNT(*) FROM reviews").fetchone()[0],
        }
        users = [
            dict(r)
            for r in conn.execute(
                "SELECT id, email, full_name, role, COALESCE(is_suspended, 0) AS is_suspended, created_at FROM users ORDER BY created_at DESC"
            ).fetchall()
        ]
        projects = [
            dict(r)
            for r in conn.execute(
                """
                SELECT mp.id, mp.title, mp.category, mp.status, mp.budget_min, mp.budget_max, mp.currency, mp.created_at,
                       u.full_name AS client_name
                FROM marketplace_projects mp
                JOIN users u ON u.id = mp.client_id
                ORDER BY mp.updated_at DESC
                """
            ).fetchall()
        ]
        disputes = [
            dict(r)
            for r in conn.execute(
                """
                SELECT d.*, u.full_name AS reporter_name, u.email AS reporter_email
                FROM reports_disputes d
                JOIN users u ON u.id = d.reporter_id
                ORDER BY CASE d.status WHEN 'open' THEN 0 WHEN 'investigating' THEN 1 ELSE 2 END, d.updated_at DESC
                """
            ).fetchall()
        ]
        recent_activity = [
            dict(r)
            for r in conn.execute(
                """
                SELECT 'workflow' AS kind, project_name AS title, status, updated_at AS at FROM client_workflows
                UNION ALL
                SELECT 'project' AS kind, title, status, updated_at AS at FROM marketplace_projects
                ORDER BY at DESC LIMIT 12
                """
            ).fetchall()
        ]
    return {
        "analytics": counts,
        "users": users,
        "projects": projects,
        "disputes": disputes,
        "recent_activity": recent_activity,
    }


def admin_toggle_user_suspension(admin: UserProfile, target_user_id: str, suspend: bool) -> Dict[str, Any]:
    init_db()
    _require_admin(admin)
    if target_user_id == admin.id:
        raise MarketplaceError(400, "Admin cannot suspend their own account.")
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE users SET is_suspended = ? WHERE id = ?",
            (1 if suspend else 0, target_user_id),
        )
        if cur.rowcount == 0:
            raise MarketplaceError(404, "User not found.")
        if suspend:
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (target_user_id,))
        conn.commit()
        return dict(conn.execute("SELECT id, email, full_name, role, COALESCE(is_suspended, 0) AS is_suspended FROM users WHERE id = ?", (target_user_id,)).fetchone())


def admin_update_dispute(admin: UserProfile, dispute_id: str, status: str, admin_note: str = "") -> Dict[str, Any]:
    init_db()
    _require_admin(admin)
    if status not in ("open", "investigating", "resolved", "dismissed"):
        raise MarketplaceError(400, "Invalid dispute status.")
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE reports_disputes SET status = ?, admin_note = ?, updated_at = ? WHERE id = ?",
            (status, (admin_note or "").strip(), _utc_now(), dispute_id),
        )
        if cur.rowcount == 0:
            raise MarketplaceError(404, "Report/dispute not found.")
        conn.commit()
        return dict(conn.execute("SELECT * FROM reports_disputes WHERE id = ?", (dispute_id,)).fetchone())


def admin_delete_project(admin: UserProfile, project_id: str) -> bool:
    init_db()
    _require_admin(admin)
    with _connect() as conn:
        cur = conn.execute("DELETE FROM marketplace_projects WHERE id = ?", (project_id,))
        conn.commit()
        return cur.rowcount > 0
