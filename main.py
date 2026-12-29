"""BriefReady FastAPI application — secured routes, middleware, and auth by default."""

from __future__ import annotations

import os
import secrets
from contextlib import asynccontextmanager
from typing import Dict, List, Optional

# Load <project-root>/.env ONCE before importing any AI, database, payment, or router services.
from services.env_loader import PROJECT_ROOT, load_project_env

load_project_env()

from fastapi import Cookie, Depends, FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from schemas import (
    AnalysisResponse,
    AnalyzeRequest,
    AssignClientRequest,
    AssistantChatRequest,
    AssistantChatResponse,
    AssistantHistoryResponse,
    AuthResponse,
    BriefPdfExportRequest,
    BriefVersionCreateRequest,
    BriefVersionRecord,
    ClientRespondRequest,
    CompareRequest,
    CompareResponse,
    DecisionUpdateRequest,
    DemoPreset,
    ExtractResponse,
    ForgotPasswordRequest,
    FreelancerReviewRequest,
    HealthResponse,
    LoginRequest,
    ProjectDetail,
    ProjectSummary,
    ReadinessBreakdown,
    ReadinessRecalcRequest,
    RecommendationUpdateRequest,
    RegisterRequest,
    ResetPasswordRequest,
    UserProfile,
    VerifyEmailRequest,
    WorkflowApproveRequest,
    WorkflowDashboardResponse,
    WorkflowDraftSaveRequest,
    WorkflowRecord,
    WorkflowVerifyItemRequest,
)
from services.ai_assistant import run_assistant_chat
from services.analyzer import (
    AnalysisInputError,
    analyze_brief,
    compare_client_messages,
    recalculate_readiness,
)
from services.auth import (
    AuthError,
    SESSION_COOKIE_NAME,
    SESSION_MAX_AGE_SECONDS,
    authenticate_user,
    confirm_email_verification,
    extract_session_token,
    get_user_by_token,
    is_demo_mode,
    list_demo_accounts_public,
    lookup_session_status,
    register_user,
    request_email_verification,
    request_password_reset,
    reset_password_with_token,
    revoke_session,
)
from services.database import (
    assign_project_client,
    clear_assistant_history,
    delete_project,
    get_assistant_history,
    get_brief_version,
    get_db_backend_info,
    get_project,
    init_db,
    list_projects,
    save_brief_version,
    save_project_analysis,
    update_decision,
    update_recommendation_decision,
)
from services.email_service import get_email_provider_status
from services.extractor import FileExtractionError, extract_document_text, get_demo_presets
from services.llm_provider import (
    detect_configured_provider,
    get_configured_model,
    get_gemini_api_version,
    get_provider_status,
)
from services.payments import get_payment_gateway_status
from services.pdf_export import generate_brief_pdf
from services.rate_limit import client_ip, enforce_rate_limit
from services.workflow import (
    WorkflowError,
    approve_and_send_final_response,
    client_respond_to_questions,
    delete_workflow,
    freelancer_review_and_send_questions,
    get_workflow_by_id,
    get_workflow_dashboard,
    mark_notifications_read,
    save_client_draft,
    submit_client_draft,
    verify_workflow_item,
)

ROOT = PROJECT_ROOT
IS_PRODUCTION = (os.getenv("BRIEFREADY_ENV") or "").strip().lower() == "production"
ENABLE_DOCS = (os.getenv("BRIEFREADY_ENABLE_DOCS") or ("0" if IS_PRODUCTION else "1")).strip().lower() in ("1", "true", "yes")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    st = get_provider_status()
    diag = st["diagnostics"]
    print(
        "[BriefReady AI Config] "
        f".env found={diag['dotenv_exists']} ({diag['dotenv_path']}) | "
        f"LLM_PROVIDER={st['preferred_provider'] or '(unset)'} | "
        f"GEMINI_API_KEY detected={diag['gemini_api_key_detected']} | "
        f"mode={st['mode']} | demo_mode={is_demo_mode()}"
        + (f" | model={st['active_model']}" if st["active_model"] else "")
    )
    for w in st["warnings"]:
        print(f"[BriefReady AI Config Warning] {w}")
    yield


app = FastAPI(
    title="BriefReady AI Freelance Marketplace",
    version="3.0.0",
    lifespan=lifespan,
    docs_url="/docs" if ENABLE_DOCS else None,
    redoc_url="/redoc" if ENABLE_DOCS else None,
    openapi_url="/openapi.json" if ENABLE_DOCS else None,
)

# Restrict CORS strictly to configured origins (same-origin by default)
allowed_origins = [
    o.strip()
    for o in (os.getenv("BRIEFREADY_ALLOWED_ORIGINS") or "").split(",")
    if o.strip()
]
if allowed_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-Session-Token"],
    )


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next) -> Response:
    response = await call_next(request)
    allow_dev_preview = (not IS_PRODUCTION) and (
        (os.getenv("BRIEFREADY_ALLOW_DEV_PREVIEW") or "").strip().lower() in ("1", "true", "yes")
    )
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    if not allow_dev_preview:
        response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    # microphone=(self) preserves the Voice Assistant while blocking camera/geolocation
    response.headers.setdefault("Permissions-Policy", "camera=(), geolocation=(), microphone=(self)")
    frame_ancestors = "" if allow_dev_preview else "frame-ancestors 'none'; "
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; "
        "script-src 'self' https://checkout.razorpay.com; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: https:; "
        "connect-src 'self' ws: wss: https://api.razorpay.com https://checkout.razorpay.com; "
        "frame-src https://api.razorpay.com https://checkout.razorpay.com; "
        f"base-uri 'self'; {frame_ancestors}object-src 'none'",
    )
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "").lower()
    if proto == "https" or IS_PRODUCTION:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")

from routers.marketplace_routes import router as marketplace_router
app.include_router(marketplace_router)


def _get_api_token() -> str:
    return (os.getenv("BRIEFREADY_API_TOKEN") or "").strip()


def _set_session_cookie(response: Response, token: str, request: Request) -> None:
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "").lower()
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        path="/",
        secure=IS_PRODUCTION or proto == "https",
    )


def _clear_session_cookie(response: Response) -> None:
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/", samesite="lax", httponly=True)


def _extract_session_token(
    x_session_token: Optional[str] = Header(default=None),
    authorization: Optional[str] = Header(default=None),
    cookie_token: Optional[str] = None,
) -> Optional[str]:
    return extract_session_token(
        x_session_token=x_session_token,
        authorization=authorization,
        cookie_token=cookie_token,
        api_token=_get_api_token(),
    )


def get_current_user_optional(
    x_session_token: Optional[str] = Header(default=None),
    authorization: Optional[str] = Header(default=None),
    session_cookie: Optional[str] = Cookie(default=None, alias=SESSION_COOKIE_NAME),
) -> Optional[UserProfile]:
    tok = _extract_session_token(x_session_token, authorization, session_cookie)
    if not tok:
        return None
    return get_user_by_token(tok)


def require_bearer_token(
    authorization: Optional[str] = Header(default=None),
) -> None:
    """Optional extra Bearer-token guard when BRIEFREADY_API_TOKEN is configured."""
    expected = _get_api_token()
    if expected:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(
                status_code=401,
                detail="Missing or invalid Authorization header. Provide Bearer token.",
            )
        provided = authorization[len("Bearer "):].strip()
        if not secrets.compare_digest(provided, expected):
            raise HTTPException(status_code=401, detail="Invalid bearer token.")


def require_authenticated_user(
    authorization: Optional[str] = Header(default=None),
    x_session_token: Optional[str] = Header(default=None),
    session_cookie: Optional[str] = Cookie(default=None, alias=SESSION_COOKIE_NAME),
) -> UserProfile:
    """Mandatory authentication by default for every route that reads or changes private data."""
    require_bearer_token(authorization=authorization)
    tok = _extract_session_token(x_session_token, authorization, session_cookie)
    status, user = lookup_session_status(tok)
    if status == "ok" and user:
        return user
    if status in ("expired", "invalid"):
        raise HTTPException(status_code=401, detail="Your session has expired. Please sign in again.")
    if status == "suspended":
        raise HTTPException(status_code=403, detail="Your account is suspended. Contact an administrator.")
    raise HTTPException(status_code=401, detail="Authentication required. Please sign in.")


def _check_project_access(detail: ProjectDetail, user: UserProfile, owner_only: bool = False) -> None:
    """Strict ownership check: ONLY owner, assigned client_email (read/collab), or admin."""
    if user.role == "admin":
        return
    is_owner = detail.owner_id == user.id
    if owner_only:
        if not is_owner:
            raise HTTPException(status_code=403, detail="Only the project owner or an admin can perform this action.")
        return
    is_assigned = bool(detail.client_email) and detail.client_email.lower() == user.email.lower()
    if not (is_owner or is_assigned):
        raise HTTPException(status_code=403, detail="You do not have access to this project.")


@app.get("/", response_class=HTMLResponse)
def home() -> str:
    return (ROOT / "static" / "index.html").read_text(encoding="utf-8")


@app.get("/api/health", response_model=HealthResponse)
def health() -> HealthResponse:
    provider, key = detect_configured_provider()
    llm_configured = bool(provider and key)
    email_st = get_email_provider_status()
    pay_st = get_payment_gateway_status()
    db_info = get_db_backend_info()
    from services.uploads import get_storage_info

    st_info = get_storage_info()
    return HealthResponse(
        status="ok",
        app="BriefReady",
        version="3.0.0",
        auth_required=bool(_get_api_token()),
        require_login=True,
        demo_mode=is_demo_mode(),
        email_configured=bool(email_st["configured"]),
        razorpay_test_configured=bool(pay_st["razorpay_sandbox_configured"]),
        llm_configured=llm_configured,
        llm_provider=provider if llm_configured else None,
        llm_model=get_configured_model(provider) if llm_configured else None,
        llm_api_version=get_gemini_api_version() if (llm_configured and provider == "gemini") else None,
        analysis_mode=f"llm:{provider}" if llm_configured else "heuristic_fallback",
        assistant_mode=f"llm:{provider}" if llm_configured else "briefready_local_ai",
        db_backend=str(db_info["backend"]),
        db_pooled=bool(db_info["pooled"]),
        storage_backend=str(st_info["storage_backend"]),
        storage_configured=bool(st_info["storage_configured"]),
        websocket_supported=not bool((os.getenv("VERCEL") or "").strip() or (os.getenv("VERCEL_ENV") or "").strip()),
    )


# ---------- Individual User, Freelancer, Client & Admin Auth Routes ----------

@app.get("/api/auth/demo-accounts")
def api_demo_accounts() -> List[Dict[str, str]]:
    if not is_demo_mode():
        raise HTTPException(status_code=404, detail="Demo mode is disabled.")
    # Ensure schema & demo accounts exist on serverless cold starts (e.g. Vercel /tmp DB)
    init_db()
    return list_demo_accounts_public()


@app.post("/api/auth/register", response_model=AuthResponse)
def api_register(payload: RegisterRequest, request: Request, response: Response) -> AuthResponse:
    enforce_rate_limit("auth_register", client_ip(request), max_requests=10, window_seconds=300)
    try:
        auth = register_user(payload.full_name, payload.email, payload.password, payload.role)
        _set_session_cookie(response, auth.token, request)
        return auth
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@app.post("/api/auth/login", response_model=AuthResponse)
def api_login(payload: LoginRequest, request: Request, response: Response) -> AuthResponse:
    ip = client_ip(request)
    enforce_rate_limit("auth_login_ip", ip, max_requests=15, window_seconds=60)
    enforce_rate_limit("auth_login_email", (payload.email or "").strip().lower()[:120], max_requests=10, window_seconds=60)
    try:
        auth = authenticate_user(payload.email, payload.password, payload.expected_role)
        _set_session_cookie(response, auth.token, request)
        return auth
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@app.post("/api/auth/logout")
def api_logout(
    response: Response,
    x_session_token: Optional[str] = Header(default=None),
    authorization: Optional[str] = Header(default=None),
    session_cookie: Optional[str] = Cookie(default=None, alias=SESSION_COOKIE_NAME),
) -> Dict[str, bool]:
    tok = _extract_session_token(x_session_token, authorization, session_cookie)
    revoked = revoke_session(tok)
    _clear_session_cookie(response)
    return {"logged_out": revoked}


@app.get("/api/auth/me", response_model=UserProfile)
def api_me(user: UserProfile = Depends(require_authenticated_user)) -> UserProfile:
    return user


@app.post("/api/auth/resend-verification")
def api_resend_verification(
    request: Request,
    user: UserProfile = Depends(require_authenticated_user),
) -> Dict[str, object]:
    enforce_rate_limit("email_verify_resend", f"{user.id}:{client_ip(request)}", max_requests=5, window_seconds=300)
    return request_email_verification(user)


@app.post("/api/auth/verify-email")
def api_verify_email(payload: VerifyEmailRequest, request: Request) -> Dict[str, object]:
    enforce_rate_limit("email_verify_confirm", client_ip(request), max_requests=15, window_seconds=300)
    try:
        return confirm_email_verification(payload.token)
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@app.post("/api/auth/forgot-password")
def api_forgot_password(payload: ForgotPasswordRequest, request: Request) -> Dict[str, object]:
    ip = client_ip(request)
    enforce_rate_limit("pwd_reset_ip", ip, max_requests=8, window_seconds=300)
    enforce_rate_limit("pwd_reset_email", (payload.email or "").strip().lower()[:120], max_requests=4, window_seconds=300)
    return request_password_reset(payload.email)


@app.post("/api/auth/reset-password")
def api_reset_password(payload: ResetPasswordRequest, request: Request, response: Response) -> Dict[str, object]:
    enforce_rate_limit("pwd_reset_confirm", client_ip(request), max_requests=10, window_seconds=300)
    try:
        res = reset_password_with_token(payload.token, payload.new_password)
        _clear_session_cookie(response)
        return res
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


# ---------- Presets & Extraction ----------

@app.get("/api/presets", response_model=List[DemoPreset])
def list_presets() -> List[DemoPreset]:
    return get_demo_presets()


@app.post("/api/extract", response_model=ExtractResponse)
async def extract_file(
    request: Request,
    file: UploadFile = File(...),
    user: UserProfile = Depends(require_authenticated_user),
) -> ExtractResponse:
    enforce_rate_limit("extract", f"{user.id}:{client_ip(request)}", max_requests=20, window_seconds=60)
    from services.extractor import MAX_FILE_SIZE_BYTES

    content = await file.read(MAX_FILE_SIZE_BYTES + 1)
    filename = file.filename or "uploaded_file"
    try:
        file_type, text = extract_document_text(filename, content)
    except FileExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return ExtractResponse(
        filename=filename,
        file_type=file_type,
        char_count=len(text),
        text=text,
    )


@app.post("/api/analyze", response_model=AnalysisResponse)
def api_analyze(
    payload: AnalyzeRequest,
    request: Request,
    user: UserProfile = Depends(require_authenticated_user),
) -> AnalysisResponse:
    enforce_rate_limit("ai_analyze", f"{user.id}:{client_ip(request)}", max_requests=20, window_seconds=60)
    try:
        result = analyze_brief(payload.text, payload.project_name or "Untitled project")
    except AnalysisInputError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    if payload.save_project:
        client_email = user.email if user.role in ("client", "project_owner") else None
        result = save_project_analysis(result, owner_id=user.id, client_email=client_email)
    return result


@app.post("/api/readiness", response_model=ReadinessBreakdown)
def api_readiness(
    payload: ReadinessRecalcRequest,
    _user: UserProfile = Depends(require_authenticated_user),
) -> ReadinessBreakdown:
    return recalculate_readiness(
        payload.requirements,
        payload.contradictions_count,
        payload.questions,
    )


@app.post("/api/compare", response_model=CompareResponse)
def api_compare(
    payload: CompareRequest,
    _user: UserProfile = Depends(require_authenticated_user),
) -> CompareResponse:
    try:
        return compare_client_messages(
            payload.previous_text,
            payload.new_text,
            payload.project_name or "Untitled project",
        )
    except AnalysisInputError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


# ---------- SQLite Persistence & Project History Routes (strict ownership) ----------

@app.get("/api/projects", response_model=List[ProjectSummary])
def api_list_projects(user: UserProfile = Depends(require_authenticated_user)) -> List[ProjectSummary]:
    return list_projects(viewer=user)


@app.get("/api/projects/{project_id}", response_model=ProjectDetail)
def api_get_project(
    project_id: str,
    user: UserProfile = Depends(require_authenticated_user),
) -> ProjectDetail:
    detail = get_project(project_id)
    if not detail:
        raise HTTPException(status_code=404, detail="Project not found.")
    _check_project_access(detail, user)
    return detail


@app.patch("/api/projects/{project_id}/assign-client", response_model=ProjectDetail)
def api_assign_client(
    project_id: str,
    payload: AssignClientRequest,
    user: UserProfile = Depends(require_authenticated_user),
) -> ProjectDetail:
    existing = get_project(project_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Project not found.")
    _check_project_access(existing, user, owner_only=True)
    detail = assign_project_client(project_id, payload.client_email)
    if not detail:
        raise HTTPException(status_code=404, detail="Project not found.")
    return detail


@app.delete("/api/projects/{project_id}")
def api_delete_project(
    project_id: str,
    user: UserProfile = Depends(require_authenticated_user),
) -> Dict[str, object]:
    existing = get_project(project_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Project not found.")
    _check_project_access(existing, user, owner_only=True)
    deleted = delete_project(project_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Project not found.")
    return {"deleted": True, "project_id": project_id}


@app.patch("/api/projects/{project_id}/decisions", response_model=ProjectDetail)
def api_update_decision(
    project_id: str,
    payload: DecisionUpdateRequest,
    user: UserProfile = Depends(require_authenticated_user),
) -> ProjectDetail:
    existing = get_project(project_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Project not found.")
    _check_project_access(existing, user)
    detail = update_decision(
        project_id,
        payload.question_id,
        payload.status,
        payload.client_reply or "",
    )
    if not detail:
        raise HTTPException(status_code=404, detail="Project not found.")
    return detail


@app.patch("/api/projects/{project_id}/recommendations", response_model=ProjectDetail)
def api_update_recommendation(
    project_id: str,
    payload: RecommendationUpdateRequest,
    user: UserProfile = Depends(require_authenticated_user),
) -> ProjectDetail:
    existing = get_project(project_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Project not found.")
    _check_project_access(existing, user)
    detail = update_recommendation_decision(project_id, payload.rec_id, payload.decision)
    if not detail:
        raise HTTPException(status_code=404, detail="Project not found.")
    return detail


def _safe_pdf_filename(name: str) -> str:
    import re as _re
    slug = _re.sub(r"[^a-zA-Z0-9]+", "-", (name or "brief").strip().lower()).strip("-")[:60]
    return f"{slug or 'briefready-brief'}.pdf"


@app.post("/api/briefs/export-pdf")
def api_export_brief_pdf(
    payload: BriefPdfExportRequest,
    _user: UserProfile = Depends(require_authenticated_user),
) -> Response:
    pdf_bytes = generate_brief_pdf(
        project_name=payload.project_name,
        markdown_content=payload.markdown,
        subtitle=payload.subtitle or "Actionable & Traceable Project Brief",
        approval_status=payload.approval_status or "Draft — Human Review Required",
    )
    fname = _safe_pdf_filename(payload.project_name)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@app.get("/api/projects/{project_id}/export-pdf")
def api_export_project_pdf(
    project_id: str,
    user: UserProfile = Depends(require_authenticated_user),
) -> Response:
    existing = get_project(project_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Project not found.")
    _check_project_access(existing, user)
    latest_md = existing.brief_versions[0].content if existing.brief_versions else existing.analysis.brief
    pdf_bytes = generate_brief_pdf(
        project_name=existing.project_name,
        markdown_content=latest_md,
        subtitle=f"Project Readiness: {existing.readiness_score}% · Language: {existing.language_name}",
        approval_status=existing.analysis.approval_status or "Draft — Human Review Required",
    )
    fname = _safe_pdf_filename(existing.project_name)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@app.post("/api/projects/{project_id}/brief-versions", response_model=BriefVersionRecord)
def api_create_brief_version(
    project_id: str,
    payload: BriefVersionCreateRequest,
    user: UserProfile = Depends(require_authenticated_user),
) -> BriefVersionRecord:
    existing = get_project(project_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Project not found.")
    _check_project_access(existing, user)
    ver = save_brief_version(project_id, payload.content, payload.note or "Manual edit")
    if not ver:
        raise HTTPException(status_code=404, detail="Project not found.")
    return ver


@app.get("/api/projects/{project_id}/brief-versions/{version_id}", response_model=BriefVersionRecord)
def api_get_brief_version(
    project_id: str,
    version_id: int,
    user: UserProfile = Depends(require_authenticated_user),
) -> BriefVersionRecord:
    existing = get_project(project_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Project not found.")
    _check_project_access(existing, user)
    ver = get_brief_version(project_id, version_id)
    if not ver:
        raise HTTPException(status_code=404, detail="Brief version not found.")
    return ver


@app.get("/api/projects/{project_id}/brief-versions/{version_id}/export-pdf")
def api_export_brief_version_pdf(
    project_id: str,
    version_id: int,
    user: UserProfile = Depends(require_authenticated_user),
) -> Response:
    existing = get_project(project_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Project not found.")
    _check_project_access(existing, user)
    ver = get_brief_version(project_id, version_id)
    if not ver:
        raise HTTPException(status_code=404, detail="Brief version not found.")
    pdf_bytes = generate_brief_pdf(
        project_name=f"{existing.project_name} (v{ver.version_number})",
        markdown_content=ver.content,
        subtitle=f"Saved Version v{ver.version_number} · {ver.note}",
        approval_status=existing.analysis.approval_status or "Saved Version",
    )
    fname = _safe_pdf_filename(f"{existing.project_name}-v{ver.version_number}")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


# ---------- Dedicated BriefReady AI Assistant Routes (auth + rate limit) ----------

@app.post("/api/assistant/chat", response_model=AssistantChatResponse)
def api_assistant_chat(
    payload: AssistantChatRequest,
    request: Request,
    user: UserProfile = Depends(require_authenticated_user),
) -> AssistantChatResponse:
    enforce_rate_limit("assistant_chat", f"{user.id}:{client_ip(request)}", max_requests=25, window_seconds=60)
    if payload.project_id:
        existing = get_project(payload.project_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Project not found.")
        _check_project_access(existing, user)
    return run_assistant_chat(
        user_message=payload.message,
        user_key=user.id,
        role_context=user.role,
        project_id=payload.project_id,
        language=payload.language,
        analysis_snapshot=payload.analysis_snapshot,
    )


@app.get("/api/assistant/history", response_model=AssistantHistoryResponse)
def api_assistant_history(
    request: Request,
    project_id: Optional[str] = None,
    user: UserProfile = Depends(require_authenticated_user),
) -> AssistantHistoryResponse:
    enforce_rate_limit("assistant_history", f"{user.id}:{client_ip(request)}", max_requests=60, window_seconds=60)
    if project_id:
        existing = get_project(project_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Project not found.")
        _check_project_access(existing, user)
    scope = project_id or "workspace"
    provider, key = detect_configured_provider()
    llm_ok = bool(provider and key)
    return AssistantHistoryResponse(
        messages=get_assistant_history(user.id, scope, limit=40),
        engine=f"llm:{provider}" if llm_ok else "briefready_local_ai",
        engine_label=f"Live LLM: {provider}" if llm_ok else "Rule-Based Assistant (no LLM key configured)",
        is_llm_configured=llm_ok,
    )


@app.delete("/api/assistant/history")
def api_clear_assistant_history(
    project_id: Optional[str] = None,
    user: UserProfile = Depends(require_authenticated_user),
) -> Dict[str, object]:
    if project_id:
        existing = get_project(project_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Project not found.")
        _check_project_access(existing, user)
    scope = project_id or "workspace"
    removed = clear_assistant_history(user.id, scope)
    return {"cleared": True, "deleted_count": removed}


# ---------- Client <-> Freelancer Draft, Q&A, Re-Split & Approval Workflow ----------

@app.get("/api/workflow", response_model=WorkflowDashboardResponse)
def api_workflow_dashboard(
    user: UserProfile = Depends(require_authenticated_user),
) -> WorkflowDashboardResponse:
    return get_workflow_dashboard(user)


@app.post("/api/workflow/drafts", response_model=WorkflowRecord)
def api_workflow_save_draft(
    payload: WorkflowDraftSaveRequest,
    user: UserProfile = Depends(require_authenticated_user),
) -> WorkflowRecord:
    try:
        return save_client_draft(
            user=user,
            project_name=payload.project_name,
            details_text=payload.details_text,
            budget_hint=payload.budget_hint or "",
            timeline_hint=payload.timeline_hint or "",
            freelancer_email=payload.freelancer_email or "",
            workflow_id=payload.workflow_id,
        )
    except WorkflowError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@app.post("/api/workflow/drafts/{workflow_id}/submit", response_model=WorkflowRecord)
def api_workflow_submit_draft(
    workflow_id: str,
    user: UserProfile = Depends(require_authenticated_user),
) -> WorkflowRecord:
    try:
        return submit_client_draft(workflow_id, user)
    except WorkflowError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@app.get("/api/workflow/{workflow_id}", response_model=WorkflowRecord)
def api_workflow_get(
    workflow_id: str,
    user: UserProfile = Depends(require_authenticated_user),
) -> WorkflowRecord:
    try:
        return get_workflow_by_id(workflow_id, user)
    except WorkflowError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@app.post("/api/workflow/{workflow_id}/freelancer-review", response_model=WorkflowRecord)
def api_workflow_freelancer_review(
    workflow_id: str,
    payload: FreelancerReviewRequest,
    user: UserProfile = Depends(require_authenticated_user),
) -> WorkflowRecord:
    try:
        return freelancer_review_and_send_questions(
            workflow_id=workflow_id,
            user=user,
            overall_opinion=payload.overall_opinion,
            feedback_items=payload.items,
        )
    except WorkflowError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@app.post("/api/workflow/{workflow_id}/client-respond", response_model=WorkflowRecord)
def api_workflow_client_respond(
    workflow_id: str,
    payload: ClientRespondRequest,
    user: UserProfile = Depends(require_authenticated_user),
) -> WorkflowRecord:
    try:
        return client_respond_to_questions(
            workflow_id=workflow_id,
            user=user,
            answers=payload.answers,
            extra_notes=payload.extra_notes or "",
        )
    except WorkflowError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@app.post("/api/workflow/{workflow_id}/approve", response_model=WorkflowRecord)
def api_workflow_approve(
    workflow_id: str,
    payload: WorkflowApproveRequest,
    user: UserProfile = Depends(require_authenticated_user),
) -> WorkflowRecord:
    try:
        return approve_and_send_final_response(
            workflow_id=workflow_id,
            user=user,
            closing_note=payload.closing_note or "",
            overrides=payload.overrides,
        )
    except WorkflowError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@app.delete("/api/workflow/{workflow_id}")
def api_workflow_delete(
    workflow_id: str,
    user: UserProfile = Depends(require_authenticated_user),
) -> Dict[str, object]:
    try:
        deleted = delete_workflow(workflow_id, user)
        return {"deleted": deleted, "workflow_id": workflow_id}
    except WorkflowError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@app.post("/api/workflow/{workflow_id}/verify-item", response_model=WorkflowRecord)
def api_workflow_verify_item(
    workflow_id: str,
    payload: WorkflowVerifyItemRequest,
    user: UserProfile = Depends(require_authenticated_user),
) -> WorkflowRecord:
    try:
        return verify_workflow_item(
            workflow_id=workflow_id,
            user=user,
            item_id=payload.item_id,
            action=payload.action,
            note=payload.note or "",
            question=payload.question or "",
        )
    except WorkflowError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@app.get("/api/workflow/{workflow_id}/export-pdf")
def api_workflow_export_pdf(
    workflow_id: str,
    user: UserProfile = Depends(require_authenticated_user),
) -> Response:
    try:
        wf = get_workflow_by_id(workflow_id, user)
    except WorkflowError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    from services.brief_builder import build_workflow_final_brief

    if wf.final_response_text.strip():
        md_content = wf.final_response_text
        status_lbl = "Approved — Final Brief Delivered"
    else:
        all_items = [*wf.confirmed_items, *wf.unconfirmed_items, *wf.excluded_items]
        status_lbl = f"In Progress ({wf.status.replace('_', ' ').title()})"
        md_content = build_workflow_final_brief(
            project_name=wf.project_name,
            client_name=wf.client_name,
            client_email=wf.client_email,
            freelancer_email=wf.freelancer_email or "",
            details_text=wf.details_text,
            budget_hint=wf.budget_hint,
            timeline_hint=wf.timeline_hint,
            items=all_items,
            clarification_history=wf.clarification_history,
            history_log=wf.history_log,
            freelancer_opinion=wf.freelancer_opinion,
            client_extra_notes=wf.client_extra_notes,
            closing_note="",
            readiness_score=wf.readiness_score,
            round_number=wf.round_number,
            approved_by="Pending approval",
            approved_at="Pending",
            status_label=status_lbl,
        )
    pdf_bytes = generate_brief_pdf(
        project_name=wf.project_name,
        markdown_content=md_content,
        subtitle=f"Client: {wf.client_name} · Clarity: {wf.readiness_score}% · Rounds: {wf.round_number}",
        approval_status=status_lbl,
    )
    fname = _safe_pdf_filename(f"{wf.project_name}-workflow-brief")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@app.post("/api/workflow/notifications/read")
def api_workflow_mark_read(
    user: UserProfile = Depends(require_authenticated_user),
) -> Dict[str, int]:
    return {"marked_read": mark_notifications_read(user)}
