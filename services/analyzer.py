"""Orchestration layer for BriefReady analysis, quote verification, and diffing."""

from __future__ import annotations

import re
from typing import List, Optional, Tuple

from schemas import (
    AnalysisResponse,
    CompareResponse,
    QuestionItem,
    ReadinessBreakdown,
    RequirementItem,
)
from services.extractor import MAX_INPUT_CHARS, MIN_INPUT_CHARS
from services.fallback_engine import (
    build_highlights,
    calculate_readiness,
    compare_messages_basic,
    is_off_topic,
    run_fallback_analysis,
)


class AnalysisInputError(Exception):
    """Raised for invalid or off-topic client input."""

    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def validate_client_text(text: str) -> str:
    """Enforce length bounds and reject off-topic non-project messages."""
    cleaned = (text or "").strip()
    if len(cleaned) < MIN_INPUT_CHARS:
        raise AnalysisInputError(
            400,
            f"Please enter a client request with at least {MIN_INPUT_CHARS} characters.",
        )
    if len(cleaned) > MAX_INPUT_CHARS:
        raise AnalysisInputError(
            413,
            f"Input exceeds maximum allowed size of {MAX_INPUT_CHARS:,} characters.",
        )
    if is_off_topic(cleaned):
        raise AnalysisInputError(
            400,
            "This text does not look like a software, web, or design project request. "
            "Please paste an actual client brief or requirement message (for example, features, timeline, or budget).",
        )
    return cleaned


def _locate_quote_in_source(source_text: str, quote: str) -> Tuple[Optional[int], Optional[int]]:
    """Return (start, end) character offsets if quote exists verbatim (or case-insensitive) in source_text."""
    if not quote or not quote.strip():
        return None, None
    q = quote.strip()

    idx = source_text.find(q)
    if idx != -1:
        return idx, idx + len(q)

    idx = source_text.lower().find(q.lower())
    if idx != -1:
        return idx, idx + len(q)

    # Whitespace-collapsed regex match so minor line-break differences still locate real spans
    tokens = [re.escape(tok) for tok in q.split() if tok]
    if not tokens:
        return None, None
    pattern = r"\s+".join(tokens)
    m = re.search(pattern, source_text, flags=re.IGNORECASE)
    if m:
        return m.start(), m.end()
    return None, None


def verify_evidence_quotes(
    source_text: str, requirements: List[RequirementItem]
) -> List[RequirementItem]:
    """Feature 4: Verify every quote against source text.

    If an item claims to be 'confirmed' (or carries an evidence_quote) and the quote
    cannot be found in source_text, downgrade it from 'confirmed' to 'unclear' and
    record a clear verification warning.
    """
    verified_list: List[RequirementItem] = []
    for req in requirements:
        if req.status == "missing" and not req.evidence_quote:
            verified_list.append(
                req.model_copy(
                    update={
                        "verified_quote": False,
                        "start_offset": None,
                        "end_offset": None,
                        "verification_note": "No source quote (item is missing from client message).",
                    }
                )
            )
            continue

        start, end = _locate_quote_in_source(source_text, req.evidence_quote or "")
        if start is not None and end is not None:
            verified_list.append(
                req.model_copy(
                    update={
                        "evidence_quote": source_text[start:end],
                        "verified_quote": True,
                        "start_offset": start,
                        "end_offset": end,
                        "verification_note": "Verified verbatim in source text.",
                    }
                )
            )
        else:
            new_status = "unclear" if req.status == "confirmed" else req.status
            downgrade_msg = (
                "Unverified quote rejected — downgraded from confirmed to unclear."
                if req.status == "confirmed"
                else "Quote could not be verified verbatim in source text."
            )
            clarification = req.clarification_needed
            if req.status == "confirmed":
                clarification = (
                    f"Re-verify '{req.item}' directly in the client message; cited quote was not found verbatim."
                )
            verified_list.append(
                req.model_copy(
                    update={
                        "status": new_status,
                        "verified_quote": False,
                        "start_offset": None,
                        "end_offset": None,
                        "verification_note": downgrade_msg,
                        "reason": f"{req.reason} ({downgrade_msg})",
                        "clarification_needed": clarification,
                    }
                )
            )
    return verified_list


def recalculate_readiness(
    requirements: List[RequirementItem],
    contradictions_count: int,
    questions: List[QuestionItem],
) -> ReadinessBreakdown:
    """Public wrapper for live readiness recalculation."""
    return calculate_readiness(requirements, contradictions_count, questions)


def analyze_brief(
    text: str,
    project_name: str = "Untitled project",
    llm_transport_fn=None,
) -> AnalysisResponse:
    """Run validation, optional LLM (with fallback), strict quote verification, and offset highlighting."""
    cleaned_text = validate_client_text(text)
    safe_name = (project_name or "Untitled project").strip() or "Untitled project"

    # Always generate full structured baseline deterministically
    result = run_fallback_analysis(cleaned_text, safe_name)

    analysis_mode = "heuristic_fallback"
    analysis_mode_label = "Heuristic Fallback Mode (rule-based, no LLM key configured)"
    llm_warning: Optional[str] = None
    candidate_reqs = result.requirements
    intent = result.intent

    from services.llm_provider import run_llm_extraction

    llm_out, provider_name, warning = run_llm_extraction(cleaned_text, transport_fn=llm_transport_fn)
    if warning:
        llm_warning = warning
        analysis_mode_label = f"Heuristic Fallback Mode (LLM {provider_name} failed — fell back to rules)"
    elif llm_out and provider_name:
        analysis_mode = f"llm:{provider_name}"
        analysis_mode_label = f"LLM-assisted ({provider_name}) + Verbatim Quote Verification"
        llm_reqs: List[RequirementItem] = [
            RequirementItem(
                id=f"req-llm-{idx}",
                item=r.item,
                status=r.status,
                evidence_quote=r.evidence_quote,
                verified_quote=False,
                reason=r.reason,
                clarification_needed=r.clarification_needed,
                category=r.category,
            )
            for idx, r in enumerate(llm_out.requirements, start=1)
        ]
        candidate_reqs = llm_reqs
        if llm_out.intent:
            intent = intent.model_copy(
                update={
                    "likely_goal": llm_out.intent.likely_goal or intent.likely_goal,
                    "client_references": llm_out.intent.client_references or intent.client_references,
                    "unspecified_details": llm_out.intent.unspecified_details or intent.unspecified_details,
                }
            )

    # Always run independent evidence verification pass (rejects fabricated quotes from any engine)
    verified_reqs = verify_evidence_quotes(cleaned_text, candidate_reqs)
    highlights = build_highlights(verified_reqs)

    confirmed = [r for r in verified_reqs if r.status == "confirmed"]
    unclear = [r for r in verified_reqs if r.status == "unclear"]
    conflict = [r for r in verified_reqs if r.status == "conflict"]
    missing = [r for r in verified_reqs if r.status == "missing"]

    readiness = calculate_readiness(
        verified_reqs,
        contradictions_count=len(result.contradictions),
        questions=result.questions,
    )

    return result.model_copy(
        update={
            "analysis_mode": analysis_mode,
            "analysis_mode_label": analysis_mode_label,
            "llm_warning": llm_warning,
            "intent": intent,
            "requirements": verified_reqs,
            "confirmed": confirmed,
            "unclear": unclear,
            "conflict": conflict,
            "missing": missing,
            "highlights": highlights,
            "readiness": readiness,
            "score": readiness.score,
        }
    )


def compare_client_messages(
    previous_text: str, new_text: str, project_name: str = "Untitled project"
) -> CompareResponse:
    """Validate both texts and compare scope changes."""
    prev_clean = validate_client_text(previous_text)
    new_clean = validate_client_text(new_text)
    safe_name = (project_name or "Untitled project").strip() or "Untitled project"
    return compare_messages_basic(prev_clean, new_clean, safe_name)
