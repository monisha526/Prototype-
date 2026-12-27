"""Feature 2 (Multilingual understanding) & Feature 14 (Prioritised questions + reply pack)."""

from __future__ import annotations

from typing import Dict, List

from schemas import (
    ContradictionItem,
    LanguageInfo,
    QuestionItem,
    ReplyPack,
    RequirementItem,
)

# Short, polite, culturally natural templates in each supported language
TEMPLATES: Dict[str, Dict[str, str]] = {
    "en": {
        "wa_intro": "Hi! Thanks for sharing your project request for *{project}*. Before we confirm the final scope, timeline, and quote, could you clarify a few quick points?",
        "wa_outro": "Once you reply, I'll share the updated brief and exact milestone plan. Thanks!",
        "em_subject": "Quick clarifications before finalizing {project}",
        "em_intro": "Hello,\n\nThank you for sharing the details for {project}. To ensure we align clearly on scope, timeline, and budget with no surprises, could you please confirm the following points?",
        "em_outro": "Once we have your replies, I will send over a concise written project brief for your approval.\n\nBest regards,\n[Your Name]",
        "topic_prefix": "{idx}. *{topic}*: {q}",
    },
    "ta": {
        "wa_intro": "வணக்கம்! *{project}* திட்ட விவரங்களைப் பகிர்ந்ததற்கு நன்றி. இறுதி scope, கால அளவு மற்றும் கட்டணத்தை உறுதி செய்வதற்கு முன், கீழே உள்ள சில முக்கிய கேள்விகளுக்குப் பதில் அளிக்க முடியுமா?",
        "wa_outro": "உங்கள் பதில்கள் கிடைத்தவுடன், தெளிவான திட்ட விவரத்தையும் (brief) கால அட்டவணையையும் அனுப்புகிறேன். நன்றி!",
        "em_subject": "{project} — தொடங்கும் முன் சில தெளிவுபடுத்தல்கள்",
        "em_intro": "வணக்கம்,\n\n{project} குறித்த உங்கள் தகவல்களுக்கு நன்றி. எந்தக் குழப்பமும் இன்றி திட்டத்தைத் தொடங்க, கீழே உள்ள விவரங்களை உறுதி செய்யவும்:",
        "em_outro": "உங்கள் பதில்களைப் பெற்றவுடன், எழுத்துப்பூர்வமான இறுதி project brief அனுப்புகிறேன்.\n\nநன்றி,\n[உங்கள் பெயர்]",
        "topic_prefix": "{idx}. *{topic}*: {q}",
    },
    "hi": {
        "wa_intro": "नमस्ते! *{project}* के बारे में जानकारी साझा करने के लिए धन्यवाद। अंतिम scope, समय-सीमा और बजट तय करने से पहले, कृपया नीचे दिए गए कुछ ज़रूरी सवालों की पुष्टि कर दें:",
        "wa_outro": "आपके जवाब मिलते ही मैं अपडेटेड project brief और स्पष्ट milestone योजना भेज दूँगा। धन्यवाद!",
        "em_subject": "{project} — अंतिम रूप देने से पहले कुछ ज़रूरी स्पष्टीकरण",
        "em_intro": "नमस्ते,\n\n{project} का विवरण साझा करने के लिए धन्यवाद। ताकि काम, बजट और समय को लेकर कोई गलतफहमी न रहे, कृपया नीचे दिए गए बिंदुओं की पुष्टि करें:",
        "em_outro": "आपके उत्तर मिलने पर मैं अनुमोदन के लिए अंतिम लिखित brief साझा कर दूँगा।\n\nसादर,\n[आपका नाम]",
        "topic_prefix": "{idx}. *{topic}*: {q}",
    },
    "ta-Latn": {
        "wa_intro": "Vanakkam! *{project}* project details share pannadhukku romba nandri. Final scope, budget, timeline confirm pannuradhukku munnadi, indha sila mukkiyamana points clarify panna mudiyuma?",
        "wa_outro": "Neenga reply pannadhum, updated written brief and milestone plan anuppuren. Nandri!",
        "em_subject": "{project} — Scope confirm panna sila quick questions",
        "em_intro": "Vanakkam,\n\n{project} request share pannadhukku nandri. Expectations clear-ah irukka, keela ulla points confirm pannunga:",
        "em_outro": "Ungal reply vandhadhum final project brief anuppuren.\n\nNandri,\n[Your Name]",
        "topic_prefix": "{idx}. *{topic}*: {q}",
    },
    "es": {
        "wa_intro": "¡Hola! Gracias por compartir los detalles de *{project}*. Antes de confirmar el alcance, plazo y presupuesto final, ¿podrías aclarar estos puntos?",
        "wa_outro": "Con tus respuestas te enviaré el resumen final y el plan de hitos. ¡Gracias!",
        "em_subject": "Aclaraciones rápidas para finalizar {project}",
        "em_intro": "Hola,\n\nGracias por compartir los requisitos de {project}. Para alinear bien el alcance, plazo y coste, por favor confirma lo siguiente:",
        "em_outro": "En cuanto respondas te enviaré el brief escrito para tu aprobación.\n\nSaludos,\n[Tu Nombre]",
        "topic_prefix": "{idx}. *{topic}*: {q}",
    },
    "fr": {
        "wa_intro": "Bonjour ! Merci pour les détails concernant *{project}*. Avant de confirmer le périmètre, les délais et le budget final, pouvez-vous préciser ces quelques points ?",
        "wa_outro": "Dès votre retour, je vous enverrai le brief final et le planning détaillé. Merci !",
        "em_subject": "Quelques précisions avant de finaliser {project}",
        "em_intro": "Bonjour,\n\nMerci d'avoir partagé votre besoin pour {project}. Afin d'éviter toute ambiguïté sur le périmètre, les délais et le budget, merci de confirmer :",
        "em_outro": "Dès réception de vos réponses, je vous transmettrai un brief écrit pour validation.\n\nCordialement,\n[Votre Nom]",
        "topic_prefix": "{idx}. *{topic}*: {q}",
    },
}

# Localized prompt text for common missing/unclear topics
LOCALIZED_QUESTIONS: Dict[str, Dict[str, str]] = {
    "ta": {
        "Login & Authentication": "பயனர்கள் email, OTP அல்லது Google வழியாக login செய்ய வேண்டுமா?",
        "Payment & Checkout": "எந்த payment gateway (Razorpay/Stripe/UPI), refund விதிகள் மற்றும் GST invoice தேவையா?",
        "Delivery / Order Tracking": "டெலிவரி tracking நேரடி GPS map வேண்டுமா, அல்லது status update (Packed/Shipped/Delivered) போதுமா?",
        "Admin Dashboard": "Admin dashboard-இல் என்னென்ன கட்டுப்பாடுகள் (orders, products, users, reports) தேவை?",
        "Budget & Commercials": "மொத்த பட்ஜெட், முன்பணம் (advance %) மற்றும் milestone கட்டண விவரங்களை உறுதி செய்யவும்.",
        "Deadline & Timeline": "இலக்கு launch தேதி மற்றும் ஒவ்வொரு கட்டத்திற்கான (design/dev/test) கால அளவு என்ன?",
        "Revisions & Change Policy": "எத்தனை round மாற்றங்கள் (revisions) சேர்க்கப்பட வேண்டும்? கூடுதல் மாற்றங்களுக்குத் தனிக் கட்டணமா?",
        "Hosting, Domain & Launch": "Domain, hosting மற்றும் மூன்றாம் தரப்பு API கட்டணங்களை யார் செலுத்துவார்கள்?",
        "Notifications (Email / WhatsApp)": "WhatsApp/Email API கணக்கை யார் வழங்குவார்கள், எந்த நிகழ்வுகளில் செய்தி செல்ல வேண்டும்?",
        "Product / Course Listing": "எத்தனை பொருட்கள்/வகைகள் இருக்கும்? அவற்றுக்கான விவரங்களையும் படங்களையும் யார் வழங்குவார்கள்?",
        "Conflict": "மேலே குறிப்பிட்ட முரண்பாட்டை (எ.கா. budget/deadline vs scope) எவ்வாறு சமநிலைப்படுத்த விரும்புகிறீர்கள்?",
        "Default": "'{topic}' பகுதிக்கான துல்லியமான எதிர்பார்ப்பையும் நிறைவு அளவுகோலையும் (acceptance criteria) பகிர முடியுமா?",
    },
    "hi": {
        "Login & Authentication": "क्या उपयोगकर्ताओं को email, OTP या Google से login चाहिए?",
        "Payment & Checkout": "कौन सा payment gateway (Razorpay/Stripe/UPI), refund नियम और GST invoice चाहिए?",
        "Delivery / Order Tracking": "क्या live GPS delivery tracking चाहिए या केवल order status updates पर्याप्त हैं?",
        "Admin Dashboard": "Admin dashboard में कौन-से विकल्प (orders, users, content, reports) होने चाहिए?",
        "Budget & Commercials": "कुल बजट, advance % और milestone भुगतान की शर्तों की पुष्टि करें।",
        "Deadline & Timeline": "लक्षित launch तारीख और हर चरण की समय-सीमा क्या है?",
        "Revisions & Change Policy": "कितने revision rounds शामिल होंगे और अतिरिक्त बदलावों का शुल्क कैसे तय होगा?",
        "Hosting, Domain & Launch": "Domain, hosting और third-party API खर्च कौन वहन करेगा?",
        "Notifications (Email / WhatsApp)": "WhatsApp/Email API अकाउंट कौन उपलब्ध कराएगा और किन स्थितियों में संदेश जाएंगे?",
        "Product / Course Listing": "कितने उत्पाद/कोर्स होंगे और उनकी सामग्री कौन प्रदान करेगा?",
        "Conflict": "कृपया बजट/समय-सीमा और बड़े scope के बीच की इस असंगति को स्पष्ट करें।",
        "Default": "कृपया '{topic}' के लिए सटीक आवश्यकताओं और स्वीकार्यता मानदंड (acceptance criteria) की पुष्टि करें।",
    },
    "ta-Latn": {
        "Login & Authentication": "Users email, OTP illa Google moolama login pannanuma?",
        "Payment & Checkout": "Endha payment gateway (Razorpay/Stripe/UPI) venum, refund rules enna?",
        "Delivery / Order Tracking": "Live GPS map tracking venuma, illa order status update (Packed/Out for Delivery) podhuma?",
        "Admin Dashboard": "Admin dashboard-la enna features (orders, products, reports) venum?",
        "Budget & Commercials": "Final budget, advance % matrum milestone payment schedule confirm pannunga.",
        "Deadline & Timeline": "Exact launch date & milestone deadlines enna?",
        "Revisions & Change Policy": "Eththanai round revisions included? Extra changes epdi charge pannalaam?",
        "Hosting, Domain & Launch": "Hosting, domain & API accounts yaar manage/pay pannuvaanga?",
        "Notifications (Email / WhatsApp)": "WhatsApp/Email API account yaar provide pannuvaanga?",
        "Conflict": "Budget/timeline matrum scope conflict-a epdi adjust pannalaam (MVP features mattum mudhal la pannalama)?",
        "Default": "'{topic}' pathi exact requirements & acceptance criteria confirm panna mudiyuma?",
    },
    "es": {
        "Login & Authentication": "¿Los usuarios iniciarán sesión con correo, OTP o Google?",
        "Payment & Checkout": "¿Qué pasarela de pago (Stripe/PayPal), moneda y política de reembolsos necesitas?",
        "Budget & Commercials": "Confirma el presupuesto total, el anticipo (%) y los hitos de pago.",
        "Deadline & Timeline": "¿Cuál es la fecha objetivo de lanzamiento y las fechas de revisión?",
        "Revisions & Change Policy": "¿Cuántas rondas de revisión están incluidas y cómo se gestionarán cambios extra?",
        "Hosting, Domain & Launch": "¿Quién gestionará el dominio, el hosting y las cuentas de API?",
        "Conflict": "¿Cómo prefieres resolver la diferencia entre el alcance pedido y el presupuesto/plazo?",
        "Default": "¿Puedes detallar los criterios exactos de aceptación para '{topic}'?",
    },
    "fr": {
        "Login & Authentication": "Les utilisateurs se connecteront-ils par e-mail, OTP ou Google ?",
        "Payment & Checkout": "Quelle passerelle de paiement (Stripe/PayPal), devise et politique de remboursement souhaitez-vous ?",
        "Budget & Commercials": "Pouvez-vous confirmer le budget total, l'acompte (%) et les jalons de paiement ?",
        "Deadline & Timeline": "Quelle est la date cible de lancement et le calendrier de validation ?",
        "Revisions & Change Policy": "Combien de séries de révisions sont incluses et comment gérer les demandes hors périmètre ?",
        "Hosting, Domain & Launch": "Qui prendra en charge le domaine, l'hébergement et les comptes API ?",
        "Conflict": "Comment souhaitez-vous ajuster le périmètre face au budget/délai indiqué ?",
        "Default": "Pouvez-vous préciser les critères d'acceptation exacts pour '{topic}' ?",
    },
}


def build_prioritized_questions(
    requirements: List[RequirementItem],
    contradictions: List[ContradictionItem],
    language: LanguageInfo,
) -> List[QuestionItem]:
    """Build prioritised high/medium/low questions in the client's detected language."""
    lang_code = language.code if language.code in TEMPLATES else "en"
    loc_map = LOCALIZED_QUESTIONS.get(lang_code, {})

    questions: List[QuestionItem] = []
    idx = 1
    seen_topics = set()

    # High priority: contradictions first
    for con in contradictions:
        q_en = con.resolution_needed
        q_text = loc_map.get("Conflict", q_en) if lang_code != "en" else q_en
        questions.append(
            QuestionItem(
                id=f"q-{idx}",
                priority="high",
                topic=con.title,
                question=q_text,
                question_english=q_en,
                why_needed=con.detail,
            )
        )
        seen_topics.add(con.title.lower())
        idx += 1

    # High/Medium/Low from requirements
    ordered = sorted(
        [r for r in requirements if r.status in ("conflict", "missing", "unclear")],
        key=lambda r: (
            0 if r.status == "conflict" else 1 if r.status == "missing" else 2,
            0 if r.category in ("commercial", "governance") else 1,
        ),
    )

    for req in ordered:
        key = req.item.lower()
        if key in seen_topics:
            continue
        seen_topics.add(key)

        item_low = req.item.lower()
        is_high_topic = any(
            kw in item_low
            for kw in (
                "budget", "commercial", "price", "pricing", "cost", "advance", "milestone", "payment",
                "deadline", "timeline", "schedule", "launch", "delivery date",
                "revision", "change policy", "change request", "iteration",
            )
        )
        if req.status == "conflict" or is_high_topic:
            prio = "high"
        elif req.status == "missing" or req.category in ("governance", "integration", "commercial"):
            prio = "medium"
        else:
            prio = "low"

        q_en = req.clarification_needed
        if lang_code == "en":
            q_text = q_en
        else:
            q_text = loc_map.get(req.item, loc_map.get("Default", q_en).format(topic=req.item))

        questions.append(
            QuestionItem(
                id=f"q-{idx}",
                priority=prio,  # type: ignore[arg-type]
                topic=req.item,
                question=q_text,
                question_english=q_en,
                why_needed=req.reason,
            )
        )
        idx += 1
        if idx > 12:
            break

    # Ensure handover/assets question exists as a low-priority baseline alignment item
    if len(questions) < 6 and "assets & handover" not in seen_topics:
        default_handover_en = "Who will supply final branding, copy, product data, and approve handover completion?"
        questions.append(
            QuestionItem(
                id=f"q-{idx}",
                priority="low",
                topic="Assets & Handover",
                question=default_handover_en if lang_code == "en" else loc_map.get("Default", default_handover_en).format(topic="Assets & Handover"),
                question_english=default_handover_en,
                why_needed="Prevents launch delays from late content or unclear sign-off criteria.",
            )
        )

    return questions


def build_reply_pack(
    project_name: str,
    questions: List[QuestionItem],
    language: LanguageInfo,
) -> ReplyPack:
    """Draft copy-ready WhatsApp and Email messages in the client's language."""
    lang_code = language.code if language.code in TEMPLATES else "en"
    tpl = TEMPLATES[lang_code]
    top_questions = questions[:6]

    wa_lines = [tpl["wa_intro"].format(project=project_name), ""]
    for i, q in enumerate(top_questions, start=1):
        wa_lines.append(tpl["topic_prefix"].format(idx=i, topic=q.topic, q=q.question))
    wa_lines.extend(["", tpl["wa_outro"]])

    em_lines = [tpl["em_intro"].format(project=project_name), ""]
    for i, q in enumerate(top_questions, start=1):
        em_lines.append(f"{i}. {q.topic}: {q.question}")
    em_lines.extend(["", tpl["em_outro"]])

    return ReplyPack(
        language=language.reply_language,
        whatsapp_draft="\n".join(wa_lines),
        email_subject=tpl["em_subject"].format(project=project_name),
        email_draft="\n".join(em_lines),
    )
