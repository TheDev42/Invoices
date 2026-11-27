"""Read an existing invoice PDF and pull out the details the app needs.

Works on the text layer of the PDF (no OCR), so it suits invoices that were
made on a computer - your own templates or ones made by this app. Anything it
can't find is left out of the result and listed in ``missing`` so the form can
ask for it.
"""

import io
import re
from datetime import datetime
from decimal import Decimal

from .calc import money
from .kinds import KIND_ORDER, KINDS

REQUIRED = ("number", "inv_date", "client", "subtotal")
_CELL = re.compile(r"\S+(?: \S+)*")          # text separated by 2+ spaces = one cell
_DATE = r"\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}"
_AMOUNT = r"(N/?A|-?[^\d\s\-]{0,3}\s?-?[\d,]+(?:\.\d+)?)"


def pdf_text(content):
    """Text of every page with the column layout kept, or '' if the PDF can't be read."""
    from pypdf import PdfReader
    try:
        reader = PdfReader(io.BytesIO(content))
        pages = [p.extract_text(extraction_mode="layout") or "" for p in reader.pages]
    except Exception:
        return ""
    text = "\n".join(pages).replace(" ", " ")
    return re.sub(r"[ \t]+\n", "\n", text)


def cells(line):
    """[(start_column, text), ...] for one line of layout text."""
    return [(m.start(), m.group(0).strip()) for m in _CELL.finditer(line)]


def cell_at(line, col, tolerance=14):
    best = None
    for start, text in cells(line):
        d = abs(start - col)
        if d <= tolerance and (best is None or d < best[0]):
            best = (d, text)
    return best[1] if best else None


def parse_date(s, date_format=None):
    s = (s or "").strip()
    for fmt in filter(None, (date_format, "%d/%m/%y", "%d/%m/%Y", "%d.%m.%y", "%d.%m.%Y",
                             "%d-%m-%y", "%d-%m-%Y", "%Y-%m-%d")):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def amount(s):
    if s is None or re.fullmatch(r"N/?A", s.strip(), re.I):
        return None
    return money(re.sub(r"[^\d.,\-]", "", s))


def _labels(cfg, key, extra=()):
    found = {cfg["types"][k]["labels"].get(key, "") for k in KIND_ORDER} | set(extra)
    return sorted({l.strip().rstrip(":").upper() for l in found if l.strip()}, key=len, reverse=True)


def _find_amount(text, labels):
    for label in labels:
        m = re.search(r"(?im)^.*?\b" + re.escape(label) + r":?\s+" + _AMOUNT + r"\s*$", text)
        if m:
            return m.group(1), amount(m.group(1))
    return None, None


def _column(lines, header, below=3):
    """Value under a column heading in a header row / value row table."""
    rx = re.compile(r"(?<!\S)" + re.escape(header) + r"(?!\S)", re.I)
    for i, line in enumerate(lines):
        m = rx.search(line)
        if not m:
            continue
        for nxt in lines[i + 1:i + 1 + below]:
            if not nxt.strip():
                continue
            val = cell_at(nxt, m.start())
            # skip a wrapped heading line such as "REF" / "POINT"
            if val and val.upper() == val and len(cells(nxt)) <= 2 and len(val) < 8:
                continue
            if val:
                return val
    return None


def _address_block(lines, header):
    rx = re.compile(r"(?<!\S)" + re.escape(header) + r"(?!\S)", re.I)
    for i, line in enumerate(lines):
        m = rx.search(line)
        if not m or line[:m.start()].strip() and header.upper() == "TO:" and \
                re.search(r"(DELIVERY|SHIP)\s+$", line[:m.start()], re.I):
            continue
        out = []
        for nxt in lines[i + 1:i + 8]:
            if not nxt.strip():
                if out:
                    break
                continue
            val = cell_at(nxt, m.start(), 20)
            if not val or val.upper().startswith("COMMENTS"):
                break
            out.append(val)
        if out:
            return "\n".join(out)
    return ""


def _items(lines, cfg):
    """Rows of the items table, each as a readable string."""
    head = None
    for i, line in enumerate(lines):
        up = line.upper()
        if "TOTAL" in up and any(w in up for w in ("DESCRIPTION", "ITEM", "TYPE", "QUANTITY", "QTY")) \
                and "SUBTOTAL" not in up:
            head = i
            break
    if head is None:
        return []
    stop = re.compile(r"(?i)^\s*(" + "|".join(re.escape(l) for l in _labels(cfg, "subtotal", ["SUBTOTAL"])) + r")\b")
    rows = []
    for line in lines[head + 1:]:
        if stop.match(line.strip()) or re.search(r"(?i)\bSUBTOTAL\b", line):
            break
        parts = [t for _, t in cells(line) if not re.fullmatch(r"[?\-–\s]+", t)]
        if not parts or re.fullmatch(r"\d{1,3}", " ".join(parts)):   # blank row / page number
            continue
        if any(re.search(r"(?i)^(QUANTITY|DESCRIPTION|ITEM|QTY|TYPE)$", p) for p in parts):
            continue                                                   # repeated header on page 2
        rows.append(" · ".join(parts))
    return rows


def guess_kind(text, cfg):
    """Best guess at which section an invoice belongs to, or None."""
    first = next((l.strip() for l in text.splitlines() if l.strip()), "")
    scores = {}
    for k in KIND_ORDER:
        t = cfg["types"][k]
        score = 0
        name = (t.get("business_name") or "").strip()
        if name and first.lower().startswith(name.lower()):
            score += 3
        prefix = (t.get("ref_prefix") or "").strip()
        if prefix and re.search(r"\b" + re.escape(prefix) + r"\d+\b", text):
            score += 2
        extra = (t["labels"].get("extra") or "").strip()
        if extra and re.search(r"(?im)^\s*" + re.escape(extra) + r"\b", text):
            score += 1
        scores[k] = score
    best = max(scores.values())
    winners = [k for k, s in scores.items() if s == best]
    return winners[0] if best and len(winners) == 1 else None


def extract(content, kind, cfg):
    """Pull invoice details out of PDF bytes for a section.

    Returns {"fields": {...}, "missing": [...], "warnings": [...], "kind_guess": str|None,
             "text": str}.
    """
    text = pdf_text(content)
    result = {"fields": {}, "missing": [], "warnings": [], "kind_guess": None, "text": text}
    if not text.strip():
        result["missing"] = list(REQUIRED)
        result["warnings"].append("This PDF has no readable text (it may be a scan), "
                                  "so nothing could be filled in.")
        return result

    t = cfg["types"][kind]
    lines = text.splitlines()
    f = result["fields"]

    # invoice number - "INVOICE # 27" (or whatever the number label is)
    labels = sorted({cfg["types"][k].get("number_label", "") for k in KIND_ORDER} | {"INVOICE #", "INVOICE NO", "INVOICE NUMBER"},
                    key=len, reverse=True)
    for label in filter(None, labels):
        m = re.search(re.escape(label.strip()) + r"\.?:?\s*(\d+)", text, re.I)
        if m:
            f["number"] = int(m.group(1))
            break

    m = re.search(r"(?im)\bDATE:\s*(" + _DATE + ")", text)
    if m:
        f["inv_date"] = parse_date(m.group(1), cfg["global"].get("date_format"))

    # reference: the section's prefix first, then any section's prefix
    prefixes = [t.get("ref_prefix", "")] + [cfg["types"][k].get("ref_prefix", "") for k in KIND_ORDER]
    for prefix in filter(None, prefixes):
        m = re.search(r"\b(" + re.escape(prefix) + r"\d+)\b", text)
        if m:
            f["ref"] = m.group(1)
            break
    if "ref" not in f:
        for key in ("info.our_ref",):
            label = t["labels"].get(key)
            val = _column(lines, label) if label else None
            if val:
                f["ref"] = val

    # client: first line of the main address box, or the company / person columns
    client = ""
    for key, default in KINDS[kind]["addresses"][:1]:
        block = _address_block(lines, t["labels"].get("addr." + key, default)) or \
            _address_block(lines, "TO:")
        if block:
            client = block.splitlines()[0]
            f["address"] = block
    if not client:
        for key in ("info.company", "info.person"):
            label = t["labels"].get(key) or KINDS["work"]["info"][2 if key.endswith("company") else 3][1]
            val = _column(lines, label)
            if val:
                client = val
                break
    if not client:
        block = _address_block(lines, "TO:")
        client = block.splitlines()[0] if block else ""
    if client:
        f["client"] = client.strip()

    # money
    _, subtotal = _find_amount(text, _labels(cfg, "subtotal", ["SUBTOTAL"]))
    raw_extra, extra = _find_amount(text, _labels(cfg, "extra", ["DELIVERY", "SHIPPING & HANDLING", "TRAVEL", "SHIPPING"]))
    _, total = _find_amount(text, _labels(cfg, "total_due", ["TOTAL DUE", "TOTAL"]))
    if subtotal is None and total is not None:
        subtotal = total - (extra or Decimal("0.00"))
    if subtotal is None and raw_extra is None and total is None:
        pass
    elif subtotal is None and re.search(r"(?im)\bSUBTOTAL\s+N/?A\s*$", text):
        subtotal = Decimal("0.00")
    if subtotal is not None:
        f["subtotal"] = str(subtotal)
    if extra is not None:
        f["extra"] = str(extra)
    if total is not None:
        f["total_on_pdf"] = str(total)
        if subtotal is not None and raw_extra is None and total > subtotal:
            extra = total - subtotal
            f["extra"] = str(extra)
            result["warnings"].append(
                f"The PDF's total ({total}) is more than its subtotal ({subtotal}) but has no "
                f"{t['labels'].get('extra', 'extra').lower()} line, so the difference ({extra}) "
                f"was put there. Check the amounts.")
        elif subtotal is not None and subtotal + (extra or Decimal("0.00")) != total:
            result["warnings"].append(
                f"The PDF's own total ({total}) doesn't equal subtotal + {t['labels'].get('extra', 'extra').lower()} "
                f"({subtotal + (extra or Decimal('0.00'))}). Check the amounts.")

    items = _items(lines, cfg)
    if items:
        f["description"] = "\n".join(items[:40])

    result["kind_guess"] = guess_kind(text, cfg)
    result["missing"] = [k for k in REQUIRED if not f.get(k) and f.get(k) != 0]
    return result
