"""Professional PDF export service for BriefReady project briefs.

Uses ReportLab with DejaVuSans Unicode font (supports ₹, →, ✓, accented Latin)
for crisp multi-page PDFs with styled headers, section dividers, quote blocks,
status pills, and page numbers. Includes a safe pure-Python fallback PDF writer
if ReportLab is unavailable.
"""

from __future__ import annotations

import io
import os
import re
from datetime import datetime, timezone
from xml.sax.saxutils import escape as xml_escape

_FONT_REGULAR = "Helvetica"
_FONT_BOLD = "Helvetica-Bold"
_FONTS_REGISTERED = False


def _register_unicode_fonts() -> None:
    global _FONT_REGULAR, _FONT_BOLD, _FONTS_REGISTERED
    if _FONTS_REGISTERED:
        return
    _FONTS_REGISTERED = True
    try:
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont

        candidates = [
            ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
            ("/usr/share/fonts/truetype/freefont/FreeSans.ttf", "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf"),
        ]
        for reg_path, bold_path in candidates:
            if os.path.exists(reg_path) and os.path.exists(bold_path):
                pdfmetrics.registerFont(TTFont("BriefReadySans", reg_path))
                pdfmetrics.registerFont(TTFont("BriefReadySans-Bold", bold_path))
                _FONT_REGULAR = "BriefReadySans"
                _FONT_BOLD = "BriefReadySans-Bold"
                return
    except Exception:
        # Keep Helvetica fallback cleanly
        pass


def _inline_md_to_rl(text: str) -> str:
    """Convert basic inline markdown (**bold**, *italic*) safely to ReportLab markup."""
    escaped = xml_escape(text)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escaped)
    escaped = re.sub(r"(?<!\*)\*([^*]+?)\*(?!\*)", r"<i>\1</i>", escaped)
    return escaped


def _minimal_pdf_fallback(title: str, body: str) -> bytes:
    """Pure-Python single/multi-page PDF 1.4 fallback when ReportLab is unavailable."""
    safe_lines = [title, "=" * min(70, max(12, len(title))), ""]
    for raw in (body or "").splitlines():
        clean = raw.encode("latin-1", "replace").decode("latin-1")
        while len(clean) > 92:
            safe_lines.append(clean[:92])
            clean = clean[92:]
        safe_lines.append(clean)

    # Paginate 48 lines per page
    pages = [safe_lines[i:i + 48] for i in range(0, max(1, len(safe_lines)), 48)]
    objs = []
    # 1: Catalog, 2: Pages
    objs.append("1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj")
    page_refs = " ".join(f"{3 + i * 2} 0 R" for i in range(len(pages)))
    objs.append(f"2 0 obj << /Type /Pages /Kids [{page_refs}] /Count {len(pages)} >> endobj")

    font_obj_num = 3 + len(pages) * 2
    for i, lines in enumerate(pages):
        p_num = 3 + i * 2
        c_num = p_num + 1
        stream_parts = ["BT", "/F1 9 Tf", "40 760 Td", "14 TL"]
        for ln in lines:
            esc_ln = ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            stream_parts.append(f"({esc_ln}) Tj T*")
        stream_parts.append("ET")
        stream_data = "\n".join(stream_parts).encode("latin-1", "replace")
        objs.append(
            f"{p_num} 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 {font_obj_num} 0 R >> >> /Contents {c_num} 0 R >> endobj"
        )
        objs.append(f"{c_num} 0 obj << /Length {len(stream_data)} >> stream\n{stream_data.decode('latin-1')}\nendstream endobj")

    objs.append(f"{font_obj_num} 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj")

    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(buf.tell())
        buf.write((obj + "\n").encode("latin-1"))
    xref_pos = buf.tell()
    buf.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        buf.write(f"{off:010d} 00000 n \n".encode("latin-1"))
    buf.write(f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1"))
    return buf.getvalue()


def generate_brief_pdf(
    project_name: str,
    markdown_content: str,
    subtitle: str = "Actionable & Traceable Project Brief",
    approval_status: str = "Draft — Human Review Required",
) -> bytes:
    """Render a BriefReady markdown brief as a styled PDF byte payload."""
    clean_title = (project_name or "BriefReady Project Brief").strip()
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.platypus import (
            HRFlowable,
            Paragraph,
            SimpleDocTemplate,
            Spacer,
            Table,
            TableStyle,
        )
    except ImportError:
        return _minimal_pdf_fallback(clean_title, markdown_content)

    _register_unicode_fonts()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=16 * mm,
        rightMargin=16 * mm,
        topMargin=16 * mm,
        bottomMargin=18 * mm,
        title=f"{clean_title} — BriefReady Brief",
        author="BriefReady",
    )

    brand_purple = colors.HexColor("#6D28D9")
    dark_bg = colors.HexColor("#1E1233")
    slate_text = colors.HexColor("#1F2937")
    muted_text = colors.HexColor("#6B7280")
    quote_bg = colors.HexColor("#F5F3FF")
    quote_border = colors.HexColor("#8B5CF6")
    status_bg = colors.HexColor("#DCFCE7") if "approved" in (approval_status or "").lower() else colors.HexColor("#FEF3C7")
    status_fg = colors.HexColor("#166534") if "approved" in (approval_status or "").lower() else colors.HexColor("#92400E")

    styles = getSampleStyleSheet()
    s_brand = ParagraphStyle("BRBrand", parent=styles["Normal"], fontName=_FONT_BOLD, fontSize=9, textColor=colors.HexColor("#E9D5FF"), leading=12)
    s_title = ParagraphStyle("BRTitle", parent=styles["Heading1"], fontName=_FONT_BOLD, fontSize=18, textColor=colors.white, leading=22, spaceAfter=2)
    s_sub = ParagraphStyle("BRSub", parent=styles["Normal"], fontName=_FONT_REGULAR, fontSize=9.5, textColor=colors.HexColor("#DDD6FE"), leading=13)
    s_status = ParagraphStyle("BRStatus", parent=styles["Normal"], fontName=_FONT_BOLD, fontSize=8.5, textColor=status_fg, leading=12)
    s_h2 = ParagraphStyle("BRH2", parent=styles["Heading2"], fontName=_FONT_BOLD, fontSize=12, textColor=brand_purple, spaceBefore=10, spaceAfter=4, leading=15)
    s_body = ParagraphStyle("BRBody", parent=styles["Normal"], fontName=_FONT_REGULAR, fontSize=9.2, textColor=slate_text, leading=13.5, spaceAfter=3)
    s_bullet = ParagraphStyle("BRBullet", parent=s_body, leftIndent=12, firstLineIndent=-8, spaceAfter=2.5)
    s_quote = ParagraphStyle("BRQuote", parent=s_body, fontSize=8.8, textColor=colors.HexColor("#374151"), leftIndent=8, rightIndent=6, leading=12.5)

    story = []

    # Branded header banner
    header_table = Table(
        [[
            [
                Paragraph("BRIEFREADY · CODEWARRIORS PROJECT INTELLIGENCE", s_brand),
                Spacer(1, 2),
                Paragraph(xml_escape(clean_title), s_title),
                Paragraph(xml_escape(subtitle), s_sub),
            ]
        ]],
        colWidths=[doc.width],
    )
    header_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), dark_bg),
        ("LEFTPADDING", (0, 0), (-1, -1), 14),
        ("RIGHTPADDING", (0, 0), (-1, -1), 14),
        ("TOPPADDING", (0, 0), (-1, -1), 12),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 12),
        ("BOX", (0, 0), (-1, -1), 1, brand_purple),
    ]))
    story.append(header_table)

    # Status strip
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    status_table = Table(
        [[Paragraph(f"STATUS: {xml_escape(approval_status)}", s_status), Paragraph(f"Generated: {generated_at}", ParagraphStyle("GenAt", parent=s_status, alignment=2, textColor=muted_text))]],
        colWidths=[doc.width * 0.65, doc.width * 0.35],
    )
    status_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), status_bg),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LINEBELOW", (0, 0), (-1, -1), 0.5, colors.HexColor("#E5E7EB")),
    ]))
    story.append(status_table)
    story.append(Spacer(1, 8))

    quote_buffer = []

    def flush_quote() -> None:
        if not quote_buffer:
            return
        qt = Table(
            [[Paragraph("<br/>".join(_inline_md_to_rl(q) for q in quote_buffer), s_quote)]],
            colWidths=[doc.width],
        )
        qt.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), quote_bg),
            ("LINEBEFORE", (0, 0), (0, -1), 3, quote_border),
            ("LEFTPADDING", (0, 0), (-1, -1), 10),
            ("RIGHTPADDING", (0, 0), (-1, -1), 10),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]))
        story.append(qt)
        story.append(Spacer(1, 5))
        quote_buffer.clear()

    for raw_line in (markdown_content or "").splitlines():
        line = raw_line.rstrip()
        stripped = line.strip()
        if not stripped:
            flush_quote()
            story.append(Spacer(1, 2))
            continue

        if stripped.startswith(">"):
            quote_buffer.append(stripped[1:].strip())
            continue

        flush_quote()

        if stripped.startswith("# "):
            # Skip duplicate top title if it matches header banner
            continue
        if stripped.startswith("## "):
            story.append(Paragraph(_inline_md_to_rl(stripped[3:].strip()), s_h2))
            story.append(HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#DDD6FE"), spaceAfter=4))
            continue
        if stripped.startswith("### "):
            story.append(Paragraph(f"<b>{_inline_md_to_rl(stripped[4:].strip())}</b>", s_body))
            continue
        if stripped.startswith("- ") or stripped.startswith("* "):
            story.append(Paragraph(f"• {_inline_md_to_rl(stripped[2:].strip())}", s_bullet))
            continue
        story.append(Paragraph(_inline_md_to_rl(stripped), s_body))

    flush_quote()

    def _draw_footer(canvas, _doc):
        canvas.saveState()
        canvas.setFont(_FONT_REGULAR, 7.5)
        canvas.setFillColor(muted_text)
        canvas.drawString(16 * mm, 9 * mm, f"BriefReady · {clean_title[:60]} · Traceable Project Brief")
        canvas.drawRightString(A4[0] - 16 * mm, 9 * mm, f"Page {canvas.getPageNumber()}")
        canvas.restoreState()

    doc.build(story, onFirstPage=_draw_footer, onLaterPages=_draw_footer)
    return buf.getvalue()
