"""Rule-based heuristic fallback engine for BriefReady.

Phase 1 core implements:
- Off-topic input detection (rejects casual non-project text)
- Feature 4: List splitting & evidence-based requirement classification
  (confirmed / unclear / conflict / missing) with verbatim evidence_quote
- Feature 5: Character offset calculation for source highlighting
- Feature 15: Weighted readiness score calculation with conflict and open-question penalties

Phases 2-4 expand the remaining analysis modules inside this engine.
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from schemas import (
    AnalysisResponse,
    BriefDraft,
    BudgetEffortAnalysis,
    ChangeEntry,
    CommunicationRisk,
    CompareResponse,
    ContradictionItem,
    DependencyItem,
    ExcludedRequirementItem,
    ExpectationItem,
    FailureScenario,
    GuardrailClause,
    IntentDecoder,
    IntegrationItem,
    LanguageInfo,
    QuestionItem,
    ReadinessBreakdown,
    RecommendationItem,
    ReplyPack,
    RequirementItem,
    RiskSummaryItem,
    ScopeCreepRisk,
    SourceHighlight,
    ToneMeter,
)

# Canonical feature dictionary (supports English + multilingual keywords)
REQUIREMENT_PATTERNS: List[Tuple[str, str, List[str]]] = [
    ("Login & Authentication", "functional", [
        "login", "log in", "sign in", "sign up", "signup", "authentication", "auth",
        "otp", "user account", "accounts", "लॉगिन", "साइन इन", "லாகின்", "உள்நுழைவு",
        "connexion", "iniciar sesión", "sesión", "cuenta",
    ]),
    ("Product / Course Listing", "functional", [
        "product listing", "product catalog", "catalog", "products", "listing",
        "cake catalog", "course listing", "courses", "menu", "inventory",
        "कोर्स", "लिस्टिंग", "उत्पाद", "பொருட்கள்", "கேட்டலாக்", "catalogue", "catálogo",
    ]),
    ("Payment & Checkout", "functional", [
        "payment", "payments", "checkout", "pay ", "stripe", "razorpay", "paypal",
        "upi", "billing", "subscription", "subscriptions", "payout", "payouts",
        "gst invoicing", "invoicing", "पेमेंट", "भुगतान", "பணம்", "கட்டணம்", "paiement", "pago",
    ]),
    ("Delivery / Order Tracking", "functional", [
        "delivery tracking", "order tracking", "track order", "live tracking",
        "shipping", "delivery", "டெலிவரி", "डिलीवरी", "ट्रैकिंग", "livraison", "envío",
    ]),
    ("Admin Dashboard", "functional", [
        "admin dashboard", "admin panel", "admin", "dashboard", "backoffice",
        "analytics dashboard", "manage schedules", "manage users", "manage",
        "एडमिन", "डैशबोर्ड", "அட்மின்", "டாஷ்போர்டு", "tableau de bord", "panel",
    ]),
    ("Booking & Scheduling", "functional", [
        "appointment", "booking", "book ", "doctor slots", "schedule", "calendar",
        "बुकिंग", "முன்பதிவு", "réservation", "reserva",
    ]),
    ("Notifications (Email / WhatsApp)", "integration", [
        "whatsapp", "email notification", "email confirmation", "email confirmations",
        "sms", "push notification", "order alerts", "order update", "नोटीफिकेशन",
        "நோட்டிபிகேஷன்", "நோட்டிஃபிகேஷன்", "alert", "notification", "notificación",
    ]),
    ("Maps & Location", "integration", [
        "google maps", "maps", "map ", "geolocation", "gps", "location tracking",
        "मैप", "மேப்",
    ]),
    ("Landing Page / Blog / Content", "functional", [
        "landing page", "homepage", "blog", "redesign", "portfolio", "website",
        "web app", "portal", "store", "site", "वेबसाइट", "வெப்சைட்", "ஆப்",
    ]),
    ("Video Classes / Media", "functional", [
        "video classes", "video", "streaming", "upload", "gallery", "media",
        "वीडियो", "வீடியோ",
    ]),
    ("Reports & CSV Export", "functional", [
        "export csv", "csv", "reports", "analytics", "reporting",
    ]),
    ("Deadline & Timeline", "commercial", [
        "within", "days", "weeks", "months", "deadline", "by ", "launch",
        "asap", "urgently", "urgent", "दिनों", "हफ्ते", "நாட்களில்", "நாள்",
        "días", "semanas", "jours", "semaines",
    ]),
    ("Budget & Commercials", "commercial", [
        "budget", "₹", "rs.", "rs ", "inr", "$", "usd", "€", "eur", "£", "gbp",
        "advance", "milestone", "payment after", "बजट", "मुनाफा", "பட்ஜெட்",
        "முன்பணம்", "presupuesto", "tarif",
    ]),
    ("Revisions & Change Policy", "governance", [
        "revision", "revisions", "iteration", "iterations", "changes",
        "unlimited revisions", "tweaking", "adjust", "संशोधन", "மாற்றங்கள்",
        "modifications", "cambios",
    ]),
    ("Hosting, Domain & Launch", "operations", [
        "hosting", "domain", "deploy", "deployment", "credentials", "server",
        "cloud", "होस्टिंग", "ஹோஸ்டிங்",
    ]),
]

# Core baseline items expected in almost any digital project brief
CORE_EXPECTED_ITEMS = [
    ("Login & Authentication", "functional"),
    ("Payment & Checkout", "functional"),
    ("Admin Dashboard", "functional"),
    ("Deadline & Timeline", "commercial"),
    ("Budget & Commercials", "commercial"),
    ("Revisions & Change Policy", "governance"),
    ("Hosting, Domain & Launch", "operations"),
]

# Project-intent signals used to reject completely off-topic input
PROJECT_INTENT_SIGNALS = [
    "website", "web app", "webapp", "app", "mobile app", "portal", "platform",
    "store", "shop", "e-commerce", "ecommerce", "marketplace", "dashboard",
    "admin", "login", "sign up", "signup", "payment", "checkout", "stripe",
    "razorpay", "paypal", "booking", "appointment", "delivery", "tracking",
    "catalog", "listing", "redesign", "landing page", "blog", "api", "whatsapp",
    "integration", "database", "saas", "crm", "erp", "budget", "deadline",
    "timeline", "milestone", "advance", "revision", "revisions", "hosting",
    "domain", "deploy", "project", "build", "develop", "create", "design",
    "need a", "we need", "i need", "want a", "looking for", "venum", "pannanum",
    "mudichiduvingala", "kulla", "client", "deliverable", "scope", "feature",
    "features", "requirement", "requirements", "quote", "proposal", "estimate",
    "freelancer", "developer", "inr", "usd", "eur", "gbp", "₹", "$", "€", "£",
    "days", "weeks", "months", "asap", "urgent",
    # Hindi / Devanagari
    "वेबसाइट", "ऐप", "लॉगिन", "पेमेंट", "भुगतान", "डैशबोर्ड", "एडमिन", "बजट",
    "दिनों", "पोर्टल", "कोर्स", "चाहिए", "बनाना", "पूरा", "ऑनलाइन", "बुक",
    # Tamil script
    "வெப்சைட்", "ஆப்", "பட்ஜெட்", "நாட்களில்", "வேண்டும்", "டெலிவரி", "கேட்டலாக்",
    "உள்நுழைவு", "கட்டணம்", "முன்பணம்", "மளிகை", "நோட்டிபிகேஷன்",
    # Spanish / French
    "sitio web", "aplicación", "tienda", "presupuesto", "pago", "plazo",
    "site web", "application", "boutique", "paiement", "délai", "besoin",
    "necesito", "quiero", "nous avons besoin", "je veux", "développer", "diseñar",
    # Technical words
    "react", "python", "node", "wordpress", "shopify", "flutter", "android",
    "ios", "backend", "frontend", "ui", "ux", "csv", "email", "sms", "maps",
    "video", "course", "coaching", "bakery", "clinic", "restaurant", "hotel",
]

VAGUE_PHRASES = [
    "like amazon", "like uber", "like netflix", "like zomato", "like swiggy",
    "like apple", "like notion", "like airbnb", "similar to", "etc", "etc.",
    "maybe", "as needed", "whenever", "somehow", "awesome", "nice", "modern",
    "best", "flexib", "discuss later", "let's discuss", "later", "பிறகு பேசலாம்",
    "अभी तय नहीं", "ellam venum", "everything", "all features", "until we love",
    "keep tweaking", "adjust",
]

CONFLICT_WORDS_SIMPLE = ["simple", "basic", "small", "minimal", "mvp", "kammi"]
CONFLICT_WORDS_COMPLEX = [
    "full marketplace", "multi-vendor", "multi vendor", "like amazon",
    "like uber", "complete redesign", "full featured", "full-featured",
    "enterprise", "everything", "unlimited", "live tracking",
]


def is_off_topic(text: str) -> bool:
    """Return True if the input does not resemble a software/design/digital project request."""
    clean = text.strip().lower()
    if not clean:
        return True
    hits = sum(1 for sig in PROJECT_INTENT_SIGNALS if sig in clean)
    if hits >= 2:
        return False
    # Allow single strong technical/project signal if paired with numeric budget/timeline
    has_strong_signal = any(sig in clean for sig in [
        "website", "web app", "ecommerce", "e-commerce", "marketplace", "mobile app",
        "dashboard", "redesign", "razorpay", "stripe", "booking", "portal",
        "वेबसाइट", "வெப்சைட்", "tienda", "site web", "boutique", "venum",
    ])
    has_num_scope = bool(re.search(r"(₹|\$|€|£|\binr\b|\busd\b|\beur\b|\bgbp\b|\b\d+\s*(days?|weeks?|months?)\b)", clean))
    if has_strong_signal and (has_num_scope or len(clean.split()) >= 5):
        return False
    return True


def detect_language_basic(text: str) -> LanguageInfo:
    """Detect English, Tamil, Hindi, Spanish, French, or Tanglish (baseline for Phase 1)."""
    tamil_chars = len(re.findall(r"[\u0B80-\u0BFF]", text))
    devanagari_chars = len(re.findall(r"[\u0900-\u097F]", text))
    total_alpha = max(1, len(re.findall(r"\w", text)))
    low = text.lower()

    if tamil_chars >= 5 and tamil_chars / total_alpha > 0.08:
        return LanguageInfo(
            code="ta", name="Tamil", confidence=0.94, script_detected="Tamil",
            reply_language="Tamil",
            note="Original Tamil quotes preserved; clarification drafts generated in Tamil.",
        )
    if devanagari_chars >= 5 and devanagari_chars / total_alpha > 0.08:
        return LanguageInfo(
            code="hi", name="Hindi", confidence=0.94, script_detected="Devanagari",
            reply_language="Hindi",
            note="Original Hindi quotes preserved; clarification drafts generated in Hindi.",
        )

    tanglish_markers = [
        "enakku", "venum", "pannanum", "mudichiduvingala", "kulla", "romba",
        "kammi", "dhaan", "ellam", "neraya", "varum", "konjam", "anna", "poganum",
    ]
    tanglish_hits = sum(1 for w in tanglish_markers if re.search(rf"\b{re.escape(w)}\b", low))
    if tanglish_hits >= 2:
        return LanguageInfo(
            code="ta-Latn", name="Tanglish", confidence=0.86, script_detected="Latin (Tamil transliterated)",
            reply_language="Tanglish",
            note="Tamil words in Latin script detected; reply drafts use friendly Tanglish.",
        )

    es_markers = ["necesito", "quiero", "sitio web", "tienda", "presupuesto", "pago", "días", "semanas", "para", "también", "aplicación", "con"]
    es_hits = sum(1 for w in es_markers if w in low)
    if es_hits >= 2:
        return LanguageInfo(
            code="es", name="Spanish", confidence=0.85, script_detected="Latin",
            reply_language="Spanish",
            note="Original Spanish quotes preserved; clarification drafts generated in Spanish.",
        )

    fr_markers = ["nous avons", "je veux", "besoin", "site web", "boutique", "paiement", "délai", "avec", "pour", "semaines", "jours", "tableau de bord"]
    fr_hits = sum(1 for w in fr_markers if w in low)
    if fr_hits >= 2:
        return LanguageInfo(
            code="fr", name="French", confidence=0.85, script_detected="Latin",
            reply_language="French",
            note="Original French quotes preserved; clarification drafts generated in French.",
        )

    return LanguageInfo(
        code="en", name="English", confidence=0.92, script_detected="Latin",
        reply_language="English",
        note="English project brief detected.",
    )


NEGATION_MARKERS = [
    "don't need", "do not need", "dont need", "don't want", "do not want", "dont want",
    "don't require", "do not require", "dont require", "don't include", "do not include",
    "no need for", "no need of", "no need to", "not needed", "not required", "isn't needed",
    "is not needed", "aren't needed", "are not needed", "won't need", "will not need",
    "no longer need", "never need", "skip ", "exclude ", "excluding ", "without ",
    "omit ", "avoid ", "drop ", "no ", "none of",
    # Tanglish
    "vendam", "venda", "venam", "thevai illa", "thevai illai", "illama",
    # Hindi
    "नहीं चाहिए", "नही चाहिए", "जरूरत नहीं", "ज़रुरी नहीं", "nahi chahiye", "zarurat nahi",
    # Tamil
    "வேண்டாம்", "தேவை இல்லை", "இல்லாமல்",
    # Spanish / French
    "no necesito", "no quiero", "sin ", "pas besoin", "sans ", "ne veux pas",
]

_NEGATION_PREFIX_RE = re.compile(
    r"(?:\b(?:don'?t|do\s+not|dont|doesn'?t|does\s+not|won'?t|will\s+not|not|no\s+need\s+(?:for|of|to)|"
    r"no\s+longer\s+need|never\s+need|skip|exclude|excluding|without|omit|avoid|drop|disable|no)\b"
    r"(?:\s+(?:need|want|require|include|add|have|any|a|an|the|separate|extra))*"
    r"|\b(?:vendam|venda|venam|thevai\s+illa(?:i)?|nahi\s+chahiye|zarurat\s+nahi)\b"
    r"|नहीं\s*चाहिए|नही\s*चाहिए|जरूरत\s*नहीं|வேண்டாம்|தேவை\s*இல்லை|இல்லாமல்"
    r"|\b(?:no\s+necesito|no\s+quiero|sin|pas\s+besoin(?:\s+de)?|sans|ne\s+veux\s+pas)\b)",
    flags=re.IGNORECASE,
)

_TRAILING_NEGATION_RE = re.compile(
    r"(?:\b(?:is|are|isn'?t|aren'?t)?\s*(?:not\s+needed|not\s+required|not\s+necessary|unnecessary|excluded|skipped|removed|optional\s+only\s*-\s*skip)\b"
    r"|\b(?:vendam|venda|venam|thevai\s+illa(?:i)?|nahi\s+chahiye)\b"
    r"|नहीं\s*चाहिए|नही\s*चाहिए|வேண்டாம்|தேவை\s*இல்லை)",
    flags=re.IGNORECASE,
)


def _kw_matches(text_low: str, kw: str) -> bool:
    """Boundary-aware matching for ASCII words; substring matching for Indic/non-Latin scripts."""
    kw_clean = kw.strip().lower()
    if not kw_clean:
        return False
    # Non-ASCII scripts (Tamil, Devanagari, currency symbols, accented words) use substring match
    if any(ord(ch) > 127 for ch in kw_clean):
        return kw_clean in text_low
    # Multi-word phrases match with word boundaries at edges
    pattern = rf"(?<![a-z0-9]){re.escape(kw_clean)}(?![a-z0-9])"
    return bool(re.search(pattern, text_low))


def _is_negated_segment(segment_low: str, matched_kws: List[str]) -> bool:
    """Return True if a matched keyword in segment_low is explicitly negated or excluded."""
    if not segment_low:
        return False
    # Trailing negation like "login is not needed" or "login vendam"
    if _TRAILING_NEGATION_RE.search(segment_low):
        return True
    # Leading negation appearing BEFORE the matched keyword in the same segment
    for kw in matched_kws:
        kw_clean = kw.strip().lower()
        if not kw_clean:
            continue
        pos = segment_low.find(kw_clean)
        if pos == -1:
            continue
        prefix = segment_low[:pos]
        if _NEGATION_PREFIX_RE.search(prefix):
            # Ensure no affirmative restart like "no login, we need payment" sits between negation and kw
            if not re.search(r"\b(?:but\s+we\s+need|we\s+need|i\s+need|must\s+have|want\s+to\s+add)\b", prefix[-45:]):
                return True
    return False


def is_text_negating_term(text: str, terms: List[str]) -> bool:
    """Public helper for checking whether ALL mentions of terms in text are negated."""
    low = (text or "").lower()
    if not low or not terms:
        return False
    clauses = _split_clauses_with_spans(text)
    saw_positive = False
    saw_negated = False
    for clause, _, _ in clauses:
        for seg in re.split(r"\b(?:but|however|except|whereas|although)\b", clause, flags=re.IGNORECASE):
            seg_clean = seg.strip().lower()
            if not seg_clean:
                continue
            parts = _split_feature_list_items(seg)
            list_negated = False
            for part in parts:
                part_low = part.lower()
                hits = [t for t in terms if _kw_matches(part_low, t)]
                if _is_negated_segment(part_low, hits) or (
                    _NEGATION_PREFIX_RE.search(part_low) and any(h in part_low for h in hits)
                ):
                    list_negated = True
                if not hits:
                    # Check if this bare phrase starts a negation list like "don't need login"
                    if _NEGATION_PREFIX_RE.search(part_low) and not re.search(r"\b(?:we\s+need|i\s+need|must\s+have)\b", part_low):
                        list_negated = True
                    elif re.search(r"\b(?:we\s+need|i\s+need|add|include|must\s+have|want)\b", part_low):
                        list_negated = False
                    continue
                if _is_negated_segment(part_low, hits) or list_negated:
                    saw_negated = True
                else:
                    saw_positive = True
    return saw_negated and not saw_positive


def _split_clauses_with_spans(text: str) -> List[Tuple[str, int, int]]:
    """Split text into sentences/lines AND preserve exact character offsets.

    Splits on newlines, semicolons, !, ?, |, ।, and sentence-ending periods
    while preserving decimals (e.g. £2.5k, 1.5) and common abbreviations (Rs., etc.).
    """
    clauses: List[Tuple[str, int, int]] = []
    # Find boundary positions
    bounds: List[int] = [0]
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if ch in "\n;!?|।":
            bounds.append(i + 1)
        elif ch == ".":
            prev_word = text[max(0, i - 4):i].lower()
            is_decimal = (i > 0 and text[i - 1].isdigit() and i + 1 < n and text[i + 1].isdigit())
            is_abbrev = bool(re.search(r"(?:^|[^a-z])(?:rs|etc|e\.g|i\.e|mr|ms|dr|no|vs)$", prev_word))
            next_is_sep = (i + 1 >= n) or text[i + 1].isspace()
            if not is_decimal and not is_abbrev and next_is_sep:
                bounds.append(i + 1)
        i += 1
    if bounds[-1] != n:
        bounds.append(n)

    for s, e in zip(bounds, bounds[1:]):
        raw = text[s:e]
        stripped = raw.strip(" \t\r\n•-*")
        if not stripped:
            continue
        start = s + raw.find(stripped)
        end = start + len(stripped)
        clauses.append((stripped, start, end))
    return clauses


def _split_feature_list_items(clause: str) -> List[str]:
    """Split comma/and/or lists like 'login, payment, delivery tracking' into atomic phrases."""
    # Remove leading affirmative filler like "It should have" / "we need" (NEVER strip negations!)
    cleaned = re.sub(
        r"^(?:it should have|should have|we need|i need|must have|need|with|also add|include|features?:?)\s+",
        "",
        clause.strip(),
        flags=re.IGNORECASE,
    )
    parts = re.split(r",(?!\d)|\band\b|\bor\b|\bऔर\b|\bமற்றும்\b|\bet\b|\by\b", cleaned, flags=re.IGNORECASE)
    return [p.strip(" .!?।;:") for p in parts if len(p.strip(" .!?।;:")) >= 2]


def find_quote_span(source_text: str, quote: str) -> Tuple[Optional[int], Optional[int]]:
    """Find exact or case-insensitive span of quote in source_text."""
    if not quote or not source_text:
        return None, None
    idx = source_text.find(quote)
    if idx != -1:
        return idx, idx + len(quote)
    idx = source_text.lower().find(quote.lower())
    if idx != -1:
        return idx, idx + len(quote)
    return None, None


def extract_requirements_and_exclusions(
    text: str,
) -> Tuple[List[RequirementItem], List[ExcludedRequirementItem]]:
    """Feature 4 + negation guard: Split lists, classify requirements, and capture explicit exclusions.

    Crucial guarantee: If a client says "I don't need login" (or "no admin dashboard",
    "without payment", etc.), that item is placed in `excluded_requirements` and NEVER
    marked as 'confirmed' (and not reported as 'missing').
    """
    low_full = text.lower()
    clauses = _split_clauses_with_spans(text)
    found_map: Dict[str, RequirementItem] = {}
    excluded_map: Dict[str, ExcludedRequirementItem] = {}
    used_canonical = set()
    excluded_canonical = set()
    req_idx = 1
    excl_idx = 1

    has_simple = any(_kw_matches(low_full, w) for w in CONFLICT_WORDS_SIMPLE)
    has_complex = any(w in low_full for w in CONFLICT_WORDS_COMPLEX)
    global_complexity_conflict = has_simple and has_complex

    for clause, c_start, c_end in clauses:
        # Split on contrastive conjunctions so "We need catalog, but no login or admin" splits cleanly
        segments = [s.strip(" ,.") for s in re.split(r"\b(?:but|however|except|whereas|although)\b", clause, flags=re.IGNORECASE) if s.strip(" ,.")]
        if not segments:
            segments = [clause]

        matched_in_clause = False
        for seg in segments:
            seg_low = seg.lower()
            clause_vague = any(vp in seg_low for vp in VAGUE_PHRASES)
            sub_items = _split_feature_list_items(seg)

            # Propagate negation across short lists like "don't need login, payment or admin"
            active_negation = False
            seg_starts_negated = bool(
                re.match(
                    r"^(?:i\s+|we\s+|they\s+)?(?:don'?t|do\s+not|dont|won'?t|will\s+not|no\s+need|not\s+needed|not\s+required|skip|exclude|excluding|without|avoid|omit|drop|no|never)\b",
                    seg_low,
                )
            )
            if seg_starts_negated:
                active_negation = True

            for sub in sub_items:
                sub_low = sub.lower()
                matched_pairs = [
                    (name, cat, [kw for kw in kws if _kw_matches(sub_low, kw)])
                    for name, cat, kws in REQUIREMENT_PATTERNS
                ]
                matched_pairs = [(n, c, m) for n, c, m in matched_pairs if m]
                if not matched_pairs:
                    # Update negation context for bare transition phrases
                    if _NEGATION_PREFIX_RE.search(sub_low) and not re.search(r"\b(?:we\s+need|i\s+need|must\s+have|want\s+to\s+build)\b", sub_low):
                        active_negation = True
                    elif re.search(r"\b(?:we\s+need|i\s+need|must\s+have|add|include|also\s+need)\b", sub_low):
                        active_negation = False
                    continue

                matched_in_clause = True
                for name, cat, hit_kws in matched_pairs:
                    # Check negation explicitly on this sub-item OR propagated from list header
                    is_neg = _is_negated_segment(sub_low, hit_kws) or (
                        active_negation
                        and not re.search(r"\b(?:we\s+need|i\s+need|must\s+have|do\s+need|please\s+include)\b", sub_low)
                    )
                    span_start, span_end = find_quote_span(text, sub)
                    if is_neg:
                        # Prefer quoting the full negated segment when shorter & clearer (e.g. "I don't need login")
                        ev_start, ev_end = find_quote_span(text, seg)
                        evidence = text[ev_start:ev_end] if (ev_start is not None and len(seg) <= 120) else (
                            text[span_start:span_end] if span_start is not None else clause
                        )
                        if ev_start is None or len(seg) > 120:
                            ev_start, ev_end = (span_start, span_end) if span_start is not None else (c_start, c_end)
                        excluded_canonical.add(name)
                        # If previously added only by accident, remove from found_map? Keep conflict if explicitly contradicted later!
                        if name not in excluded_map:
                            excluded_map[name] = ExcludedRequirementItem(
                                id=f"excl-{excl_idx}",
                                item=name,
                                evidence_quote=evidence,
                                verified_quote=True,
                                start_offset=ev_start,
                                end_offset=ev_end,
                                reason="Client explicitly stated this feature is NOT needed / out of scope.",
                                category=cat,
                            )
                            excl_idx += 1
                        continue

                    # Positive match
                    used_canonical.add(name)
                    evidence = text[span_start:span_end] if span_start is not None else clause
                    if span_start is None:
                        span_start, span_end = c_start, c_end

                    sub_vague = any(vp in sub_low for vp in VAGUE_PHRASES)
                    sub_is_conflict = (
                        (name in ("Budget & Commercials", "Deadline & Timeline") and "urgent" in low_full)
                        or ("unlimited" in sub_low and name == "Revisions & Change Policy")
                        or (global_complexity_conflict and any(w in sub_low for w in ["simple", "marketplace", "multi-vendor", "like amazon"]))
                    )

                    if name in excluded_canonical:
                        # Client BOTH excluded AND positively requested the same feature -> real contradiction!
                        status = "conflict"
                        reason = f"Client both excluded and requested {name} — clarify which applies."
                        clarification = f"Resolve contradiction: is {name} in scope or excluded?"
                    elif sub_is_conflict:
                        status = "conflict"
                        reason = "This statement conflicts with stated scope, budget, or timeline constraints."
                        clarification = f"Resolve the scope/constraint conflict around {name} before starting."
                    elif sub_vague or clause_vague:
                        status = "unclear"
                        reason = "Mentioned using vague or reference-based wording without testable acceptance criteria."
                        clarification = f"Specify exact features, boundaries, and acceptance criteria for {name}."
                    elif name == "Payment & Checkout" and not any(_kw_matches(low_full, p) for p in ["razorpay", "stripe", "paypal", "upi"]):
                        status = "unclear"
                        reason = "Payment is requested, but gateway provider, payment methods, and refund rules are not specified."
                        clarification = "Which gateway (e.g., Razorpay, Stripe, UPI), currency, and test/live setup are required?"
                    elif name == "Notifications (Email / WhatsApp)" and "official" not in low_full and "twilio" not in low_full:
                        status = "unclear"
                        reason = "Notification channel is named, but provider/API account, triggers, and templates are not confirmed."
                        clarification = "Who provides the email/WhatsApp API account and which events trigger messages?"
                    else:
                        status = "confirmed"
                        reason = "Explicitly stated in the client request."
                        clarification = f"Confirm exact workflow details and edge cases for {name}."

                    priority_rank = {"conflict": 3, "unclear": 2, "confirmed": 1, "missing": 0}
                    existing = found_map.get(name)
                    if existing is None or priority_rank[status] > priority_rank[existing.status]:
                        found_map[name] = RequirementItem(
                            id=existing.id if existing else f"req-{req_idx}",
                            item=name,
                            status=status,
                            evidence_quote=evidence,
                            verified_quote=True,
                            verification_note="Verbatim match located in source text.",
                            start_offset=span_start,
                            end_offset=span_end,
                            reason=reason,
                            clarification_needed=clarification,
                            category=cat,
                        )
                        if existing is None:
                            req_idx += 1

        if not matched_in_clause and len(clause) >= 10:
            clause_low_full = clause.lower()
            # If clause is purely a generic exclusion sentence (e.g. "No extra animations"), record as excluded note
            if _NEGATION_PREFIX_RE.match(clause_low_full) or "not needed" in clause_low_full or "don't need" in clause_low_full:
                key = clause[:60]
                if key not in excluded_map:
                    excluded_map[key] = ExcludedRequirementItem(
                        id=f"excl-{excl_idx}",
                        item=clause[:70] + ("…" if len(clause) > 70 else ""),
                        evidence_quote=clause,
                        verified_quote=True,
                        start_offset=c_start,
                        end_offset=c_end,
                        reason="Client explicitly marked this item as not needed / excluded.",
                        category="functional",
                    )
                    excl_idx += 1
                continue

            # Capture unmatched substantive clauses as unclear so nothing important is lost
            key = clause[:60]
            if key not in found_map:
                found_map[key] = RequirementItem(
                    id=f"req-{req_idx}",
                    item=clause[:70] + ("…" if len(clause) > 70 else ""),
                    status="unclear",
                    evidence_quote=clause,
                    verified_quote=True,
                    verification_note="Verbatim match located in source text.",
                    start_offset=c_start,
                    end_offset=c_end,
                    reason="Statement is present in the message but lacks structured scope/acceptance criteria.",
                    clarification_needed="Clarify whether this is mandatory in v1 and define how completion will be checked.",
                    category="functional",
                )
                req_idx += 1

    # Flag contradiction if an item was requested positively first and excluded later
    for name in list(used_canonical & excluded_canonical):
        if name in found_map and found_map[name].status != "conflict":
            found_map[name] = found_map[name].model_copy(
                update={
                    "status": "conflict",
                    "reason": f"Client both requested and excluded {name} — clarify which applies.",
                    "clarification_needed": f"Resolve contradiction: is {name} in scope or excluded?",
                }
            )

    # Add missing core baseline items (skip items explicitly excluded by the client!)
    for base_name, base_cat in CORE_EXPECTED_ITEMS:
        if base_name not in used_canonical and base_name not in excluded_canonical:
            found_map[base_name] = RequirementItem(
                id=f"req-{req_idx}",
                item=base_name,
                status="missing",
                evidence_quote=None,
                verified_quote=False,
                verification_note="No source quote (item is missing from client message).",
                start_offset=None,
                end_offset=None,
                reason="No explicit information was found for this essential project area.",
                clarification_needed=f"Confirm whether {base_name} is in scope and share specifics.",
                category=base_cat,
            )
            req_idx += 1

    return list(found_map.values()), list(excluded_map.values())


def extract_requirements_and_highlights(text: str) -> List[RequirementItem]:
    """Backward-compatible wrapper returning only active requirements (excluding negated items)."""
    reqs, _ = extract_requirements_and_exclusions(text)
    return reqs


def build_highlights(requirements: List[RequirementItem]) -> List[SourceHighlight]:
    """Feature 5: Convert verified requirement spans to non-overlapping source highlights."""
    label_map = {
        "confirmed": "stated",
        "unclear": "vague",
        "conflict": "conflict",
    }
    severity = {"conflict": 3, "vague": 2, "stated": 1}

    candidates: List[SourceHighlight] = []
    for req in requirements:
        if (
            req.verified_quote
            and req.evidence_quote
            and req.start_offset is not None
            and req.end_offset is not None
            and req.end_offset > req.start_offset
            and req.status in label_map
        ):
            candidates.append(
                SourceHighlight(
                    start=req.start_offset,
                    end=req.end_offset,
                    quote=req.evidence_quote,
                    label=label_map[req.status],  # type: ignore[arg-type]
                    requirement_item=req.item,
                    note=req.reason,
                )
            )

    # Sort by start ascending, higher severity first on ties, longer span first
    candidates.sort(key=lambda h: (h.start, -severity[h.label], -(h.end - h.start)))

    resolved: List[SourceHighlight] = []
    for cand in candidates:
        if not resolved:
            resolved.append(cand)
            continue
        last = resolved[-1]
        if cand.start >= last.end:
            resolved.append(cand)
        else:
            # Overlap: keep the higher-severity highlight
            if severity[cand.label] > severity[last.label]:
                resolved[-1] = cand
    return resolved


def calculate_readiness(
    requirements: List[RequirementItem],
    contradictions_count: int = 0,
    questions: Optional[List[QuestionItem]] = None,
) -> ReadinessBreakdown:
    """Feature 15: Weighted readiness score minus conflict and open-question penalties."""
    confirmed = sum(1 for r in requirements if r.status == "confirmed")
    unclear = sum(1 for r in requirements if r.status == "unclear")
    conflict = sum(1 for r in requirements if r.status == "conflict")
    missing = sum(1 for r in requirements if r.status == "missing")
    total = max(1, confirmed + unclear + conflict + missing)

    weighted_sum = confirmed * 1.0 + unclear * 0.45 + conflict * 0.1 + missing * 0.0
    base_score = (weighted_sum / total) * 100.0

    q_list = questions or []
    answered_q = sum(1 for q in q_list if q.status == "answered")
    open_q = sum(1 for q in q_list if q.status != "answered")

    # Answering clarification questions improves readiness slightly and reduces open-question penalty
    conflict_penalty = (contradictions_count + conflict) * 6
    open_question_penalty = min(20, open_q * 2)
    answered_bonus = min(15, answered_q * 3)

    final_score = int(round(max(0.0, min(100.0, base_score - conflict_penalty - open_question_penalty + answered_bonus))))

    return ReadinessBreakdown(
        score=final_score,
        confirmed_count=confirmed,
        unclear_count=unclear,
        conflict_count=conflict,
        missing_count=missing,
        answered_questions=answered_q,
        open_questions=open_q,
        conflict_penalty=conflict_penalty,
        open_question_penalty=open_question_penalty,
        formula_note="Weighted status score (confirmed=1.0, unclear=0.45, conflict=0.1, missing=0) − conflict penalty − open-question penalty + answered bonus.",
    )


def _build_phase1_questions(requirements: List[RequirementItem]) -> List[QuestionItem]:
    questions: List[QuestionItem] = []
    idx = 1
    for req in requirements:
        if req.status in ("conflict", "missing", "unclear"):
            prio = "high" if req.status in ("conflict", "missing") else "medium"
            questions.append(
                QuestionItem(
                    id=f"q-{idx}",
                    priority=prio,  # type: ignore[arg-type]
                    topic=req.item,
                    question=req.clarification_needed,
                    question_english=req.clarification_needed,
                    why_needed=req.reason,
                    status="pending",
                    client_reply="",
                )
            )
            idx += 1
            if idx > 10:
                break
    return questions


def _build_basic_brief(project_name: str, requirements: List[RequirementItem], questions: List[QuestionItem]) -> str:
    confirmed = [r for r in requirements if r.status == "confirmed"]
    unclear = [r for r in requirements if r.status == "unclear"]
    conflict = [r for r in requirements if r.status == "conflict"]
    missing = [r for r in requirements if r.status == "missing"]

    lines = [
        f"# {project_name} — Draft Project Brief",
        "",
        "> **Human review required before sharing with the client.**",
        "",
        "## 1. Confirmed Requirements (Client Evidence Verified)",
    ]
    if confirmed:
        for r in confirmed:
            q_str = f' — "{r.evidence_quote}"' if r.evidence_quote else ""
            lines.append(f"- **{r.item}**{q_str}")
    else:
        lines.append("- None fully confirmed yet.")

    lines.append("\n## 2. Unclear Items (Need Acceptance Criteria)")
    for r in unclear:
        lines.append(f"- **{r.item}**: {r.reason}")
    if not unclear:
        lines.append("- None flagged.")

    lines.append("\n## 3. Conflicts to Resolve")
    for r in conflict:
        lines.append(f"- **{r.item}**: {r.reason}")
    if not conflict:
        lines.append("- None flagged.")

    lines.append("\n## 4. Missing Information")
    for r in missing:
        lines.append(f"- **{r.item}**: {r.reason}")
    if not missing:
        lines.append("- None flagged.")

    lines.append("\n## 5. Priority Questions")
    for q in questions[:6]:
        lines.append(f"- [{q.priority.upper()}] {q.question}")

    return "\n".join(lines)


from services.analysis_modules import (
    analyze_budget_and_effort,
    analyze_tone_meter,
    build_expectation_simulator,
    decode_intent,
    detect_contradictions,
    detect_integrations,
    generate_failure_scenarios,
    generate_guardrail_clauses,
    generate_recommendations,
    predict_scope_creep,
    suggest_dependencies,
)
from services.brief_builder import build_traceable_brief
from services.multilingual import build_prioritized_questions, build_reply_pack


def run_fallback_analysis(text: str, project_name: str) -> AnalysisResponse:
    """Fallback rule-based analysis covering all 17 BriefReady features + negation guard."""
    lang = detect_language_basic(text)
    requirements, excluded_requirements = extract_requirements_and_exclusions(text)

    # Phase 2 modules (Features 3, 6, 7, 8, 9, 10, 11)
    budget_effort = analyze_budget_and_effort(text, requirements)
    integrations = detect_integrations(text)
    contradictions = detect_contradictions(text, requirements, budget_effort)
    dependencies = suggest_dependencies(text, integrations)
    tone_meter = analyze_tone_meter(text)
    scope_creep_risks = predict_scope_creep(requirements, contradictions, budget_effort)
    guardrail_clauses = generate_guardrail_clauses(requirements, contradictions, budget_effort)
    intent = decode_intent(text, requirements, budget_effort)

    # Mark conflict-flagged evidence highlights when contradictions exist
    if contradictions:
        conflict_tokens = set()
        for c in contradictions:
            for q in c.evidence_quotes:
                conflict_tokens.add(q.lower())
        updated_reqs: List[RequirementItem] = []
        for req in requirements:
            if req.status != "missing" and req.evidence_quote and any(tok in req.evidence_quote.lower() for tok in conflict_tokens):
                if req.status == "confirmed":
                    req = req.model_copy(update={
                        "status": "conflict",
                        "reason": f"{req.reason} Flagged in a contradiction check.",
                    })
            updated_reqs.append(req)
        requirements = updated_reqs

    # Phase 3 modules (Features 2, 12, 13, 14)
    recommendations = generate_recommendations(text)
    expectations = build_expectation_simulator(requirements, budget_effort, integrations)
    questions = build_prioritized_questions(requirements, contradictions, lang)
    reply_pack = build_reply_pack(project_name, questions, lang)

    # Phase 4 module (Feature 16)
    failure_scenarios = generate_failure_scenarios(
        requirements, contradictions, budget_effort, integrations
    )

    highlights = build_highlights(requirements)
    readiness = calculate_readiness(
        requirements,
        contradictions_count=len(contradictions),
        questions=questions,
    )

    confirmed = [r for r in requirements if r.status == "confirmed"]
    unclear = [r for r in requirements if r.status == "unclear"]
    conflict = [r for r in requirements if r.status == "conflict"]
    missing = [r for r in requirements if r.status == "missing"]

    mode_label = "Heuristic Fallback Mode (rule-based, no LLM key configured)"
    brief_md = build_traceable_brief(
        project_name=project_name,
        source_text=text,
        requirements=requirements,
        questions=questions,
        budget_effort=budget_effort,
        language=lang,
        integrations=integrations,
        dependencies=dependencies,
        contradictions=contradictions,
        recommendations=recommendations,
        guardrail_clauses=guardrail_clauses,
        excluded_requirements=excluded_requirements,
        readiness=readiness,
        analysis_mode_label=mode_label,
        approval_status="Draft — Human Review Required",
    )

    risks: List[RiskSummaryItem] = []
    for c in contradictions:
        risks.append(RiskSummaryItem(level=c.severity, title=c.title, detail=c.detail))
    for s in tone_meter.signals[:3]:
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

    return AnalysisResponse(
        project_name=project_name,
        source_text=text,
        analysis_mode="heuristic_fallback",
        analysis_mode_label=mode_label,
        human_review_required=True,
        score=readiness.score,
        readiness=readiness,
        language=lang,
        intent=intent,
        confirmed=confirmed,
        unclear=unclear,
        conflict=conflict,
        missing=missing,
        excluded_requirements=excluded_requirements,
        requirements=requirements,
        highlights=highlights,
        contradictions=contradictions,
        dependencies=dependencies,
        tone_meter=tone_meter,
        scope_creep_risks=scope_creep_risks,
        guardrail_clauses=guardrail_clauses,
        budget_effort=budget_effort,
        integrations=integrations,
        recommendations=recommendations,
        expectations=expectations,
        questions=questions,
        reply_pack=reply_pack,
        failure_scenarios=failure_scenarios,
        risks=risks,
        approval_status="Draft — Human Review Required",
        brief=brief_md,
        brief_draft=BriefDraft(markdown=brief_md, version=1, human_review_required=True),
    )


def compare_messages_basic(previous_text: str, new_text: str, project_name: str) -> CompareResponse:
    """Compare two client messages into added, changed, removed, and unchanged scope."""
    prev_res = run_fallback_analysis(previous_text, project_name)
    new_res = run_fallback_analysis(new_text, project_name)

    prev_map = {r.item.lower(): r for r in prev_res.requirements if r.status != "missing"}
    new_map = {r.item.lower(): r for r in new_res.requirements if r.status != "missing"}

    added: List[ChangeEntry] = []
    changed: List[ChangeEntry] = []
    removed: List[ChangeEntry] = []
    unchanged: List[ChangeEntry] = []

    all_keys = list(dict.fromkeys(list(prev_map.keys()) + list(new_map.keys())))
    for k in all_keys:
        p = prev_map.get(k)
        n = new_map.get(k)
        if p is None and n is not None:
            added.append(
                ChangeEntry(
                    item=n.item,
                    change_type="added",
                    new_status=n.status,
                    new_evidence=n.evidence_quote,
                    note="Newly mentioned in the latest client message.",
                )
            )
        elif p is not None and n is None:
            removed.append(
                ChangeEntry(
                    item=p.item,
                    change_type="removed",
                    previous_status=p.status,
                    previous_evidence=p.evidence_quote,
                    note="Present earlier, not mentioned in the latest message. Confirm if intentionally dropped.",
                )
            )
        elif p is not None and n is not None:
            same_quote = (p.evidence_quote or "").strip().lower() == (n.evidence_quote or "").strip().lower()
            same_status = p.status == n.status
            if same_quote and same_status:
                unchanged.append(
                    ChangeEntry(
                        item=n.item,
                        change_type="unchanged",
                        previous_status=p.status,
                        new_status=n.status,
                        previous_evidence=p.evidence_quote,
                        new_evidence=n.evidence_quote,
                        note="No scope change detected.",
                    )
                )
            else:
                changed.append(
                    ChangeEntry(
                        item=n.item,
                        change_type="changed",
                        previous_status=p.status,
                        new_status=n.status,
                        previous_evidence=p.evidence_quote,
                        new_evidence=n.evidence_quote,
                        note=f"Status or wording changed ({p.status} → {n.status}). Review timeline and cost impact.",
                    )
                )

    summary = f"{len(added)} added, {len(changed)} changed, {len(removed)} removed, {len(unchanged)} unchanged."
    return CompareResponse(
        project_name=project_name,
        added=added,
        changed=changed,
        removed=removed,
        unchanged=unchanged,
        summary=summary,
        previous_score=prev_res.score,
        new_score=new_res.score,
    )
