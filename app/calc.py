"""All invoice maths lives here so the totals on screen and on the PDF agree."""

import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from .kinds import KINDS

CENT = Decimal("0.01")
_HM = re.compile(
    r"^\s*(?:(\d+(?:\.\d+)?)\s*h(?:ours?|rs?)?)?\s*(?:(\d+(?:\.\d+)?)\s*m(?:ins?|inutes?)?)?\s*$",
    re.I,
)


def money(value):
    """Parse a money amount; returns Decimal (2dp) or None when blank/invalid."""
    if value is None:
        return None
    s = re.sub(r"[£$€,\s]", "", str(value))
    if not s:
        return None
    try:
        return Decimal(s).quantize(CENT, ROUND_HALF_UP)
    except InvalidOperation:
        return None


def qty(value):
    """Parse a quantity. Accepts 3, 2.5, 6:45, 6H 45M, 7h, 30m."""
    s = str(value or "").strip()
    if not s:
        return None
    m = re.fullmatch(r"(\d+):(\d{1,2})", s)
    if m:
        return Decimal(m[1]) + Decimal(m[2]) / 60
    m = _HM.match(s)
    if m and (m[1] or m[2]):
        return Decimal(m[1] or 0) + Decimal(m[2] or 0) / 60
    try:
        return Decimal(s.replace(",", ""))
    except InvalidOperation:
        return None


def fmt_money(d, currency="£"):
    if d is None:
        return ""
    sign = "-" if d < 0 else ""
    return f"{sign}{currency}{abs(d):,.2f}"


def parse_date(s):
    try:
        return datetime.strptime(str(s), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def fmt_date(s, fmt="%d/%m/%y"):
    d = parse_date(s) if not isinstance(s, date) else s
    if not d:
        return str(s or "")
    try:
        return d.strftime(fmt)
    except ValueError:
        return d.strftime("%d/%m/%y")


def compute(kind, data):
    """Return line totals, subtotal, extra charge and total due for an invoice."""
    lines = []
    subtotal = Decimal("0.00")
    any_total = False
    for row in data.get("items", []):
        q, p = qty(row.get("qty")), money(row.get("price"))
        total = None
        if p is not None:
            total = ((q if q is not None else Decimal(1)) * p).quantize(CENT, ROUND_HALF_UP)
            subtotal += total
            any_total = True
        lines.append(total)
    extra = money(data.get("extra"))
    total_due = subtotal + (extra or Decimal("0.00"))
    return {
        "lines": lines,
        "subtotal": subtotal if any_total else Decimal("0.00"),
        "extra": extra,
        "total": total_due,
    }


def due_date(type_cfg, data):
    """Work out when an invoice is due from the type's payment settings."""
    mode = type_cfg.get("due_from", "invoice")
    if mode == "none":
        return None
    start = None
    if mode == "hire_end":
        start = parse_date(data.get("hire_end"))
    if start is None:
        start = parse_date(data.get("inv_date"))
    if start is None:
        return None
    try:
        days = int(type_cfg.get("due_days") or 0)
    except (TypeError, ValueError):
        days = 0
    return (start + timedelta(days=days)).isoformat()


def client_name(kind, data):
    if kind == "work":
        return (data.get("company") or data.get("person") or "").strip()
    for key, _ in KINDS[kind]["addresses"]:
        first = (data.get(key) or "").strip().splitlines()
        if first:
            return first[0].strip()
    return ""
