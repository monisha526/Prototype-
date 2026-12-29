"""FastAPI router for BriefReady v3 Marketplace, AI Verification, Files, Messaging (WS), Payments, Trust & Admin."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from fastapi import (
    APIRouter,
    Body,
    Cookie,
    Depends,
    File,
    Header,
    HTTPException,
    Query,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import FileResponse, Response

logger = logging.getLogger(__name__)

from schemas import RazorpayVerifyRequest, UserProfile
from services.ai_assistant import draft_marketplace_message, generate_followup_questions
from services.auth import (
    SESSION_COOKIE_NAME,
    extract_session_token,
    get_user_by_token,
    lookup_session_status,
)
from services.llm_provider import get_provider_status, verify_llm_connection
from services.marketplace import (
    CATEGORIES,
    MarketplaceError,
    attach_file_to_project,
    create_marketplace_project,
    get_freelancer_profile,
    get_marketplace_project,
    list_freelancer_proposals,
    list_freelancers,
    list_marketplace_projects,
    list_project_proposals,
    match_freelancers_for_project,
    submit_proposal,
    update_marketplace_project_status,
    update_proposal_status,
    upsert_freelancer_profile,
)
from services.messaging import (
    can_access_conversation,
    get_messages,
    get_or_create_conversation,
    list_conversations_for_user,
    list_platform_notifications,
    mark_platform_notifications_read,
    save_message,
    ws_manager,
)
from services.payments import (
    create_milestone,
    get_payment_gateway_status,
    handle_razorpay_webhook,
    initiate_sandbox_payment,
    list_milestones,
    list_transactions_for_user,
    review_milestone,
    submit_milestone_deliverable,
    verify_razorpay_checkout_payment,
)
from services.rate_limit import client_ip, enforce_rate_limit
from services.trust_admin import (
    admin_delete_project,
    admin_toggle_user_suspension,
    admin_update_dispute,
    create_report_or_dispute,
    create_review,
    get_admin_dashboard,
    list_reviews_for_user,
)
from services.uploads import (
    UploadError,
    can_access_file,
    can_upload_to_context,
    delete_uploaded_file,
    get_file_record,
    get_max_upload_bytes,
    read_uploaded_file,
    resolve_uploaded_file,
    save_uploaded_file,
)

router = APIRouter()


import os as _os
import secrets as _secrets


def _require_optional_api_token(authorization: Optional[str]) -> None:
    expected = (_os.getenv("BRIEFREADY_API_TOKEN") or "").strip()
    if not expected:
        return
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=401,
            detail="Missing or invalid Authorization header. Provide Bearer token.",
        )
    provided = authorization[len("Bearer "):].strip()
    if not _secrets.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="Invalid bearer token.")


def _get_user(
    x_session_token: Optional[str] = Header(default=None),
    authorization: Optional[str] = Header(default=None),
    session_cookie: Optional[str] = Cookie(default=None, alias=SESSION_COOKIE_NAME),
) -> Optional[UserProfile]:
    tok = extract_session_token(
        x_session_token=x_session_token,
        authorization=authorization,
        cookie_token=session_cookie,
        api_token=(_os.getenv("BRIEFREADY_API_TOKEN") or "").strip(),
    )
    return get_user_by_token(tok) if tok else None


def _require_user(
    x_session_token: Optional[str] = Header(default=None),
    authorization: Optional[str] = Header(default=None),
    session_cookie: Optional[str] = Cookie(default=None, alias=SESSION_COOKIE_NAME),
) -> UserProfile:
    _require_optional_api_token(authorization)
    tok = extract_session_token(
        x_session_token=x_session_token,
        authorization=authorization,
        cookie_token=session_cookie,
        api_token=(_os.getenv("BRIEFREADY_API_TOKEN") or "").strip(),
    )
    status, user = lookup_session_status(tok)
    if status == "ok" and user:
        return user
    if status in ("expired", "invalid"):
        raise HTTPException(status_code=401, detail="Your session has expired. Please sign in again.")
    if status == "suspended":
        raise HTTPException(status_code=403, detail="Your account is suspended. Contact an administrator.")
    raise HTTPException(status_code=401, detail="Please sign in to access this feature.")


# ---------- AI Diagnostics, Follow-up Questions & Message Drafting (auth + rate limit) ----------

def _sanitize_ai_diagnostics(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Never expose server filesystem paths in production or Vercel API responses."""
    is_prod_or_vercel = (
        (_os.getenv("BRIEFREADY_ENV") or "").strip().lower() == "production"
        or bool((_os.getenv("VERCEL") or "").strip() or (_os.getenv("VERCEL_ENV") or "").strip())
    )
    if not is_prod_or_vercel:
        return payload
    out = dict(payload)
    diag = out.get("diagnostics")
    if isinstance(diag, dict):
        safe_diag = dict(diag)
        safe_diag.pop("project_root", None)
        safe_diag.pop("dotenv_path", None)
        out["diagnostics"] = safe_diag
    return out


@router.get("/api/ai/status")
def api_ai_status(
    request: Request,
    user: UserProfile = Depends(_require_user),
) -> Dict[str, Any]:
    enforce_rate_limit("ai_status", f"{user.id}:{client_ip(request)}", max_requests=30, window_seconds=60)
    return _sanitize_ai_diagnostics(get_provider_status())


@router.post("/api/ai/verify")
def api_ai_verify(
    request: Request,
    user: UserProfile = Depends(_require_user),
) -> Dict[str, Any]:
    enforce_rate_limit("ai_verify", f"{user.id}:{client_ip(request)}", max_requests=10, window_seconds=60)
    return _sanitize_ai_diagnostics(verify_llm_connection())


@router.post("/api/ai/follow-up-questions")
def api_ai_followups(
    request: Request,
    payload: Dict[str, Any] = Body(...),
    user: UserProfile = Depends(_require_user),
) -> Dict[str, Any]:
    enforce_rate_limit("ai_followups", f"{user.id}:{client_ip(request)}", max_requests=15, window_seconds=60)
    source = str(payload.get("source_text") or "").strip()
    if len(source) < 20:
        raise HTTPException(status_code=400, detail="Enter at least 20 characters of project text.")
    return generate_followup_questions(
        source_text=source,
        project_name=str(payload.get("project_name") or "Untitled Project"),
        previous_qa=payload.get("previous_qa") or [],
        language=str(payload.get("language") or "en-IN"),
    )


@router.post("/api/ai/draft-message")
def api_ai_draft_message(
    request: Request,
    payload: Dict[str, Any] = Body(...),
    user: UserProfile = Depends(_require_user),
) -> Dict[str, Any]:
    enforce_rate_limit("ai_draft", f"{user.id}:{client_ip(request)}", max_requests=20, window_seconds=60)
    return draft_marketplace_message(
        context=str(payload.get("context") or ""),
        goal=str(payload.get("goal") or ""),
        role=user.role,
        language=str(payload.get("language") or "en-IN"),
    )


# ---------- Secure File Uploads & Authorized Downloads ----------

@router.post("/api/files/upload")
async def api_upload_file(
    file: UploadFile = File(...),
    context_type: str = Query(default="project"),
    context_id: str = Query(default=""),
    user: UserProfile = Depends(_require_user),
) -> Dict[str, Any]:
    if context_id and not can_upload_to_context(context_type, context_id, user):
        raise HTTPException(status_code=403, detail="You do not have permission to upload to this resource.")
    try:
        max_bytes = get_max_upload_bytes()
        data = await file.read(max_bytes + 1)
        return save_uploaded_file(file.filename or "upload", data, user.id, context_type, context_id)
    except UploadError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except Exception as exc:
        logger.exception("Unhandled error during file upload (%s)", type(exc).__name__)
        raise HTTPException(status_code=500, detail="File upload failed due to a server error.") from exc


@router.get("/api/files/{file_id}")
def api_download_file(
    file_id: str,
    user: UserProfile = Depends(_require_user),
):
    rec = get_file_record(file_id)
    if not rec:
        raise HTTPException(status_code=404, detail="File not found.")
    if not can_access_file(file_id, user):
        raise HTTPException(status_code=403, detail="You do not have permission to access this file.")

    # Stream local-disk files efficiently with FileResponse
    local_found = resolve_uploaded_file(file_id)
    if local_found:
        path, orig_name = local_found
        return FileResponse(
            path,
            filename=orig_name,
            content_disposition_type="attachment",
            headers={"X-Content-Type-Options": "nosniff"},
        )

    # Serve persistent external backends (PostgreSQL BYTEA or Vercel Blob) through auth proxy
    try:
        loaded = read_uploaded_file(file_id)
    except UploadError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except Exception as exc:
        logger.exception("Unhandled error reading stored file (%s)", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Failed to retrieve stored file.") from exc
    if not loaded:
        raise HTTPException(status_code=404, detail="File not found.")
    data, orig_name, content_type = loaded
    safe_ascii = orig_name.replace('"', "_").replace("\r", "_").replace("\n", "_")
    disposition = f"attachment; filename=\"{safe_ascii}\"; filename*=UTF-8''{quote(orig_name)}"
    return Response(
        content=data,
        media_type=content_type,
        headers={
            "Content-Disposition": disposition,
            "X-Content-Type-Options": "nosniff",
        },
    )


# ---------- Marketplace Categories & Freelancer Profiles (public read, private email hidden) ----------

def _redact_public_profile(prof: Dict[str, Any], viewer: Optional[UserProfile]) -> Dict[str, Any]:
    if viewer and (viewer.role == "admin" or viewer.id == prof.get("user_id")):
        return prof
    out = dict(prof)
    out["email"] = ""
    return out


@router.get("/api/marketplace/categories")
def api_categories() -> List[str]:
    return CATEGORIES


@router.get("/api/freelancers")
def api_list_freelancers(
    q: str = "",
    category: str = "",
    skill: str = "",
    user: Optional[UserProfile] = Depends(_get_user),
) -> List[Dict[str, Any]]:
    return [_redact_public_profile(p, user) for p in list_freelancers(q=q, category=category, skill=skill)]


@router.get("/api/freelancers/{user_id}")
def api_get_freelancer(
    user_id: str,
    user: Optional[UserProfile] = Depends(_get_user),
) -> Dict[str, Any]:
    try:
        prof = _redact_public_profile(get_freelancer_profile(user_id), user)
        prof["reviews"] = list_reviews_for_user(user_id)
        return prof
    except MarketplaceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.put("/api/freelancers/me/profile")
def api_update_my_profile(
    payload: Dict[str, Any] = Body(...),
    user: UserProfile = Depends(_require_user),
) -> Dict[str, Any]:
    try:
        return upsert_freelancer_profile(user, payload)
    except MarketplaceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.get("/api/freelancers/me/proposals")
def api_my_proposals(user: UserProfile = Depends(_require_user)) -> List[Dict[str, Any]]:
    return list_freelancer_proposals(user.id)


# ---------- Marketplace Projects & Hiring ----------

@router.get("/api/marketplace/projects")
def api_list_mp_projects(
    q: str = "",
    category: str = "",
    skill: str = "",
    min_budget: float = 0,
    max_budget: float = 0,
    status: str = "",
    mine: bool = False,
    hired_me: bool = False,
    user: Optional[UserProfile] = Depends(_get_user),
) -> List[Dict[str, Any]]:
    if (mine or hired_me) and not user:
        raise HTTPException(status_code=401, detail="Please sign in to view your projects.")
    cid = user.id if (mine and user) else ""
    hfid = user.id if (hired_me and user) else ""
    return list_marketplace_projects(
        q=q, category=category, skill=skill,
        min_budget=min_budget, max_budget=max_budget,
        status=status, client_id=cid, hired_freelancer_id=hfid,
        viewer=user,
    )


@router.post("/api/marketplace/projects")
def api_create_mp_project(
    payload: Dict[str, Any] = Body(...),
    user: UserProfile = Depends(_require_user),
) -> Dict[str, Any]:
    try:
        return create_marketplace_project(user, payload)
    except MarketplaceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.get("/api/marketplace/projects/{project_id}")
def api_get_mp_project(
    project_id: str,
    user: Optional[UserProfile] = Depends(_get_user),
) -> Dict[str, Any]:
    try:
        proj = get_marketplace_project(project_id, viewer=user)
        is_participant = bool(
            user
            and (
                user.role == "admin"
                or proj["client_id"] == user.id
                or proj.get("hired_freelancer_id") == user.id
            )
        )
        proj["milestones"] = list_milestones(project_id, viewer=user) if is_participant else []
        return proj
    except MarketplaceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.patch("/api/marketplace/projects/{project_id}/status")
def api_update_mp_status(
    project_id: str,
    payload: Dict[str, Any] = Body(...),
    user: UserProfile = Depends(_require_user),
) -> Dict[str, Any]:
    try:
        return update_marketplace_project_status(project_id, user, str(payload.get("status") or ""))
    except MarketplaceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post("/api/marketplace/projects/{project_id}/attachments")
async def api_upload_project_attachment(
    project_id: str,
    file: UploadFile = File(...),
    user: UserProfile = Depends(_require_user),
) -> Dict[str, Any]:
    # Verify project exists (404) and caller is owner/admin (403) BEFORE reading or persisting bytes.
    try:
        proj = get_marketplace_project(project_id, viewer=user)
    except MarketplaceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    if user.role != "admin" and proj["client_id"] != user.id:
        raise HTTPException(status_code=403, detail="Only the project owner or admin can attach documents.")

    saved_meta: Optional[Dict[str, Any]] = None
    try:
        max_bytes = get_max_upload_bytes()
        data = await file.read(max_bytes + 1)
        saved_meta = save_uploaded_file(file.filename or "doc", data, user.id, "project", project_id)
        return attach_file_to_project(project_id, user, saved_meta)
    except UploadError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except MarketplaceError as exc:
        if saved_meta:
            delete_uploaded_file(saved_meta["id"])
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except Exception as exc:
        if saved_meta:
            delete_uploaded_file(saved_meta["id"])
        logger.exception("Unhandled error attaching file to project (%s)", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Attachment upload failed due to a server error.") from exc


@router.get("/api/marketplace/projects/{project_id}/matches")
def api_match_freelancers(
    project_id: str,
    user: UserProfile = Depends(_require_user),
) -> List[Dict[str, Any]]:
    try:
        return match_freelancers_for_project(project_id, viewer=user)
    except MarketplaceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post("/api/marketplace/projects/{project_id}/proposals")
def api_submit_proposal(
    project_id: str,
    payload: Dict[str, Any] = Body(...),
    user: UserProfile = Depends(_require_user),
) -> Dict[str, Any]:
    try:
        return submit_proposal(
            project_id=project_id,
            user=user,
            cover_letter=str(payload.get("cover_letter") or ""),
            quote_amount=float(payload.get("quote_amount") or 0),
            delivery_days=int(payload.get("delivery_days") or 7),
            currency=str(payload.get("currency") or "INR"),
        )
    except MarketplaceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.get("/api/marketplace/projects/{project_id}/proposals")
def api_list_proposals(
    project_id: str,
    user: UserProfile = Depends(_require_user),
) -> List[Dict[str, Any]]:
    try:
        return list_project_proposals(project_id, user)
    except MarketplaceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.patch("/api/proposals/{proposal_id}")
def api_update_proposal(
    proposal_id: str,
    payload: Dict[str, Any] = Body(...),
    user: UserProfile = Depends(_require_user),
) -> Dict[str, Any]:
    try:
        return update_proposal_status(proposal_id, user, str(payload.get("status") or ""))
    except MarketplaceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


# ---------- Milestones & Razorpay Test Mode Verification / Webhook ----------

@router.get("/api/payments/status")
def api_payment_gw_status(_user: UserProfile = Depends(_require_user)) -> Dict[str, Any]:
    return get_payment_gateway_status()


@router.get("/api/payments/transactions")
def api_my_transactions(user: UserProfile = Depends(_require_user)) -> List[Dict[str, Any]]:
    return list_transactions_for_user(user)


@router.post("/api/marketplace/projects/{project_id}/milestones")
def api_create_milestone(
    project_id: str,
    payload: Dict[str, Any] = Body(...),
    user: UserProfile = Depends(_require_user),
) -> Dict[str, Any]:
    try:
        return create_milestone(project_id, user, payload)
    except MarketplaceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.get("/api/marketplace/projects/{project_id}/milestones")
def api_list_milestones(
    project_id: str,
    user: UserProfile = Depends(_require_user),
) -> List[Dict[str, Any]]:
    try:
        return list_milestones(project_id, viewer=user)
    except MarketplaceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post("/api/milestones/{milestone_id}/deliver")
def api_deliver_milestone(
    milestone_id: str,
    payload: Dict[str, Any] = Body(...),
    user: UserProfile = Depends(_require_user),
) -> Dict[str, Any]:
    try:
        return submit_milestone_deliverable(
            milestone_id,
            user,
            str(payload.get("deliverable_note") or ""),
            payload.get("file_id"),
        )
    except MarketplaceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post("/api/milestones/{milestone_id}/review")
def api_review_milestone(
    milestone_id: str,
    payload: Dict[str, Any] = Body(...),
    user: UserProfile = Depends(_require_user),
) -> Dict[str, Any]:
    try:
        return review_milestone(
            milestone_id,
            user,
            str(payload.get("decision") or ""),
            str(payload.get("feedback") or ""),
        )
    except MarketplaceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post("/api/milestones/{milestone_id}/pay-sandbox")
def api_pay_milestone_sandbox(
    milestone_id: str,
    user: UserProfile = Depends(_require_user),
) -> Dict[str, Any]:
    try:
        return initiate_sandbox_payment(milestone_id, user)
    except MarketplaceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post("/api/payments/razorpay/verify")
def api_verify_razorpay_payment(
    payload: RazorpayVerifyRequest,
    user: UserProfile = Depends(_require_user),
) -> Dict[str, Any]:
    try:
        return verify_razorpay_checkout_payment(
            user=user,
            tx_id=payload.tx_id,
            razorpay_order_id=payload.razorpay_order_id,
            razorpay_payment_id=payload.razorpay_payment_id,
            razorpay_signature=payload.razorpay_signature,
        )
    except MarketplaceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post("/api/payments/razorpay/webhook")
async def api_razorpay_webhook(
    request: Request,
    x_razorpay_signature: str = Header(default=""),
    x_razorpay_event_id: str = Header(default=""),
) -> Dict[str, Any]:
    raw_body = await request.body()
    try:
        return handle_razorpay_webhook(raw_body, x_razorpay_signature, x_razorpay_event_id)
    except MarketplaceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


# ---------- Real-Time WebSocket Messaging & Notifications ----------

@router.get("/api/conversations")
def api_list_conversations(user: UserProfile = Depends(_require_user)) -> List[Dict[str, Any]]:
    return list_conversations_for_user(user)


@router.post("/api/conversations")
def api_create_conversation(
    payload: Dict[str, Any] = Body(...),
    user: UserProfile = Depends(_require_user),
) -> Dict[str, Any]:
    try:
        return get_or_create_conversation(
            user,
            str(payload.get("other_user_id") or ""),
            payload.get("project_id"),
        )
    except MarketplaceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.get("/api/conversations/{conversation_id}/messages")
def api_get_messages(
    conversation_id: str,
    user: UserProfile = Depends(_require_user),
) -> List[Dict[str, Any]]:
    try:
        return get_messages(conversation_id, user)
    except MarketplaceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post("/api/conversations/{conversation_id}/messages")
async def api_send_message(
    conversation_id: str,
    payload: Dict[str, Any] = Body(...),
    user: UserProfile = Depends(_require_user),
) -> Dict[str, Any]:
    try:
        msg = save_message(
            conversation_id,
            user,
            str(payload.get("body") or ""),
            payload.get("attachment_file_id"),
            payload.get("attachment_name"),
        )
        await ws_manager.broadcast(conversation_id, {"type": "message", "message": msg})
        return msg
    except MarketplaceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.websocket("/ws/chat/{conversation_id}")
async def ws_chat_endpoint(websocket: WebSocket, conversation_id: str, token: str = Query(default="")) -> None:
    tok = (token or "").strip() or (websocket.cookies.get(SESSION_COOKIE_NAME) or "").strip()
    user = get_user_by_token(tok)
    if not user or not can_access_conversation(conversation_id, user):
        await websocket.close(code=1008)
        return
    await ws_manager.connect(conversation_id, websocket)
    try:
        while True:
            data = await websocket.receive_json()
            body = str(data.get("body") or "").strip()
            att_id = data.get("attachment_file_id")
            att_name = data.get("attachment_name")
            if body or att_id:
                try:
                    msg = save_message(conversation_id, user, body, att_id, att_name)
                    await ws_manager.broadcast(conversation_id, {"type": "message", "message": msg})
                except MarketplaceError as exc:
                    await websocket.send_json({"type": "error", "detail": exc.message})
    except WebSocketDisconnect:
        ws_manager.disconnect(conversation_id, websocket)
    except Exception:
        ws_manager.disconnect(conversation_id, websocket)


@router.get("/api/notifications")
def api_platform_notifications(user: UserProfile = Depends(_require_user)) -> Dict[str, Any]:
    return list_platform_notifications(user)


@router.post("/api/notifications/read")
def api_mark_platform_read(user: UserProfile = Depends(_require_user)) -> Dict[str, int]:
    return {"marked_read": mark_platform_notifications_read(user)}


# ---------- Reviews, Reports/Disputes & Admin Moderation ----------

@router.post("/api/marketplace/projects/{project_id}/reviews")
def api_create_review(
    project_id: str,
    payload: Dict[str, Any] = Body(...),
    user: UserProfile = Depends(_require_user),
) -> Dict[str, Any]:
    try:
        return create_review(project_id, user, int(payload.get("rating") or 0), str(payload.get("comment") or ""))
    except MarketplaceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.get("/api/users/{user_id}/reviews")
def api_get_user_reviews(user_id: str) -> List[Dict[str, Any]]:
    return list_reviews_for_user(user_id)


@router.post("/api/reports")
def api_create_report(
    payload: Dict[str, Any] = Body(...),
    user: UserProfile = Depends(_require_user),
) -> Dict[str, Any]:
    try:
        return create_report_or_dispute(
            user,
            str(payload.get("target_type") or ""),
            str(payload.get("target_id") or ""),
            str(payload.get("reason") or ""),
            str(payload.get("description") or ""),
        )
    except MarketplaceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.get("/api/admin/dashboard")
def api_admin_dashboard(user: UserProfile = Depends(_require_user)) -> Dict[str, Any]:
    try:
        return get_admin_dashboard(user)
    except MarketplaceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.patch("/api/admin/users/{target_user_id}/suspend")
def api_admin_suspend(
    target_user_id: str,
    payload: Dict[str, Any] = Body(...),
    user: UserProfile = Depends(_require_user),
) -> Dict[str, Any]:
    try:
        return admin_toggle_user_suspension(user, target_user_id, bool(payload.get("suspend")))
    except MarketplaceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.patch("/api/admin/disputes/{dispute_id}")
def api_admin_dispute(
    dispute_id: str,
    payload: Dict[str, Any] = Body(...),
    user: UserProfile = Depends(_require_user),
) -> Dict[str, Any]:
    try:
        return admin_update_dispute(user, dispute_id, str(payload.get("status") or ""), str(payload.get("admin_note") or ""))
    except MarketplaceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.delete("/api/admin/projects/{project_id}")
def api_admin_delete_project(
    project_id: str,
    user: UserProfile = Depends(_require_user),
) -> Dict[str, Any]:
    try:
        deleted = admin_delete_project(user, project_id)
        return {"deleted": deleted, "project_id": project_id}
    except MarketplaceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
