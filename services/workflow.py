"""Client <-> Freelancer Draft, Split, Review, Q&A, Re-Split & Approval Workflow.

Implements the complete end-to-end loop on top of BriefReady's analyzer:
1. Client logs in and saves project details as a private Draft (`draft`).
2. Client submits Draft -> analyzer splits into Confirmed vs Unconfirmed (`awaiting_freelancer`).
3. Freelancer reviews split, adds suggestion/opinion + questions for Unconfirmed items -> sends to Client (`questions_sent`).
4. Client replies to Unconfirmed questions -> system re-splits replies + original brief into updated
   Confirmed & Unconfirmed items (`awaiting_approval`) and alerts the User/Freelancer.
5. User/Freelancer explicitly reviews & approves the final split -> generates & delivers the final
   response back to BOTH User (Freelancer) and Client notifications/inboxes (`approved`).
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any, Dict, List, Optional, Tuple

from schemas import (
    ApprovalItemOverride,
    ClientAnswerEntry,
    FreelancerItemFeedback,
    UserProfile,
    WorkflowDashboardResponse,
    WorkflowNotificationRecord,
    WorkflowRecord,
    WorkflowSplitItem,
)
from services.analyzer import AnalysisInputError, analyze_brief
from services.database import _connect, _utc_now, init_db


class WorkflowError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


_VAGUE_ANSWERS = (
    "tbd", "later", "not sure", "dont know", "don't know", "maybe", "will tell",
    "decide later", "unsure", "unknown", "none", "na", "n/a", "skip", "terila",
    "therila", "aprm solren", "later solren", "தெரியாது", "பிறகு",
)


def _is_answer_confirmed(answer: str) -> bool:
    """Determine if a client's answer clearly resolves an unconfirmed item."""
    clean = re.sub(r"\s+", " ", (answer or "").strip())
    if len(clean) < 3:
        return False
    low = clean.lower().strip(" .!?")
    if low in _VAGUE_ANSWERS:
        return False
    if any(low == v or low.startswith(v + " ") and len(clean) < 22 for v in _VAGUE_ANSWERS):
        return False
    return True


def _add_notification(
    conn,
    workflow_id: str,
    recipient_role: str,
    recipient_email: str,
    title: str,
    message: str,
) -> None:
    conn.execute(
        """
        INSERT INTO workflow_notifications (
            workflow_id, recipient_role, recipient_email, title, message, is_read, created_at
        ) VALUES (?, ?, ?, ?, ?, 0, ?)
        """,
        (workflow_id, recipient_role, (recipient_email or "").strip().lower(), title, message, _utc_now()),
    )


def _append_log(log: List[Dict[str, str]], actor: str, action: str) -> List[Dict[str, str]]:
    return [*log, {"at": _utc_now(), "actor": actor, "action": action}]


def _split_items_from_analysis(
    source_text: str,
    project_name: str,
    round_number: int = 1,
) -> Tuple[List[WorkflowSplitItem], int]:
    """Run BriefReady analyzer and map items cleanly into Confirmed vs Unconfirmed."""
    analysis = analyze_brief(source_text, project_name)
    items: List[WorkflowSplitItem] = []

    for req in analysis.requirements:
        is_confirmed = req.status == "confirmed"
        question = "" if is_confirmed else (
            req.clarification_needed.strip()
            or f"Please clarify the exact requirement for '{req.item}'."
        )
        items.append(
            WorkflowSplitItem(
                id=f"wf_it_{uuid.uuid4().hex[:8]}",
                item=req.item,
                bucket="confirmed" if is_confirmed else "unconfirmed",
                original_status=req.status,
                evidence_quote=req.evidence_quote,
                reason=req.reason,
                question=question,
                freelancer_suggestion="",
                client_answer="",
                round_updated=round_number,
            )
        )

    return items, int(analysis.score)


def _compute_workflow_readiness(items: List[WorkflowSplitItem]) -> int:
    if not items:
        return 0
    confirmed = sum(1 for x in items if x.bucket == "confirmed")
    return int(round((confirmed / len(items)) * 100))


def _row_to_workflow(row) -> WorkflowRecord:
    raw_items = json.loads(row["items_json"] or "[]")
    parsed_items = [WorkflowSplitItem.model_validate(i) for i in raw_items]
    confirmed = [i for i in parsed_items if i.bucket == "confirmed"]
    unconfirmed = [i for i in parsed_items if i.bucket == "unconfirmed"]
    log = json.loads(row["history_log_json"] or "[]")
    return WorkflowRecord(
        id=row["id"],
        project_name=row["project_name"],
        client_id=row["client_id"],
        client_name=row["client_name"],
        client_email=row["client_email"],
        freelancer_email=row["freelancer_email"],
        details_text=row["details_text"],
        budget_hint=row["budget_hint"],
        timeline_hint=row["timeline_hint"],
        status=row["status"],
        round_number=row["round_number"],
        readiness_score=row["readiness_score"],
        confirmed_items=confirmed,
        unconfirmed_items=unconfirmed,
        freelancer_opinion=row["freelancer_opinion"],
        client_extra_notes=row["client_extra_notes"],
        final_response_text=row["final_response_text"],
        history_log=log,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        approved_at=row["approved_at"],
    )


def _build_combined_source(
    details_text: str,
    budget_hint: str,
    timeline_hint: str,
) -> str:
    parts = [(details_text or "").strip()]
    if (budget_hint or "").strip():
        parts.append(f"Budget: {budget_hint.strip()}.")
    if (timeline_hint or "").strip():
        parts.append(f"Timeline: {timeline_hint.strip()}.")
    return "\n".join(p for p in parts if p).strip()


def _format_final_response(
    project_name: str,
    client_name: str,
    items: List[WorkflowSplitItem],
    freelancer_opinion: str,
    closing_note: str,
    readiness_score: int,
    round_number: int,
) -> str:
    confirmed = [x for x in items if x.bucket == "confirmed"]
    unconfirmed = [x for x in items if x.bucket == "unconfirmed"]

    lines = [
        f"FINAL APPROVED BRIEF RESPONSE — {project_name}",
        f"Client: {client_name} | Clarity Score: {readiness_score}% | Rounds Completed: {round_number}",
        "",
        f"CONFIRMED SCOPE ({len(confirmed)}):",
    ]
    if confirmed:
        for c in confirmed:
            detail = f" — Client reply: {c.client_answer}" if c.client_answer else (
                f' — Quote: "{c.evidence_quote}"' if c.evidence_quote else ""
            )
            lines.append(f"  ✓ {c.item}{detail}")
    else:
        lines.append("  (No confirmed items yet.)")

    lines.append("")
    lines.append(f"STILL UNCONFIRMED / EXCLUDED FROM INITIAL SCOPE ({len(unconfirmed)}):")
    if unconfirmed:
        for u in unconfirmed:
            note = f" (Reason: {u.reason})" if u.reason else ""
            lines.append(f"  ? {u.item}{note}")
    else:
        lines.append("  ✓ None — every item has been confirmed!")

    if freelancer_opinion.strip():
        lines.extend(["", "FREELANCER SUGGESTION / OPINION:", f"  {freelancer_opinion.strip()}"])
    if closing_note.strip():
        lines.extend(["", "FINAL APPROVAL NOTE:", f"  {closing_note.strip()}"])

    return "\n".join(lines)


def _fetch_row(conn, workflow_id: str):
    row = conn.execute("SELECT * FROM client_workflows WHERE id = ?", (workflow_id,)).fetchone()
    if not row:
        raise WorkflowError(404, "Workflow record not found.")
    return row


def _can_access_workflow(row, viewer: UserProfile) -> bool:
    if viewer.role == "admin":
        return True
    email_low = viewer.email.lower()
    if row["client_id"] == viewer.id or (row["client_email"] or "").lower() == email_low:
        return True
    if row["status"] == "draft":
        return False
    return viewer.role in ("user", "freelancer") and (row["freelancer_email"] or "").lower() == email_low


def get_workflow_by_id(workflow_id: str, viewer: UserProfile) -> WorkflowRecord:
    init_db()
    with _connect() as conn:
        row = _fetch_row(conn, workflow_id)
        if not _can_access_workflow(row, viewer):
            raise WorkflowError(403, "You do not have access to this workflow.")
        return _row_to_workflow(row)


def save_client_draft(
    user: UserProfile,
    project_name: str,
    details_text: str,
    budget_hint: str = "",
    timeline_hint: str = "",
    freelancer_email: str = "",
    workflow_id: Optional[str] = None,
) -> WorkflowRecord:
    """Client saves or updates their project details as a private draft."""
    init_db()
    if user.role != "client":
        raise WorkflowError(403, "Only Client accounts can create or edit client drafts.")

    clean_name = (project_name or "").strip()
    if len(clean_name) < 2:
        raise WorkflowError(400, "Please enter a project title (at least 2 characters).")

    now = _utc_now()
    clean_fl_email = (freelancer_email or "").strip().lower() or None

    with _connect() as conn:
        if workflow_id:
            row = _fetch_row(conn, workflow_id)
            if row["client_id"] != user.id:
                raise WorkflowError(403, "You can only edit your own drafts.")
            if row["status"] != "draft":
                raise WorkflowError(400, "Only unsubmitted drafts can be edited directly.")
            log = _append_log(json.loads(row["history_log_json"] or "[]"), user.full_name, "Updated draft details")
            conn.execute(
                """
                UPDATE client_workflows
                SET project_name = ?, details_text = ?, budget_hint = ?, timeline_hint = ?,
                    freelancer_email = ?, history_log_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    clean_name,
                    (details_text or "").strip(),
                    (budget_hint or "").strip(),
                    (timeline_hint or "").strip(),
                    clean_fl_email,
                    json.dumps(log),
                    now,
                    workflow_id,
                ),
            )
            conn.commit()
            return _row_to_workflow(_fetch_row(conn, workflow_id))

        new_id = f"wf_{uuid.uuid4().hex[:10]}"
        log = _append_log([], user.full_name, "Saved project details as Draft")
        conn.execute(
            """
            INSERT INTO client_workflows (
                id, project_name, client_id, client_name, client_email, freelancer_email,
                details_text, budget_hint, timeline_hint, status, round_number, readiness_score,
                items_json, freelancer_opinion, client_extra_notes, final_response_text,
                history_log_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', 0, 0, '[]', '', '', '', ?, ?, ?)
            """,
            (
                new_id,
                clean_name,
                user.id,
                user.full_name,
                user.email.lower(),
                clean_fl_email,
                (details_text or "").strip(),
                (budget_hint or "").strip(),
                (timeline_hint or "").strip(),
                json.dumps(log),
                now,
                now,
            ),
        )
        conn.commit()
        return _row_to_workflow(_fetch_row(conn, new_id))


def submit_client_draft(workflow_id: str, user: UserProfile) -> WorkflowRecord:
    """Submit a saved client draft -> split into Confirmed / Unconfirmed & alert Freelancer."""
    init_db()
    if user.role != "client":
        raise WorkflowError(403, "Only the Client can submit a draft.")

    with _connect() as conn:
        row = _fetch_row(conn, workflow_id)
        if row["client_id"] != user.id:
            raise WorkflowError(403, "You can only submit your own draft.")
        if row["status"] != "draft":
            raise WorkflowError(400, "This draft has already been submitted.")

        combined = _build_combined_source(row["details_text"], row["budget_hint"], row["timeline_hint"])
        try:
            items, score = _split_items_from_analysis(combined, row["project_name"], round_number=1)
        except AnalysisInputError as exc:
            raise WorkflowError(exc.status_code, exc.message) from exc

        confirmed_cnt = sum(1 for x in items if x.bucket == "confirmed")
        unconfirmed_cnt = len(items) - confirmed_cnt
        log = _append_log(
            json.loads(row["history_log_json"] or "[]"),
            user.full_name,
            f"Submitted draft -> auto-split into {confirmed_cnt} Confirmed & {unconfirmed_cnt} Unconfirmed items (sent to Freelancer)",
        )
        now = _utc_now()
        conn.execute(
            """
            UPDATE client_workflows
            SET status = 'awaiting_freelancer',
                round_number = 1,
                readiness_score = ?,
                items_json = ?,
                history_log_json = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                score,
                json.dumps([i.model_dump() for i in items]),
                json.dumps(log),
                now,
                workflow_id,
            ),
        )
        _add_notification(
            conn,
            workflow_id,
            "user",
            row["freelancer_email"] or "",
            f"New client brief: {row['project_name']}",
            f"{user.full_name} submitted a brief — {confirmed_cnt} Confirmed, {unconfirmed_cnt} Unconfirmed. Share your opinion & send questions.",
        )
        conn.commit()
        return _row_to_workflow(_fetch_row(conn, workflow_id))


def freelancer_review_and_send_questions(
    workflow_id: str,
    user: UserProfile,
    overall_opinion: str,
    feedback_items: List[FreelancerItemFeedback],
) -> WorkflowRecord:
    """Freelancer adds suggestion/opinion + questions for Unconfirmed items and sends to Client."""
    init_db()
    if user.role not in ("user", "freelancer", "admin"):
        raise WorkflowError(403, "Only Freelancer / Team User accounts can review and send questions.")

    with _connect() as conn:
        row = _fetch_row(conn, workflow_id)
        if user.role != "admin" and (row["freelancer_email"] or "").lower() != user.email.lower():
            raise WorkflowError(403, "Only the assigned freelancer or an admin can review this workflow.")
        if row["status"] not in ("awaiting_freelancer", "awaiting_approval"):
            raise WorkflowError(400, f"Cannot send questions while workflow status is '{row['status']}'.")

        items = [WorkflowSplitItem.model_validate(i) for i in json.loads(row["items_json"] or "[]")]
        by_id = {f.item_id: f for f in feedback_items}
        updated_items: List[WorkflowSplitItem] = []

        for item in items:
            fb = by_id.get(item.id)
            if fb:
                item = item.model_copy(
                    update={
                        "bucket": fb.bucket,
                        "freelancer_suggestion": (fb.suggestion or item.freelancer_suggestion).strip(),
                        "question": (fb.question or item.question).strip(),
                    }
                )
            if item.bucket == "unconfirmed" and not item.question.strip():
                item = item.model_copy(
                    update={"question": f"Please clarify details for '{item.item}'."}
                )
            updated_items.append(item)

        unconfirmed_cnt = sum(1 for x in updated_items if x.bucket == "unconfirmed")
        score = _compute_workflow_readiness(updated_items)
        now = _utc_now()
        opinion_clean = (overall_opinion or "").strip()
        log = _append_log(
            json.loads(row["history_log_json"] or "[]"),
            user.full_name,
            f"Added suggestion/opinion and sent {unconfirmed_cnt} unconfirmed question(s) to Client",
        )
        conn.execute(
            """
            UPDATE client_workflows
            SET status = 'questions_sent',
                freelancer_email = COALESCE(freelancer_email, ?),
                freelancer_opinion = ?,
                readiness_score = ?,
                items_json = ?,
                history_log_json = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                user.email.lower(),
                opinion_clean,
                score,
                json.dumps([i.model_dump() for i in updated_items]),
                json.dumps(log),
                now,
                workflow_id,
            ),
        )
        _add_notification(
            conn,
            workflow_id,
            "client",
            row["client_email"],
            f"Freelancer opinion & {unconfirmed_cnt} question(s) for {row['project_name']}",
            f"{user.full_name} reviewed your brief and sent {unconfirmed_cnt} question(s) for unconfirmed items. Please reply.",
        )
        conn.commit()
        return _row_to_workflow(_fetch_row(conn, workflow_id))


def client_respond_to_questions(
    workflow_id: str,
    user: UserProfile,
    answers: List[ClientAnswerEntry],
    extra_notes: str = "",
) -> WorkflowRecord:
    """Client answers unconfirmed questions -> system re-splits Confirmed vs Unconfirmed & asks User to approve."""
    init_db()
    if user.role != "client":
        raise WorkflowError(403, "Only the Client can respond to these questions.")

    with _connect() as conn:
        row = _fetch_row(conn, workflow_id)
        if row["client_id"] != user.id and row["client_email"].lower() != user.email.lower():
            raise WorkflowError(403, "You can only reply to your own project workflow.")
        if row["status"] != "questions_sent":
            raise WorkflowError(400, "There are no pending freelancer questions awaiting your reply.")

        new_round = int(row["round_number"] or 1) + 1
        items = [WorkflowSplitItem.model_validate(i) for i in json.loads(row["items_json"] or "[]")]
        ans_map = {a.item_id: (a.answer or "").strip() for a in answers}

        updated_items: List[WorkflowSplitItem] = []
        moved_to_confirmed = 0
        still_unconfirmed = 0

        for item in items:
            reply = ans_map.get(item.id, "")
            if item.bucket == "unconfirmed":
                if reply:
                    if _is_answer_confirmed(reply):
                        moved_to_confirmed += 1
                        updated_items.append(
                            item.model_copy(
                                update={
                                    "bucket": "confirmed",
                                    "client_answer": reply,
                                    "reason": f"Confirmed via client reply in Round {new_round}.",
                                    "round_updated": new_round,
                                }
                            )
                        )
                    else:
                        still_unconfirmed += 1
                        updated_items.append(
                            item.model_copy(
                                update={
                                    "bucket": "unconfirmed",
                                    "client_answer": reply,
                                    "reason": "Client reply is still tentative/unclear — needs follow-up or decision.",
                                    "round_updated": new_round,
                                }
                            )
                        )
                else:
                    still_unconfirmed += 1
                    updated_items.append(item)
            else:
                updated_items.append(item)

        # Also check extra_notes for any newly mentioned requirements (optional bonus)
        clean_notes = (extra_notes or "").strip()
        if len(clean_notes) >= 20:
            try:
                extra_items, _ = _split_items_from_analysis(clean_notes, row["project_name"], round_number=new_round)
                existing_names = {x.item.lower() for x in updated_items}
                for ex in extra_items:
                    if ex.item.lower() not in existing_names:
                        updated_items.append(ex)
                        if ex.bucket == "unconfirmed":
                            still_unconfirmed += 1
            except AnalysisInputError:
                pass

        score = _compute_workflow_readiness(updated_items)
        now = _utc_now()
        log = _append_log(
            json.loads(row["history_log_json"] or "[]"),
            user.full_name,
            f"Client replied -> Round {new_round} re-split: {moved_to_confirmed} moved to Confirmed, {still_unconfirmed} still Unconfirmed (awaiting User approval)",
        )
        conn.execute(
            """
            UPDATE client_workflows
            SET status = 'awaiting_approval',
                round_number = ?,
                readiness_score = ?,
                items_json = ?,
                client_extra_notes = ?,
                history_log_json = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                new_round,
                score,
                json.dumps([i.model_dump() for i in updated_items]),
                clean_notes,
                json.dumps(log),
                now,
                workflow_id,
            ),
        )
        _add_notification(
            conn,
            workflow_id,
            "user",
            row["freelancer_email"] or "",
            f"Approval needed: {row['project_name']} (Round {new_round})",
            f"{user.full_name} replied! Re-split complete: {moved_to_confirmed} newly Confirmed, {still_unconfirmed} Unconfirmed. Review & Approve to send final response.",
        )
        conn.commit()
        return _row_to_workflow(_fetch_row(conn, workflow_id))


def approve_and_send_final_response(
    workflow_id: str,
    user: UserProfile,
    closing_note: str = "",
    overrides: Optional[List[ApprovalItemOverride]] = None,
) -> WorkflowRecord:
    """User/Freelancer approves the final Confirmed/Unconfirmed split and delivers the final response."""
    init_db()
    if user.role not in ("user", "freelancer", "admin"):
        raise WorkflowError(403, "Only Freelancer / Team User accounts can approve the final split.")

    with _connect() as conn:
        row = _fetch_row(conn, workflow_id)
        if user.role != "admin" and (row["freelancer_email"] or "").lower() != user.email.lower():
            raise WorkflowError(403, "Only the assigned freelancer or an admin can approve this workflow.")
        if row["status"] not in ("awaiting_approval", "awaiting_freelancer"):
            raise WorkflowError(400, f"Cannot approve workflow in status '{row['status']}'.")

        items = [WorkflowSplitItem.model_validate(i) for i in json.loads(row["items_json"] or "[]")]
        ovr_map = {o.item_id: o.bucket for o in (overrides or [])}
        final_items = [
            item.model_copy(update={"bucket": ovr_map[item.id]}) if item.id in ovr_map else item
            for item in items
        ]

        confirmed_cnt = sum(1 for x in final_items if x.bucket == "confirmed")
        unconfirmed_cnt = len(final_items) - confirmed_cnt
        score = _compute_workflow_readiness(final_items)
        now = _utc_now()
        final_text = _format_final_response(
            project_name=row["project_name"],
            client_name=row["client_name"],
            items=final_items,
            freelancer_opinion=row["freelancer_opinion"],
            closing_note=closing_note or "",
            readiness_score=score,
            round_number=int(row["round_number"] or 1),
        )
        log = _append_log(
            json.loads(row["history_log_json"] or "[]"),
            user.full_name,
            f"Approved final split ({confirmed_cnt} Confirmed, {unconfirmed_cnt} Unconfirmed) and delivered final response",
        )
        conn.execute(
            """
            UPDATE client_workflows
            SET status = 'approved',
                readiness_score = ?,
                items_json = ?,
                final_response_text = ?,
                history_log_json = ?,
                approved_at = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                score,
                json.dumps([i.model_dump() for i in final_items]),
                final_text,
                json.dumps(log),
                now,
                now,
                workflow_id,
            ),
        )
        # Deliver final response notification to BOTH User (Freelancer) and Client!
        _add_notification(
            conn,
            workflow_id,
            "user",
            user.email.lower(),
            f"Final response delivered: {row['project_name']}",
            f"Approved! Final response ({confirmed_cnt} Confirmed, {unconfirmed_cnt} Unconfirmed · {score}% ready) has been recorded and sent to {row['client_name']}.",
        )
        _add_notification(
            conn,
            workflow_id,
            "client",
            row["client_email"],
            f"Approved final brief: {row['project_name']}",
            f"{user.full_name} approved the final brief ({confirmed_cnt} Confirmed, {unconfirmed_cnt} Unconfirmed). Open Workflow to view the final summary.",
        )
        conn.commit()
        return _row_to_workflow(_fetch_row(conn, workflow_id))


def delete_workflow(workflow_id: str, user: UserProfile) -> bool:
    init_db()
    with _connect() as conn:
        row = _fetch_row(conn, workflow_id)
        if user.role != "admin":
            is_client_owner_draft = row["client_id"] == user.id and row["status"] == "draft"
            if not is_client_owner_draft:
                raise WorkflowError(403, "Only the client who owns an unsubmitted draft (or an admin) can delete a workflow.")
        cur = conn.execute("DELETE FROM client_workflows WHERE id = ?", (workflow_id,))
        conn.commit()
        return cur.rowcount > 0


def get_workflow_dashboard(user: UserProfile) -> WorkflowDashboardResponse:
    init_db()
    email_low = user.email.lower()
    with _connect() as conn:
        if user.role == "admin":
            wf_rows = conn.execute(
                "SELECT * FROM client_workflows ORDER BY updated_at DESC"
            ).fetchall()
            notif_rows = conn.execute(
                "SELECT * FROM workflow_notifications ORDER BY id DESC LIMIT 30"
            ).fetchall()
        elif user.role == "client":
            wf_rows = conn.execute(
                """
                SELECT * FROM client_workflows
                WHERE client_id = ? OR lower(client_email) = ?
                ORDER BY updated_at DESC
                """,
                (user.id, email_low),
            ).fetchall()
            notif_rows = conn.execute(
                """
                SELECT * FROM workflow_notifications
                WHERE recipient_role = 'client' AND lower(recipient_email) = ?
                ORDER BY id DESC LIMIT 30
                """,
                (email_low,),
            ).fetchall()
        else:
            wf_rows = conn.execute(
                """
                SELECT * FROM client_workflows
                WHERE status != 'draft' AND lower(COALESCE(freelancer_email, '')) = ?
                ORDER BY updated_at DESC
                """,
                (email_low,),
            ).fetchall()
            notif_rows = conn.execute(
                """
                SELECT * FROM workflow_notifications
                WHERE recipient_role IN ('user', 'freelancer') AND lower(recipient_email) = ?
                ORDER BY id DESC LIMIT 30
                """,
                (email_low,),
            ).fetchall()

    workflows = [_row_to_workflow(r) for r in wf_rows]
    notifications = [
        WorkflowNotificationRecord(
            id=n["id"],
            workflow_id=n["workflow_id"],
            recipient_role=n["recipient_role"],
            recipient_email=n["recipient_email"],
            title=n["title"],
            message=n["message"],
            is_read=bool(n["is_read"]),
            created_at=n["created_at"],
        )
        for n in notif_rows
    ]
    unread = sum(1 for n in notifications if not n.is_read)
    return WorkflowDashboardResponse(
        workflows=workflows,
        notifications=notifications,
        unread_count=unread,
    )


def mark_notifications_read(user: UserProfile) -> int:
    init_db()
    email_low = user.email.lower()
    with _connect() as conn:
        if user.role == "admin":
            cur = conn.execute("UPDATE workflow_notifications SET is_read = 1 WHERE lower(recipient_email) = ?", (email_low,))
        elif user.role == "client":
            cur = conn.execute(
                "UPDATE workflow_notifications SET is_read = 1 WHERE recipient_role = 'client' AND lower(recipient_email) = ?",
                (email_low,),
            )
        else:
            cur = conn.execute(
                "UPDATE workflow_notifications SET is_read = 1 WHERE recipient_role IN ('user', 'freelancer') AND lower(recipient_email) = ?",
                (email_low,),
            )
        conn.commit()
        return cur.rowcount
