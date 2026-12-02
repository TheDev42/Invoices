"""Read-only summary for the network Dashboard (GET /api/v1/dashboard).

Every figure is one "metric": {key, label, group, format, value, tone?}. A list metric's value is
[{title, sub?, value?, tone?}]. Keys are stable; the Dashboard stores them in its layout, so rename with care.
"""
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal

from .calc import fmt_money
from .kinds import KIND_ORDER


def _d(value):
    try:
        return Decimal(value or "0")
    except Exception:
        return Decimal("0")


def build(invoices, cfg, is_overdue):
    today = date.today()
    t = today.isoformat()
    month_start = today.replace(day=1).isoformat()
    last_month_end = today.replace(day=1) - timedelta(days=1)
    last_month_start = last_month_end.replace(day=1).isoformat()
    year_start = today.replace(month=1, day=1).isoformat()
    week_end = (today + timedelta(days=7)).isoformat()
    cur = cfg["global"].get("currency", "£")

    metrics = []

    def add(group, key, label, value, fmt="number", **extra):
        if isinstance(value, Decimal):
            value = float(value)
        m = {"key": key, "label": label, "group": group, "format": fmt, "value": value}
        m.update({k: v for k, v in extra.items() if v is not None})
        metrics.append(m)

    live = [i for i in invoices if i["status"] != "Cancelled"]
    unpaid = [i for i in live if i["status"] != "Paid"]
    overdue = [i for i in unpaid if is_overdue(i)]

    def kind_label(k):
        return cfg["types"].get(k, {}).get("label") or k.title()

    def line(i, show_due=False):
        bits = [kind_label(i["kind"]), i["ref"] or f"#{i['number']}"]
        if show_due and i.get("due_date"):
            bits.append(f"due {i['due_date']}")
        return {
            "title": i["client"] or "(no client)",
            "sub": " · ".join(bits),
            "value": fmt_money(_d(i["total"]), cur),
            "tone": "critical" if is_overdue(i) else ("good" if i["status"] == "Paid" else None),
        }

    # ---------- totals ----------
    paid_total = sum((_d(i["total"]) for i in live if i["status"] == "Paid"), Decimal("0"))
    out_total = sum((_d(i["total"]) for i in unpaid), Decimal("0"))
    overdue_total = sum((_d(i["total"]) for i in overdue), Decimal("0"))

    def paid_between(start, end=None):
        return sum((_d(i["total"]) for i in live if i["status"] == "Paid" and i.get("paid_date")
                    and i["paid_date"] >= start and (end is None or i["paid_date"] <= end)), Decimal("0"))

    def invoiced_since(start):
        return sum((_d(i["total"]) for i in live if (i.get("inv_date") or "") >= start), Decimal("0"))

    add("Money", "paid_total", "Paid in total", paid_total, "money", tone="good")
    add("Money", "outstanding_total", "Outstanding (unpaid)", out_total, "money")
    add("Money", "overdue_total", "Overdue amount", overdue_total, "money", tone="critical" if overdue else "good")
    add("Money", "paid_this_month", "Paid this month", paid_between(month_start), "money")
    add("Money", "paid_last_month", "Paid last month", paid_between(last_month_start, last_month_end.isoformat()), "money")
    add("Money", "paid_this_year", "Paid this year", paid_between(year_start), "money")
    add("Money", "invoiced_this_month", "Invoiced this month", invoiced_since(month_start), "money")
    add("Money", "invoiced_this_year", "Invoiced this year", invoiced_since(year_start), "money")

    # ---------- counts ----------
    by_status = defaultdict(int)
    for i in invoices:
        by_status[i["status"]] += 1
    add("Invoices", "invoices_count", "Invoices (not cancelled)", len(live))
    add("Invoices", "unpaid_count", "Unpaid invoices", len(unpaid))
    add("Invoices", "overdue_count", "Overdue invoices", len(overdue), tone="critical" if overdue else "good")
    add("Invoices", "draft_count", "Draft invoices", by_status.get("Draft", 0))
    add("Invoices", "sent_count", "Sent, awaiting payment", by_status.get("Sent", 0))
    due_week = [i for i in unpaid if i.get("due_date") and t <= i["due_date"] <= week_end]
    add("Invoices", "due_this_week_count", "Due in the next 7 days", len(due_week))
    attention = [i for i in invoices if is_overdue(i) or any(str(tg).lower().startswith("needs") for tg in i["tags"])]
    add("Invoices", "attention_count", "Invoices needing attention", len(attention), tone="warning" if attention else None)
    add("Invoices", "created_this_month", "Invoices created this month",
        sum(1 for i in invoices if (i.get("created_at") or "") >= month_start))

    # ---------- per section (hire / sales / work) ----------
    for k in KIND_ORDER:
        mine = [i for i in live if i["kind"] == k]
        lab = kind_label(k)
        add(lab, f"{k}_paid", f"{lab}: paid", sum((_d(i["total"]) for i in mine if i["status"] == "Paid"), Decimal("0")), "money")
        add(lab, f"{k}_outstanding", f"{lab}: outstanding",
            sum((_d(i["total"]) for i in mine if i["status"] != "Paid"), Decimal("0")), "money")
        add(lab, f"{k}_paid_this_month", f"{lab}: paid this month",
            sum((_d(i["total"]) for i in mine if i["status"] == "Paid" and (i.get("paid_date") or "") >= month_start), Decimal("0")), "money")
        add(lab, f"{k}_count", f"{lab}: invoices", len(mine))
        k_over = sum(1 for i in mine if is_overdue(i))
        add(lab, f"{k}_overdue", f"{lab}: overdue", k_over, tone="critical" if k_over else None)

    # ---------- lists ----------
    add("Lists", "overdue_list", "Overdue invoices",
        [line(i, True) for i in sorted(overdue, key=lambda i: i.get("due_date") or "")], "list")
    add("Lists", "due_this_week_list", "Due in the next 7 days",
        [line(i, True) for i in sorted(due_week, key=lambda i: i["due_date"])], "list")
    add("Lists", "unpaid_list", "Unpaid invoices",
        [line(i, True) for i in sorted(unpaid, key=lambda i: i.get("due_date") or "9999")][:40], "list")
    add("Lists", "attention_list", "Needs attention", [line(i, True) for i in attention][:40], "list")
    add("Lists", "recent_list", "Recently changed", [line(i) for i in invoices[:20]], "list")
    add("Lists", "recent_paid_list", "Recently paid", [
        {**line(i), "sub": f"{kind_label(i['kind'])} · paid {i['paid_date']}"}
        for i in sorted((i for i in live if i["status"] == "Paid" and i.get("paid_date")),
                        key=lambda i: i["paid_date"], reverse=True)[:20]], "list")

    owed = defaultdict(Decimal)
    for i in unpaid:
        owed[i["client"] or "(no client)"] += _d(i["total"])
    add("Lists", "top_clients_owing", "Clients owing the most", [
        {"title": c, "value": fmt_money(v, cur)} for c, v in sorted(owed.items(), key=lambda kv: kv[1], reverse=True)[:15]
    ], "list")

    return {"app": "invoices", "name": "Invoices", "generated_at": datetime.now().isoformat(timespec="seconds"),
            "metrics": metrics}
