"""Definitions of the three invoice types and the default (blank) settings.

Nothing in here is personal: business names, addresses, bank details and logos
come from a template file you import in the app's Settings page.
"""

import copy

# Structure of each invoice type. Labels here are only defaults; every label
# can be renamed per type in Settings.
KINDS = {
    "hire": {
        "addresses": [("to", "TO:"), ("deliver_to", "DELIVERY TO:")],
        "info": [
            ("salesperson", "SALESPERSON"),
            ("payment_ref", "PAYMENT REF"),
            ("our_ref", "OUR REF"),
            ("transport", "TRANSPORT"),
            ("fob", "F.O.B. POINT"),
            ("payment", "PAYMENT"),
        ],
        "info_widths": [137, 155, 147, 110, 110, 100],
        # (key, default header, kind of input, width, alignment)
        "columns": [
            ("item", "ITEM", "text", 296, "LEFT"),
            ("qty", "QTY", "qty", 132, "CENTER"),
            ("dates", "RENTAL DATES", "text", 121, "CENTER"),
            ("price", "PRICE", "money", 110, "RIGHT"),
            ("total", "TOTAL", "calc", 100, "RIGHT"),
        ],
        "extra": ("delivery", "DELIVERY"),
        "has_hire_dates": True,
    },
    "sales": {
        "addresses": [("to", "TO:"), ("ship_to", "SHIP TO:")],
        "info": [
            ("salesperson", "SALESPERSON"),
            ("payment_ref", "PAYMENT REF"),
            ("our_ref", "OUR REF"),
            ("shipped_via", "SHIPPED VIA"),
            ("fob", "F.O.B. POINT"),
            ("terms", "TERMS"),
        ],
        "info_widths": [143, 148, 147, 110, 110, 100],
        "columns": [
            ("item", "ITEM", "text", 440, "LEFT"),
            ("qty", "QTY", "qty", 110, "CENTER"),
            ("price", "UNIT PRICE", "money", 110, "RIGHT"),
            ("total", "TOTAL", "calc", 100, "RIGHT"),
        ],
        "extra": ("shipping", "SHIPPING & HANDLING"),
        "has_hire_dates": False,
    },
    "work": {
        "addresses": [],
        "info": [
            ("our_ref", "JOB REF"),
            ("payment_ref", "PAYMENT REF"),
            ("company", "COMPANY"),
            ("person", "PERSON"),
            ("info_date", "DATE"),
            ("terms", "TERMS"),
        ],
        "info_widths": [110, 110, 132, 209, 99, 100],
        "columns": [
            ("type", "TYPE", "linetype", 110, "CENTER"),
            ("qty", "QTY", "qty", 110, "CENTER"),
            ("price", "RATE", "money", 132, "CENTER"),
            ("comment", "COMMENT", "text", 209, "LEFT"),
            ("date", "DATE", "date", 99, "CENTER"),
            ("total", "TOTAL", "calc", 100, "RIGHT"),
        ],
        "extra": ("travel", "TRAVEL"),
        "has_hire_dates": False,
    },
}

KIND_ORDER = ["hire", "sales", "work"]

# Info-table fields that are filled automatically rather than typed.
AUTO_INFO = {"our_ref", "info_date"}

# The info-table field that holds the payment terms on each type.
TERMS_KEY = {"hire": "payment", "sales": "terms", "work": "terms"}


def default_labels(kind):
    k = KINDS[kind]
    labels = {}
    for key, label in k["addresses"]:
        labels["addr." + key] = label
    for key, label in k["info"]:
        labels["info." + key] = label
    for key, label, *_ in k["columns"]:
        labels["col." + key] = label
    labels["comments"] = "COMMENTS OR SPECIAL INSTRUCTIONS:"
    labels["subtotal"] = "SUBTOTAL"
    labels["extra"] = k["extra"][1]
    labels["total_due"] = "TOTAL DUE"
    return labels


def _type_defaults(kind, label, number_label, ref_prefix, ref_padding,
                   filename, due_days, due_from, min_rows, defaults, extra_settings=None):
    cfg = {
        "label": label,                 # name of the section in the app
        "business_name": "",
        "business_address": "",         # multi-line, include phone if wanted
        "logo": "",                     # data: URI, set by upload/import
        "title": "INVOICE",
        "number_label": number_label,   # e.g. "INVOICE #"
        "next_number": 1,
        "number_padding": 2,
        "ref_prefix": ref_prefix,
        "next_ref": 1,
        "ref_padding": ref_padding,
        "filename_pattern": filename,
        "due_days": due_days,
        "due_from": due_from,           # "invoice", "hire_end" or "none"
        "min_rows": min_rows,
        "blank_extra": "N/A",           # printed when the extra charge is empty
        "footer": "",                   # supports **bold**, __underline__, *italic*
        "defaults": defaults,
        "labels": default_labels(kind),
        "line_types": [],
    }
    if extra_settings:
        cfg.update(extra_settings)
    return cfg


DEFAULT_CONFIG = {
    "global": {
        "currency": "£",
        "date_format": "%d/%m/%y",
        "statuses": ["Draft", "Sent", "Paid", "Cancelled"],
        "tags": ["Needs Dispatch", "Dispatched", "Awaiting Collection",
                 "Collected", "Returned", "Chased"],
        # payment terms offered in a drop-down on the invoice form
        "payment_terms": ["Before Dispatch", "Due on receipt", "Net7", "Net14", "Net30"],
    },
    "types": {
        "hire": _type_defaults(
            "hire", "Hire", "HIRE INVOICE #", "HIR", 5, "Hire_{ref}",
            14, "hire_end", 5,
            {"salesperson": "", "transport": "Delivery", "fob": "Drop Off",
             "payment": "", "payment_ref": "", "comments": "Rental:"}),
        "sales": _type_defaults(
            "sales", "Sales", "INVOICE #", "ORD", 5, "Sale_{ref}",
            0, "invoice", 8,
            {"salesperson": "", "shipped_via": "Local", "fob": "Drop Off",
             "terms": "Before Dispatch", "payment_ref": "",
             "comments": "Local Pickup Or Delivery"}),
        "work": _type_defaults(
            "work", "Work", "INVOICE #", "RATE", 4, "Work_{ref}",
            30, "invoice", 5,
            {"terms": "Net30", "payment_ref": "", "company": "", "person": ""},
            {"line_types": ["Hourly", "Day Rate", "Fixed", "Expense"]}),
    },
}

# Keys of a type's settings that a template file may set.
TEMPLATE_TYPE_KEYS = set(DEFAULT_CONFIG["types"]["hire"].keys())


def default_config():
    return copy.deepcopy(DEFAULT_CONFIG)


def merge_config(stored):
    """Fill any keys missing from a stored/imported config with defaults."""
    cfg = default_config()
    if not isinstance(stored, dict):
        return cfg
    g = stored.get("global")
    if isinstance(g, dict):
        for k in cfg["global"]:
            if k in g:
                cfg["global"][k] = g[k]
    types = stored.get("types")
    if isinstance(types, dict):
        for kind in KIND_ORDER:
            t = types.get(kind)
            if not isinstance(t, dict):
                continue
            dest = cfg["types"][kind]
            for k in TEMPLATE_TYPE_KEYS:
                if k not in t:
                    continue
                if k in ("labels", "defaults") and isinstance(t[k], dict):
                    dest[k].update({str(a): str(b) for a, b in t[k].items()})
                else:
                    dest[k] = t[k]
    return cfg
