"""Unified 12-section actionable and traceable project brief builder.

Generates consistent, auditable markdown briefs for both:
- Analysis reports (`AnalysisResponse` -> draft / live-updated briefs)
- Approved Client <-> Freelancer Workflows (`WorkflowRecord` -> final approved brief)

Required 12 sections:
1. Project Overview
2. Original Client Requirements
3. Confirmed Requirements
4. Unclear Requirements
5. Unresolved Questions
6. Project Scope
7. In-Scope Features
8. Out-of-Scope Features
9. Expected Deliverables
10. Technical Requirements
11. Clarification History
12. Final Approval Status
"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence

from schemas import (
    BudgetEffortAnalysis,
    ClarificationHistoryEntry,
    ContradictionItem,
    DependencyItem,
    ExcludedRequirementItem,
    GuardrailClause,
    IntegrationItem,
    LanguageInfo,
    QuestionItem,
    ReadinessBreakdown,
    RecommendationItem,
    RequirementItem,
    WorkflowSplitItem,
)


def _format_bullets(items: Sequence[str], empty_text: str) -> List[str]:
    if not items:
        return [f"- {empty_text}"]
    return [f"- {line}" for line in items]


def build_traceable_brief(
    project_name: str,
    source_text: str,
    requirements: List[RequirementItem],
    questions: List[QuestionItem],
    budget_effort: Optional[BudgetEffortAnalysis] = None,
    language: Optional[LanguageInfo] = None,
    integrations: Optional[List[IntegrationItem]] = None,
    dependencies: Optional[List[DependencyItem]] = None,
    contradictions: Optional[List[ContradictionItem]] = None,
    recommendations: Optional[List[RecommendationItem]] = None,
    guardrail_clauses: Optional[List[GuardrailClause]] = None,
    excluded_requirements: Optional[List[ExcludedRequirementItem]] = None,
    readiness: Optional[ReadinessBreakdown] = None,
    analysis_mode_label: str = "",
    clarification_history: Optional[List[Dict[str, str]]] = None,
    approval_status: str = "Draft — Human Review Required",
    approved_by: Optional[str] = None,
    approved_at: Optional[str] = None,
    closing_note: str = "",
) -> str:
    """Build a complete, traceable 12-section BriefReady markdown project brief."""
    confirmed = [r for r in requirements if r.status == "confirmed"]
    unclear = [r for r in requirements if r.status == "unclear"]
    conflict = [r for r in requirements if r.status == "conflict"]
    missing = [r for r in requirements if r.status == "missing"]
    excluded = list(excluded_requirements or [])
    ints = list(integrations or [])
    deps = list(dependencies or [])
    contras = list(contradictions or [])
    recs = list(recommendations or [])
    clauses = list(guardrail_clauses or [])
    history = list(clarification_history or [])

    score_val = readiness.score if readiness else 0
    budget_str = budget_effort.amount if budget_effort else "To be confirmed"
    advance_str = budget_effort.advance if budget_effort else "To be confirmed"
    deadline_str = budget_effort.deadline if budget_effort else "To be confirmed"
    lang_str = f"{language.name} ({language.script_detected})" if language else "English"

    in_scope_features = [
        f"**{r.item}**" + (f' — verbatim: "{r.evidence_quote}"' if r.evidence_quote else "")
        for r in confirmed
    ]
    # Accepted optional recommendations stay separated as explicitly approved additions if chosen
    accepted_recs = [r for r in recs if r.decision == "accept"]
    rejected_recs = [r for r in recs if r.decision == "reject"]
    pending_recs = [r for r in recs if r.decision in ("pending", "discuss")]

    out_of_scope: List[str] = []
    for ex in excluded:
        quote_part = f' (client stated: "{ex.evidence_quote}")' if ex.evidence_quote else ""
        out_of_scope.append(f"**{ex.item}** — Explicitly excluded by client{quote_part}.")
    for r in rejected_recs:
        out_of_scope.append(f"**{r.title}** — Rejected optional suggestion.")
    for r in pending_recs:
        out_of_scope.append(f"**{r.title}** — Optional suggestion ({r.decision}); NOT included unless approved.")
    if any(r.status == "missing" for r in requirements):
        out_of_scope.append("Unstated features, Phase 2 wishlist items, and features only implied by reference brands.")

    unresolved_qs = [q for q in questions if q.status != "answered"]
    answered_qs = [q for q in questions if q.status == "answered"]

    # Section 1: Project Overview
    lines: List[str] = [
        f"# {project_name} — Project Brief",
        "",
        f"> **{approval_status}**",
        "",
        "## 1. Project Overview",
        f"- **Project Name:** {project_name}",
        f"- **Readiness Score:** {score_val}%",
        f"- **Language Detected:** {lang_str}",
        f"- **Budget:** {budget_str} | **Advance:** {advance_str} | **Deadline:** {deadline_str}",
    ]
    if analysis_mode_label:
        lines.append(f"- **Analysis Engine:** {analysis_mode_label}")
    lines.append(
        f"- **Requirement Snapshot:** {len(confirmed)} confirmed · {len(unclear)} unclear · "
        f"{len(conflict)} conflicting · {len(missing)} missing · {len(excluded)} explicitly excluded"
    )

    # Section 2: Original Client Requirements
    lines.extend(["", "## 2. Original Client Requirements (Verbatim Source)"])
    src_clean = (source_text or "").strip()
    if src_clean:
        for src_line in src_clean.splitlines():
            lines.append(f"> {src_line}" if src_line.strip() else ">")
    else:
        lines.append("> (No original source text provided.)")

    # Section 3: Confirmed Requirements
    lines.extend(["", f"## 3. Confirmed Requirements ({len(confirmed)})"])
    if confirmed:
        for r in confirmed:
            ver_tag = "verified quote" if r.verified_quote else "needs verification"
            quote = f' — "{r.evidence_quote}" ({ver_tag})' if r.evidence_quote else ""
            lines.append(f"- **{r.item}** [{r.category}]{quote}")
    else:
        lines.append("- None fully confirmed yet.")

    # Section 4: Unclear Requirements
    lines.extend(["", f"## 4. Unclear Requirements ({len(unclear) + len(conflict) + len(missing)})"])
    unclear_lines: List[str] = []
    for r in conflict:
        quote = f' — "{r.evidence_quote}"' if r.evidence_quote else ""
        unclear_lines.append(f"**[CONFLICT] {r.item}**{quote}: {r.reason}")
    for r in unclear:
        quote = f' — "{r.evidence_quote}"' if r.evidence_quote else ""
        unclear_lines.append(f"**[UNCLEAR] {r.item}**{quote}: {r.reason}")
    for r in missing:
        unclear_lines.append(f"**[MISSING] {r.item}**: {r.reason}")
    lines.extend(_format_bullets(unclear_lines, "No unclear, conflicting, or missing items flagged."))

    # Section 5: Unresolved Questions
    lines.extend(["", f"## 5. Unresolved Questions ({len(unresolved_qs)})"])
    uq_lines = [
        f"[{q.priority.upper()} | {q.status.upper()}] **{q.topic}:** {q.question}"
        + (f" *(Previous reply: {q.client_reply})*" if q.client_reply else "")
        for q in unresolved_qs
    ]
    lines.extend(_format_bullets(uq_lines, "No unresolved clarification questions remaining."))

    # Section 6: Project Scope
    lines.extend(["", "## 6. Project Scope"])
    lines.append(
        f"This brief covers the verified v1 scope for **{project_name}**. "
        f"Only items listed under **In-Scope Features** are committed for delivery. "
        f"Items marked unclear, conflicting, missing, or pending optional suggestions require written sign-off before development starts."
    )
    if contras:
        lines.append("")
        lines.append("**Key Scope/Constraint Conflicts to Resolve Before Kickoff:**")
        for c in contras:
            lines.append(f"- [{c.severity.upper()}] **{c.title}:** {c.detail} *(Resolution: {c.resolution_needed})*")

    # Section 7: In-Scope Features
    lines.extend(["", f"## 7. In-Scope Features ({len(in_scope_features)})"])
    lines.extend(_format_bullets(in_scope_features, "No features confirmed in scope yet."))
    if accepted_recs:
        lines.append("")
        lines.append("**Accepted Optional Recommendations (confirm pricing/timeline separately):**")
        for rec in accepted_recs:
            lines.append(f"- **{rec.title}** ({rec.effort_hint}) — marked *accept* (not auto-priced).")

    # Section 8: Out-of-Scope Features
    lines.extend(["", f"## 8. Out-of-Scope Features ({len(out_of_scope)})"])
    lines.extend(_format_bullets(out_of_scope, "No explicit exclusions recorded yet."))

    # Section 9: Expected Deliverables
    lines.extend(["", "## 9. Expected Deliverables"])
    deliverables = [
        "Written & approved project brief with version history.",
        "Implemented and QA-tested v1 features listed in Section 7 (In-Scope Features).",
        "Source code repository handover & environment setup instructions.",
        "Staging deployment link for client review prior to production launch.",
    ]
    if budget_effort and budget_effort.milestones:
        for ms in budget_effort.milestones:
            deliverables.append(f"Milestone — **{ms.label}:** {ms.detail}")
    lines.extend(_format_bullets(deliverables, "Deliverables to be finalized."))

    # Section 10: Technical Requirements
    lines.extend(["", "## 10. Technical Requirements"])
    tech_lines: List[str] = []
    stated_ints = [i for i in ints if i.source == "client_stated"]
    suggested_ints = [i for i in ints if i.source == "ai_suggested"]
    if stated_ints:
        for i in stated_ints:
            tech_lines.append(f"**Integration (Client-Stated):** {i.name} ({i.category}) — {i.details_to_confirm}")
    if suggested_ints:
        for i in suggested_ints:
            tech_lines.append(f"**Integration (Suggested — confirm first):** {i.name} ({i.category}) — {i.details_to_confirm}")
    for d in deps:
        tech_lines.append(f"**Dependency ({d.requirement}):** {d.suggested_dependency} — {d.reason}")
    if clauses:
        for gc in clauses:
            tech_lines.append(f"**Scoping Guardrail — {gc.title}:** {gc.clause_text}")
    lines.extend(_format_bullets(tech_lines, "Technical stack, hosting, and API requirements to be confirmed."))

    # Section 11: Clarification History
    lines.extend(["", "## 11. Clarification History"])
    hist_lines: List[str] = []
    for q in answered_qs:
        reply = q.client_reply.strip() if q.client_reply else "(Marked answered without reply text)"
        hist_lines.append(f"**[ANSWERED] {q.topic}:** Q: {q.question} → A: {reply}")
    for h in history:
        actor = h.get("actor") or "System"
        action = h.get("action") or h.get("note") or ""
        at = (h.get("at") or "").replace("T", " ")[:16]
        if action:
            hist_lines.append(f"**{actor}** ({at}): {action}" if at else f"**{actor}:** {action}")
    lines.extend(_format_bullets(hist_lines, "No clarification replies recorded yet."))

    # Section 12: Final Approval Status
    lines.extend(["", "## 12. Final Approval Status"])
    lines.append(f"- **Status:** {approval_status}")
    lines.append(f"- **Human Review Required:** {'No — Approved' if approved_at else 'Yes — Required before sharing externally'}")
    if approved_by:
        lines.append(f"- **Approved By:** {approved_by}")
    if approved_at:
        lines.append(f"- **Approved At:** {approved_at}")
    if closing_note.strip():
        lines.append(f"- **Approval Note:** {closing_note.strip()}")
    lines.append("- **Disclaimer:** Guardrail clauses are practical project-scoping templates, not legal advice.")

    return "\n".join(lines)


def build_workflow_final_brief(
    project_name: str,
    client_name: str,
    client_email: str,
    freelancer_email: str,
    details_text: str,
    budget_hint: str,
    timeline_hint: str,
    items: List[WorkflowSplitItem],
    clarification_history: List[ClarificationHistoryEntry],
    history_log: List[Dict[str, str]],
    freelancer_opinion: str,
    client_extra_notes: str,
    closing_note: str,
    readiness_score: int,
    round_number: int,
    approved_by: str,
    approved_at: str,
    status_label: str = "Approved — Final Brief Delivered",
) -> str:
    """Build a complete, traceable 12-section final brief for a Client <-> Freelancer workflow."""
    confirmed = [x for x in items if x.bucket == "confirmed" and not x.is_excluded]
    unconfirmed = [x for x in items if x.bucket == "unconfirmed" and not x.is_excluded]
    excluded = [x for x in items if x.is_excluded]
    unresolved = [x for x in unconfirmed if x.answer_status != "verified"]

    lines: List[str] = [
        f"FINAL APPROVED BRIEF RESPONSE — {project_name}",
        f"# {project_name} — Final Approved Project Brief",
        "",
        f"> **{status_label}**",
        "",
        "## 1. Project Overview",
        f"- **Project Name:** {project_name}",
        f"- **Client:** {client_name} ({client_email})",
        f"- **Assigned Freelancer:** {freelancer_email or 'Unassigned'}",
        f"- **Budget Hint:** {budget_hint or 'To be confirmed'}",
        f"- **Timeline Hint:** {timeline_hint or 'To be confirmed'}",
        f"- **Clarity Score:** {readiness_score}% | **Clarification Rounds Completed:** {round_number}",
        "",
        "## 2. Original Client Requirements (Verbatim Source)",
    ]
    for src_line in (details_text or "").strip().splitlines() or ["(No initial brief text)"]:
        lines.append(f"> {src_line}" if src_line.strip() else ">")
    if client_extra_notes.strip():
        lines.append(f"> Additional client notes: {client_extra_notes.strip()}")

    lines.extend(["", f"## 3. Confirmed Requirements ({len(confirmed)})"])
    if confirmed:
        for c in confirmed:
            ver_tag = "FREELANCER VERIFIED" if c.freelancer_verified else "CONFIRMED ON APPROVAL"
            if c.client_answer:
                detail = f" — Client reply: {c.client_answer} [{ver_tag}]"
            elif c.evidence_quote:
                detail = f' — Quote: "{c.evidence_quote}" [{ver_tag}]'
            else:
                detail = f" [{ver_tag}]"
            lines.append(f"- **{c.item}**{detail}")
    else:
        lines.append("- No confirmed items yet.")

    lines.extend(["", f"## 4. Unclear Requirements ({len(unconfirmed)})"])
    if unconfirmed:
        for u in unconfirmed:
            reply_part = f" (Latest reply: {u.client_answer})" if u.client_answer else ""
            lines.append(f"- **{u.item}** [{u.answer_status.upper()}]: {u.reason}{reply_part}")
    else:
        lines.append("- None remaining — all active requirements are confirmed.")

    lines.extend(["", f"## 5. Unresolved Questions ({len(unresolved)})"])
    if unresolved:
        for u in unresolved:
            q_text = u.question or f"Clarify requirements for '{u.item}'."
            lines.append(f"- [{u.answer_status.upper()}] **{u.item}:** {q_text}")
    else:
        lines.append("- None — all clarification questions resolved.")

    lines.extend([
        "",
        "## 6. Project Scope",
        f"Approved v1 scope covers **{len(confirmed)} confirmed feature(s)** for **{project_name}**. "
        f"{len(unconfirmed)} item(s) remain unconfirmed/deferred and {len(excluded)} item(s) are explicitly out of scope.",
    ])
    if freelancer_opinion.strip():
        lines.append(f"- **Freelancer Technical Opinion:** {freelancer_opinion.strip()}")

    lines.extend(["", f"## 7. In-Scope Features ({len(confirmed)})"])
    lines.extend(_format_bullets([f"**{c.item}**" for c in confirmed], "No in-scope features finalized yet."))

    lines.extend(["", f"## 8. Out-of-Scope Features ({len(excluded) + len(unconfirmed)})"])
    oos: List[str] = []
    for ex in excluded:
        q = f' — client stated: "{ex.evidence_quote}"' if ex.evidence_quote else ""
        oos.append(f"**{ex.item}** (Explicitly excluded){q}")
    for u in unconfirmed:
        oos.append(f"**{u.item}** (Still unconfirmed — excluded from initial fixed scope)")
    lines.extend(_format_bullets(oos, "No excluded features."))

    lines.extend(["", "## 9. Expected Deliverables"])
    deliverables = [
        "Final approved project brief & clarification audit log.",
        "Working implementation of all In-Scope Features listed in Section 7.",
        "Testing/QA verification and deployment handover.",
    ]
    if timeline_hint:
        deliverables.append(f"Delivery target: {timeline_hint}")
    lines.extend(_format_bullets(deliverables, "Deliverables to be finalized."))

    lines.extend(["", "## 10. Technical Requirements"])
    tech_notes = [
        f"**{c.item}:** {c.freelancer_suggestion}"
        for c in items
        if c.freelancer_suggestion and c.freelancer_suggestion.strip()
    ]
    lines.extend(
        _format_bullets(
            tech_notes,
            "Standard web/app architecture, secure authentication (if in scope), responsive UI, and verified integrations per confirmed scope.",
        )
    )

    lines.extend(["", "## 11. Clarification History"])
    ch_lines: List[str] = []
    for entry in clarification_history:
        ver = "VERIFIED" if entry.freelancer_verified else entry.answer_status.upper()
        qa = f"Round {entry.round_number} · **{entry.item}** [{ver}]"
        if entry.question:
            qa += f" | Q: {entry.question}"
        if entry.client_answer:
            qa += f" | A: {entry.client_answer}"
        if entry.verification_note:
            qa += f" | Note: {entry.verification_note}"
        ch_lines.append(qa)
    for log_item in history_log:
        at = (log_item.get("at") or "").replace("T", " ")[:16]
        ch_lines.append(f"**{log_item.get('actor', 'System')}** ({at}): {log_item.get('action', '')}")
    lines.extend(_format_bullets(ch_lines, "No clarification rounds recorded."))

    lines.extend([
        "",
        "## 12. Final Approval Status",
        f"- **Status:** {status_label}",
        f"- **Approved By:** {approved_by}",
        f"- **Approved At:** {approved_at}",
        f"- **Rounds Completed:** {round_number}",
        f"- **Final Clarity Score:** {readiness_score}%",
    ])
    if closing_note.strip():
        lines.append(f"- **Final Approval Note:** {closing_note.strip()}")

    return "\n".join(lines)
