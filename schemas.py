"""Pydantic v2 schemas for BriefReady API and internal analysis payloads."""

from __future__ import annotations

from typing import Dict, List, Literal, Optional
from pydantic import BaseModel, Field, field_validator, model_validator

RequirementStatus = Literal["confirmed", "unclear", "conflict", "missing"]
HighlightLabel = Literal["stated", "vague", "conflict"]
RiskLevel = Literal["high", "medium", "low"]
Priority = Literal["high", "medium", "low"]
IntegrationSource = Literal["client_stated", "ai_suggested"]
RecommendationDecision = Literal["pending", "accept", "discuss", "reject"]
QuestionStatus = Literal["pending", "answered", "needs_clarification"]


# ---------- Requests ----------

class AnalyzeRequest(BaseModel):
    text: str = Field(..., min_length=1, description="Raw client message or extracted document text.")
    project_name: Optional[str] = Field(default="Untitled project", max_length=160)
    save_project: bool = Field(default=False, description="Persist this analysis into SQLite project history.")


class ReadinessRecalcRequest(BaseModel):
    requirements: List[RequirementItem]
    contradictions_count: int = Field(default=0, ge=0)
    questions: List[QuestionItem] = Field(default_factory=list)


class CompareRequest(BaseModel):
    previous_text: str = Field(..., min_length=1)
    new_text: str = Field(..., min_length=1)
    project_name: Optional[str] = Field(default="Untitled project", max_length=160)


class DecisionUpdateRequest(BaseModel):
    question_id: str
    status: QuestionStatus
    client_reply: Optional[str] = Field(default="", max_length=5000)


class RecommendationUpdateRequest(BaseModel):
    rec_id: str
    decision: RecommendationDecision


class BriefVersionCreateRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=100000)
    note: Optional[str] = Field(default="Manual edit", max_length=240)


class ProjectCreateRequest(BaseModel):
    project_name: str = Field(..., min_length=1, max_length=160)
    source_text: str = Field(..., min_length=1)


# ---------- Core Analysis Models ----------

class SourceHighlight(BaseModel):
    start: int = Field(..., ge=0)
    end: int = Field(..., ge=0)
    quote: str
    label: HighlightLabel
    requirement_item: str
    note: Optional[str] = None


class RequirementItem(BaseModel):
    id: str
    item: str
    status: RequirementStatus
    evidence_quote: Optional[str] = None
    verified_quote: bool = False
    verification_note: Optional[str] = None
    start_offset: Optional[int] = None
    end_offset: Optional[int] = None
    reason: str
    clarification_needed: str
    category: str = "functional"


class ExcludedRequirementItem(BaseModel):
    id: str
    item: str
    evidence_quote: str
    verified_quote: bool = True
    start_offset: Optional[int] = None
    end_offset: Optional[int] = None
    reason: str
    category: str = "functional"


class BriefPdfExportRequest(BaseModel):
    project_name: str = Field(default="Untitled project", max_length=160)
    markdown: str = Field(..., min_length=1, max_length=120000)
    subtitle: Optional[str] = Field(default="Actionable & Traceable Project Brief", max_length=240)
    approval_status: Optional[str] = Field(default="Draft — Human Review Required", max_length=160)


class LanguageInfo(BaseModel):
    code: str
    name: str
    confidence: float = Field(..., ge=0.0, le=1.0)
    script_detected: str
    reply_language: str
    note: str


class IntentDecoder(BaseModel):
    likely_goal: str
    client_references: List[str] = Field(default_factory=list)
    unspecified_details: List[str] = Field(default_factory=list)
    interpretation_warning: str = (
        "This is an AI/rule interpretation of intent, not confirmed scope."
    )


class ContradictionItem(BaseModel):
    id: str
    title: str
    severity: RiskLevel
    detail: str
    evidence_quotes: List[str] = Field(default_factory=list)
    resolution_needed: str


class DependencyItem(BaseModel):
    id: str
    requirement: str
    suggested_dependency: str
    reason: str
    confirmed_scope: bool = False
    status_label: str = "Suggestion to confirm — not automatic scope"


class CommunicationRisk(BaseModel):
    id: str
    category: str
    level: RiskLevel
    signal: str
    evidence_quote: Optional[str] = None
    collaboration_note: str
    suggested_approach: str


class ToneMeter(BaseModel):
    overall_risk_level: RiskLevel
    risk_score: int = Field(..., ge=0, le=100)
    signals: List[CommunicationRisk] = Field(default_factory=list)
    framing_note: str = (
        "Signals highlight collaboration and alignment risks, never judgments about the client."
    )


class ScopeCreepRisk(BaseModel):
    id: str
    title: str
    level: RiskLevel
    trigger_gap: str
    impact: str
    mitigation: str


class GuardrailClause(BaseModel):
    id: str
    title: str
    linked_gap: str
    clause_text: str


class BudgetMilestone(BaseModel):
    label: str
    detail: str


class BudgetEffortAnalysis(BaseModel):
    amount: str = "To be confirmed"
    raw_amount: Optional[float] = None
    currency: str = "To be confirmed"
    advance: str = "To be confirmed"
    milestones: List[BudgetMilestone] = Field(default_factory=list)
    deadline: str = "To be confirmed"
    effort_drivers: List[str] = Field(default_factory=list)
    budget_note: str = ""


class IntegrationItem(BaseModel):
    id: str
    name: str
    category: str
    source: IntegrationSource
    evidence_quote: Optional[str] = None
    reason: str
    details_to_confirm: str


class RecommendationItem(BaseModel):
    id: str
    title: str
    reason: str
    effort_hint: str
    decision: RecommendationDecision = "pending"
    confirmed_scope: bool = False
    separation_note: str = "Optional suggestion — never added to approved scope automatically."


class ExpectationItem(BaseModel):
    dimension: Literal["outputs", "deliverables", "responsibilities", "deadlines", "payment"]
    title: str
    current_state: str
    gap_risk: str
    aligned_assumption_to_confirm: str


class QuestionItem(BaseModel):
    id: str
    priority: Priority
    topic: str
    question: str
    question_english: Optional[str] = None
    why_needed: str
    status: QuestionStatus = "pending"
    client_reply: str = ""


class ReplyPack(BaseModel):
    language: str
    whatsapp_draft: str
    email_subject: str
    email_draft: str
    human_review_notice: str = (
        "Human review required before sending any message to the client."
    )


class FailureScenario(BaseModel):
    id: str
    title: str
    likelihood: RiskLevel
    cause: str
    impact: str
    preventive_action: str
    phrasing_note: str = "Possible scenario to plan around — not a prediction."


class RiskSummaryItem(BaseModel):
    level: RiskLevel
    title: str
    detail: str


class ReadinessBreakdown(BaseModel):
    score: int = Field(..., ge=0, le=100)
    confirmed_count: int
    unclear_count: int
    conflict_count: int
    missing_count: int
    answered_questions: int
    open_questions: int
    conflict_penalty: int
    open_question_penalty: int
    formula_note: str


class BriefDraft(BaseModel):
    markdown: str
    version: int = 1
    human_review_required: bool = True


class AnalysisResponse(BaseModel):
    project_id: Optional[str] = None
    project_name: str
    source_text: str
    analysis_mode: str = "heuristic_fallback"
    analysis_mode_label: str = "Heuristic Fallback Mode (rule-based, no LLM key configured)"
    llm_warning: Optional[str] = None
    human_review_required: bool = True
    not_legal_advice_note: str = (
        "Guardrail clauses are project-scoping templates, not legal advice."
    )
    score: int = Field(..., ge=0, le=100)
    readiness: ReadinessBreakdown
    language: LanguageInfo
    intent: IntentDecoder
    confirmed: List[RequirementItem] = Field(default_factory=list)
    unclear: List[RequirementItem] = Field(default_factory=list)
    conflict: List[RequirementItem] = Field(default_factory=list)
    missing: List[RequirementItem] = Field(default_factory=list)
    excluded_requirements: List[ExcludedRequirementItem] = Field(default_factory=list)
    requirements: List[RequirementItem] = Field(default_factory=list)
    highlights: List[SourceHighlight] = Field(default_factory=list)
    contradictions: List[ContradictionItem] = Field(default_factory=list)
    dependencies: List[DependencyItem] = Field(default_factory=list)
    tone_meter: ToneMeter
    scope_creep_risks: List[ScopeCreepRisk] = Field(default_factory=list)
    guardrail_clauses: List[GuardrailClause] = Field(default_factory=list)
    budget_effort: BudgetEffortAnalysis
    integrations: List[IntegrationItem] = Field(default_factory=list)
    recommendations: List[RecommendationItem] = Field(default_factory=list)
    expectations: List[ExpectationItem] = Field(default_factory=list)
    questions: List[QuestionItem] = Field(default_factory=list)
    reply_pack: ReplyPack
    failure_scenarios: List[FailureScenario] = Field(default_factory=list)
    risks: List[RiskSummaryItem] = Field(default_factory=list)
    clarification_history: List[Dict[str, str]] = Field(default_factory=list)
    approval_status: str = "Draft — Human Review Required"
    brief: str
    brief_draft: BriefDraft


# ---------- Change Tracking / Diff ----------

class ChangeEntry(BaseModel):
    item: str
    change_type: Literal["added", "changed", "removed", "unchanged"]
    previous_status: Optional[str] = None
    new_status: Optional[str] = None
    previous_evidence: Optional[str] = None
    new_evidence: Optional[str] = None
    note: str


class CompareResponse(BaseModel):
    project_name: str
    added: List[ChangeEntry] = Field(default_factory=list)
    changed: List[ChangeEntry] = Field(default_factory=list)
    removed: List[ChangeEntry] = Field(default_factory=list)
    unchanged: List[ChangeEntry] = Field(default_factory=list)
    summary: str
    previous_score: int
    new_score: int


# ---------- File Extraction & Presets ----------

class ExtractResponse(BaseModel):
    filename: str
    file_type: str
    char_count: int
    text: str


class DemoPreset(BaseModel):
    id: str
    title: str
    category: str
    language: str
    project_name: str
    text: str
    highlights_hint: str


# ---------- Persistence / History ----------

class BriefVersionRecord(BaseModel):
    id: int
    project_id: str
    version_number: int
    content: str
    note: str
    created_at: str


class ProjectSummary(BaseModel):
    id: str
    project_name: str
    language_name: str
    readiness_score: int
    analysis_mode: str
    confirmed_count: int
    unclear_count: int
    conflict_count: int
    missing_count: int
    owner_id: Optional[str] = None
    client_email: Optional[str] = None
    created_at: str
    updated_at: str


class ProjectDetail(BaseModel):
    id: str
    project_name: str
    source_text: str
    language_name: str
    readiness_score: int
    analysis_mode: str
    analysis: AnalysisResponse
    decisions: Dict[str, Dict[str, str]] = Field(default_factory=dict)
    brief_versions: List[BriefVersionRecord] = Field(default_factory=list)
    owner_id: Optional[str] = None
    client_email: Optional[str] = None
    created_at: str
    updated_at: str


# ---------- LLM Structured Output Validation Schema ----------

class LLMRequirementDraft(BaseModel):
    item: str = Field(..., min_length=2, max_length=120)
    status: RequirementStatus
    evidence_quote: Optional[str] = None
    reason: str = Field(..., min_length=3)
    clarification_needed: str = ""
    category: str = "functional"

    @field_validator("clarification_needed", mode="before")
    @classmethod
    def _none_to_empty(cls, v):
        return "" if v is None else v

    @model_validator(mode="after")
    def _default_question(self):
        # Only confirmed items may go without a follow-up question.
        if self.status != "confirmed" and not self.clarification_needed.strip():
            self.clarification_needed = f"Please clarify the details of: {self.item}."
        return self


class LLMIntentDraft(BaseModel):
    likely_goal: str
    client_references: List[str] = Field(default_factory=list)
    unspecified_details: List[str] = Field(default_factory=list)


class LLMStructuredOutput(BaseModel):
    requirements: List[LLMRequirementDraft] = Field(..., min_length=1)
    excluded_items: List[Dict[str, str]] = Field(default_factory=list)
    intent: Optional[LLMIntentDraft] = None
    extra_questions: List[str] = Field(default_factory=list)


# ---------- Health & Config ----------

class HealthResponse(BaseModel):
    status: str = "ok"
    app: str = "BriefReady"
    version: str = "3.0.0"
    auth_required: bool = False
    require_login: bool = True
    demo_mode: bool = False
    email_configured: bool = False
    razorpay_test_configured: bool = False
    llm_configured: bool = False
    llm_provider: Optional[str] = None
    llm_model: Optional[str] = None
    llm_api_version: Optional[str] = None
    analysis_mode: str = "heuristic_fallback"
    assistant_mode: str = "briefready_local_ai"


# ---------- Individual User & Client Auth ----------

UserRole = Literal["user", "freelancer", "client", "admin"]


class RegisterRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=120)
    email: str = Field(..., min_length=3, max_length=160)
    password: str = Field(..., min_length=8, max_length=128)
    role: UserRole = "client"


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=160)
    password: str = Field(..., min_length=1, max_length=128)
    expected_role: Optional[UserRole] = None


class UserProfile(BaseModel):
    id: str
    email: str
    full_name: str
    role: UserRole
    email_verified: bool = False
    created_at: str


class AuthResponse(BaseModel):
    token: str
    user: UserProfile
    expires_at: str


class ForgotPasswordRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=160)


class ResetPasswordRequest(BaseModel):
    token: str = Field(..., min_length=16, max_length=256)
    new_password: str = Field(..., min_length=8, max_length=128)


class VerifyEmailRequest(BaseModel):
    token: str = Field(..., min_length=16, max_length=256)


class RazorpayVerifyRequest(BaseModel):
    tx_id: str = Field(..., min_length=4, max_length=80)
    razorpay_order_id: str = Field(..., min_length=4, max_length=120)
    razorpay_payment_id: str = Field(..., min_length=4, max_length=120)
    razorpay_signature: str = Field(..., min_length=16, max_length=256)


class RazorpayAttemptStatusRequest(BaseModel):
    tx_id: str = Field(..., min_length=4, max_length=80)
    razorpay_order_id: str = Field(default="", max_length=120)
    outcome: Literal["failed", "cancelled"]
    reason: str = Field(default="", max_length=240)


class AssignClientRequest(BaseModel):
    client_email: str = Field(..., max_length=160)


# ---------- Dedicated BriefReady AI Assistant ----------

class AssistantAction(BaseModel):
    label: str
    action: str
    tab_id: Optional[str] = None


class AssistantMessageRecord(BaseModel):
    id: int
    role: Literal["user", "assistant"]
    content: str
    engine: str = "briefready_local_ai"
    language: str = "en"
    actions: List[AssistantAction] = Field(default_factory=list)
    created_at: str


class AssistantChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    project_id: Optional[str] = None
    language: Optional[str] = "en-IN"
    analysis_snapshot: Optional[Dict[str, object]] = None
    source_text: Optional[str] = None


class AssistantChatResponse(BaseModel):
    reply: str
    spoken_reply: str
    engine: str
    engine_label: str
    is_llm_response: bool = False
    llm_warning: Optional[str] = None
    language: str
    role_context: str
    actions: List[AssistantAction] = Field(default_factory=list)
    history: List[AssistantMessageRecord] = Field(default_factory=list)


class AssistantHistoryResponse(BaseModel):
    messages: List[AssistantMessageRecord] = Field(default_factory=list)
    engine: str = "rule_based_assistant"
    engine_label: str = "Rule-Based BriefReady Assistant (no LLM key configured)"
    is_llm_configured: bool = False


# ---------- Client <-> Freelancer Approval Workflow ----------

WorkflowStatus = Literal[
    "draft",
    "awaiting_freelancer",
    "questions_sent",
    "awaiting_approval",
    "approved",
]


AnswerStatus = Literal["pending", "answered", "needs_clarification", "verified"]


class WorkflowSplitItem(BaseModel):
    id: str
    item: str
    bucket: Literal["confirmed", "unconfirmed"]
    original_status: str = "unclear"
    evidence_quote: Optional[str] = None
    reason: str = ""
    question: str = ""
    freelancer_suggestion: str = ""
    client_answer: str = ""
    answer_status: AnswerStatus = "pending"
    freelancer_verified: bool = False
    verification_note: str = ""
    is_excluded: bool = False
    round_updated: int = 1


class ClarificationHistoryEntry(BaseModel):
    round_number: int = 1
    item_id: str = ""
    item: str
    question: str = ""
    client_answer: str = ""
    answer_status: str = "pending"
    freelancer_verified: bool = False
    verification_note: str = ""
    actor: str = ""
    at: str = ""


class WorkflowVerifyItemRequest(BaseModel):
    item_id: str
    action: Literal["verify", "reject", "exclude", "restore"]
    note: Optional[str] = Field(default="", max_length=1000)
    question: Optional[str] = Field(default="", max_length=1000)


class WorkflowDraftSaveRequest(BaseModel):
    workflow_id: Optional[str] = None
    project_name: str = Field(..., min_length=2, max_length=160)
    details_text: str = Field(default="", max_length=30000)
    budget_hint: Optional[str] = Field(default="", max_length=120)
    timeline_hint: Optional[str] = Field(default="", max_length=120)
    freelancer_email: Optional[str] = Field(default="", max_length=160)


class FreelancerItemFeedback(BaseModel):
    item_id: str
    bucket: Literal["confirmed", "unconfirmed"]
    suggestion: Optional[str] = Field(default="", max_length=1000)
    question: Optional[str] = Field(default="", max_length=1000)


class FreelancerReviewRequest(BaseModel):
    overall_opinion: str = Field(default="", max_length=3000)
    items: List[FreelancerItemFeedback] = Field(default_factory=list)


class ClientAnswerEntry(BaseModel):
    item_id: str
    answer: str = Field(default="", max_length=3000)


class ClientRespondRequest(BaseModel):
    answers: List[ClientAnswerEntry] = Field(default_factory=list)
    extra_notes: Optional[str] = Field(default="", max_length=3000)


class ApprovalItemOverride(BaseModel):
    item_id: str
    bucket: Literal["confirmed", "unconfirmed"]


class WorkflowApproveRequest(BaseModel):
    closing_note: Optional[str] = Field(default="", max_length=3000)
    overrides: List[ApprovalItemOverride] = Field(default_factory=list)


class WorkflowNotificationRecord(BaseModel):
    id: int
    workflow_id: str
    recipient_role: UserRole
    recipient_email: str
    title: str
    message: str
    is_read: bool = False
    created_at: str


class WorkflowRecord(BaseModel):
    id: str
    project_name: str
    client_id: str
    client_name: str
    client_email: str
    freelancer_email: Optional[str] = None
    details_text: str
    budget_hint: str = ""
    timeline_hint: str = ""
    status: WorkflowStatus
    round_number: int = 0
    readiness_score: int = 0
    confirmed_items: List[WorkflowSplitItem] = Field(default_factory=list)
    unconfirmed_items: List[WorkflowSplitItem] = Field(default_factory=list)
    excluded_items: List[WorkflowSplitItem] = Field(default_factory=list)
    question_summary: Dict[str, int] = Field(default_factory=dict)
    clarification_history: List[ClarificationHistoryEntry] = Field(default_factory=list)
    freelancer_opinion: str = ""
    client_extra_notes: str = ""
    final_response_text: str = ""
    history_log: List[Dict[str, str]] = Field(default_factory=list)
    created_at: str
    updated_at: str
    approved_at: Optional[str] = None


class WorkflowDashboardResponse(BaseModel):
    workflows: List[WorkflowRecord] = Field(default_factory=list)
    notifications: List[WorkflowNotificationRecord] = Field(default_factory=list)
    unread_count: int = 0


