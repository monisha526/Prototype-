"""Phase 1 tests: core extraction, quote verification, offsets, list splitting, readiness, API guards."""

import io
import zipfile

from docx import Document
from fastapi.testclient import TestClient

from main import app
from schemas import QuestionItem, RequirementItem
from services.analyzer import analyze_brief, verify_evidence_quotes
from services.extractor import MAX_FILE_SIZE_BYTES, MAX_INPUT_CHARS
from services.fallback_engine import calculate_readiness

client = TestClient(app)


def _make_docx_bytes(paragraphs: list[str], table_rows: list[list[str]] | None = None) -> bytes:
    doc = Document()
    for p in paragraphs:
        doc.add_paragraph(p)
    if table_rows:
        table = doc.add_table(rows=len(table_rows), cols=len(table_rows[0]))
        for r_idx, row in enumerate(table_rows):
            for c_idx, val in enumerate(row):
                table.cell(r_idx, c_idx).text = val
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_blank_pdf_bytes() -> bytes:
    # Minimal valid single-page PDF with empty content stream (simulates scanned/image-only PDF)
    return (
        b"%PDF-1.4\n"
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] >> endobj\n"
        b"xref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n0000000058 00000 n \n0000000115 00000 n \n"
        b"trailer << /Size 4 /Root 1 0 R >>\nstartxref\n190\n%%EOF\n"
    )


def test_health_and_presets():
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["analysis_mode"] == "heuristic_fallback"

    presets = client.get("/api/presets")
    assert presets.status_code == 200
    assert len(presets.json()) >= 5


def test_upload_validation_txt_and_errors(auth_headers):
    hdrs = auth_headers(client, email="upload@briefready.test", role="user")
    # Anonymous rejected (fresh client without cookie jar)
    assert TestClient(app).post("/api/extract", files={"file": ("brief.txt", b"Need a website with login.", "text/plain")}).status_code == 401

    # Valid TXT
    r = client.post("/api/extract", headers=hdrs, files={"file": ("brief.txt", b"Need a website with login and payment.", "text/plain")})
    assert r.status_code == 200
    assert "login" in r.json()["text"]

    # Empty file
    r_empty = client.post("/api/extract", headers=hdrs, files={"file": ("empty.txt", b"", "text/plain")})
    assert r_empty.status_code == 400
    assert "empty" in r_empty.json()["detail"].lower()

    # Fake PDF extension without %PDF magic bytes
    r_fake_pdf = client.post("/api/extract", headers=hdrs, files={"file": ("fake.pdf", b"not actually a pdf", "application/pdf")})
    assert r_fake_pdf.status_code == 400
    assert "%pdf" in r_fake_pdf.json()["detail"].lower()

    # Corrupt PDF with %PDF header
    r_corrupt_pdf = client.post("/api/extract", headers=hdrs, files={"file": ("bad.pdf", b"%PDF-1.4\ngarbage corrupt bytes", "application/pdf")})
    assert r_corrupt_pdf.status_code == 400

    # Blank/scanned PDF
    r_blank_pdf = client.post("/api/extract", headers=hdrs, files={"file": ("scan.pdf", _make_blank_pdf_bytes(), "application/pdf")})
    assert r_blank_pdf.status_code == 400
    assert "scanned" in r_blank_pdf.json()["detail"].lower()

    # Fake DOCX extension without PK magic bytes
    r_fake_docx = client.post("/api/extract", headers=hdrs, files={"file": ("fake.docx", b"plain text pretending to be docx", "application/octet-stream")})
    assert r_fake_docx.status_code == 400
    assert "pk" in r_fake_docx.json()["detail"].lower()

    # Zip without word/document.xml
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w") as zf:
        zf.writestr("hello.txt", "world")
    r_not_docx = client.post("/api/extract", headers=hdrs, files={"file": ("other.docx", zip_buf.getvalue(), "application/octet-stream")})
    assert r_not_docx.status_code == 400
    assert "document.xml" in r_not_docx.json()["detail"].lower()

    # Valid DOCX including a table
    docx_bytes = _make_docx_bytes(
        ["We need a web app with login."],
        table_rows=[["Feature", "Details"], ["Payment", "Razorpay checkout"]],
    )
    r_docx = client.post("/api/extract", headers=hdrs, files={"file": ("scope.docx", docx_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
    assert r_docx.status_code == 200
    assert "Razorpay checkout" in r_docx.json()["text"]
    assert "Payment" in r_docx.json()["text"]

    # Oversized file (> 5 MB)
    r_big = client.post("/api/extract", headers=hdrs, files={"file": ("big.txt", b"a" * (MAX_FILE_SIZE_BYTES + 10), "text/plain")})
    assert r_big.status_code == 413

    # Unsupported extension
    r_unsup = client.post("/api/extract", headers=hdrs, files={"file": ("image.png", b"\x89PNG\r\n\x1a\n", "image/png")})
    assert r_unsup.status_code == 415


def test_list_splitting_and_highlight_offsets():
    src = "We need a website with login, Razorpay payment, delivery tracking and an admin dashboard. Budget is ₹50,000."
    res = analyze_brief(src, "Split Test")
    names = {r.item for r in res.requirements if r.status != "missing"}
    assert "Login & Authentication" in names
    assert "Payment & Checkout" in names
    assert "Delivery / Order Tracking" in names
    assert "Admin Dashboard" in names

    # Every highlight offset must slice back to the exact quote in source text
    assert len(res.highlights) >= 3
    for h in res.highlights:
        assert src[h.start:h.end] == h.quote
        assert h.label in ("stated", "vague", "conflict")


def test_fabricated_quote_is_rejected_and_downgraded():
    src = "We need a clinic booking website with login and email confirmations."
    fabricated = RequirementItem(
        id="req-fake",
        item="Blockchain Ledger",
        status="confirmed",
        evidence_quote="We demand an immutable Ethereum smart contract ledger.",
        reason="Claimed by model.",
        clarification_needed="Confirm chain.",
    )
    real = RequirementItem(
        id="req-real",
        item="Login & Authentication",
        status="confirmed",
        evidence_quote="login",
        reason="Stated.",
        clarification_needed="Confirm method.",
    )
    verified = verify_evidence_quotes(src, [fabricated, real])
    assert verified[0].status == "unclear"
    assert verified[0].verified_quote is False
    assert verified[0].start_offset is None
    assert "downgraded" in (verified[0].verification_note or "").lower()

    assert verified[1].status == "confirmed"
    assert verified[1].verified_quote is True
    assert src[verified[1].start_offset:verified[1].end_offset] == "login"


def test_readiness_updates_on_conflicts_and_answered_questions():
    reqs = [
        RequirementItem(id="1", item="Login", status="confirmed", reason="ok", clarification_needed="ok"),
        RequirementItem(id="2", item="Payment", status="unclear", reason="vague", clarification_needed="clarify"),
        RequirementItem(id="3", item="Hosting", status="missing", reason="none", clarification_needed="ask"),
    ]
    q_pending = [
        QuestionItem(id="q1", priority="high", topic="Payment", question="Which gateway?", why_needed="scope", status="pending"),
        QuestionItem(id="q2", priority="medium", topic="Hosting", question="Who hosts?", why_needed="ops", status="pending"),
    ]
    q_answered = [q.model_copy(update={"status": "answered", "client_reply": "Razorpay / AWS"}) for q in q_pending]

    base = calculate_readiness(reqs, contradictions_count=0, questions=q_pending)
    with_conflict = calculate_readiness(reqs, contradictions_count=2, questions=q_pending)
    after_answers = calculate_readiness(reqs, contradictions_count=0, questions=q_answered)

    assert with_conflict.score < base.score
    assert after_answers.score > base.score


def test_input_guards_and_off_topic_rejection(auth_headers):
    hdrs = auth_headers(client, email="guards@briefready.test", role="user")
    r_short = client.post("/api/analyze", headers=hdrs, json={"text": "too short"})
    assert r_short.status_code == 400

    r_long = client.post("/api/analyze", headers=hdrs, json={"text": "website login " * (MAX_INPUT_CHARS // 10)})
    assert r_long.status_code == 413

    r_offtopic = client.post("/api/analyze", headers=hdrs, json={"text": "The weather is really nice today and I had a cup of coffee in the park."})
    assert r_offtopic.status_code == 400
    assert "project request" in r_offtopic.json()["detail"].lower()
