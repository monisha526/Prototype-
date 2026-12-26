"""Multi-format file extraction (Feature 1) with magic-byte validation and demo presets."""

from __future__ import annotations

import io
import zipfile
from typing import List, Tuple

from schemas import DemoPreset

MAX_FILE_SIZE_BYTES = 5 * 1024 * 1024  # 5 MB
MIN_INPUT_CHARS = 20
MAX_INPUT_CHARS = 30_000


class FileExtractionError(Exception):
    """Raised when an uploaded file fails validation or cannot be parsed."""

    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


DEMO_PRESETS: List[DemoPreset] = [
    DemoPreset(
        id="ecommerce-conflict",
        title="E-commerce Like Amazon (Conflicts)",
        category="E-commerce · Budget/Scope Conflict",
        language="English",
        project_name="E-commerce Marketplace MVP",
        highlights_hint="Reference-app ambiguity, tight 10-day deadline, low INR budget, split feature list.",
        text=(
            "I need a simple e-commerce website like Amazon. It should have login, product listing, "
            "payment, delivery tracking and an admin dashboard. Also add WhatsApp order alerts and "
            "Google Maps live tracking. Keep it simple, full marketplace with multi-vendor payouts "
            "and GST invoicing. Complete it within 10 days. Budget is ₹15,000 with final payment after launch."
        ),
    ),
    DemoPreset(
        id="saas-clinic",
        title="Clinic Booking SaaS (Moderate)",
        category="Healthcare SaaS · Integrations",
        language="English",
        project_name="Clinic Appointment Portal",
        highlights_hint="Razorpay + email reminders stated, missing cancellation/refund & revision policy.",
        text=(
            "We need a patient appointment booking web app for our 2 dental clinics. Patients should "
            "be able to sign up, view doctor slots, book appointments, pay consultation fees via Razorpay, "
            "and get email confirmations. Staff need an admin dashboard to manage schedules and export CSV reports. "
            "Timeline: 6 weeks. Budget is $4,500 USD with 30% advance and 2 milestones (UI approval, live launch). "
            "We need 2 rounds of revisions included. Hosting credentials will be shared by our team."
        ),
    ),
    DemoPreset(
        id="urgent-openended",
        title="Urgent Redesign (Open-ended Risk)",
        category="Agency · Communication Risk",
        language="English",
        project_name="Urgent Brand Website Redesign",
        highlights_hint="ASAP urgency, unlimited changes, open-ended wording, Stripe checkout.",
        text=(
            "Need this ASAP!! Our investor demo is in 5 days so we urgently need a complete redesign "
            "of our landing page, blog, customer login, Stripe subscriptions and analytics dashboard. "
            "Just make it look awesome like Apple and Notion. Keep tweaking it until we love everything, "
            "unlimited revisions obviously. Budget flexible — maybe €800 EUR, let's discuss later. "
            "We'll send logos and copy whenever we get time."
        ),
    ),
    DemoPreset(
        id="tamil-delivery",
        title="Tamil — Grocery Delivery App",
        category="Multilingual · Tamil",
        language="Tamil",
        project_name="மளிகை டெலிவரி ஆப்",
        highlights_hint="Native Tamil script input with payment, tracking, deadline and INR budget.",
        text=(
            "எங்களுக்கு ஒரு மளிகை டெலிவரி வெப்சைட் மற்றும் ஆப் வேண்டும். "
            "login, product catalog, Razorpay payment, delivery tracking, admin dashboard எல்லாம் இருக்க வேண்டும். "
            "15 நாட்களில் முடித்து கொடுக்க வேண்டும். பட்ஜெட் ₹25,000. "
            "WhatsApp நோட்டிபிகேஷன் இருந்தால் நல்லது. முன்பணம் பற்றி பிறகு பேசலாம்."
        ),
    ),
    DemoPreset(
        id="hindi-edtech",
        title="Hindi — Coaching Course Portal",
        category="Multilingual · Hindi",
        language="Hindi",
        project_name="ऑनलाइन कोचिंग पोर्टल",
        highlights_hint="Devanagari Hindi input with course login, payment, dashboard, deadline and budget.",
        text=(
            "हमें एक ऑनलाइन कोचिंग वेबसाइट चाहिए जहां छात्र login, course listing, Razorpay payment और "
            "video classes देख सकें। एक admin dashboard भी चाहिए जिससे हम छात्रों को manage कर सकें। "
            "इसे 20 दिनों के अंदर पूरा करना है। हमारा बजट ₹40,000 है और 25% advance दे सकते हैं। "
            "Email notification और revision की सीमा अभी तय नहीं है।"
        ),
    ),
    DemoPreset(
        id="tanglish-bakery",
        title="Tanglish — Home Bakery Store",
        category="Multilingual · Tanglish",
        language="Tanglish",
        project_name="Home Bakery Ordering Site",
        highlights_hint="Tamil written in English script (Tanglish) with informal tone and open gaps.",
        text=(
            "Anna enakku oru simple bakery website venum like Zomato. Customer login, cake catalog, "
            "checkout payment, delivery tracking ellam venum. WhatsApp la order update poganum. "
            "Budget romba kammi dhaan, ₹12,000 kulla mudichiduvingala? 7 days la launch pannanum urgent. "
            "Changes neraya varum, konjam adjust pannikonga."
        ),
    ),
]


def get_demo_presets() -> List[DemoPreset]:
    return DEMO_PRESETS


def _is_probably_binary(data: bytes) -> bool:
    if not data:
        return True
    if b"\x00" in data[:1024]:
        return True
    sample = data[:1024]
    non_text = sum(1 for b in sample if b < 9 or (13 < b < 32))
    return (non_text / len(sample)) > 0.15


def _extract_txt(content: bytes) -> str:
    if _is_probably_binary(content):
        raise FileExtractionError(
            400,
            "This file does not look like valid plain text (binary bytes detected).",
        )
    text = None
    for encoding in ("utf-8-sig", "utf-8", "utf-16", "latin-1"):
        try:
            text = content.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise FileExtractionError(400, "Could not decode TXT file encoding.")
    text = text.strip()
    if not text:
        raise FileExtractionError(400, "The uploaded TXT file is empty.")
    return text


def _extract_pdf(content: bytes) -> str:
    if not content.startswith(b"%PDF"):
        raise FileExtractionError(
            400,
            "Invalid PDF file: missing %PDF magic bytes header.",
        )
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise FileExtractionError(500, f"PDF parser unavailable: {exc}") from exc

    try:
        reader = PdfReader(io.BytesIO(content))
    except Exception as exc:
        raise FileExtractionError(
            400,
            f"Corrupt or unreadable PDF file: {exc}",
        ) from exc

    if getattr(reader, "is_encrypted", False):
        # Attempt blank password once; if still locked, report encrypted clearly.
        try:
            unlocked = reader.decrypt("")
            if unlocked == 0:
                raise FileExtractionError(
                    400,
                    "This PDF is password-protected/encrypted. Please upload an unlocked PDF.",
                )
        except FileExtractionError:
            raise
        except Exception as exc:
            raise FileExtractionError(
                400,
                "This PDF is encrypted and cannot be read. Please upload an unlocked PDF.",
            ) from exc

    if len(reader.pages) == 0:
        raise FileExtractionError(400, "The uploaded PDF has no pages.")

    chunks: List[str] = []
    for idx, page in enumerate(reader.pages, start=1):
        try:
            page_text = page.extract_text() or ""
        except Exception as exc:
            raise FileExtractionError(
                400,
                f"Failed to extract text from PDF page {idx}: {exc}",
            ) from exc
        if page_text.strip():
            chunks.append(page_text.strip())

    full_text = "\n\n".join(chunks).strip()
    if not full_text:
        raise FileExtractionError(
            400,
            "No selectable text found in this PDF. It appears to be a scanned image PDF (OCR is not enabled).",
        )
    return full_text


def _extract_docx(content: bytes) -> str:
    if not content.startswith(b"PK"):
        raise FileExtractionError(
            400,
            "Invalid DOCX file: missing PK/ZIP magic bytes header.",
        )
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            names = set(zf.namelist())
            if "word/document.xml" not in names:
                raise FileExtractionError(
                    400,
                    "Invalid DOCX archive: missing word/document.xml. This may be a different ZIP file.",
                )
    except FileExtractionError:
        raise
    except zipfile.BadZipFile as exc:
        raise FileExtractionError(
            400,
            "Corrupt DOCX file: archive could not be opened.",
        ) from exc

    try:
        from docx import Document
    except ImportError as exc:
        raise FileExtractionError(500, f"DOCX parser unavailable: {exc}") from exc

    try:
        doc = Document(io.BytesIO(content))
    except Exception as exc:
        raise FileExtractionError(
            400,
            f"Corrupt or unreadable DOCX file: {exc}",
        ) from exc

    lines: List[str] = []
    seen_hf = set()
    for section in doc.sections:
        for hf in (section.header, section.footer):
            if hf is None:
                continue
            for paragraph in hf.paragraphs:
                txt = (paragraph.text or "").strip()
                if txt and txt not in seen_hf:
                    seen_hf.add(txt)
                    lines.append(txt)

    for paragraph in doc.paragraphs:
        if paragraph.text and paragraph.text.strip():
            lines.append(paragraph.text.strip())

    for table in doc.tables:
        table_lines: List[str] = []
        for row in table.rows:
            cells = [c.text.replace("\n", " ").strip() for c in row.cells]
            if any(cells):
                table_lines.append(" | ".join(cells))
        if table_lines:
            lines.append("\n".join(table_lines))

    full_text = "\n".join(lines).strip()
    if not full_text:
        raise FileExtractionError(
            400,
            "The uploaded DOCX file contains no readable text or table content.",
        )
    return full_text


def extract_document_text(filename: str, content: bytes) -> Tuple[str, str]:
    """Validate uploaded file using magic bytes + extension and return (file_type, text)."""
    safe_name = (filename or "").strip()
    lower = safe_name.lower()

    if not content:
        raise FileExtractionError(400, "The uploaded file is empty (0 bytes).")

    if len(content) > MAX_FILE_SIZE_BYTES:
        raise FileExtractionError(413, "File is larger than the 5 MB limit.")

    # Detect format by magic bytes first, then extension.
    if content.startswith(b"%PDF"):
        return "pdf", _extract_pdf(content)

    if lower.endswith(".pdf"):
        # Extension claims PDF but magic bytes don't match -> clear error
        raise FileExtractionError(
            400,
            "File extension is .pdf, but content does not start with %PDF magic bytes (corrupt or mismatched format).",
        )

    if content.startswith(b"PK"):
        if lower.endswith(".docx") or not lower.endswith(".txt"):
            return "docx", _extract_docx(content)

    if lower.endswith(".docx"):
        raise FileExtractionError(
            400,
            "File extension is .docx, but content does not start with PK/ZIP magic bytes (corrupt or mismatched format).",
        )

    if lower.endswith(".txt"):
        return "txt", _extract_txt(content)

    raise FileExtractionError(
        415,
        "Unsupported file format. Please upload TXT, PDF (%PDF), or DOCX (PK/ZIP) files.",
    )
