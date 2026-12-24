"""Phase 2 tests: contradictions, dependencies, tone meter, scope creep, guardrails, budget, integrations, intent."""

from services.analyzer import analyze_brief


def test_budget_parsing_currencies_and_tbc():
    # INR with missing advance/milestones
    r_inr = analyze_brief(
        "We need a web app with login, Razorpay payment and admin dashboard. Budget is ₹50,000.",
        "INR App",
    )
    assert r_inr.budget_effort.currency == "INR"
    assert r_inr.budget_effort.raw_amount == 50000
    assert r_inr.budget_effort.advance == "To be confirmed"
    assert r_inr.budget_effort.deadline == "To be confirmed"
    assert len(r_inr.budget_effort.effort_drivers) >= 2

    # USD with advance and milestones
    r_usd = analyze_brief(
        "Patient booking web app with login, Stripe payments and admin dashboard. Timeline: 6 weeks. Budget is $4,500 USD with 30% advance and 2 milestones (UI, launch).",
        "USD SaaS",
    )
    assert r_usd.budget_effort.currency == "USD"
    assert r_usd.budget_effort.raw_amount == 4500
    assert "30%" in r_usd.budget_effort.advance
    assert "2 milestones" in r_usd.budget_effort.milestones[0].detail.lower()
    assert "6 weeks" in r_usd.budget_effort.deadline.lower()

    # EUR
    r_eur = analyze_brief(
        "Need a landing page redesign with blog and Stripe checkout. Budget maybe €800 EUR.",
        "EUR Site",
    )
    assert r_eur.budget_effort.currency == "EUR"
    assert r_eur.budget_effort.raw_amount == 800

    # GBP
    r_gbp = analyze_brief(
        "Build a simple store website with login and checkout. Budget £2.5k GBP within 4 weeks.",
        "GBP Store",
    )
    assert r_gbp.budget_effort.currency == "GBP"
    assert r_gbp.budget_effort.raw_amount == 2500

    # Unstated budget -> "To be confirmed"
    r_none = analyze_brief(
        "We need a booking portal with login, calendar scheduling and email notifications.",
        "No Budget",
    )
    assert r_none.budget_effort.amount == "To be confirmed"
    assert r_none.budget_effort.currency == "To be confirmed"


def test_contradictions_and_non_auto_dependencies():
    text = (
        "I need a simple e-commerce website like Amazon. It should have login, product listing, "
        "payment, delivery tracking and an admin dashboard. Full marketplace with multi-vendor payouts. "
        "Complete it within 10 days. Budget is ₹15,000 with payment after launch."
    )
    res = analyze_brief(text, "Conflict Test")
    titles = " ".join(c.title.lower() for c in res.contradictions)
    assert "mismatch" in titles or "scope" in titles
    assert "budget" in titles
    assert "deadline" in titles
    assert len(res.contradictions) >= 3

    # Dependencies must NEVER be marked as confirmed automatic scope
    assert len(res.dependencies) >= 2
    assert all(d.confirmed_scope is False for d in res.dependencies)
    assert all("suggestion" in d.status_label.lower() for d in res.dependencies)


def test_tone_meter_framed_as_collaboration_risk():
    text = (
        "Need this ASAP!! Investor demo in 5 days. Build a complete redesign with login, Stripe "
        "subscriptions and dashboard. Keep tweaking until we love it, unlimited revisions obviously."
    )
    res = analyze_brief(text, "Urgent App")
    assert res.tone_meter.overall_risk_level == "high"
    assert len(res.tone_meter.signals) >= 2
    assert "never judgments" in res.tone_meter.framing_note.lower()
    # Ensure no insulting labels
    combined = " ".join(s.collaboration_note.lower() for s in res.tone_meter.signals)
    for bad in ("bad client", "toxic", "rude", "difficult client", "red flag person"):
        assert bad not in combined


def test_scope_creep_and_guardrail_clauses():
    text = (
        "Need an e-commerce website like Amazon with login, product listing, payment and admin dashboard. "
        "Budget is ₹15,000 within 10 days."
    )
    res = analyze_brief(text, "Guardrail Test")
    assert len(res.scope_creep_risks) >= 2
    assert len(res.guardrail_clauses) >= 3
    assert "not legal advice" in res.not_legal_advice_note.lower()
    # Clause linked to missing revision policy
    assert any("revision" in g.title.lower() for g in res.guardrail_clauses)


def test_integrations_client_stated_vs_ai_suggested():
    text = (
        "Need an e-commerce site with login, Razorpay payment, WhatsApp order alerts "
        "and Google Maps live tracking."
    )
    res = analyze_brief(text, "Integrations Test")
    stated = {i.name for i in res.integrations if i.source == "client_stated"}
    suggested = [i for i in res.integrations if i.source == "ai_suggested"]
    assert any("Razorpay" in n for n in stated)
    assert any("WhatsApp" in n for n in stated)
    assert any("Google Maps" in n for n in stated)
    assert len(suggested) >= 1


def test_intent_decoder_flags_reference_product_gaps():
    text = "I need a website like Amazon with login, product listing and payment."
    res = analyze_brief(text, "Intent Test")
    assert "like amazon" in res.intent.client_references
    assert any("amazon" in u.lower() for u in res.intent.unspecified_details)
    assert "confirmed scope" in res.intent.interpretation_warning.lower()
    assert "never" in res.intent.interpretation_warning.lower()
