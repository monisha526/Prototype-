"""Phase 3 tests: multilingual (EN/TA/HI/ES/FR/Tanglish), reply pack, recommendations, expectations, diff."""

from fastapi.testclient import TestClient

from main import app
from services.analyzer import analyze_brief

client = TestClient(app)


def test_hindi_detection_quotes_and_localized_drafts():
    text = (
        "हमें एक ऑनलाइन कोचिंग वेबसाइट चाहिए जहां छात्र login, course listing, Razorpay payment और "
        "video classes देख सकें। एक admin dashboard भी चाहिए। 20 दिनों के अंदर पूरा करना है। बजट ₹40,000 है।"
    )
    res = analyze_brief(text, "Hindi Coaching")
    assert res.language.code == "hi"
    assert res.language.name == "Hindi"
    # Reply pack drafted in Hindi (Devanagari script)
    assert "नमस्ते" in res.reply_pack.whatsapp_draft
    assert "नमस्ते" in res.reply_pack.email_draft
    assert any("\u0900" <= ch <= "\u097F" for ch in res.questions[0].question)
    assert res.budget_effort.currency == "INR"
    assert res.budget_effort.raw_amount == 40000


def test_tamil_detection_quotes_and_localized_drafts():
    text = (
        "எங்களுக்கு ஒரு மளிகை டெலிவரி வெப்சைட் வேண்டும். login, product catalog, Razorpay payment, "
        "delivery tracking, admin dashboard இருக்க வேண்டும். 15 நாட்களில் முடித்து கொடுக்க வேண்டும். பட்ஜெட் ₹25,000."
    )
    res = analyze_brief(text, "Tamil Grocery")
    assert res.language.code == "ta"
    assert res.language.name == "Tamil"
    assert "வணக்கம்" in res.reply_pack.whatsapp_draft
    assert "வணக்கம்" in res.reply_pack.email_draft
    assert any("\u0B80" <= ch <= "\u0BFF" for ch in res.questions[0].question)
    assert res.budget_effort.currency == "INR"
    assert res.budget_effort.raw_amount == 25000


def test_tanglish_spanish_french_detection():
    tanglish = (
        "Anna enakku oru simple bakery website venum like Zomato. Customer login, cake catalog, "
        "checkout payment ellam venum. Budget ₹12,000 kulla mudichiduvingala? 7 days la pannanum."
    )
    r_tl = analyze_brief(tanglish, "Tanglish Bakery")
    assert r_tl.language.code == "ta-Latn"
    assert "vanakkam" in r_tl.reply_pack.whatsapp_draft.lower()

    spanish = (
        "Necesito una tienda web con inicio de sesión, pago con Stripe y panel de administración. "
        "Presupuesto €2,000 EUR en 4 semanas."
    )
    r_es = analyze_brief(spanish, "Tienda ES")
    assert r_es.language.code == "es"
    assert "hola" in r_es.reply_pack.whatsapp_draft.lower()

    french = (
        "Nous avons besoin d'un site web boutique avec paiement Stripe et tableau de bord. "
        "Budget €3,000 EUR sous 5 semaines."
    )
    r_fr = analyze_brief(french, "Boutique FR")
    assert r_fr.language.code == "fr"
    assert "bonjour" in r_fr.reply_pack.whatsapp_draft.lower()


def test_recommendations_expectations_and_priorities():
    text = (
        "We need an e-commerce website with login, product listing, Razorpay payment and admin dashboard. "
        "Timeline: 4 weeks. Budget is $3,000 USD."
    )
    res = analyze_brief(text, "Shop MVP")

    # Feature 12: Recommendations separate from confirmed scope
    assert len(res.recommendations) >= 3
    assert all(r.confirmed_scope is False for r in res.recommendations)
    assert all(r.decision == "pending" for r in res.recommendations)

    # Feature 13: All 5 expectation dimensions
    dims = {e.dimension for e in res.expectations}
    assert dims == {"outputs", "deliverables", "responsibilities", "deadlines", "payment"}

    # Feature 14: Prioritised questions
    prios = {q.priority for q in res.questions}
    assert "high" in prios
    assert res.reply_pack.whatsapp_draft
    assert res.reply_pack.email_subject


def test_change_comparison_added_changed_removed_unchanged(auth_headers):
    hdrs = auth_headers(client, email="compare@briefready.test", role="user")
    prev = (
        "We need a website with login, product listing and Razorpay payment. "
        "Budget is ₹50,000. Complete within 30 days."
    )
    updated = (
        "We need a website with login, delivery tracking, Google Maps live tracking and an admin dashboard. "
        "Budget is ₹20,000. Complete within 10 days urgent."
    )
    r = client.post(
        "/api/compare",
        headers=hdrs,
        json={"previous_text": prev, "new_text": updated, "project_name": "Scope Change Test"},
    )
    assert r.status_code == 200
    body = r.json()
    added_names = {x["item"] for x in body["added"]}
    removed_names = {x["item"] for x in body["removed"]}
    changed_names = {x["item"] for x in body["changed"]}
    unchanged_names = {x["item"] for x in body["unchanged"]}

    assert "Delivery / Order Tracking" in added_names
    assert "Admin Dashboard" in added_names
    assert "Payment & Checkout" in removed_names
    assert "Budget & Commercials" in changed_names or "Deadline & Timeline" in changed_names
    assert "Login & Authentication" in unchanged_names
