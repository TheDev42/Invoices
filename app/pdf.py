"""Draws an invoice PDF laid out like the original Word templates."""

import base64
import io
import os
import re
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (Image, KeepTogether, Paragraph, SimpleDocTemplate,
                                Spacer, Table, TableStyle)

from .calc import compute, fmt_date, fmt_money, money
from .kinds import KINDS

PAGE_W, PAGE_H = A4
MARGIN_X = 54
CW = PAGE_W - 2 * MARGIN_X
GRID = colors.HexColor("#a6a6a6")
TITLE_GREY = colors.HexColor("#595959")


def _register_fonts():
    """Use Liberation Sans (Arial-compatible, full Unicode) when installed."""
    base = "/usr/share/fonts/truetype/liberation/"
    files = {"Sans": "LiberationSans-Regular.ttf", "Sans-Bold": "LiberationSans-Bold.ttf",
             "Sans-Italic": "LiberationSans-Italic.ttf",
             "Sans-BoldItalic": "LiberationSans-BoldItalic.ttf"}
    try:
        for name, f in files.items():
            pdfmetrics.registerFont(TTFont(name, os.path.join(base, f)))
        pdfmetrics.registerFontFamily("Sans", normal="Sans", bold="Sans-Bold",
                                      italic="Sans-Italic", boldItalic="Sans-BoldItalic")
        return "Sans", "Sans-Bold"
    except Exception:
        return "Helvetica", "Helvetica-Bold"


FONT, FONT_BOLD = _register_fonts()


def _style(size=8.5, bold=False, align=TA_LEFT, leading=None, color=colors.black):
    return ParagraphStyle(
        "s", fontName=FONT_BOLD if bold else FONT, fontSize=size,
        leading=leading or size * 1.3, alignment=align, textColor=color)


ALIGN = {"LEFT": TA_LEFT, "CENTER": TA_CENTER, "RIGHT": TA_RIGHT}


def markup(text):
    """Turn simple markup into ReportLab tags.

    ***bold italic***, **bold**, *italic*, __underline__, newlines kept.
    """
    s = escape(str(text or ""))
    s = re.sub(r"\*\*\*(.+?)\*\*\*", r"<b><i>\1</i></b>", s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"(?<![*\w])\*(?!\s)(.+?)(?<!\s)\*(?![*\w])", r"<i>\1</i>", s)
    s = re.sub(r"__(.+?)__", r"<u>\1</u>", s)
    return s.replace("\n", "<br/>")


def para(text, style, rich=True):
    if not rich:
        return Paragraph(escape(str(text or "")).replace("\n", "<br/>"), style)
    try:
        return Paragraph(markup(text), style)
    except Exception:  # bad markup combination: fall back to plain text
        return Paragraph(escape(str(text or "")).replace("\n", "<br/>"), style)


def _scale(widths):
    total = float(sum(widths))
    return [CW * w / total for w in widths]


def _logo(data_uri, max_w=150, max_h=58):
    if not data_uri or "," not in data_uri:
        return ""
    try:
        raw = base64.b64decode(data_uri.split(",", 1)[1])
        reader = ImageReader(io.BytesIO(raw))
        iw, ih = reader.getSize()
        ratio = min(max_w / iw, max_h / ih)
        return Image(io.BytesIO(raw), width=iw * ratio, height=ih * ratio)
    except Exception:
        return ""


def _min_height(cells, widths, minimum):
    h = 0
    for cell, w in zip(cells, widths):
        if hasattr(cell, "wrap"):
            h = max(h, cell.wrap(w - 12, PAGE_H)[1] + 10)
    return max(h, minimum)


def render(kind, data, profile, page_title=""):
    """Return the PDF bytes for one invoice."""
    spec = KINDS[kind]
    tcfg = profile["type"]
    gcfg = profile["global"]
    labels = tcfg.get("labels", {})
    cur = gcfg.get("currency", "£")
    dfmt = gcfg.get("date_format", "%d/%m/%y")
    calc = compute(kind, data)

    def label(key, fallback):
        return labels.get(key) or fallback

    story = []

    # ---- Header: business / logo / title -------------------------------
    left = [para(tcfg.get("business_name", ""), _style(12, True, leading=14), rich=False),
            para(tcfg.get("business_address", ""), _style(8.5, leading=11), rich=False)]
    number = str(data.get("number", ""))
    try:
        number = str(int(number)).zfill(int(tcfg.get("number_padding") or 0))
    except (TypeError, ValueError):
        pass
    right = [
        para(data.get("title") or tcfg.get("title") or "INVOICE",
             _style(20, True, TA_RIGHT, leading=24, color=TITLE_GREY), rich=False),
        Spacer(1, 20),
        para(f"{tcfg.get('number_label', 'INVOICE #')} {number}\n"
             f"DATE: {fmt_date(data.get('inv_date'), dfmt)}",
             _style(8.5, align=TA_RIGHT, leading=11), rich=False),
    ]
    header = Table([[left, _logo(tcfg.get("logo")), right]],
                   colWidths=[CW * 0.34, CW * 0.36, CW * 0.30])
    header.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ALIGN", (1, 0), (1, 0), "CENTER"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
    ]))
    story += [header, Spacer(1, 18)]

    # ---- Addresses ------------------------------------------------------
    if spec["addresses"]:
        cells, widths = [], [CW * 0.52, CW * 0.48]
        for key, default in spec["addresses"]:
            cells.append(Paragraph(
                f"<b>{escape(label('addr.' + key, default))}</b><br/>" +
                escape(str(data.get(key) or "")).replace("\n", "<br/>"),
                _style(8.5, leading=11)))
        h = _min_height(cells, widths, 80)
        t = Table([cells], colWidths=widths, rowHeights=[h])
        t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
        story += [t, Spacer(1, 6)]

        story.append(para(f"**{label('comments', 'COMMENTS OR SPECIAL INSTRUCTIONS:')}**",
                          _style(8.5, leading=11)))
        story.append(para(data.get("comments", ""), _style(8.5, leading=11)))
        story.append(Spacer(1, 40))
    else:
        story.append(Spacer(1, 70))

    # ---- Info table -----------------------------------------------------
    widths = _scale(spec["info_widths"])
    head, vals = [], []
    for i, (key, default) in enumerate(spec["info"]):
        head.append(para(label("info." + key, default), _style(8.5, True, TA_CENTER), rich=False))
        if key == "our_ref":
            value = data.get("ref", "")
        elif key == "info_date":
            value = fmt_date(data.get("inv_date"), dfmt)
        else:
            value = data.get(key, "")
        vals.append(para(value, _style(8.5, i == 0, TA_CENTER), rich=False))
    t = Table([head, vals], colWidths=widths,
              rowHeights=[_min_height(head, widths, 28), _min_height(vals, widths, 38)])
    t.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, GRID),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    story += [t, Spacer(1, 12)]

    # ---- Items ----------------------------------------------------------
    cols = spec["columns"]
    widths = _scale([c[3] for c in cols])
    rows = [[para(label("col." + key, default), _style(8.5, True, TA_CENTER), rich=False)
             for key, default, *_ in cols]]
    items = data.get("items", [])
    for row, line_total in zip(items, calc["lines"]):
        cells = []
        for key, _, ctype, _, align in cols:
            if ctype == "calc":
                value = fmt_money(line_total, cur)
            elif ctype == "money":
                m = money(row.get(key))
                value = fmt_money(m, cur) if m is not None else row.get(key, "")
            elif ctype == "date":
                value = fmt_date(row.get(key), dfmt) if row.get(key) else ""
            else:
                value = row.get(key, "")
            cells.append(para(value, _style(8.5, align=ALIGN[align]), rich=False))
        rows.append(cells)
    try:
        min_rows = int(tcfg.get("min_rows") or 0)
    except (TypeError, ValueError):
        min_rows = 0
    heights = [20] + [None] * (len(rows) - 1)
    while len(rows) - 1 < min_rows:
        rows.append([""] * len(cols))
        heights.append(18)
    t = Table(rows, colWidths=widths, repeatRows=1, rowHeights=heights)
    t.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, GRID),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 1), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 1), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
    ]))
    story.append(t)

    # ---- Totals + footer ------------------------------------------------
    last_w = widths[-1]
    extra_value = (fmt_money(calc["extra"], cur) if calc["extra"] is not None
                   else tcfg.get("blank_extra", "N/A"))
    trows = [
        ["", para(label("subtotal", "SUBTOTAL"), _style(8.5, True, TA_RIGHT), rich=False),
         para(fmt_money(calc["subtotal"], cur), _style(8.5, True, TA_RIGHT), rich=False)],
        ["", para(label("extra", spec["extra"][1]), _style(8.5, align=TA_RIGHT), rich=False),
         para(extra_value, _style(8.5, align=TA_RIGHT), rich=False)],
        ["", para(label("total_due", "TOTAL DUE"), _style(8.5, align=TA_RIGHT), rich=False),
         para(fmt_money(calc["total"], cur), _style(8.5, align=TA_RIGHT), rich=False)],
    ]
    totals = Table(trows, colWidths=[CW - last_w - 150, 150, last_w], rowHeights=[19] * 3)
    totals.setStyle(TableStyle([
        ("BOX", (2, 0), (2, -1), 0.5, GRID),
        ("INNERGRID", (2, 0), (2, -1), 0.5, GRID),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
    ]))

    tail = [totals, Spacer(1, 22)]
    footer = (tcfg.get("footer") or "").replace("\r\n", "\n").strip()
    for block in re.split(r"\n\s*\n", footer) if footer else []:
        centred = block.startswith(">>")
        block = block[2:].strip() if centred else block
        tail.append(para(block, _style(8.5, align=TA_CENTER if centred else TA_LEFT,
                                       leading=11)))
        tail.append(Spacer(1, 11 if not centred else 6))
    story.append(KeepTogether(tail[:2]))
    story += tail[2:]

    # ---- Build ----------------------------------------------------------
    buf = io.BytesIO()

    def later_pages(canvas, doc):
        canvas.saveState()
        canvas.setFont(FONT, 8.5)
        canvas.drawString(MARGIN_X, 30, str(doc.page))
        canvas.restoreState()

    # the frame adds 6pt padding each side; offset it so text lines up with tables
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=MARGIN_X - 6, rightMargin=MARGIN_X - 6,
                            topMargin=52, bottomMargin=50, title=page_title or "Invoice",
                            author=tcfg.get("business_name", ""))
    doc.build(story, onLaterPages=later_pages)
    return buf.getvalue()

