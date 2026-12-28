"""Dedicated BriefReady AI Assistant service (honest dual-engine + memory).

Honest attribution rules:
- When a real LLM key (OPENAI_API_KEY / GEMINI_API_KEY / ANTHROPIC_API_KEY) is configured
  and succeeds, `is_llm_response=True` and `engine="llm:<provider>"`.
- When NO LLM key is configured, runs transparent Rule-Based BriefReady Assistant
  (`is_llm_response=False`, `engine="briefready_local_ai"` — never claimed to be an LLM!).
- When a configured LLM fails, returns a clear, actionable `llm_warning` explaining why
  instead of silently swallowing the error.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from schemas import AssistantAction, AssistantChatResponse, AssistantMessageRecord
from services.database import get_assistant_history, get_project, save_assistant_message
from services.llm_provider import (
    _extract_json_object,
    call_llm_chat,
    classify_llm_error,
    detect_configured_provider,
    get_configured_model,
)


def _detect_lang(message: str, selected_lang: Optional[str]) -> str:
    txt = message or ""
    if re.search(r"[\u0B80-\u0BFF]", txt):
        return "ta"
    if re.search(r"[\u0900-\u097F]", txt):
        return "hi"
    low = txt.lower()
    tanglish_markers = (
        "enna", "epdi", "sollu", "kaatu", "pannu", "iruku", "irukku", "evlo",
        "venum", "illai", "illa", "machan", "bro", "anna", "kelvi", "selavu",
        "prachanai", "thappu", "konjam", "seri", "aama", "panna", "mudiyum",
        "quotation", "evvalavu", "eppadi", "mudiyuma",
    )
    if sum(1 for w in tanglish_markers if re.search(rf"\b{w}\b", low)) >= 1:
        return "ta-Latn"
    sel = (selected_lang or "").lower()
    if sel.startswith("ta"):
        return "ta"
    if sel.startswith("hi"):
        return "hi"
    return "en"


def _strip_for_speech(text: str) -> str:
    clean = re.sub(r"[*_`#]+", "", text or "")
    clean = re.sub(r"•\s*", "", clean)
    clean = re.sub(r"\n{2,}", ". ", clean)
    clean = re.sub(r"\n", " ", clean)
    clean = re.sub(r"\s{2,}", " ", clean).strip()
    return clean[:500]


def _estimate_quote_and_timeline(analysis: Dict[str, Any]) -> Dict[str, Any]:
    """Build transparent scope-based quotation & timeline estimates from verified requirements."""
    reqs = analysis.get("requirements") or []
    integrations = analysis.get("integrations") or []
    stated_budget = (analysis.get("budget_effort") or {}).get("amount") or "To be confirmed"
    stated_deadline = (analysis.get("budget_effort") or {}).get("deadline") or "To be confirmed"

    functional_count = sum(1 for r in reqs if r.get("category") in ("functional", "integration"))
    int_count = len(integrations)
    base_days = max(10, 6 + functional_count * 3 + int_count * 2)
    low_days = max(7, base_days - 3)
    high_days = base_days + 7

    # Transparent indicative INR / USD range (clearly labeled as rough estimate, not final quote)
    low_inr = max(25_000, functional_count * 8_000 + int_count * 6_000)
    high_inr = int(round(low_inr * 1.45, -3))
    low_usd = max(500, int(round(low_inr / 83, -2)))
    high_usd = max(800, int(round(high_inr / 83, -2)))

    deliverables = [
        f"{r.get('item')} ({'Confirmed' if r.get('status') == 'confirmed' else 'Needs confirmation'})"
        for r in reqs
        if r.get("category") in ("functional", "integration")
    ][:8] or ["Requirements discovery & wireframes", "Core MVP implementation", "Testing & handover"]

    acceptance = [
        f"{r.get('item')}: demonstrated end-to-end with agreed test cases and client sign-off."
        for r in reqs
        if r.get("status") == "confirmed"
    ][:5] or ["All confirmed features pass acceptance checklist on staging before final payment."]

    return {
        "stated_budget": stated_budget,
        "stated_deadline": stated_deadline,
        "estimated_timeline": f"{low_days}–{high_days} days (indicative estimate)",
        "estimated_budget_inr": f"₹{low_inr:,} – ₹{high_inr:,}",
        "estimated_budget_usd": f"${low_usd:,} – ${high_usd:,}",
        "deliverables": deliverables,
        "acceptance_criteria": acceptance,
        "disclaimer": "Indicative rule-based estimate only — confirm exact pricing after all unconfirmed requirements are resolved.",
    }


def _build_llm_system_prompt(
    role: str,
    lang: str,
    analysis: Optional[Dict[str, Any]],
    prior_history: List[AssistantMessageRecord],
) -> str:
    role_guide = {
        "admin": "You are speaking with a **Platform Administrator**. Focus on quality, trust, dispute resolution, and platform clarity.",
        "client": (
            "You are speaking with a **Client** posting or reviewing a freelance project. "
            "Be clear, helpful, and jargon-free. Ask smart follow-up questions based on what they already said, "
            "highlight vague statements, missing requirements, and contradictions, and help finalize scope, deliverables, and budget."
        ),
    }.get(
        role,
        "You are speaking with a **Freelancer / Developer**. Help them understand client intent, "
        "spot risks, conflicts, hidden effort, scope creep, guardrail clauses, draft winning proposals/messages, "
        "and formulate sharp clarification questions and quotations.",
    )
    lang_note = {
        "ta": "Respond naturally in Tamil (தமிழ்). Preserve English technical terms where helpful.",
        "ta-Latn": "Respond naturally in friendly Tanglish (Tamil written in English letters).",
        "hi": "Respond naturally in Hindi (हिन्दी).",
    }.get(lang, "Respond clearly and concisely in English.")

    memory_note = ""
    if prior_history:
        recent_user = [m.content[:140] for m in prior_history if m.role == "user"][-4:]
        if recent_user:
            memory_note = "Prior conversation topics/answers to remember:\n- " + "\n- ".join(recent_user)

    ctx = "No active project analysis is open yet."
    if analysis:
        compact = {
            "project_name": analysis.get("project_name"),
            "score": analysis.get("score"),
            "confirmed": [{"item": x.get("item"), "quote": x.get("evidence_quote")} for x in (analysis.get("confirmed") or [])[:12]],
            "unclear": [{"item": x.get("item"), "reason": x.get("reason")} for x in (analysis.get("unclear") or [])[:8]],
            "conflict": [{"item": x.get("item"), "reason": x.get("reason")} for x in (analysis.get("conflict") or [])[:6]],
            "missing": [x.get("item") for x in (analysis.get("missing") or [])[:10]],
            "contradictions": [{"title": c.get("title"), "detail": c.get("detail")} for c in (analysis.get("contradictions") or [])[:5]],
            "budget_effort": analysis.get("budget_effort"),
            "open_questions": [
                {"priority": q.get("priority"), "topic": q.get("topic"), "question": q.get("question"), "status": q.get("status"), "client_reply": q.get("client_reply")}
                for q in (analysis.get("questions") or [])[:8]
            ],
            "integrations": [{"name": i.get("name"), "source": i.get("source")} for i in (analysis.get("integrations") or [])[:8]],
            "recommendations": [{"title": r.get("title"), "decision": r.get("decision")} for r in (analysis.get("recommendations") or [])[:6]],
        }
        if role not in ("client", "project_owner"):
            compact["tone_meter"] = analysis.get("tone_meter")
            compact["scope_creep_risks"] = (analysis.get("scope_creep_risks") or [])[:5]
            compact["guardrail_clauses"] = [{"title": g.get("title")} for g in (analysis.get("guardrail_clauses") or [])[:3]]
        ctx = json.dumps(compact, ensure_ascii=False)[:6500]

    return (
        "You are **BriefReady AI**, the dedicated AI assistant built into the BriefReady Freelance Marketplace.\n"
        f"{role_guide}\n"
        f"{lang_note}\n"
        "Rules:\n"
        "- Ground every requirement claim in the active project context; NEVER invent client quotes.\n"
        "- Separate confirmed evidence, unclear assumptions, conflicts, and optional suggestions.\n"
        "- Ask targeted follow-up questions building on previous answers in this conversation.\n"
        "- Guardrail clauses are scoping templates only — NOT legal advice.\n"
        "- When estimating budgets/timelines, label them clearly as indicative estimates.\n"
        f"{memory_note}\n\nActive Project Context:\n{ctx}"
    )


def _local_rule_reply(
    message: str,
    role: str,
    lang: str,
    analysis: Optional[Dict[str, Any]],
    prior_history: List[AssistantMessageRecord],
) -> Tuple[str, List[AssistantAction]]:
    """Transparent rule-based assistant grounded in the active project + conversation history."""
    q = (message or "").lower().strip()
    actions: List[AssistantAction] = []

    def has_any(*words: str) -> bool:
        return any(w in q for w in words)

    # Greetings & Identity
    if has_any("who are you", "what are you", "your name", "help", "what can you do", "enna panna mudiyum", "உதவி") and len(q.split()) <= 8:
        if lang == "ta-Latn":
            return (
                "Vanakkam! Naan **BriefReady Assistant** — rule-based project guide (LLM API key set panna live AI-ah maarum). "
                "Confirmed/Unconfirmed split, conflicts, missing requirements, follow-up questions, quotation/timeline estimate, "
                "WhatsApp/Email reply draft ellam assist pannuven. Voice-layum pesalam!",
                [
                    AssistantAction(label="Open Marketplace", action="open_view:marketplace"),
                    AssistantAction(label="Load Demo Brief", action="load_demo"),
                ],
            )
        if lang == "ta":
            return (
                "வணக்கம்! நான் **BriefReady Assistant** (தற்போது rule-based முறையில் இயங்குகிறது). "
                "உங்கள் திட்ட விவரங்களை பகுப்பாய்வு செய்து, முரண்பாடுகள், விடுபட்ட தகவல்கள், பட்ஜெட் மதிப்பீடு "
                "மற்றும் வாடிக்கையாளர் கேள்விகளை உருவாக்க உதவுவேன்.",
                [AssistantAction(label="Load Demo Brief", action="load_demo")],
            )
        return (
            "Hi! I'm **BriefReady Assistant**. Right now I'm running in **Rule-Based Fallback Mode** "
            "(add an OpenAI/Gemini/Anthropic key in `.env` for live LLM responses). I can analyze briefs, "
            "flag conflicts & missing items, generate follow-up questions, draft scope/deliverables & indicative quotes, "
            "and draft marketplace messages.",
            [
                AssistantAction(label="Load Demo Brief", action="load_demo"),
                AssistantAction(label="Browse Marketplace", action="open_view:marketplace"),
            ],
        )

    if re.fullmatch(r"(hi|hello|hey|vanakkam|namaste|yo|good morning|good evening|good afternoon)[!. ]*", q):
        if analysis:
            return (
                f"Hello! Active project: **{analysis.get('project_name', 'Untitled')}** "
                f"(Readiness: **{analysis.get('score', 0)}%**). "
                "Ask me about *conflicts*, *missing items*, *follow-up questions*, *quotation & deliverables*, or *reply drafts*!",
                [
                    AssistantAction(label="Quote & Deliverables", action="ask:Generate scope, deliverables and quotation estimate"),
                    AssistantAction(label="Follow-up Questions", action="ask:Generate contextual follow-up questions"),
                ],
            )
        return (
            "Hello! Paste or upload a client brief (or open a project from the **Marketplace** / **Client Workflow**), "
            "and I'll analyze requirements, gaps, risks, and indicative quotes.",
            [
                AssistantAction(label="Load Demo Brief", action="load_demo"),
                AssistantAction(label="Browse Marketplace", action="open_view:marketplace"),
            ],
        )

    # Check if user is asking about their OWN prior message (basic conversational memory test)
    if has_any("what did i", "earlier", "previously", "remember", "last question", "before"):
        prev_users = [m.content for m in prior_history if m.role == "user"]
        if prev_users:
            return (
                f"From our conversation memory, your earlier message(s) included:\n"
                + "\n".join(f"• “{p[:120]}”" for p in prev_users[-3:]),
                [],
            )
        return "This is the start of our conversation — I'll remember your questions and answers as we go!", []

    if not analysis:
        if has_any("marketplace", "proposal", "hire", "freelancer", "bid", "profile"):
            return (
                "Open the **Marketplace** tab to browse open projects with category/skill filters, "
                "submit proposals (Freelancers), or compare proposals, view **AI Match** scores, and hire (Clients).",
                [AssistantAction(label="Open Marketplace", action="open_view:marketplace")],
            )
        if has_any("voice", "mic", "listen", "wait", "speak", "speaker"):
            return (
                "The Voice Assistant uses continuous listening with a **Smart Silence Wait** timer "
                "(Patient 5s / Standard 3.5s / Fast 2s / Manual) and routes natural spoken questions directly to this assistant.",
                [],
            )
        return (
            "No project analysis is currently open. Click **Load Demo Brief** or paste a client message (20+ chars) "
            "and run **Analyse request** — then ask me for questions, conflicts, scope, deliverables, or an indicative quote.",
            [
                AssistantAction(label="Load Demo Brief", action="load_demo"),
                AssistantAction(label="Open Workflow", action="open_view:workflow"),
            ],
        )

    pname = analysis.get("project_name", "This project")
    score = int(analysis.get("score", 0))
    confirmed = analysis.get("confirmed") or []
    unclear = analysis.get("unclear") or []
    conflict = analysis.get("conflict") or []
    missing = analysis.get("missing") or []
    contradictions = analysis.get("contradictions") or []
    budget = analysis.get("budget_effort") or {}
    questions = analysis.get("questions") or []
    integrations = analysis.get("integrations") or []
    recs = analysis.get("recommendations") or []
    tone = analysis.get("tone_meter") or {}
    creep = analysis.get("scope_creep_risks") or []
    guardrails = analysis.get("guardrail_clauses") or []
    failures = analysis.get("failure_scenarios") or []
    reply_pack = analysis.get("reply_pack") or {}
    open_qs = [x for x in questions if x.get("status") != "answered"]

    # Scope / Deliverables / Acceptance Criteria / Quotation / Estimate
    if has_any("quote", "quotation", "estimate", "deliverable", "acceptance", "scope plan", "how much", "how long", "proposal draft"):
        est = _estimate_quote_and_timeline(analysis)
        deliv_lines = "\n".join(f"• {d}" for d in est["deliverables"])
        acc_lines = "\n".join(f"• {a}" for a in est["acceptance_criteria"])
        return (
            f"**Indicative Scope, Deliverables & Quote — {pname}**\n"
            f"• Stated budget / deadline: **{est['stated_budget']}** · **{est['stated_deadline']}**\n"
            f"• Estimated timeline: **{est['estimated_timeline']}**\n"
            f"• Indicative range: **{est['estimated_budget_inr']}** (≈ **{est['estimated_budget_usd']}**)\n\n"
            f"**Deliverables:**\n{deliv_lines}\n\n"
            f"**Acceptance Criteria:**\n{acc_lines}\n\n"
            f"*{est['disclaimer']}*",
            [
                AssistantAction(label="Open Budget Tab", action="open_tab", tab_id="tab-budget"),
                AssistantAction(label="Open Brief Draft", action="open_tab", tab_id="tab-brief"),
            ],
        )

    # Follow-up / Contextual Questions
    if has_any("follow-up", "followup", "follow up", "question", "ask", "clarif", "reply", "draft", "email", "message", "kelvi", "கேள்வி"):
        if has_any("draft", "email", "reply", "whatsapp", "send message"):
            wa = (reply_pack.get("whatsapp_draft") or "").strip()
            snippet = wa[:360] + ("…" if len(wa) > 360 else "")
            return (
                f"Here's a review-ready draft for **{pname}** (review before sending):\n\n{snippet}",
                [
                    AssistantAction(label="Open Reply Pack", action="open_tab", tab_id="tab-comms"),
                    AssistantAction(label="Copy WhatsApp Draft", action="copy_whatsapp"),
                ],
            )
        answered = [x for x in questions if x.get("status") == "answered" and x.get("client_reply")]
        top_qs = open_qs[:5] or questions[:5]
        lines = [f"• [{str(x.get('priority','')).upper()}] {x.get('question')}" for x in top_qs]
        if answered:
            follow_intro = f"Based on **{len(answered)}** earlier answer(s), here are the remaining follow-up question(s):\n"
        else:
            follow_intro = f"Here are the top **{len(top_qs)}** contextual question(s) grounded in **{pname}**:\n"
        if not lines:
            return f"All clarification questions for **{pname}** are resolved! Ready to finalize the brief.", [
                AssistantAction(label="Open Brief", action="open_tab", tab_id="tab-brief")
            ]
        return follow_intro + "\n".join(lines), [
            AssistantAction(label="Open Questions & Tracker", action="open_tab", tab_id="tab-comms"),
        ]

    # Readiness Score
    if has_any("score", "readiness", "ready", "percent", "improve", "raise", "low", "மதிப்பெண்"):
        readiness = analysis.get("readiness") or {}
        c_pen = readiness.get("conflict_penalty", 0)
        q_pen = readiness.get("open_question_penalty", 0)
        steps = []
        if conflict or contradictions:
            steps.append(f"Resolve **{len(contradictions) or len(conflict)}** conflict(s) (costing **-{c_pen} pts**).")
        if open_qs:
            steps.append(f"Answer **{len(open_qs)}** open question(s) (costing **-{q_pen} pts**).")
        if missing:
            steps.append(f"Confirm **{len(missing)}** missing item(s): {', '.join(x.get('item', '') for x in missing[:3])}.")
        if not steps:
            steps.append("Most details look clear — verify the brief draft before signing off.")
        return (
            f"**{pname}** readiness score: **{score}%** "
            f"({len(confirmed)} confirmed, {len(unclear)} unclear, {len(conflict)} conflict, {len(missing)} missing).\n"
            + "\n".join(f"• {s}" for s in steps),
            [
                AssistantAction(label="Open Questions", action="open_tab", tab_id="tab-comms"),
                AssistantAction(label="Open Conflicts", action="open_tab", tab_id="tab-risks"),
            ],
        )

    # Conflicts / Contradictions / Risks
    if has_any("conflict", "contradiction", "risk", "danger", "problem", "issue", "prachanai", "ஆபத்து", "முரண்பாடு"):
        if contradictions:
            lines = [f"• **{c.get('title')}** ({str(c.get('severity','')).upper()}): {c.get('detail')}" for c in contradictions[:4]]
            return f"Found **{len(contradictions)} contradiction(s)** in **{pname}**:\n" + "\n".join(lines), [
                AssistantAction(label="Open Risks Tab", action="open_tab", tab_id="tab-risks")
            ]
        if conflict:
            lines = [f"• **{c.get('item')}**: {c.get('reason')}" for c in conflict[:4]]
            return f"**{len(conflict)} conflicting requirement(s)** flagged:\n" + "\n".join(lines), [
                AssistantAction(label="Open Risks Tab", action="open_tab", tab_id="tab-risks")
            ]
        return f"No major contradictions detected in **{pname}**. Still review the {len(unclear)} unclear item(s).", [
            AssistantAction(label="View Evidence", action="open_tab", tab_id="tab-evidence")
        ]

    # Missing / Unclear
    if has_any("missing", "gap", "unclear", "vague", "forgot", "விடுபட்ட", "தெளிவற்ற"):
        parts = []
        if missing:
            parts.append("**Missing:** " + ", ".join(x.get("item", "") for x in missing[:6]))
        if unclear:
            parts.append("**Unclear:** " + ", ".join(x.get("item", "") for x in unclear[:6]))
        if not parts:
            return f"No missing or unclear items remain in **{pname}**!", []
        return f"Open gaps in **{pname}**:\n" + "\n".join(f"• {p}" for p in parts), [
            AssistantAction(label="Open Evidence", action="open_tab", tab_id="tab-evidence"),
            AssistantAction(label="Open Questions", action="open_tab", tab_id="tab-comms"),
        ]

    # Budget / Timeline
    if has_any("budget", "cost", "price", "money", "advance", "deadline", "timeline", "effort", "selavu", "evlo", "பட்ஜெட்", "செலவு"):
        est = _estimate_quote_and_timeline(analysis)
        drivers = budget.get("effort_drivers") or []
        d_txt = "\n• Hidden effort drivers: " + "; ".join(drivers[:3]) if drivers and role not in ("client", "project_owner") else ""
        return (
            f"Commercials for **{pname}**:\n"
            f"• Stated Budget: **{budget.get('amount', 'To be confirmed')}**\n"
            f"• Advance: **{budget.get('advance', 'To be confirmed')}**\n"
            f"• Stated Deadline: **{budget.get('deadline', 'To be confirmed')}**\n"
            f"• Indicative Estimate: **{est['estimated_budget_inr']}** / **{est['estimated_timeline']}**"
            f"{d_txt}",
            [AssistantAction(label="Open Budget & Effort", action="open_tab", tab_id="tab-budget")],
        )

    # Integrations
    if has_any("integration", "api", "razorpay", "stripe", "whatsapp", "gateway", "third party"):
        if not integrations:
            return f"No third-party integrations detected in **{pname}**.", []
        stated = [i.get("name") for i in integrations if i.get("source") == "client_stated"]
        suggested = [i.get("name") for i in integrations if i.get("source") != "client_stated"]
        lines = []
        if stated:
            lines.append("• **Client-stated:** " + ", ".join(stated))
        if suggested:
            lines.append("• **Optional suggestions:** " + ", ".join(suggested))
        return f"Integrations in **{pname}**:\n" + "\n".join(lines), [
            AssistantAction(label="Open Integrations", action="open_tab", tab_id="tab-budget")
        ]

    # Scope Creep / Guardrails / Tone
    if has_any("scope creep", "guardrail", "clause", "contract", "agreement", "legal"):
        if role in ("client", "project_owner"):
            return "Review the **Brief** tab for clear alignment notes covering revisions, milestones, and deliverables.", [
                AssistantAction(label="Open Brief", action="open_tab", tab_id="tab-brief")
            ]
        parts = []
        if creep:
            parts.append("• **Scope-creep risk:** " + creep[0].get("title", "") + " — " + creep[0].get("mitigation", ""))
        if guardrails:
            parts.append("• **Guardrail template (not legal advice):** " + guardrails[0].get("title", ""))
        return "Scope protection:\n" + ("\n".join(parts) or "See Risks tab."), [
            AssistantAction(label="Open Guardrails", action="open_tab", tab_id="tab-risks")
        ]

    if has_any("tone", "communication"):
        if role in ("client", "project_owner"):
            return "Notes are framed collaboratively to keep expectations aligned before development starts.", []
        return (
            f"Collaboration risk meter: **{str(tone.get('overall_risk_level', 'low')).upper()} ({tone.get('risk_score', 0)}/100)**.",
            [AssistantAction(label="Open Tone Meter", action="open_tab", tab_id="tab-risks")],
        )

    if has_any("recommend", "suggest", "optional", "idea"):
        if not recs:
            return f"No optional recommendations listed for **{pname}**.", []
        return "Optional suggestions (never auto-added to scope):\n" + "\n".join(
            f"• **{r.get('title')}** ({r.get('effort_hint', '')})" for r in recs[:4]
        ), [AssistantAction(label="Open Suggestions", action="open_tab", tab_id="tab-scope")]

    if has_any("wrong", "fail", "disaster", "prevent"):
        if not failures:
            return f"No failure scenarios yet for **{pname}**.", []
        return "Possible scenarios (not predictions):\n" + "\n".join(
            f"• **{f.get('title')}**: {f.get('preventive_action')}" for f in failures[:3]
        ), [AssistantAction(label="Open Risks Tab", action="open_tab", tab_id="tab-risks")]

    # Default concise grounded summary
    top_con = contradictions[0].get("title") if contradictions else "None detected"
    return (
        f"Quick brief for **{pname}** (**{score}% ready**):\n"
        f"• Evidence: **{len(confirmed)}** confirmed, **{len(unclear)}** unclear, **{len(conflict)}** conflict, **{len(missing)}** missing\n"
        f"• Top conflict: **{top_con}**\n"
        f"• Budget / Deadline: **{budget.get('amount', 'To be confirmed')}** · **{budget.get('deadline', 'To be confirmed')}**\n"
        f"• Open questions: **{len(open_qs)}**\n\n"
        "Ask about *conflicts*, *missing items*, *follow-up questions*, *quotation & deliverables*, or *reply draft*.",
        [
            AssistantAction(label="Risks & Conflicts", action="open_tab", tab_id="tab-risks"),
            AssistantAction(label="Questions & Replies", action="open_tab", tab_id="tab-comms"),
            AssistantAction(label="Quote & Deliverables", action="ask:Generate scope, deliverables and quotation estimate"),
        ],
    )


def _infer_actions(message: str, analysis: Optional[Dict[str, Any]]) -> List[AssistantAction]:
    if not analysis:
        return [AssistantAction(label="Load Demo Brief", action="load_demo")]
    low = (message or "").lower()
    if any(w in low for w in ("conflict", "risk", "creep", "guardrail", "tone", "wrong")):
        return [AssistantAction(label="Open Risks", action="open_tab", tab_id="tab-risks")]
    if any(w in low for w in ("budget", "cost", "deadline", "integration", "effort", "quote")):
        return [AssistantAction(label="Open Budget", action="open_tab", tab_id="tab-budget")]
    if any(w in low for w in ("question", "reply", "whatsapp", "email", "ask")):
        return [AssistantAction(label="Open Questions", action="open_tab", tab_id="tab-comms")]
    return [AssistantAction(label="View Brief", action="open_tab", tab_id="tab-brief")]


def generate_followup_questions(
    source_text: str,
    project_name: str,
    previous_qa: List[Dict[str, str]],
    language: str = "en-IN",
    llm_chat_fn: Optional[Callable[..., str]] = None,
) -> Dict[str, Any]:
    """Generate contextual follow-up questions grounded in prior Q&A answers."""
    from services.analyzer import analyze_brief

    combined = source_text.strip()
    if previous_qa:
        qa_lines = "\n".join(
            f"Q: {pair.get('question', '')}\nA: {pair.get('answer', '')}"
            for pair in previous_qa
            if pair.get("question") or pair.get("answer")
        )
        combined = f"{combined}\n\nClient Follow-up Answers:\n{qa_lines}"

    analysis = analyze_brief(combined, project_name)
    lang = _detect_lang(source_text, language)
    provider, api_key = detect_configured_provider()
    llm_warning: Optional[str] = None

    if provider and api_key:
        prompt = (
            f"Project: {project_name}\n"
            f"Client Brief & Previous Q&A:\n\"\"\"\n{combined[:5000]}\n\"\"\"\n\n"
            "Generate 5 sharp, contextual follow-up questions based strictly on gaps, "
            "vague phrases, or unresolved items in the brief and previous answers. "
            "Return JSON: {\"questions\": [{\"priority\": \"high\"|\"medium\"|\"low\", \"topic\": str, \"question\": str, \"why_needed\": str}]}"
        )
        try:
            if llm_chat_fn:
                raw = llm_chat_fn(provider, api_key, "Return strictly valid JSON.", [], prompt)
            else:
                raw = call_llm_chat(
                    provider=provider,
                    api_key=api_key,
                    system_prompt="You are BriefReady AI. Ask concrete clarification questions grounded in the client text. Reply strictly in JSON.",
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.25,
                    max_tokens=1536,
                    json_mode=True,
                )
            parsed = json.loads(_extract_json_object(raw))
            qs = parsed.get("questions") or []
            if isinstance(qs, list) and qs:
                return {
                    "questions": qs[:6],
                    "engine": f"llm:{provider}",
                    "is_llm_response": True,
                    "llm_warning": None,
                }
        except Exception as exc:
            llm_warning = classify_llm_error(provider, exc, api_key=api_key)

    # Rule-based grounded fallback
    out_qs = [
        {
            "priority": q.priority,
            "topic": q.topic,
            "question": q.question,
            "why_needed": q.why_needed,
        }
        for q in analysis.questions[:6]
    ]
    return {
        "questions": out_qs,
        "engine": "briefready_rule_based",
        "is_llm_response": False,
        "llm_warning": llm_warning,
        "language": lang,
    }


def draft_marketplace_message(
    context: str,
    goal: str,
    role: str = "freelancer",
    language: str = "en-IN",
    llm_chat_fn: Optional[Callable[..., str]] = None,
) -> Dict[str, Any]:
    """AI-assisted message drafting for Client <-> Freelancer chat."""
    lang = _detect_lang(context + " " + goal, language)
    provider, api_key = detect_configured_provider()
    llm_warning: Optional[str] = None

    if provider and api_key:
        prompt = (
            f"Sender role: {role}\nGoal: {goal}\n"
            f"Conversation context:\n{context[:2000]}\n"
            "Write a polite, clear, concise message (3–5 sentences) ready for human review."
        )
        try:
            if llm_chat_fn:
                draft = llm_chat_fn(provider, api_key, "Draft concise marketplace messages.", [], prompt)
            else:
                draft = call_llm_chat(
                    provider=provider,
                    api_key=api_key,
                    system_prompt=f"You draft concise, professional freelance marketplace messages in {lang}.",
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.4,
                    max_tokens=768,
                )
            return {"draft": draft.strip(), "engine": f"llm:{provider}", "is_llm_response": True, "llm_warning": None}
        except Exception as exc:
            llm_warning = classify_llm_error(provider, exc, api_key=api_key)

    if lang == "ta-Latn":
        draft = f"Vanakkam! {goal.strip() or 'Project update share pannanum.'} Confirm pannuna udane next milestone start pannidalam. Ungal feedback sollunga — nandri!"
    else:
        draft = (
            f"Hi! Reaching out regarding: {goal.strip() or 'our active project'}. "
            "Could you please confirm the next step or share any updates so we can stay on schedule? "
            "Happy to adjust anything needed before moving forward. Thanks!"
        )
    return {
        "draft": draft,
        "engine": "briefready_rule_based",
        "is_llm_response": False,
        "llm_warning": llm_warning,
    }


def run_assistant_chat(
    user_message: str,
    user_key: str,
    role_context: str = "user",
    project_id: Optional[str] = None,
    language: Optional[str] = "en-IN",
    analysis_snapshot: Optional[Dict[str, Any]] = None,
    llm_chat_fn: Optional[Callable[[str, str, str, List[AssistantMessageRecord], str], str]] = None,
) -> AssistantChatResponse:
    """Persist turn, run real LLM (if configured) with explicit error reporting, fallback honestly, and return."""
    clean_msg = (user_message or "").strip()
    project_scope = project_id or "workspace"
    lang = _detect_lang(clean_msg, language)

    analysis: Optional[Dict[str, Any]] = analysis_snapshot
    if not analysis and project_id:
        detail = get_project(project_id)
        if detail:
            analysis = detail.analysis.model_dump()

    prior_history = get_assistant_history(user_key, project_scope, limit=16)
    save_assistant_message(user_key, project_scope, "user", clean_msg, engine="user", language=lang)

    provider, api_key = detect_configured_provider()
    engine = "briefready_local_ai"
    engine_label = "Rule-Based Assistant (no LLM key configured)"
    is_llm = False
    llm_warning: Optional[str] = None
    reply_text = ""
    actions: List[AssistantAction] = []

    if provider and api_key:
        model = get_configured_model(provider)
        sys_prompt = _build_llm_system_prompt(role_context, lang, analysis, prior_history)
        try:
            if llm_chat_fn:
                reply_text = llm_chat_fn(provider, api_key, sys_prompt, prior_history, clean_msg)
            else:
                turns = [{"role": m.role, "content": m.content} for m in prior_history[-10:]]
                turns.append({"role": "user", "content": clean_msg})
                reply_text = call_llm_chat(
                    provider=provider,
                    api_key=api_key,
                    system_prompt=sys_prompt,
                    messages=turns,
                    temperature=0.35,
                    max_tokens=1536,
                )
            if reply_text:
                engine = f"llm:{provider}"
                engine_label = f"Live LLM: {provider} ({model})"
                is_llm = True
                actions = _infer_actions(clean_msg, analysis)
        except Exception as exc:
            llm_warning = classify_llm_error(provider, exc, api_key=api_key)
            reply_text = ""

    if not reply_text:
        reply_text, actions = _local_rule_reply(clean_msg, role_context, lang, analysis, prior_history)
        if llm_warning:
            engine_label = f"Rule-Based Fallback (LLM {provider} unavailable)"

    save_assistant_message(
        user_key,
        project_scope,
        "assistant",
        reply_text,
        engine=engine,
        language=lang,
        actions=actions,
    )
    updated_history = get_assistant_history(user_key, project_scope, limit=40)

    return AssistantChatResponse(
        reply=reply_text,
        spoken_reply=_strip_for_speech(reply_text),
        engine=engine,
        engine_label=engine_label,
        is_llm_response=is_llm,
        llm_warning=llm_warning,
        language=lang,
        role_context=role_context,
        actions=actions,
        history=updated_history,
    )
