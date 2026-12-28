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
    ClarificationHistoryEntry,
    ClientAnswerEntry,
    FreelancerItemFeedback,
    UserProfile,
    WorkflowDashboardResponse,
    WorkflowNotificationRecord,
    WorkflowRecord,
    WorkflowSplitItem,
)
from services.analyzer import AnalysisInputError, analyze_brief
from services.brief_builder import build_workflow_final_brief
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
    "yes", "no", "ok", "okay", "sure", "fine", "good", "nice", "yep", "yeah",
    "depends", "it depends", "we'll see", "well see", "will see", "will check",
    "check later", "let's see", "lets see", "let's discuss", "discuss later",
    "as discussed", "same as before", "same", "standard", "normal", "basic",
    "anything", "whatever", "idk", "hmm", "soon", "probably", "possibly",
    "not decided", "still deciding", "pending", "default", "usual", "similar",
    "do whatever", "up to you", "you decide", "your call", "not finalized",
    "will confirm", "will get back", "later maybe", "approx", "roughly",
)

_VAGUE_PREFIX_PATTERNS = (
    r"^maybe\b",
    r"^probably\b",
    r"^not sure\b",
    r"^will (?:tell|check|confirm|decide|update|let you know|get back)\b",
    r"^let'?s (?:discuss|see|decide|check)\b",
    r"^depends on\b",
    r"^we'?ll (?:see|decide|check|discuss)\b",
    r"^i'?m not sure\b",
    r"^something (?:like|simple|basic|nice)\b",
)


def _is_answer_confirmed(answer: str) -> bool:
    """Strictly determine whether a client reply is concrete (never auto-confirm vague replies)."""
    clean = re.sub(r"\s+", " ", (answer or "").strip())
    if len(clean) < 3:
        return False
    low = clean.lower().strip(" .!?,;:-")
    if low in _VAGUE_ANSWERS:
        return False
    if any(low.startswith(v + " ") and len(clean) < 28 for v in _VAGUE_ANSWERS):
        return False
    if any(re.search(pat, low) and len(clean) < 55 for pat in _VAGUE_PREFIX_PATTERNS):
        return False
    # Reject bare filler like "yes ok sure"
    tokens = [t.strip(".,!?") for t in low.split() if t.strip(".,!?")]
    if tokens and all(t in _VAGUE_ANSWERS for t in tokens):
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
    """Run BriefReady analyzer and map items cleanly into Confirmed / Unconfirmed / Excluded."""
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
                answer_status="verified" if is_confirmed else "pending",
                freelancer_verified=False,
                verification_note="Verbatim quote verified in client brief." if is_confirmed else "",
                is_excluded=False,
                round_updated=round_number,
            )
        )

    for excl in analysis.excluded_requirements:
        items.append(
            WorkflowSplitItem(
                id=f"wf_ex_{uuid.uuid4().hex[:8]}",
                item=excl.item,
                bucket="unconfirmed",
                original_status="excluded",
                evidence_quote=excl.evidence_quote,
                reason=excl.reason,
                question="",
                freelancer_suggestion="",
                client_answer="",
                answer_status="verified",
                freelancer_verified=False,
                verification_note="Client explicitly excluded this item (out of scope).",
                is_excluded=True,
                round_updated=round_number,
            )
        )

    return items, int(analysis.score)


def _compute_workflow_readiness(items: List[WorkflowSplitItem]) -> int:
    active = [x for x in items if not x.is_excluded]
    if not active:
        return 0
    confirmed = sum(1 for x in active if x.bucket == "confirmed")
    return int(round((confirmed / len(active)) * 100))


def _compute_question_summary(items: List[WorkflowSplitItem]) -> Dict[str, int]:
    active = [x for x in items if not x.is_excluded]
    excluded = [x for x in items if x.is_excluded]
    return {
        "total": len(active),
        "pending": sum(1 for x in active if x.bucket == "unconfirmed" and x.answer_status == "pending"),
        "answered": sum(1 for x in active if x.answer_status == "answered"),
        "needs_clarification": sum(1 for x in active if x.answer_status == "needs_clarification"),
        "verified": sum(1 for x in active if x.freelancer_verified or (x.bucket == "confirmed" and x.answer_status == "verified")),
        "unverified_replies": sum(1 for x in active if x.client_answer and not x.freelancer_verified and x.answer_status == "answered"),
        "excluded": len(excluded),
    }


def _row_to_workflow(row) -> WorkflowRecord:
    raw_items = json.loads(row["items_json"] or "[]")
    parsed_items = [WorkflowSplitItem.model_validate(i) for i in raw_items]
    confirmed = [i for i in parsed_items if i.bucket == "confirmed" and not i.is_excluded]
    unconfirmed = [i for i in parsed_items if i.bucket == "unconfirmed" and not i.is_excluded]
    excluded = [i for i in parsed_items if i.is_excluded]
    log = json.loads(row["history_log_json"] or "[]")
    row_keys = set(row.keys())
    raw_ch = json.loads(row["clarification_history_json"] or "[]") if "clarification_history_json" in row_keys else []
    ch_entries = [ClarificationHistoryEntry.model_validate(e) for e in raw_ch]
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
        excluded_items=excluded,
        question_summary=_compute_question_summary(parsed_items),
        clarification_history=ch_entries,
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
    if user.role not in ("client", "project_owner"):
        raise WorkflowError(403, "Only Client or Project Owner accounts can create or edit drafts.")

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
    if user.role not in ("client", "project_owner"):
        raise WorkflowError(403, "Only the Client or Project Owner can submit a draft.")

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

        confirmed_cnt = sum(1 for x in items if x.bucket == "confirmed" and not x.is_excluded)
        unconfirmed_cnt = sum(1 for x in items if x.bucket == "unconfirmed" and not x.is_excluded)
        excluded_cnt = sum(1 for x in items if x.is_excluded)
        log = _append_log(
            json.loads(row["history_log_json"] or "[]"),
            user.full_name,
            f"Submitted draft -> auto-split into {confirmed_cnt} Confirmed, {unconfirmed_cnt} Unconfirmed, {excluded_cnt} Excluded (sent to Freelancer)",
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
            "freelancer",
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
        row_keys = set(row.keys())
        ch_list = json.loads(row["clarification_history_json"] or "[]") if "clarification_history_json" in row_keys else []
        now = _utc_now()
        round_num = int(row["round_number"] or 1)

        for item in items:
            if item.is_excluded:
                updated_items.append(item)
                continue
            fb = by_id.get(item.id)
            if fb:
                item = item.model_copy(
                    update={
                        "bucket": fb.bucket,
                        "freelancer_suggestion": (fb.suggestion or item.freelancer_suggestion).strip(),
                        "question": (fb.question or item.question).strip(),
                    }
                )
            if item.bucket == "unconfirmed":
                q_text = item.question.strip() or f"Please clarify details for '{item.item}'."
                item = item.model_copy(
                    update={
                        "question": q_text,
                        "answer_status": "pending" if not item.client_answer else "needs_clarification",
                        "freelancer_verified": False,
                    }
                )
                ch_list.append(
                    ClarificationHistoryEntry(
                        round_number=round_num,
                        item_id=item.id,
                        item=item.item,
                        question=q_text,
                        client_answer=item.client_answer,
                        answer_status=item.answer_status,
                        freelancer_verified=False,
                        verification_note="Question sent to client.",
                        actor=user.full_name,
                        at=now,
                    ).model_dump()
                )
            updated_items.append(item)

        unconfirmed_cnt = sum(1 for x in updated_items if x.bucket == "unconfirmed" and not x.is_excluded)
        score = _compute_workflow_readiness(updated_items)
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
                clarification_history_json = ?,
                history_log_json = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                user.email.lower(),
                opinion_clean,
                score,
                json.dumps([i.model_dump() for i in updated_items]),
                json.dumps(ch_list),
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
    """Client answers unconfirmed questions -> concrete replies flagged for freelancer verification; vague replies stay unconfirmed."""
    init_db()
    if user.role not in ("client", "project_owner"):
        raise WorkflowError(403, "Only the Client or Project Owner can respond to these questions.")

    with _connect() as conn:
        row = _fetch_row(conn, workflow_id)
        if row["client_id"] != user.id and row["client_email"].lower() != user.email.lower():
            raise WorkflowError(403, "You can only reply to your own project workflow.")
        if row["status"] != "questions_sent":
            raise WorkflowError(400, "There are no pending freelancer questions awaiting your reply.")

        new_round = int(row["round_number"] or 1) + 1
        items = [WorkflowSplitItem.model_validate(i) for i in json.loads(row["items_json"] or "[]")]
        row_keys = set(row.keys())
        ch_list = json.loads(row["clarification_history_json"] or "[]") if "clarification_history_json" in row_keys else []
        ans_map = {a.item_id: (a.answer or "").strip() for a in answers}
        now = _utc_now()

        updated_items: List[WorkflowSplitItem] = []
        moved_to_confirmed = 0
        still_unconfirmed = 0

        for item in items:
            if item.is_excluded:
                updated_items.append(item)
                continue
            reply = ans_map.get(item.id, "")
            if item.bucket == "unconfirmed":
                if reply:
                    if _is_answer_confirmed(reply):
                        moved_to_confirmed += 1
                        new_item = item.model_copy(
                            update={
                                "bucket": "confirmed",
                                "client_answer": reply,
                                "answer_status": "answered",
                                "freelancer_verified": False,
                                "verification_note": "Client replied — awaiting freelancer verification.",
                                "reason": f"Concrete client reply received in Round {new_round} (pending freelancer verification).",
                                "round_updated": new_round,
                            }
                        )
                        updated_items.append(new_item)
                        ch_list.append(
                            ClarificationHistoryEntry(
                                round_number=new_round,
                                item_id=item.id,
                                item=item.item,
                                question=item.question,
                                client_answer=reply,
                                answer_status="answered",
                                freelancer_verified=False,
                                verification_note="Concrete reply — needs freelancer verification.",
                                actor=user.full_name,
                                at=now,
                            ).model_dump()
                        )
                    else:
                        still_unconfirmed += 1
                        new_item = item.model_copy(
                            update={
                                "bucket": "unconfirmed",
                                "client_answer": reply,
                                "answer_status": "needs_clarification",
                                "freelancer_verified": False,
                                "verification_note": "Vague or tentative reply — NOT auto-confirmed.",
                                "reason": "Client reply is still vague/tentative — needs follow-up clarification.",
                                "round_updated": new_round,
                            }
                        )
                        updated_items.append(new_item)
                        ch_list.append(
                            ClarificationHistoryEntry(
                                round_number=new_round,
                                item_id=item.id,
                                item=item.item,
                                question=item.question,
                                client_answer=reply,
                                answer_status="needs_clarification",
                                freelancer_verified=False,
                                verification_note="Auto-held as unconfirmed (vague answer).",
                                actor=user.full_name,
                                at=now,
                            ).model_dump()
                        )
                else:
                    still_unconfirmed += 1
                    updated_items.append(item.model_copy(update={"answer_status": "pending"}))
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
                        if not ex.is_excluded and ex.bucket == "unconfirmed":
                            still_unconfirmed += 1
            except AnalysisInputError:
                pass

        score = _compute_workflow_readiness(updated_items)
        log = _append_log(
            json.loads(row["history_log_json"] or "[]"),
            user.full_name,
            f"Client replied -> Round {new_round} re-split: {moved_to_confirmed} awaiting verification, {still_unconfirmed} still Unconfirmed",
        )
        conn.execute(
            """
            UPDATE client_workflows
            SET status = 'awaiting_approval',
                round_number = ?,
                readiness_score = ?,
                items_json = ?,
                clarification_history_json = ?,
                client_extra_notes = ?,
                history_log_json = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                new_round,
                score,
                json.dumps([i.model_dump() for i in updated_items]),
                json.dumps(ch_list),
                clean_notes,
                json.dumps(log),
                now,
                workflow_id,
            ),
        )
        _add_notification(
            conn,
            workflow_id,
            "freelancer",
            row["freelancer_email"] or "",
            f"Approval needed: {row['project_name']} (Round {new_round})",
            f"{user.full_name} replied! {moved_to_confirmed} answer(s) need verification, {still_unconfirmed} remain Unconfirmed. Verify & Approve to send final brief.",
        )
        conn.commit()
        return _row_to_workflow(_fetch_row(conn, workflow_id))


def verify_workflow_item(
    workflow_id: str,
    user: UserProfile,
    item_id: str,
    action: str,
    note: str = "",
    question: str = "",
) -> WorkflowRecord:
    """Freelancer/Admin explicitly verifies, rejects back to unconfirmed, excludes, or restores an item."""
    init_db()
    if user.role not in ("user", "freelancer", "admin"):
        raise WorkflowError(403, "Only Freelancer / Team User accounts can verify workflow items.")

    with _connect() as conn:
        row = _fetch_row(conn, workflow_id)
        if user.role != "admin" and (row["freelancer_email"] or "").lower() != user.email.lower():
            raise WorkflowError(403, "Only the assigned freelancer or an admin can verify this workflow.")
        if row["status"] == "approved":
            raise WorkflowError(400, "This workflow is already approved and locked.")

        items = [WorkflowSplitItem.model_validate(i) for i in json.loads(row["items_json"] or "[]")]
        row_keys = set(row.keys())
        ch_list = json.loads(row["clarification_history_json"] or "[]") if "clarification_history_json" in row_keys else []
        now = _utc_now()
        clean_note = (note or "").strip()
        target_name = ""
        found = False
        updated_items: List[WorkflowSplitItem] = []

        for item in items:
            if item.id != item_id:
                updated_items.append(item)
                continue
            found = True
            target_name = item.item
            if action == "verify":
                new_item = item.model_copy(
                    update={
                        "bucket": "confirmed",
                        "is_excluded": False,
                        "answer_status": "verified",
                        "freelancer_verified": True,
                        "verification_note": clean_note or f"Verified by {user.full_name}.",
                        "reason": clean_note or "Verified and confirmed by freelancer.",
                    }
                )
            elif action == "reject":
                new_q = (question or "").strip() or item.question or f"Please clarify exact details for '{item.item}'."
                new_item = item.model_copy(
                    update={
                        "bucket": "unconfirmed",
                        "is_excluded": False,
                        "answer_status": "needs_clarification",
                        "freelancer_verified": False,
                        "question": new_q,
                        "verification_note": clean_note or f"Sent back for clarification by {user.full_name}.",
                        "reason": clean_note or "Freelancer marked answer insufficient — needs clarification.",
                    }
                )
            elif action == "exclude":
                new_item = item.model_copy(
                    update={
                        "bucket": "unconfirmed",
                        "is_excluded": True,
                        "answer_status": "verified",
                        "freelancer_verified": True,
                        "verification_note": clean_note or f"Moved to Out-of-Scope by {user.full_name}.",
                        "reason": clean_note or "Explicitly excluded from v1 scope.",
                    }
                )
            elif action == "restore":
                new_item = item.model_copy(
                    update={
                        "bucket": "unconfirmed",
                        "is_excluded": False,
                        "answer_status": "pending",
                        "freelancer_verified": False,
                        "verification_note": clean_note or f"Restored to active review by {user.full_name}.",
                    }
                )
            else:
                raise WorkflowError(400, f"Unsupported verification action '{action}'.")

            updated_items.append(new_item)
            ch_list.append(
                ClarificationHistoryEntry(
                    round_number=int(row["round_number"] or 1),
                    item_id=item.id,
                    item=item.item,
                    question=new_item.question,
                    client_answer=new_item.client_answer,
                    answer_status=new_item.answer_status,
                    freelancer_verified=new_item.freelancer_verified,
                    verification_note=new_item.verification_note,
                    actor=user.full_name,
                    at=now,
                ).model_dump()
            )

        if not found:
            raise WorkflowError(404, "Workflow requirement item not found.")

        score = _compute_workflow_readiness(updated_items)
        log = _append_log(
            json.loads(row["history_log_json"] or "[]"),
            user.full_name,
            f"Verification action '{action.upper()}' on '{target_name}'" + (f" ({clean_note})" if clean_note else ""),
        )
        conn.execute(
            """
            UPDATE client_workflows
            SET readiness_score = ?,
                items_json = ?,
                clarification_history_json = ?,
                history_log_json = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                score,
                json.dumps([i.model_dump() for i in updated_items]),
                json.dumps(ch_list),
                json.dumps(log),
                now,
                workflow_id,
            ),
        )
        conn.commit()
        return _row_to_workflow(_fetch_row(conn, workflow_id))


def approve_and_send_final_response(
    workflow_id: str,
    user: UserProfile,
    closing_note: str = "",
    overrides: Optional[List[ApprovalItemOverride]] = None,
) -> WorkflowRecord:
    """User/Freelancer approves the final Confirmed/Unconfirmed split and generates the 12-section final brief."""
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
        row_keys = set(row.keys())
        raw_ch = json.loads(row["clarification_history_json"] or "[]") if "clarification_history_json" in row_keys else []
        ch_entries = [ClarificationHistoryEntry.model_validate(e) for e in raw_ch]
        ovr_map = {o.item_id: o.bucket for o in (overrides or [])}
        final_items: List[WorkflowSplitItem] = []
        for item in items:
            if item.is_excluded:
                final_items.append(item.model_copy(update={"freelancer_verified": True}))
                continue
            new_bucket = ovr_map.get(item.id, item.bucket)
            final_items.append(
                item.model_copy(
                    update={
                        "bucket": new_bucket,
                        "freelancer_verified": True if new_bucket == "confirmed" else item.freelancer_verified,
                        "answer_status": "verified" if new_bucket == "confirmed" else item.answer_status,
                    }
                )
            )

        confirmed_cnt = sum(1 for x in final_items if x.bucket == "confirmed" and not x.is_excluded)
        unconfirmed_cnt = sum(1 for x in final_items if x.bucket == "unconfirmed" and not x.is_excluded)
        score = _compute_workflow_readiness(final_items)
        now = _utc_now()
        log = _append_log(
            json.loads(row["history_log_json"] or "[]"),
            user.full_name,
            f"Approved final split ({confirmed_cnt} Confirmed, {unconfirmed_cnt} Unconfirmed) and delivered 12-section final brief",
        )
        final_text = build_workflow_final_brief(
            project_name=row["project_name"],
            client_name=row["client_name"],
            client_email=row["client_email"],
            freelancer_email=row["freelancer_email"] or user.email,
            details_text=row["details_text"],
            budget_hint=row["budget_hint"],
            timeline_hint=row["timeline_hint"],
            items=final_items,
            clarification_history=ch_entries,
            history_log=log,
            freelancer_opinion=row["freelancer_opinion"],
            client_extra_notes=row["client_extra_notes"],
            closing_note=closing_note or "",
            readiness_score=score,
            round_number=int(row["round_number"] or 1),
            approved_by=f"{user.full_name} ({user.email})",
            approved_at=now,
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
        _add_notification(
            conn,
            workflow_id,
            "freelancer",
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
            f"{user.full_name} approved the final brief ({confirmed_cnt} Confirmed, {unconfirmed_cnt} Unconfirmed). Open Workflow to view & export the final brief.",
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
        elif user.role in ("client", "project_owner"):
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
                WHERE recipient_role IN ('client', 'project_owner') AND lower(recipient_email) = ?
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
        elif user.role in ("client", "project_owner"):
            cur = conn.execute(
                "UPDATE workflow_notifications SET is_read = 1 WHERE recipient_role IN ('client', 'project_owner') AND lower(recipient_email) = ?",
                (email_low,),
            )
        else:
            cur = conn.execute(
                "UPDATE workflow_notifications SET is_read = 1 WHERE recipient_role IN ('user', 'freelancer') AND lower(recipient_email) = ?",
                (email_low,),
            )
        conn.commit()
        return cur.rowcount
