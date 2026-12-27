"""Orchestration layer for BriefReady analysis, quote verification, and diffing."""

from __future__ import annotations

import re
from typing import List, Optional, Tuple

from schemas import (
    AnalysisResponse,
    BriefDraft,
    CompareResponse,
    ExcludedRequirementItem,
    QuestionItem,
    ReadinessBreakdown,
    RequirementItem,
    RiskSummaryItem,
)
from services.analysis_modules import (
    analyze_budget_and_effort,
    build_expectation_simulator,
    detect_contradictions,
    generate_failure_scenarios,
    generate_guardrail_clauses,
    predict_scope_creep,
)
from services.brief_builder import build_traceable_brief
from services.extractor import MAX_INPUT_CHARS, MIN_INPUT_CHARS
from services.fallback_engine import (
    _NEGATION_PREFIX_RE,
    _TRAILING_NEGATION_RE,
    build_highlights,
    calculate_readiness,
    compare_messages_basic,
    is_off_topic,
    is_text_negating_term,
    run_fallback_analysis,
)
from services.multilingual import build_prioritized_questions, build_reply_pack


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


def _merge_unique_strings(base_items: List[str], extra_items: List[str]) -> List[str]:
    """Preserve deterministic baseline entries and append unique new entries case-insensitively."""
    merged: List[str] = []
    seen = set()
    for raw in (*base_items, *extra_items):
        clean = (raw or "").strip()
        if not clean:
            continue
        norm = re.sub(r"\s+", " ", clean.lower())
        if norm in seen:
            continue
        # Avoid adding bare "amazon" if "like amazon" is already recorded
        if any(norm == s or (len(norm) >= 4 and f"like {norm}" == s) for s in seen):
            continue
        seen.add(norm)
        merged.append(clean)
    return merged


def _exclusion_tokens(label: str) -> set[str]:
    stop = {"and", "the", "for", "with", "from", "user", "client", "system", "module", "feature", "page", "app"}
    return {
        tok
        for tok in re.findall(r"[a-z0-9]{3,}", (label or "").lower())
        if tok not in stop
    }


def _is_duplicate_exclusion(
    existing: List[ExcludedRequirementItem],
    item: str,
    evidence_quote: str,
    start_offset: Optional[int],
    end_offset: Optional[int],
) -> bool:
    """Return True if an exclusion duplicates an existing one by name, quote span, or key tokens."""
    item_low = (item or "").strip().lower()
    item_tokens = _exclusion_tokens(item)
    quote_low = re.sub(r"\s+", " ", (evidence_quote or "").strip().lower())

    for ex in existing:
        if ex.item.strip().lower() == item_low:
            return True
        ex_tokens = _exclusion_tokens(ex.item)
        # Same concept (e.g., "User Login" vs "Login & Authentication", "Admin Panel" vs "Admin Dashboard")
        if item_tokens and ex_tokens and (item_tokens & ex_tokens):
            ex_quote_low = re.sub(r"\s+", " ", (ex.evidence_quote or "").strip().lower())
            spans_overlap = (
                start_offset is not None
                and end_offset is not None
                and ex.start_offset is not None
                and ex.end_offset is not None
                and max(start_offset, ex.start_offset) < min(end_offset, ex.end_offset)
            )
            quotes_related = bool(quote_low and ex_quote_low and (quote_low in ex_quote_low or ex_quote_low in quote_low))
            if spans_overlap or quotes_related or item_tokens <= ex_tokens or ex_tokens <= item_tokens:
                return True
    return False


def _apply_negation_guard(
    source_text: str,
    requirements: List[RequirementItem],
    existing_excluded: List[ExcludedRequirementItem],
) -> Tuple[List[RequirementItem], List[ExcludedRequirementItem]]:
    """Never allow a negated/excluded client statement (e.g. 'I don't need login') to stay confirmed."""
    kept: List[RequirementItem] = []
    excluded: List[ExcludedRequirementItem] = list(existing_excluded)
    excl_idx = len(excluded) + 1

    for req in requirements:
        if req.status != "confirmed":
            kept.append(req)
            continue
        is_neg = False
        ev_quote = req.evidence_quote or ""
        if req.verified_quote and ev_quote:
            # Check direct quote negation
            q_low = ev_quote.lower()
            if _TRAILING_NEGATION_RE.search(q_low) or _NEGATION_PREFIX_RE.search(q_low):
                is_neg = True
            elif req.start_offset is not None and req.end_offset is not None:
                # Inspect the local clause prefix directly preceding the quote
                prefix_start = max(0, req.start_offset - 45)
                local_prefix = source_text[prefix_start:req.start_offset]
                # Stop at previous sentence boundary
                for sep in (".", ";", "\n", "!", "?"):
                    pos = local_prefix.rfind(sep)
                    if pos != -1:
                        local_prefix = local_prefix[pos + 1:]
                local_suffix = source_text[req.end_offset:min(len(source_text), req.end_offset + 28)]
                for sep in (".", ";", "\n", "!", "?", ","):
                    pos = local_suffix.find(sep)
                    if pos != -1:
                        local_suffix = local_suffix[:pos]
                if _NEGATION_PREFIX_RE.search(local_prefix.lower()) and not re.search(
                    r"\b(?:but\s+we\s+need|however|we\s+need|i\s+need|must\s+have)\b",
                    local_prefix.lower()[-25:],
                ):
                    is_neg = True
                elif _TRAILING_NEGATION_RE.search(local_suffix.lower()):
                    is_neg = True
            # Fallback: check full-text negation for key words in item name
            if not is_neg:
                key_tokens = [w.lower() for w in re.findall(r"[A-Za-z]{4,}", req.item) if w.lower() not in ("and", "with", "for", "from", "system", "module", "feature")]
                if key_tokens and is_text_negating_term(source_text, key_tokens):
                    is_neg = True

        if is_neg:
            if not _is_duplicate_exclusion(excluded, req.item, ev_quote or req.item, req.start_offset, req.end_offset):
                excluded.append(
                    ExcludedRequirementItem(
                        id=f"excl-{excl_idx}",
                        item=req.item,
                        evidence_quote=ev_quote or req.item,
                        verified_quote=req.verified_quote,
                        start_offset=req.start_offset,
                        end_offset=req.end_offset,
                        reason="Negation guard caught explicit client exclusion — never confirmed as scope.",
                        category=req.category,
                    )
                )
                excl_idx += 1
            continue
        kept.append(req)
    return kept, excluded


def _merge_extra_questions(
    questions: List[QuestionItem],
    extra_questions: List[str],
) -> List[QuestionItem]:
    """Append unique LLM-proposed clarification questions without duplicating existing ones."""
    if not extra_questions:
        return questions
    merged = list(questions)
    seen = {re.sub(r"\s+", " ", q.question.strip().lower()) for q in merged}
    next_idx = len(merged) + 1
    for raw_q in extra_questions:
        clean_q = (raw_q or "").strip()
        if len(clean_q) < 8:
            continue
        norm = re.sub(r"\s+", " ", clean_q.lower())
        if norm in seen:
            continue
        seen.add(norm)
        merged.append(
            QuestionItem(
                id=f"q-{next_idx}",
                priority="medium",
                topic="LLM Clarification",
                question=clean_q,
                question_english=clean_q,
                why_needed="Suggested by AI requirement analysis to prevent ambiguity.",
                status="pending",
                client_reply="",
            )
        )
        next_idx += 1
        if len(merged) >= 16:
            break
    return merged


def analyze_brief(
    text: str,
    project_name: str = "Untitled project",
    llm_transport_fn=None,
) -> AnalysisResponse:
    """Run validation, optional LLM (with fallback), strict quote verification, negation guard, and brief sync."""
    cleaned_text = validate_client_text(text)
    safe_name = (project_name or "Untitled project").strip() or "Untitled project"

    # Always generate full structured baseline deterministically
    result = run_fallback_analysis(cleaned_text, safe_name)

    analysis_mode = "heuristic_fallback"
    analysis_mode_label = "Heuristic Fallback Mode (rule-based, no LLM key configured)"
    llm_warning: Optional[str] = None
    candidate_reqs = result.requirements
    candidate_excluded = list(result.excluded_requirements)
    extra_questions: List[str] = []
    intent = result.intent
    used_llm = False

    from services.llm_provider import run_llm_extraction

    llm_out, provider_name, warning = run_llm_extraction(cleaned_text, transport_fn=llm_transport_fn)
    if warning:
        llm_warning = warning
        analysis_mode_label = f"Heuristic Fallback Mode (LLM {provider_name} failed — fell back to rules)"
    elif llm_out and provider_name:
        used_llm = True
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
        extra_questions = list(llm_out.extra_questions or [])

        # Merge LLM-detected exclusions with verbatim verification & overlap deduplication
        next_excl = len(candidate_excluded) + 1
        for raw_ex in (llm_out.excluded_items or []):
            ex_item = str(raw_ex.get("item") or "").strip()
            ex_quote = str(raw_ex.get("evidence_quote") or "").strip()
            if not ex_item:
                continue
            start, end = _locate_quote_in_source(cleaned_text, ex_quote)
            resolved_quote = cleaned_text[start:end] if (start is not None and end is not None) else ex_quote
            if _is_duplicate_exclusion(candidate_excluded, ex_item, resolved_quote, start, end):
                continue
            candidate_excluded.append(
                ExcludedRequirementItem(
                    id=f"excl-llm-{next_excl}",
                    item=ex_item,
                    evidence_quote=resolved_quote,
                    verified_quote=(start is not None),
                    start_offset=start,
                    end_offset=end,
                    reason=str(raw_ex.get("reason") or "Explicitly excluded by client.").strip(),
                    category=str(raw_ex.get("category") or "functional").strip(),
                )
            )
            next_excl += 1

        if llm_out.intent:
            merged_refs = _merge_unique_strings(intent.client_references, llm_out.intent.client_references)
            merged_unspecified = _merge_unique_strings(intent.unspecified_details, llm_out.intent.unspecified_details)
            intent = intent.model_copy(
                update={
                    "likely_goal": llm_out.intent.likely_goal or intent.likely_goal,
                    "client_references": merged_refs,
                    "unspecified_details": merged_unspecified,
                }
            )

    # Always run independent evidence verification pass (rejects fabricated quotes from any engine)
    verified_reqs = verify_evidence_quotes(cleaned_text, candidate_reqs)
    # Always run independent negation guard (prevents "I don't need login" from ever being confirmed)
    verified_reqs, verified_excluded = _apply_negation_guard(cleaned_text, verified_reqs, candidate_excluded)
    highlights = build_highlights(verified_reqs)

    confirmed = [r for r in verified_reqs if r.status == "confirmed"]
    unclear = [r for r in verified_reqs if r.status == "unclear"]
    conflict = [r for r in verified_reqs if r.status == "conflict"]
    missing = [r for r in verified_reqs if r.status == "missing"]

    # When LLM output was applied, rebuild downstream risk/question/brief artifacts so everything stays synchronized
    contradictions = result.contradictions
    budget_effort = result.budget_effort
    integrations = result.integrations
    dependencies = result.dependencies
    scope_creep_risks = result.scope_creep_risks
    guardrail_clauses = result.guardrail_clauses
    expectations = result.expectations
    failure_scenarios = result.failure_scenarios
    questions = result.questions
    reply_pack = result.reply_pack
    risks = result.risks

    if used_llm:
        budget_effort = analyze_budget_and_effort(cleaned_text, verified_reqs)
        contradictions = detect_contradictions(cleaned_text, verified_reqs, budget_effort)
        scope_creep_risks = predict_scope_creep(verified_reqs, contradictions, budget_effort)
        guardrail_clauses = generate_guardrail_clauses(verified_reqs, contradictions, budget_effort)
        expectations = build_expectation_simulator(verified_reqs, budget_effort, integrations)
        failure_scenarios = generate_failure_scenarios(verified_reqs, contradictions, budget_effort, integrations)
        questions = _merge_extra_questions(
            build_prioritized_questions(verified_reqs, contradictions, result.language),
            extra_questions,
        )
        reply_pack = build_reply_pack(safe_name, questions, result.language)
        risks = []
        for c in contradictions:
            risks.append(RiskSummaryItem(level=c.severity, title=c.title, detail=c.detail))
        for s in result.tone_meter.signals[:3]:
            risks.append(RiskSummaryItem(level=s.level, title=s.category, detail=s.collaboration_note))
        for sc in scope_creep_risks[:2]:
            risks.append(RiskSummaryItem(level=sc.level, title=sc.title, detail=sc.impact))
        if not risks:
            risks.append(
                RiskSummaryItem(
                    level="low",
                    title="No major contradiction signals",
                    detail="Still review unclear and missing items with the client before locking final scope.",
                )
            )

    readiness = calculate_readiness(
        verified_reqs,
        contradictions_count=len(contradictions),
        questions=questions,
    )

    brief_md = build_traceable_brief(
        project_name=safe_name,
        source_text=cleaned_text,
        requirements=verified_reqs,
        questions=questions,
        budget_effort=budget_effort,
        language=result.language,
        integrations=integrations,
        dependencies=dependencies,
        contradictions=contradictions,
        recommendations=result.recommendations,
        guardrail_clauses=guardrail_clauses,
        excluded_requirements=verified_excluded,
        readiness=readiness,
        analysis_mode_label=analysis_mode_label,
        approval_status="Draft — Human Review Required",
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
            "excluded_requirements": verified_excluded,
            "highlights": highlights,
            "contradictions": contradictions,
            "scope_creep_risks": scope_creep_risks,
            "guardrail_clauses": guardrail_clauses,
            "budget_effort": budget_effort,
            "expectations": expectations,
            "failure_scenarios": failure_scenarios,
            "questions": questions,
            "reply_pack": reply_pack,
            "risks": risks,
            "readiness": readiness,
            "score": readiness.score,
            "brief": brief_md,
            "brief_draft": BriefDraft(markdown=brief_md, version=1, human_review_required=True),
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
