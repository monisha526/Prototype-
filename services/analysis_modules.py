"""Phase 2 & 3 domain analysis modules for BriefReady's rule-based engine.

Includes:
- Feature 3: Client intent decoder
- Feature 6: Contradiction + dependency detection
- Feature 7: Client communication risk & tone meter
- Feature 8: Scope creep predictor
- Feature 9: Guardrail clause generator
- Feature 10: Hidden effort + budget analysis
- Feature 11: Integration detector
- Feature 12: Optional feature recommendations
- Feature 13: Expectation simulator
- Feature 16: "What could go wrong?" failure scenarios
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from schemas import (
    BudgetEffortAnalysis,
    BudgetMilestone,
    CommunicationRisk,
    ContradictionItem,
    DependencyItem,
    ExpectationItem,
    FailureScenario,
    GuardrailClause,
    IntentDecoder,
    IntegrationItem,
    RecommendationItem,
    RequirementItem,
    ScopeCreepRisk,
    ToneMeter,
)

# ---------- Feature 10: Hidden Effort + Budget Analysis ----------

CURRENCY_PATTERNS = [
    ("INR", r"(?:₹|\brs\.?\s*|\binr\s*)(\d[\d,]*(?:\.\d{1,2})?)(\s*(?:k|l|lakh|lakhs|cr|crore))?", r"(\d[\d,]*(?:\.\d{1,2})?)(\s*(?:k|l|lakh|lakhs|cr|crore))?\s*(?:inr|rupees|rs\.?)"),
    ("USD", r"(?:\$|\busd\s*)(\d[\d,]*(?:\.\d{1,2})?)(\s*k)?", r"(\d[\d,]*(?:\.\d{1,2})?)(\s*k)?\s*(?:usd|dollars?)"),
    ("EUR", r"(?:€|\beur\s*)(\d[\d,]*(?:\.\d{1,2})?)(\s*k)?", r"(\d[\d,]*(?:\.\d{1,2})?)(\s*k)?\s*(?:eur|euros?)"),
    ("GBP", r"(?:£|\bgbp\s*)(\d[\d,]*(?:\.\d{1,2})?)(\s*k)?", r"(\d[\d,]*(?:\.\d{1,2})?)(\s*k)?\s*(?:gbp|pounds?)"),
]

CURRENCY_SYMBOLS = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£"}


def _parse_multiplier(num_str: str, suffix: Optional[str]) -> float:
    base = float(num_str.replace(",", ""))
    if not suffix:
        return base
    s = suffix.strip().lower()
    if s == "k":
        return base * 1_000
    if s in ("l", "lakh", "lakhs"):
        return base * 100_000
    if s in ("cr", "crore"):
        return base * 10_000_000
    return base


def _to_inr_rough(amount: float, currency: str) -> float:
    """Coarse comparative normalization solely for scope-vs-budget mismatch checks."""
    rates = {"INR": 1.0, "USD": 84.0, "EUR": 91.0, "GBP": 106.0}
    return amount * rates.get(currency, 1.0)


def analyze_budget_and_effort(
    text: str, requirements: List[RequirementItem]
) -> BudgetEffortAnalysis:
    """Feature 10: Extract budget, currency, advance, milestones, deadline, and hidden effort drivers."""
    low = text.lower()
    raw_amount: Optional[float] = None
    currency = "To be confirmed"
    amount_display = "To be confirmed"

    for cur_code, pat1, pat2 in CURRENCY_PATTERNS:
        m = re.search(pat1, text, flags=re.IGNORECASE) or re.search(pat2, text, flags=re.IGNORECASE)
        if m:
            num_str = m.group(1)
            suffix = m.group(2) if len(m.groups()) >= 2 else None
            raw_amount = _parse_multiplier(num_str, suffix)
            currency = cur_code
            sym = CURRENCY_SYMBOLS[cur_code]
            amount_display = f"{sym}{raw_amount:,.0f} ({cur_code})" if raw_amount == int(raw_amount) else f"{sym}{raw_amount:,.2f} ({cur_code})"
            break

    # Advance extraction
    advance = "To be confirmed"
    adv_match = re.search(r"(\d{1,3}\s*%\s*(?:advance|upfront|deposit))", text, flags=re.IGNORECASE)
    if adv_match:
        advance = adv_match.group(1).strip()
    elif re.search(r"(?:advance|upfront|deposit)\s*(?:of|:)?\s*(\d{1,3}\s*%)", text, flags=re.IGNORECASE):
        advance = re.search(r"(?:advance|upfront|deposit)\s*(?:of|:)?\s*(\d{1,3}\s*%)", text, flags=re.IGNORECASE).group(1).strip()
    elif "payment after launch" in low or "pay after launch" in low:
        advance = "0% stated (payment after launch — high delivery risk)"
    elif any(k in low for k in ["முன்பணம் பற்றி பிறகு", "advance later", "discuss advance"]):
        advance = "To be confirmed"

    # Milestones extraction
    milestones: List[BudgetMilestone] = []
    ms_paren = re.search(r"(\d+\s*milestones?\s*\([^)]+\))", text, flags=re.IGNORECASE)
    if ms_paren:
        milestones.append(BudgetMilestone(label="Stated milestones", detail=ms_paren.group(1).strip()))
    else:
        ms_num = re.search(r"(\d+\s*milestones?)", text, flags=re.IGNORECASE)
        if ms_num:
            milestones.append(BudgetMilestone(label="Milestone count", detail=ms_num.group(1).strip()))
    if "payment after launch" in low or "after launch" in low and "pay" in low:
        milestones.append(BudgetMilestone(label="Final payment", detail="After launch (no interim milestone stated)"))
    if not milestones:
        milestones.append(BudgetMilestone(label="Milestones", detail="To be confirmed"))

    # Deadline extraction
    deadline = "To be confirmed"
    dl_patterns = [
        r"(\bwithin\s+\d+\s*(?:days?|weeks?|months?)\b)",
        r"(\bin\s+\d+\s*(?:days?|weeks?|months?)\b)",
        r"(\btimeline\s*:\s*\d+\s*(?:days?|weeks?|months?)\b)",
        r"(\b\d+\s*(?:days?|weeks?|months?)\s*(?:la\s*launch|deadline)\b)",
        r"(\b\d+\s*(?:நாட்களில்|நாள்))",
        r"(\b\d+\s*(?:दिनों|हफ्ते|हफ़्तों))",
        r"(\b\d+\s*(?:días|semanas|jours|semaines)\b)",
    ]
    for pat in dl_patterns:
        dm = re.search(pat, text, flags=re.IGNORECASE)
        if dm:
            deadline = dm.group(1).strip()
            break
    if deadline == "To be confirmed" and re.search(r"\basap\b|\burgently\b", low):
        deadline = "Urgent / ASAP (exact date to be confirmed)"

    # Hidden effort drivers based on active (non-negated) scope
    from services.fallback_engine import is_text_negating_term

    def _active(terms: List[str]) -> bool:
        return any(k in low for k in terms) and not is_text_negating_term(text, terms)

    effort_drivers: List[str] = []
    if _active(["payment", "checkout", "razorpay", "stripe", "payout"]):
        effort_drivers.append("Payment gateway KYC/API setup, webhook verification, failure handling, and refund edge cases.")
    if _active(["multi-vendor", "multi vendor", "marketplace", "payout"]):
        effort_drivers.append("Vendor onboarding, commission splits, payout reconciliation, and role-based permissions.")
    if _active(["delivery tracking", "live tracking", "google maps", "gps"]):
        effort_drivers.append("Map API billing setup, real-time location state sync, and driver/customer status views.")
    if _active(["login", "sign up", "auth", "otp"]):
        effort_drivers.append("Password reset, session security, OTP/email verification, and role access rules.")
    if _active(["admin", "dashboard", "csv", "analytics"]):
        effort_drivers.append("Admin CRUD screens, data validation, search/filtering, and secure role guards.")
    if _active(["whatsapp", "email", "sms", "notification"]):
        effort_drivers.append("Provider account approval, message template compliance, and retry/delivery logging.")
    if _active(["gst", "invoic"]):
        effort_drivers.append("Tax calculation rules, sequential invoice numbering, and downloadable PDF receipts.")
    if _active(["video", "streaming", "course"]):
        effort_drivers.append("Video hosting/CDN bandwidth, access protection, and playback buffering across devices.")
    if not effort_drivers:
        effort_drivers.append("QA testing across devices, deployment configuration, security hardening, and handover docs.")
    # Always remind about baseline hidden effort
    effort_drivers.append("Discovery, QA/bug-fixing, staging deployment, and client review cycles are rarely visible in feature lists.")

    budget_note = (
        "All missing commercial terms are marked 'To be confirmed'. Never treat unstated items as included."
        if amount_display == "To be confirmed" or advance == "To be confirmed"
        else "Verify whether third-party fees (hosting, domain, APIs, gateway charges) are separate from this budget."
    )

    return BudgetEffortAnalysis(
        amount=amount_display,
        raw_amount=raw_amount,
        currency=currency,
        advance=advance,
        milestones=milestones,
        deadline=deadline,
        effort_drivers=effort_drivers,
        budget_note=budget_note,
    )


# ---------- Feature 11: Integration Detector ----------

INTEGRATION_RULES: List[Tuple[str, str, List[str], str]] = [
    ("Razorpay", "Payment Gateway", ["razorpay"], "Confirm merchant account owner, test/live keys, webhooks, refunds, and GST invoices."),
    ("Stripe", "Payment Gateway", ["stripe"], "Confirm region, currencies, webhook secrets, subscription billing, and tax settings."),
    ("PayPal", "Payment Gateway", ["paypal"], "Confirm business account, supported currencies, and dispute/refund handling."),
    ("UPI / Generic Payment API", "Payment Gateway", ["upi", "payment", "checkout"], "Confirm exact payment provider and whether saved cards/UPI intents are needed."),
    ("WhatsApp Business API", "Messaging", ["whatsapp", "whats app"], "Confirm Meta/BSP account (e.g., Twilio/Gupshup), approved templates, and per-message cost owner."),
    ("Google Maps / Geolocation API", "Maps & Location", ["google maps", "maps", "live tracking", "gps"], "Confirm billing account owner, API key restrictions, and real-time update interval."),
    ("Email Service (SMTP / SendGrid / SES)", "Email", ["email", "mail"], "Confirm sending domain (SPF/DKIM), email provider account, and transactional templates."),
    ("SMS / OTP Provider", "Messaging", ["sms", "otp"], "Confirm DLT registration (India) or provider account (Twilio/MSG91) and sender ID."),
    ("Video Hosting / Streaming API", "Media", ["video classes", "video", "streaming"], "Confirm hosting provider (Vimeo, Cloudflare Stream, S3) and DRM/download protection."),
    ("CSV / Reporting Export", "Data & Analytics", ["csv", "export", "analytics"], "Confirm exact columns, date filters, and scheduled vs on-demand export rules."),
]


def detect_integrations(text: str) -> List[IntegrationItem]:
    """Feature 11: Detect third-party integrations, skipping explicitly negated mentions."""
    from services.fallback_engine import is_text_negating_term

    low = text.lower()
    items: List[IntegrationItem] = []
    seen = set()
    idx = 1

    for name, category, keywords, details in INTEGRATION_RULES:
        if is_text_negating_term(text, keywords):
            continue
        matched_kw = None
        for kw in keywords:
            if kw in low:
                matched_kw = kw
                break
        if matched_kw:
            pos = low.find(matched_kw)
            quote = text[pos:pos + len(matched_kw)] if pos != -1 else matched_kw
            seen.add(name)
            items.append(
                IntegrationItem(
                    id=f"int-{idx}",
                    name=name,
                    category=category,
                    source="client_stated",
                    evidence_quote=quote,
                    reason=f"Explicitly referenced in the client message ('{quote}').",
                    details_to_confirm=details,
                )
            )
            idx += 1

    # AI/rule suggested integrations based on project type — NEVER auto-scope
    if any(k in low for k in ["e-commerce", "ecommerce", "marketplace", "delivery", "order", "bakery"]):
        if not any("Email" in s for s in seen) and not is_text_negating_term(text, ["email", "mail"]):
            items.append(
                IntegrationItem(
                    id=f"int-{idx}",
                    name="Email Service (Order Receipts)",
                    category="Email",
                    source="ai_suggested",
                    evidence_quote=None,
                    reason="Commonly needed for password resets and order receipts in commerce apps.",
                    details_to_confirm="Confirm if needed in v1 or deferred; never assumed as approved scope.",
                )
            )
            idx += 1
    if any(k in low for k in ["login", "sign up", "auth"]) and not is_text_negating_term(text, ["login", "sign up", "auth"]) and not any("SMS" in s for s in seen):
        items.append(
            IntegrationItem(
                id=f"int-{idx}",
                name="Transactional Email / Reset Flow",
                category="Auth Support",
                source="ai_suggested",
                evidence_quote=None,
                reason="Needed if users can reset forgotten passwords or verify email addresses.",
                details_to_confirm="Confirm whether password reset/verification is required in v1.",
            )
        )
        idx += 1

    if any(k in low for k in ["website", "portal", "store", "landing page"]) and not any("CSV" in s for s in seen):
        items.append(
            IntegrationItem(
                id=f"int-{idx}",
                name="Error Monitoring / Analytics API",
                category="Operations",
                source="ai_suggested",
                evidence_quote=None,
                reason="Helpful for tracking launch errors and basic traffic post-release.",
                details_to_confirm="Optional suggestion — confirm with client before adding.",
            )
        )
        idx += 1

    return items


# ---------- Feature 3: Client Intent Decoder ----------

REFERENCE_PRODUCT_EXPANSIONS = {
    "like amazon": "Amazon includes multi-vendor onboarding, warehouses, AI recommendations, reviews, returns, fraud detection, coupons, and logistics — none of these are confirmed by saying 'like Amazon'.",
    "like zomato": "Zomato includes live rider fleets, zone pricing, restaurant portals, ratings, offers, and real-time dispatch — confirm which exact flows are in v1.",
    "like swiggy": "Swiggy includes delivery partner apps, live routing, coupons, and order batching — confirm exact v1 scope.",
    "like uber": "Uber includes real-time GPS matching, dynamic pricing, driver payouts, and separate rider/driver apps.",
    "like netflix": "Netflix includes adaptive video streaming, CDN billing, DRM, profiles, and recommendation engines.",
    "like apple": "Referencing Apple implies high-polish visual design and animations, not defined page templates or asset production.",
    "like notion": "Notion implies block-level rich text editing, nested permissions, and real-time sync.",
}


def decode_intent(
    text: str,
    requirements: List[RequirementItem],
    budget: BudgetEffortAnalysis,
) -> IntentDecoder:
    """Feature 3: Infer likely goal and list details NOT actually specified."""
    low = text.lower()
    refs: List[str] = []
    unspecified: List[str] = []

    for phrase, note in REFERENCE_PRODUCT_EXPANSIONS.items():
        if phrase in low:
            refs.append(phrase)
            unspecified.append(note)

    if any(k in low for k in ["e-commerce", "ecommerce", "marketplace", "bakery", "store"]):
        likely_goal = "Launch an online ordering or e-commerce platform to sell products and manage orders digitally."
        unspecified.extend([
            "Exact user roles (buyer, seller, delivery partner, super-admin) are not fully specified.",
            "Cancellation, return, refund, and failed-payment policies are not stated.",
        ])
    elif any(k in low for k in ["clinic", "appointment", "booking", "doctor"]):
        likely_goal = "Digitise appointment scheduling and consultation payments for a service business."
        unspecified.extend([
            "No-show, rescheduling, and refund policies are not specified.",
            "Whether patients receive automated SMS/WhatsApp reminders is unconfirmed.",
        ])
    elif any(k in low for k in ["coaching", "course", "video classes"]):
        likely_goal = "Deliver paid online courses with gated student access and admin management."
        unspecified.extend([
            "Video hosting ownership, download protection, and course completion certificates are unconfirmed.",
        ])
    elif any(k in low for k in ["redesign", "landing page", "blog"]):
        likely_goal = "Refresh the brand's web presence and support conversions/subscriptions quickly."
        unspecified.extend([
            "Number of unique page layouts, copywriting ownership, and SEO migration scope are unspecified.",
        ])
    else:
        likely_goal = "Build or upgrade a web/mobile application matching the listed features."

    if budget.amount == "To be confirmed":
        unspecified.append("Total budget and payment terms are not confirmed.")
    if budget.deadline == "To be confirmed":
        unspecified.append("Target launch date and milestone deadlines are not confirmed.")
    missing_names = [r.item for r in requirements if r.status == "missing"]
    if missing_names:
        unspecified.append(f"Missing baseline areas: {', '.join(missing_names[:4])}.")

    return IntentDecoder(
        likely_goal=likely_goal,
        client_references=refs,
        unspecified_details=list(dict.fromkeys(unspecified)),
        interpretation_warning="This is an interpretation of client intent — never treat it as confirmed scope.",
    )


# ---------- Feature 6: Contradiction + Dependency Detection ----------

def detect_contradictions(
    text: str,
    requirements: List[RequirementItem],
    budget: BudgetEffortAnalysis,
) -> List[ContradictionItem]:
    """Feature 6a: Detect concrete scope, complexity, timeline, and budget contradictions."""
    low = text.lower()
    items: List[ContradictionItem] = []
    idx = 1

    # 1. "Simple" vs "Full marketplace" / complex reference
    simple_hit = next((w for w in ["simple", "basic", "minimal", "mvp", "kammi"] if w in low), None)
    complex_hit = next((w for w in ["full marketplace", "multi-vendor", "multi vendor", "like amazon", "like uber", "enterprise", "complete redesign"] if w in low), None)
    if simple_hit and complex_hit:
        items.append(
            ContradictionItem(
                id=f"con-{idx}",
                title="Scope label mismatch ('simple' vs complex platform)",
                severity="high",
                detail=f"The request calls the project '{simple_hit}' while also asking for '{complex_hit}', which typically requires significantly more engineering than a simple site.",
                evidence_quotes=[simple_hit, complex_hit],
                resolution_needed="Agree on a concrete v1 feature list and move marketplace/advanced features to Phase 2.",
            )
        )
        idx += 1

    # 2. Low budget vs large feature count
    active_features = [r for r in requirements if r.category in ("functional", "integration") and r.status != "missing"]
    if budget.raw_amount is not None and budget.currency in ("INR", "USD", "EUR", "GBP"):
        approx_inr = _to_inr_rough(budget.raw_amount, budget.currency)
        if len(active_features) >= 4 and approx_inr < 35_000:
            items.append(
                ContradictionItem(
                    id=f"con-{idx}",
                    title="Budget vs stated scope mismatch",
                    severity="high",
                    detail=f"Stated budget ({budget.amount}) is low relative to {len(active_features)} functional/integration areas mentioned (including payments, tracking, or admin).",
                    evidence_quotes=[budget.amount],
                    resolution_needed="Either reduce v1 scope to core essentials, increase budget, or confirm if this budget is only for an initial prototype.",
                )
            )
            idx += 1

    # 3. Short timeline vs broad scope
    dl_match = re.search(r"(\d+)\s*(days?|நாட்களில்|दिनों|días|jours)", low)
    if dl_match:
        days = int(dl_match.group(1))
        if days <= 14 and len(active_features) >= 4:
            items.append(
                ContradictionItem(
                    id=f"con-{idx}",
                    title="Tight deadline vs multi-module scope",
                    severity="high",
                    detail=f"A {days}-day delivery window conflicts with building and testing {len(active_features)} distinct modules plus third-party approvals.",
                    evidence_quotes=[dl_match.group(0)],
                    resolution_needed="Set a realistic milestone schedule or ship a narrowed MVP for the initial deadline.",
                )
            )
            idx += 1

    # 4. Unlimited revisions vs fixed budget/timeline
    if "unlimited" in low and ("revision" in low or "changes" in low):
        items.append(
            ContradictionItem(
                id=f"con-{idx}",
                title="Unlimited revisions vs fixed delivery/budget",
                severity="high",
                detail="Open-ended or unlimited revisions cannot be reconciled with a fixed deadline or fixed project fee.",
                evidence_quotes=["unlimited"],
                resolution_needed="Cap included revision rounds (e.g., 2 rounds) and price extra changes separately.",
            )
        )
        idx += 1

    # 5. Zero upfront advance with complex build
    if "payment after launch" in low and len(active_features) >= 4:
        items.append(
            ContradictionItem(
                id=f"con-{idx}",
                title="Full payment deferred until after launch",
                severity="medium",
                detail="Paying only after launch concentrates all delivery and scope-delay risk on the builder without milestone validation.",
                evidence_quotes=["payment after launch"],
                resolution_needed="Propose staged milestones (e.g., kickoff deposit, staging demo, final handover).",
            )
        )
        idx += 1

    return items


def suggest_dependencies(text: str, integrations: List[IntegrationItem]) -> List[DependencyItem]:
    """Feature 6b: Suggest technical/operational dependencies — NEVER as automatic scope."""
    from services.fallback_engine import is_text_negating_term

    low = text.lower()
    deps: List[DependencyItem] = []
    idx = 1

    if any(k in low for k in ["payment", "checkout", "razorpay", "stripe"]) and not is_text_negating_term(text, ["payment", "checkout", "razorpay", "stripe"]):
        deps.append(
            DependencyItem(
                id=f"dep-{idx}",
                requirement="Payment & Checkout",
                suggested_dependency="Merchant KYC approval, webhook endpoint, and refund/failure flow",
                reason="Live payments cannot operate safely without verified merchant accounts and failed-payment states.",
            )
        )
        idx += 1
    if any(k in low for k in ["delivery tracking", "live tracking", "google maps"]) and not is_text_negating_term(text, ["delivery tracking", "live tracking", "google maps"]):
        deps.append(
            DependencyItem(
                id=f"dep-{idx}",
                requirement="Delivery / Order Tracking",
                suggested_dependency="Google Maps billing account + order status workflow (or driver app)",
                reason="Live tracking needs a source of location/status updates and API quota.",
            )
        )
        idx += 1
    if any(k in low for k in ["whatsapp", "email"]) and not is_text_negating_term(text, ["whatsapp", "email"]):
        deps.append(
            DependencyItem(
                id=f"dep-{idx}",
                requirement="Notifications",
                suggested_dependency="Approved sender domain / WhatsApp Business template approval",
                reason="Third-party approval lead times can delay launch if started late.",
            )
        )
        idx += 1
    if any(k in low for k in ["login", "sign up", "auth"]) and not is_text_negating_term(text, ["login", "sign up", "auth"]):
        deps.append(
            DependencyItem(
                id=f"dep-{idx}",
                requirement="Login & Authentication",
                suggested_dependency="Password reset / OTP delivery + privacy policy page",
                reason="Users need account recovery and basic data-handling disclosures.",
            )
        )
        idx += 1
    if not deps and integrations:
        deps.append(
            DependencyItem(
                id=f"dep-{idx}",
                requirement=integrations[0].name,
                suggested_dependency="API credentials, sandbox keys, and billing ownership",
                reason="External integrations require credentials before integration testing can finish.",
            )
        )
    return deps


# ---------- Feature 7: Client Communication Risk & Tone Meter ----------

def analyze_tone_meter(text: str) -> ToneMeter:
    """Feature 7: Flag urgency, open-ended wording, and unrealistic expectations as collaboration risks."""
    low = text.lower()
    signals: List[CommunicationRisk] = []
    idx = 1

    # Urgency signal
    urg_m = re.search(r"\b(asap|urgently|urgent|investor demo in \d+\s*days?|today|tomorrow)\b", low)
    if urg_m:
        signals.append(
            CommunicationRisk(
                id=f"com-{idx}",
                category="Urgency & timeline pressure",
                level="high",
                signal="Accelerated delivery language detected",
                evidence_quote=urg_m.group(0),
                collaboration_note="Compressed timelines increase the chance of missed edge cases or rushed reviews.",
                suggested_approach="Confirm exact launch date, critical MVP subset, and rapid daily feedback windows.",
            )
        )
        idx += 1

    # Open-ended wording
    open_m = re.search(r"(unlimited revisions?|keep tweaking|until we love|whenever we get time|adjust pannikonga|changes neraya|flexib|discuss later|பிறகு பேசலாம்|अभी तय नहीं)", low)
    if open_m:
        signals.append(
            CommunicationRisk(
                id=f"com-{idx}",
                category="Open-ended expectations",
                level="high" if "unlimited" in open_m.group(0) or "tweaking" in open_m.group(0) else "medium",
                signal="Unbounded scope or deferred decision wording detected",
                evidence_quote=open_m.group(0),
                collaboration_note="Leaving revision counts or inputs open-ended can create friction when deciding when work is complete.",
                suggested_approach="Agree on specific acceptance criteria, content handover dates, and a written change-request process.",
            )
        )
        idx += 1

    # Reference-driven / unrealistic expectation
    ref_m = re.search(r"(like amazon|like uber|like apple|like notion|like zomato|like netflix)", low)
    if ref_m:
        signals.append(
            CommunicationRisk(
                id=f"com-{idx}",
                category="Reference-product expectation gap",
                level="medium",
                signal="Large consumer product used as shorthand",
                evidence_quote=ref_m.group(0),
                collaboration_note="Both sides may picture completely different feature depth when referencing a mature brand.",
                suggested_approach="Walk through a short checklist of specific v1 screens to align expectations early.",
            )
        )
        idx += 1

    # Missing/delayed client inputs
    if re.search(r"(send.*later|whenever|still deciding|not sure yet|பிறகு)", low):
        signals.append(
            CommunicationRisk(
                id=f"com-{idx}",
                category="Dependency handover uncertainty",
                level="medium",
                signal="Content or credential timing is undecided",
                evidence_quote="deferred input/decision",
                collaboration_note="Waiting on logos, copy, or API keys can pause development and shift delivery dates.",
                suggested_approach="Tie the start of the timeline clock to receiving required content and credentials.",
            )
        )

    score = min(100, sum(30 if s.level == "high" else 18 if s.level == "medium" else 8 for s in signals))
    overall = "high" if score >= 50 else "medium" if score >= 20 else "low"

    return ToneMeter(
        overall_risk_level=overall,  # type: ignore[arg-type]
        risk_score=score,
        signals=signals,
        framing_note="These signals highlight collaboration and alignment risks — never judgments about the client.",
    )


# ---------- Feature 8: Scope Creep Predictor ----------

def _is_revisions_item(item_name: str) -> bool:
    low = (item_name or "").lower()
    return any(kw in low for kw in ("revision", "change policy", "change request", "iteration"))


def _is_hosting_item(item_name: str) -> bool:
    low = (item_name or "").lower()
    return any(kw in low for kw in ("hosting", "domain", "deploy", "launch", "server", "cloud"))


def predict_scope_creep(
    requirements: List[RequirementItem],
    contradictions: List[ContradictionItem],
    budget: BudgetEffortAnalysis,
) -> List[ScopeCreepRisk]:
    """Feature 8: Scope-creep risks tied directly to the actual gaps found."""
    risks: List[ScopeCreepRisk] = []
    idx = 1

    if any(_is_revisions_item(r.item) and r.status in ("missing", "conflict", "unclear") for r in requirements):
        risks.append(
            ScopeCreepRisk(
                id=f"scr-{idx}",
                title="Unbounded revision cycles",
                level="high",
                trigger_gap="Revisions & Change Policy is missing, unclear, or conflicting",
                impact="Small 'quick tweaks' accumulate into significant unpaid redesign/rework time.",
                mitigation="Define 2 revision rounds per milestone and route extra requests through a written change note.",
            )
        )
        idx += 1

    unclear_items = [r.item for r in requirements if r.status == "unclear"]
    if unclear_items:
        risks.append(
            ScopeCreepRisk(
                id=f"scr-{idx}",
                title="Ambiguous acceptance criteria expansion",
                level="medium" if len(unclear_items) <= 2 else "high",
                trigger_gap=f"Unclear items: {', '.join(unclear_items[:4])}",
                impact="Without testable criteria, 'done' shifts during UAT/review and stretches launch.",
                mitigation="Attach 2-3 clear acceptance bullets to every v1 feature before writing code.",
            )
        )
        idx += 1

    if any(_is_hosting_item(r.item) and r.status == "missing" for r in requirements):
        risks.append(
            ScopeCreepRisk(
                id=f"scr-{idx}",
                title="Hidden DevOps & post-launch support drift",
                level="medium",
                trigger_gap="Hosting, Domain & Launch responsibilities are missing",
                impact="DNS setup, SSL, server bills, and bug support may fall on the builder unexpectedly.",
                mitigation="Clarify account ownership, deployment handover, and post-launch support window.",
            )
        )
        idx += 1

    if contradictions:
        risks.append(
            ScopeCreepRisk(
                id=f"scr-{idx}",
                title="Unresolved expectation mismatch",
                level="high",
                trigger_gap=contradictions[0].title,
                impact="Mid-build discovery of missing features forces rework or tense renegotiations.",
                mitigation="Pause kickoff until the flagged contradiction is resolved in writing.",
            )
        )
        idx += 1

    if budget.advance == "To be confirmed" or "0%" in budget.advance:
        risks.append(
            ScopeCreepRisk(
                id=f"scr-{idx}",
                title="Uncommitted commercial milestones",
                level="medium",
                trigger_gap="Advance / milestone schedule not locked",
                impact="Scope decisions linger because checkpoints are not tied to sign-off and payment.",
                mitigation="Attach each delivery milestone to written client approval before starting the next.",
            )
        )

    return risks


# ---------- Feature 9: Guardrail Clause Generator ----------

def generate_guardrail_clauses(
    requirements: List[RequirementItem],
    contradictions: List[ContradictionItem],
    budget: BudgetEffortAnalysis,
) -> List[GuardrailClause]:
    """Feature 9: Copy-ready guardrail clauses tailored to actual gaps found."""
    clauses: List[GuardrailClause] = []
    idx = 1

    # Always include written scope boundary
    clauses.append(
        GuardrailClause(
            id=f"gc-{idx}",
            title="Written Scope Boundary",
            linked_gap="Baseline alignment (confirmed vs unspecified items)",
            clause_text="Only features explicitly listed and approved in this written brief are included in the agreed fee. Reference apps (e.g., 'like Amazon') illustrate general style and do not include unlisted features.",
        )
    )
    idx += 1

    if any(_is_revisions_item(r.item) and r.status != "confirmed" for r in requirements):
        clauses.append(
            GuardrailClause(
                id=f"gc-{idx}",
                title="Revision & Change-Request Limit",
                linked_gap="Revisions & Change Policy missing or open-ended",
                clause_text="The fee includes up to 2 consolidated revision rounds per milestone based on the approved scope. Requests beyond these rounds or introducing new features will receive a separate cost and timeline estimate for approval before work begins.",
            )
        )
        idx += 1

    if budget.advance == "To be confirmed" or "0%" in budget.advance or "To be confirmed" in [m.detail for m in budget.milestones]:
        clauses.append(
            GuardrailClause(
                id=f"gc-{idx}",
                title="Milestone Payment & Kickoff Trigger",
                linked_gap="Advance / payment milestones incomplete",
                clause_text="Work commences once the agreed kickoff advance is received and all required access/content inputs are shared. Remaining payments are tied to milestone demos rather than open-ended post-launch dates.",
            )
        )
        idx += 1

    if any(_is_hosting_item(r.item) and r.status != "confirmed" for r in requirements):
        clauses.append(
            GuardrailClause(
                id=f"gc-{idx}",
                title="Third-Party Costs & Ownership",
                linked_gap="Hosting, Domain & Launch missing",
                clause_text="Hosting, domain renewal, SMS/WhatsApp/Map API usage, and payment gateway transaction fees are billed directly to the client's accounts and are excluded from the development fee unless stated otherwise.",
            )
        )
        idx += 1

    if contradictions:
        clauses.append(
            GuardrailClause(
                id=f"gc-{idx}",
                title="Timeline Dependency Clause",
                linked_gap=contradictions[0].title,
                clause_text="Delivery timelines depend on timely client feedback (within 2 business days) and complete handover of logos, copy, and API credentials. Delays in feedback or approvals shift the delivery schedule accordingly.",
            )
        )

    return clauses


# ---------- Feature 12: Optional Feature Recommendations ----------

def generate_recommendations(text: str) -> List[RecommendationItem]:
    """Feature 12: Optional value-add recommendations — strictly separate from confirmed scope."""
    low = text.lower()
    recs: List[RecommendationItem] = [
        RecommendationItem(
            id="rec-1",
            title="Automated backups & staging environment",
            reason="Protects production data and gives the client a safe link to approve updates before going live.",
            effort_hint="Low–Medium (+1–2 days)",
        ),
        RecommendationItem(
            id="rec-2",
            title="Privacy policy, terms & cookie consent banner",
            reason="Recommended when collecting logins, emails, or payment information.",
            effort_hint="Low (+0.5–1 day)",
        ),
    ]
    if any(k in low for k in ["e-commerce", "ecommerce", "marketplace", "bakery", "store", "payment"]):
        recs.append(
            RecommendationItem(
                id="rec-3",
                title="Coupon / discount codes & abandoned-cart reminder",
                reason="Optional revenue booster once the core checkout flow is stable.",
                effort_hint="Medium (+2–4 days)",
            )
        )
    if any(k in low for k in ["admin", "dashboard", "course", "clinic"]):
        recs.append(
            RecommendationItem(
                id="rec-4",
                title="Role-based audit log for admin actions",
                reason="Tracks who modified prices, schedules, or order statuses.",
                effort_hint="Low–Medium (+1–2 days)",
            )
        )
    recs.append(
        RecommendationItem(
            id="rec-5",
            title="30-day post-launch bug-fix warranty",
            reason="Clarifies support boundaries without creating indefinite free maintenance.",
            effort_hint="Commercial term to confirm",
        )
    )
    return recs


# ---------- Feature 13: Expectation Simulator ----------

def build_expectation_simulator(
    requirements: List[RequirementItem],
    budget: BudgetEffortAnalysis,
    integrations: List[IntegrationItem],
) -> List[ExpectationItem]:
    """Feature 13: Simulate alignment across outputs, deliverables, responsibilities, deadlines, payment."""
    confirmed_names = [r.item for r in requirements if r.status == "confirmed"]
    unclear_names = [r.item for r in requirements if r.status in ("unclear", "conflict")]
    missing_hosting = any(_is_hosting_item(r.item) and r.status == "missing" for r in requirements)
    client_ints = [i.name for i in integrations if i.source == "client_stated"]

    return [
        ExpectationItem(
            dimension="outputs",
            title="Functional Outputs (v1)",
            current_state=f"{len(confirmed_names)} confirmed, {len(unclear_names)} unclear/conflicting.",
            gap_risk="High chance of differing views on what 'complete' means for unclarified features." if unclear_names else "Core outputs are reasonably named.",
            aligned_assumption_to_confirm="Confirm exact v1 screen list and defer Phase 2 wishlist items.",
        ),
        ExpectationItem(
            dimension="deliverables",
            title="Handover Deliverables",
            current_state="Source code repo, deployment docs, and admin training are not explicitly listed.",
            gap_risk="Clients often assume design source files, full documentation, and handover videos are included.",
            aligned_assumption_to_confirm="List exact handover artifacts: repo access, staging/prod deploy, credentials doc.",
        ),
        ExpectationItem(
            dimension="responsibilities",
            title="Client vs Builder Responsibilities",
            current_state=(
                "Hosting/domain owner unspecified." if missing_hosting else "Hosting details partially mentioned."
            ) + (f" Stated integrations: {', '.join(client_ints[:3])}." if client_ints else ""),
            gap_risk="Missing logos, copy, or API approvals can stall progress unpredictably.",
            aligned_assumption_to_confirm="Client provides copy, branding, and third-party accounts; builder handles implementation.",
        ),
        ExpectationItem(
            dimension="deadlines",
            title="Timeline & Review Cadence",
            current_state=f"Deadline: {budget.deadline}.",
            gap_risk="A deadline without feedback SLAs breaks if approvals sit idle.",
            aligned_assumption_to_confirm="Confirm milestone dates and a 48-hour client review window per milestone.",
        ),
        ExpectationItem(
            dimension="payment",
            title="Payment Schedule & Fee Scope",
            current_state=f"Amount: {budget.amount} | Advance: {budget.advance}.",
            gap_risk="Third-party API costs and out-of-scope revisions can cause billing surprises.",
            aligned_assumption_to_confirm="Lock currency, advance %, milestone triggers, and separate billing for third-party APIs.",
        ),
    ]


# ---------- Feature 16: "What Could Go Wrong?" ----------

def generate_failure_scenarios(
    requirements: List[RequirementItem],
    contradictions: List[ContradictionItem],
    budget: BudgetEffortAnalysis,
    integrations: List[IntegrationItem],
) -> List[FailureScenario]:
    """Feature 16: Practical failure scenarios worded as possibilities, never predictions."""
    scenarios: List[FailureScenario] = []
    idx = 1

    if contradictions:
        scenarios.append(
            FailureScenario(
                id=f"fs-{idx}",
                title="Mid-project scope freeze or rework dispute",
                likelihood="high",
                cause=f"The tension around '{contradictions[0].title}' remains unresolved at kickoff.",
                impact="It could lead to missed milestones, unexpected cost requests, or stalled sign-off.",
                preventive_action="Resolve the flagged conflict in writing and approve a trimmed v1 checklist before starting.",
            )
        )
        idx += 1

    if any(i.source == "client_stated" for i in integrations):
        names = ", ".join(i.name for i in integrations if i.source == "client_stated")[:80]
        scenarios.append(
            FailureScenario(
                id=f"fs-{idx}",
                title="External API / KYC approval delays launch",
                likelihood="medium",
                cause=f"Integrations ({names}) may require business KYC, template approval, or billing setup.",
                impact="Development could finish while live launch stays blocked waiting on third-party verification.",
                preventive_action="Start merchant/API account setup in Week 1 and test with sandbox keys first.",
            )
        )
        idx += 1

    if any(_is_revisions_item(r.item) and r.status != "confirmed" for r in requirements):
        scenarios.append(
            FailureScenario(
                id=f"fs-{idx}",
                title="Endless feedback loop delays final handover",
                likelihood="medium",
                cause="No written cap on revision rounds or criteria for what counts as a bug vs a new feature.",
                impact="Final sign-off and payment could slip repeatedly due to late design/feature requests.",
                preventive_action="Set 2 consolidated revision rounds per milestone and document change requests separately.",
            )
        )
        idx += 1

    if budget.deadline != "To be confirmed" and any(w in budget.deadline.lower() for w in ["5", "7", "10", "asap", "urgent"]):
        scenarios.append(
            FailureScenario(
                id=f"fs-{idx}",
                title="Testing shortcuts under a compressed schedule",
                likelihood="high",
                cause="Aggressive timeline leaves limited room for cross-device QA and payment edge-case testing.",
                impact="Launch-day bugs (broken checkout or mobile layout glitches) could affect early users.",
                preventive_action="Protect a dedicated QA buffer before go-live and launch only core verified flows.",
            )
        )
        idx += 1

    scenarios.append(
        FailureScenario(
            id=f"fs-{idx}",
            title="Missing content or credential handover stalls progress",
            likelihood="medium",
            cause="Logos, product catalogs, copy, or hosting logins may arrive later than expected.",
            impact="Build tasks could pause idle while the delivery deadline stays unchanged.",
            preventive_action="Collect all required client assets before starting the official timeline clock.",
        )
    )
    return scenarios
