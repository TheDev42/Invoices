import base64
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import sqlite3
import tempfile
from datetime import date, datetime, timedelta
from decimal import Decimal

from flask import (Flask, Response, abort, flash, jsonify, redirect, render_template, request,
                   send_file, session, url_for)

from . import api, db
from .extract import extract
from .calc import client_name, compute, due_date, fmt_date, fmt_money, money
from .kinds import AUTO_INFO, KIND_ORDER, KINDS, TERMS_KEY, merge_config
from .pdf import render

app = Flask(__name__)


def _secret_key():
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    os.makedirs(db.DATA_DIR, exist_ok=True)
    path = os.path.join(db.DATA_DIR, "secret_key")
    if not os.path.exists(path):
        with open(path, "w") as fh:
            fh.write(secrets.token_hex(32))
    with open(path) as fh:
        return fh.read().strip()


app.secret_key = _secret_key()
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("SECURE_COOKIES", "0") == "1",
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
    MAX_CONTENT_LENGTH=100 * 1024 * 1024,   # room for importing a batch of old PDFs
)
APP_USERNAME = os.environ.get("APP_USERNAME", "admin")
APP_PASSWORD = os.environ.get("APP_PASSWORD", "")
# Key the network Dashboard sends (X-API-Key header or ?key=) to read /api/v1/dashboard without logging in
API_KEY = os.environ.get("API_KEY", "")
NEEDS_DETAILS = "Needs details"

db.init_db()


# ---------------------------------------------------------------- helpers

def kind_or_404(kind):
    if kind not in KINDS:
        abort(404)
    return kind


def safe_next(target, fallback="/"):
    if target and target.startswith("/") and not target.startswith("//"):
        return target
    return fallback


def pad(value, width):
    try:
        return str(int(value)).zfill(int(width or 0))
    except (TypeError, ValueError):
        return str(value)


def next_ref(tcfg):
    return f"{tcfg.get('ref_prefix', '')}{pad(tcfg.get('next_ref', 1), tcfg.get('ref_padding', 0))}"


def ref_number(tcfg, ref):
    prefix = tcfg.get("ref_prefix", "") or ""
    if ref.upper().startswith(prefix.upper()):
        digits = ref[len(prefix):]
        if digits.isdigit():
            return int(digits)
    return None


def profile_for(cfg, kind):
    t = dict(cfg["types"][kind])
    for k in ("next_number", "next_ref"):
        t.pop(k, None)
    return {"type": t, "global": cfg["global"]}


def build_filename(inv):
    data, tcfg = inv["data"], inv["profile"]["type"]
    pattern = data.get("filename") or tcfg.get("filename_pattern") or "Invoice_{ref}"
    tokens = {
        "ref": data.get("ref", ""),
        "refnum": data.get("ref", "")[len(tcfg.get("ref_prefix", "")):]
        if data.get("ref", "").upper().startswith(tcfg.get("ref_prefix", "").upper())
        else data.get("ref", ""),
        "number": pad(data.get("number", ""), tcfg.get("number_padding", 0)),
        "client": inv.get("client", ""),
        "date": data.get("inv_date", ""),
        "type": tcfg.get("label", inv["kind"]),
    }
    name = re.sub(r"\{(\w+)\}", lambda m: str(tokens.get(m.group(1), m.group(0))), pattern)
    name = re.sub(r"[^\w\-. ]+", "_", name).strip(" ._") or "invoice"
    return name if name.lower().endswith(".pdf") else name + ".pdf"


def is_overdue(inv):
    if inv["status"] in ("Paid", "Cancelled") or not inv.get("due_date"):
        return False
    return inv["due_date"] < date.today().isoformat()


_NOT_SURNAMES = {"ltd", "limited", "plc", "llp", "llc", "inc", "co", "company", "and", "&",
                 "mr", "mrs", "ms", "miss", "dr", "jr", "sr"}


def surname(kind, data):
    """The customer's surname, for the payment reference: the last word of their
    name (work: the person, otherwise the first line of the address)."""
    name = (data.get("person") or "").strip() if kind == "work" else ""
    name = name or client_name(kind, data)
    words = [w for w in re.split(r"[\s,.]+", name) if w]
    while words and words[-1].lower() in _NOT_SURNAMES:
        words.pop()
    return words[-1] if words else ""


def known_emails():
    """Email addresses saved on earlier invoices, most recent first."""
    conn = db.connect()
    try:
        rows = conn.execute("SELECT data FROM invoices ORDER BY updated_at DESC").fetchall()
    finally:
        conn.close()
    seen, out = set(), []
    for row in rows:
        email = (json.loads(row["data"]).get("email") or "").strip()
        if email and email.lower() not in seen:
            seen.add(email.lower())
            out.append(email)
    return out


def form_to_data(kind):
    f, spec = request.form, KINDS[kind]
    try:
        number = int(f.get("number") or 0)
    except ValueError:
        number = 0
    data = {
        "number": number,
        "ref": f.get("ref", "").strip(),
        "inv_date": f.get("inv_date") or date.today().isoformat(),
        "title": f.get("title", "").strip(),
        "name": f.get("name", "").strip(),
        "filename": f.get("filename", "").strip(),
        "extra": f.get("extra", "").strip(),
        "email": f.get("email", "").strip(),
    }
    for key, _ in spec["addresses"]:
        data[key] = f.get(key, "").strip()
    if spec["addresses"]:
        data["comments"] = f.get("comments", "").strip()
    for key, _ in spec["info"]:
        if key not in AUTO_INFO:
            data[key] = f.get(key, "").strip()
    if spec["has_hire_dates"]:
        data["hire_start"] = f.get("hire_start", "")
        data["hire_end"] = f.get("hire_end", "")
    cols = [c[0] for c in spec["columns"] if c[2] != "calc"]
    lists = {c: f.getlist("col_" + c) for c in cols}
    items = []
    for i in range(max(len(v) for v in lists.values()) if lists else 0):
        row = {c: (lists[c][i] if i < len(lists[c]) else "").strip() for c in cols}
        if any(v for k, v in row.items() if k != "type"):
            items.append(row)
    data["items"] = items
    if "payment_ref" in data and not data["payment_ref"]:
        data["payment_ref"] = surname(kind, data)
    return data


def blank_data(kind, cfg, source=None):
    tcfg = cfg["types"][kind]
    data = dict(tcfg.get("defaults", {}))
    if source:
        data.update(source)
    data.update({
        "number": tcfg.get("next_number", 1),
        "ref": next_ref(tcfg),
        "inv_date": date.today().isoformat(),
        "filename": "",
        "name": "",
        "title": (source or {}).get("title") or tcfg.get("title", "INVOICE"),
    })
    data.setdefault("items", [])
    return data


def invoice_calc(kind, data):
    """Totals for an invoice: from the item lines, or the typed amounts for a manual one."""
    if not data.get("manual"):
        return compute(kind, data)
    subtotal = money(data.get("subtotal")) or Decimal("0.00")
    extra = money(data.get("extra"))
    return {"lines": [], "subtotal": subtotal, "extra": extra,
            "total": subtotal + (extra or Decimal("0.00"))}


def manual_form_data(kind):
    """Data for an invoice made outside the app - just the headline figures."""
    f = request.form
    try:
        number = int(f.get("number") or 0)
    except ValueError:
        number = 0
    return {
        "manual": True,
        "name": f.get("name", "").strip(),
        "number": number,
        "ref": f.get("ref", "").strip(),
        "inv_date": f.get("inv_date") or date.today().isoformat(),
        "due_date": f.get("due_date", ""),
        "client": f.get("client", "").strip(),
        "email": f.get("email", "").strip(),
        "description": f.get("description", "").strip(),
        "subtotal": f.get("subtotal", "").strip(),
        "extra": f.get("extra", "").strip(),
        "filename": f.get("filename", "").strip(),
        "items": [],
    }


def manual_missing(data):
    """Boxes a manually added invoice still needs filling in."""
    missing = []
    if not data.get("number"):
        missing.append("number")
    if not data.get("inv_date"):
        missing.append("inv_date")
    if not (data.get("client") or "").strip():
        missing.append("client")
    if money(data.get("subtotal")) is None:
        missing.append("subtotal")
    return missing


def fill_from_pdf(kind, data, content, cfg, overwrite=False):
    """Copy what can be read from the PDF into data. Returns the extraction result."""
    result = extract(content, kind, cfg)
    for key, value in result["fields"].items():
        if key in ("total_on_pdf", "address"):
            continue
        if overwrite or not data.get(key):
            data[key] = value
    if result["fields"].get("address"):
        data["address"] = result["fields"]["address"]
    data["pdf_sha256"] = hashlib.sha256(content).hexdigest()
    if result["text"]:
        data["pdf_text"] = re.sub(r"\s+", " ", result["text"]).strip()[:30000]
    return result


def find_existing(kind, ref, number=None, inv_date=None, exclude_id=None, digest=None):
    """An invoice that is the same as this one: the identical PDF, or the same
    reference, number and date (refs alone get copied between old invoices)."""
    conn = db.connect()
    try:
        rows = conn.execute("SELECT id, ref, number, inv_date, data FROM invoices "
                            "WHERE kind=? AND id!=?", (kind, exclude_id or -1)).fetchall()
    finally:
        conn.close()
    for row in rows:
        if digest and json.loads(row["data"]).get("pdf_sha256") == digest:
            return row["id"]
        if (row["ref"] or "") == (ref or "") and row["number"] == (number or 0)                 and (row["inv_date"] or "") == (inv_date or ""):
            return row["id"]
    return None


def read_pdf_upload():
    """Returns (filename, bytes), None for no upload, or False for a file that isn't a PDF."""
    upload = request.files.get("pdf")
    if not upload or not upload.filename:
        return None
    content = upload.read()
    if not content.startswith(b"%PDF"):
        return False
    return upload.filename, content


def save_invoice(kind, data, inv_id=None, refresh_profile=False, status=None, pdf=None,
                 remove_pdf=False):
    calc = invoice_calc(kind, data)
    with db.transaction() as conn:
        cfg = db.load_config(conn)
        tcfg = cfg["types"][kind]
        if data.get("manual"):
            due, client = data.get("due_date") or None, data.get("client", "")
        else:
            due, client = due_date(tcfg, data), client_name(kind, data)
        fields = {
            "number": data["number"],
            "ref": data["ref"],
            "inv_date": data["inv_date"],
            "due_date": due,
            "client": client,
            "data": json.dumps(data),
            "subtotal": str(calc["subtotal"]),
            "total": str(calc["total"]),
            "updated_at": db.now(),
        }
        if inv_id is None or refresh_profile:
            fields["profile"] = json.dumps(profile_for(cfg, kind))
        if inv_id is None:
            fields.update(kind=kind, status="Draft", tags="[]", created_at=db.now())
            if status:
                fields.update(status=status["status"], paid_date=status["paid_date"],
                              tags=json.dumps(status["tags"]), notes=status["notes"])
            cols = ", ".join(fields)
            cur = conn.execute(
                f"INSERT INTO invoices ({cols}) VALUES ({', '.join('?' * len(fields))})",
                list(fields.values()))
            inv_id = cur.lastrowid
            # move the counters on past whatever was used (not for old invoices added
            # by hand - their numbers are often out of order or mistyped)
            if not data.get("manual"):
                tcfg["next_number"] = max(int(tcfg.get("next_number") or 1), data["number"] + 1)
                n = ref_number(tcfg, data["ref"])
                if n is not None:
                    tcfg["next_ref"] = max(int(tcfg.get("next_ref") or 1), n + 1)
        else:
            sets = ", ".join(f"{k}=?" for k in fields)
            conn.execute(f"UPDATE invoices SET {sets} WHERE id=?", [*fields.values(), inv_id])
        if not data.get("manual"):
            # a payment term typed on an invoice is offered on later ones too
            terms = (data.get(TERMS_KEY.get(kind, "")) or "").strip()
            known = [t.lower() for t in cfg["global"]["payment_terms"]]
            if terms and terms.lower() not in known:
                cfg["global"]["payment_terms"].append(terms)
            db.save_config(cfg, conn)
        if remove_pdf:
            conn.execute("DELETE FROM attachments WHERE invoice_id=?", (inv_id,))
        if pdf:
            conn.execute("INSERT INTO attachments(invoice_id, filename, content) VALUES(?, ?, ?) "
                         "ON CONFLICT(invoice_id) DO UPDATE SET filename=excluded.filename, "
                         "content=excluded.content", (inv_id, pdf[0], pdf[1]))
        has_pdf = conn.execute("SELECT 1 FROM attachments WHERE invoice_id=?",
                               (inv_id,)).fetchone() is not None
        if data.get("manual") and data.get("has_pdf") != has_pdf:
            data["has_pdf"] = has_pdf
            conn.execute("UPDATE invoices SET data=? WHERE id=?", (json.dumps(data), inv_id))
        if data.get("manual"):
            # keep the "Needs details" tag in step with what's still blank
            tags = json.loads(conn.execute("SELECT tags FROM invoices WHERE id=?",
                                           (inv_id,)).fetchone()["tags"])
            wanted = [t for t in tags if t != NEEDS_DETAILS]
            if manual_missing(data):
                wanted.append(NEEDS_DETAILS)
            if wanted != tags:
                conn.execute("UPDATE invoices SET tags=? WHERE id=?", (json.dumps(wanted), inv_id))
    return inv_id


_MONEY_PART = re.compile(r"^-?[£$€]\s?-?[\d,]+(?:\.\d+)?$")
_NUM_PART = re.compile(r"^\d+(?:\.\d+)?$")
_DATEISH = re.compile(r"\d{1,2}/\d{1,2}(/\d{2,4})?")


def _parse_described_line(line):
    """Best-effort (name, price) from an item line read off an imported PDF,
    e.g. '3 · 20m 2.5mm 16a cable · £53 · £159' -> ('20m 2.5mm 16a cable', '53.00')."""
    parts = [p.strip() for p in line.split(" · ") if p.strip()]
    texts = [p for p in parts if re.search(r"[A-Za-z]", p) and not _MONEY_PART.match(p)
             and not _DATEISH.search(p)]
    if not texts:
        return None, None
    name = max(texts, key=len)
    monies = [money(p) for p in parts if _MONEY_PART.match(p)]
    qtys = [p for p in parts if _NUM_PART.match(p)]
    price = None
    if len(monies) >= 2:
        price = monies[0]
    elif len(monies) == 1:
        price = monies[0]
        if qtys and Decimal(qtys[0]) not in (0, 1):
            price = (monies[0] / Decimal(qtys[0])).quantize(Decimal("0.01"))
    return name, (str(price) if price is not None else "")


def item_suggestions(kind):
    """Items used on earlier invoices of this type, most recent first, one per name."""
    spec = KINDS[kind]
    keys = [c[0] for c in spec["columns"]]
    main = "item" if "item" in keys else "comment"
    # copy what describes the item; leave quantities and dates to be typed each time
    copy_keys = [c[0] for c in spec["columns"]
                 if c[2] not in ("calc", "qty", "date") and c[0] != "dates"]
    seen, out = set(), []
    conn = db.connect()
    try:
        rows = conn.execute("SELECT data FROM invoices WHERE kind=? "
                            "ORDER BY inv_date DESC, id DESC", (kind,)).fetchall()
    finally:
        conn.close()
    for row in rows:
        data = json.loads(row["data"])
        found = []
        if data.get("manual"):
            for line in (data.get("description") or "").splitlines():
                name, price = _parse_described_line(line)
                if name:
                    found.append({main: name, "price": price})
        else:
            for item in data.get("items", []):
                if (item.get(main) or "").strip():
                    found.append({k: item.get(k, "") for k in copy_keys})
        for item in found:
            key = item[main].strip().lower()
            if key in seen:
                continue
            seen.add(key)
            out.append(item)
    return {"main": main, "items": out[:2000]}


def duplicate_number_warning(kind, number, exclude_id=None):
    conn = db.connect()
    try:
        row = conn.execute("SELECT id FROM invoices WHERE kind=? AND number=? AND id!=?",
                           (kind, number, exclude_id or -1)).fetchone()
    finally:
        conn.close()
    if row:
        flash(f"Heads up: another {kind} invoice already uses number {number}.", "warn")


# ---------------------------------------------------------------- auth / csrf

@app.before_request
def guard():
    if request.endpoint in ("login", "static", "health"):
        return None
    if request.endpoint == "api_dashboard":
        given = request.headers.get("X-API-Key") or request.args.get("key") or ""
        if API_KEY:
            if not hmac.compare_digest(given, API_KEY):
                return jsonify(error="Wrong or missing API key"), 401
            return None
        if APP_PASSWORD and not session.get("auth"):
            return jsonify(error="Set API_KEY in .env so the Dashboard can read this"), 401
        return None
    if APP_PASSWORD and not session.get("auth"):
        return redirect(url_for("login", next=request.full_path))
    if request.method == "POST":
        token = request.form.get("csrf", "")
        if not token or not hmac.compare_digest(token, session.get("csrf", "")):
            abort(400, "Form expired - go back, refresh the page and try again.")
    return None


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


@app.template_filter("nice")
def nice_label(text):
    """'F.O.B. POINT' -> 'F.O.B. Point', 'PAYMENT REF' -> 'Payment Ref' for form labels."""
    words = str(text or "").replace(":", "").split()
    return " ".join(w if "." in w or "&" in w else w.capitalize() for w in words)


@app.context_processor
def inject():
    return {
        "csrf_token": csrf_token,
        "cfg": db.load_config(),
        "KINDS": KINDS,
        "KIND_ORDER": KIND_ORDER,
        "TERMS_KEY": TERMS_KEY,
        "fmt_money": fmt_money,
        "fmt_date": fmt_date,
        "money": money,
        "Decimal": Decimal,
        "is_overdue": is_overdue,
        "auth_enabled": bool(APP_PASSWORD),
        "today": date.today().isoformat(),
    }


@app.route("/health")
def health():
    return "ok"


@app.route("/api/v1/dashboard")
def api_dashboard():
    resp = jsonify(api.build(all_invoices(), db.load_config(), is_overdue))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/login", methods=["GET", "POST"])
def login():
    if not APP_PASSWORD:
        return redirect("/")
    error = None
    if request.method == "POST":
        user_ok = hmac.compare_digest(request.form.get("username", ""), APP_USERNAME)
        pass_ok = hmac.compare_digest(request.form.get("password", ""), APP_PASSWORD)
        if user_ok and pass_ok:
            session.clear()
            session.permanent = True
            session["auth"] = True
            return redirect(safe_next(request.args.get("next")))
        error = "Wrong username or password."
    return render_template("login.html", error=error)


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


# ---------------------------------------------------------------- pages

def all_invoices(kind=None):
    conn = db.connect()
    try:
        if kind:
            rows = conn.execute("SELECT * FROM invoices WHERE kind=? "
                                "ORDER BY number DESC, id DESC", (kind,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM invoices ORDER BY updated_at DESC").fetchall()
    finally:
        conn.close()
    return [db.row_to_invoice(r) for r in rows]


def summarise(invoices):
    s = {"count": 0, "outstanding": Decimal("0.00"), "paid": Decimal("0.00"), "overdue": 0}
    for inv in invoices:
        if inv["status"] == "Cancelled":
            continue
        s["count"] += 1
        total = Decimal(inv["total"])
        if inv["status"] == "Paid":
            s["paid"] += total
        else:
            s["outstanding"] += total
        if is_overdue(inv):
            s["overdue"] += 1
    return s


@app.route("/")
def dashboard():
    invoices = all_invoices()
    sections = {k: summarise([i for i in invoices if i["kind"] == k]) for k in KIND_ORDER}
    attention = [i for i in invoices if is_overdue(i) or
                 any(t.lower().startswith("needs") for t in i["tags"])]
    return render_template("dashboard.html", sections=sections, recent=invoices[:10],
                           attention=attention)


def matches(inv, q):
    return q in json.dumps(inv["data"], ensure_ascii=False).lower() or q in inv["notes"].lower() \
        or q in (inv["client"] or "").lower() or q in " ".join(inv["tags"]).lower()


@app.route("/search")
def search():
    q = request.args.get("q", "").strip()
    results = [i for i in all_invoices() if matches(i, q.lower())] if q else []
    results.sort(key=lambda i: (i["inv_date"] or "", i["id"]), reverse=True)
    return render_template("search.html", q=q, results=results)


@app.route("/<kind>/")
def invoice_list(kind):
    kind_or_404(kind)
    invoices = all_invoices(kind)
    status, tag, q = request.args.get("status", ""), request.args.get("tag", ""), \
        request.args.get("q", "").strip().lower()
    if status == "Overdue":
        invoices = [i for i in invoices if is_overdue(i)]
    elif status == "Unpaid":
        invoices = [i for i in invoices if i["status"] not in ("Paid", "Cancelled")]
    elif status:
        invoices = [i for i in invoices if i["status"] == status]
    if tag:
        invoices = [i for i in invoices if tag in i["tags"]]
    if q:
        invoices = [i for i in invoices if matches(i, q)]
    used_tags = sorted({t for i in all_invoices(kind) for t in i["tags"]})
    return render_template("list.html", kind=kind, invoices=invoices,
                           summary=summarise(invoices), status=status, tag=tag,
                           q=request.args.get("q", ""), used_tags=used_tags)


@app.route("/<kind>/new", methods=["GET", "POST"])
def invoice_new(kind):
    kind_or_404(kind)
    cfg = db.load_config()
    if request.method == "POST":
        data = form_to_data(kind)
        duplicate_number_warning(kind, data["number"])
        inv_id = save_invoice(kind, data)
        flash("Invoice saved.", "ok")
        return redirect(url_for("invoice_view", inv_id=inv_id))
    source = None
    if request.args.get("from"):
        src = db.get_invoice(request.args.get("from", type=int) or 0)
        if src and src["kind"] == kind:
            source = dict(src["data"])
            if source.get("manual"):
                # an invoice added from a PDF only has the customer's name/address
                addr = KINDS[kind]["addresses"]
                key = addr[0][0] if addr else "company"
                source = {key: source.get("address") or src["client"] or "",
                          "email": source.get("email", "")}
            source.pop("hire_start", None)
            source.pop("hire_end", None)
    return render_template("form.html", kind=kind, data=blank_data(kind, cfg, source),
                           inv=None, suggestions=item_suggestions(kind), emails=known_emails(),
                           duplicated=bool(source))


@app.route("/<kind>/add", methods=["GET", "POST"])
def invoice_add(kind):
    """Record an invoice that was made outside the app (optionally with its PDF)."""
    kind_or_404(kind)
    cfg = db.load_config()
    if request.method == "POST":
        data = manual_form_data(kind)
        pdf = read_pdf_upload()
        if pdf is False:
            flash("That file isn't a PDF - the invoice wasn't saved.", "warn")
            return render_template("manual.html", kind=kind, data=data, inv=None,
                                   st=status_from_form(), missing=[])
        if pdf:
            fill_from_pdf(kind, data, pdf[1], cfg)     # only fills boxes left blank
        if manual_missing(data):
            flash("Saved, but some details are still blank - it's tagged "
                  f"\"{NEEDS_DETAILS}\" until you fill them in.", "warn")
        duplicate_number_warning(kind, data["number"])
        inv_id = save_invoice(kind, data, status=status_from_form(), pdf=pdf)
        flash("Invoice added.", "ok")
        if request.form.get("again"):
            return redirect(url_for("invoice_add", kind=kind))
        return redirect(url_for("invoice_view", inv_id=inv_id))
    tcfg = cfg["types"][kind]
    data = {"number": tcfg.get("next_number", 1), "ref": next_ref(tcfg),
            "inv_date": date.today().isoformat()}
    return render_template("manual.html", kind=kind, data=data, inv=None, missing=[],
                           st={"status": "Sent", "paid_date": None, "tags": [], "notes": ""})


@app.route("/<kind>/extract", methods=["POST"])
def invoice_extract(kind):
    """Read an uploaded PDF and return what was found, for filling in the form."""
    kind_or_404(kind)
    pdf = read_pdf_upload()
    if not pdf:
        return jsonify(error="That file isn't a PDF."), 400
    cfg = db.load_config()
    result = extract(pdf[1], kind, cfg)
    fields = result["fields"]
    if fields.get("inv_date"):
        fields["due_date"] = due_date(cfg["types"][kind], {"inv_date": fields["inv_date"]}) or ""
    existing = find_existing(kind, fields.get("ref"), fields.get("number"), fields.get("inv_date"),
                             request.form.get("inv_id", type=int),
                             hashlib.sha256(pdf[1]).hexdigest())
    guess = result["kind_guess"]
    return jsonify(
        fields={k: v for k, v in fields.items() if k != "address"},
        missing=result["missing"],
        warnings=result["warnings"],
        kind_guess=guess if guess and guess != kind else None,
        kind_guess_label=cfg["types"][guess]["label"] if guess and guess != kind else None,
        kind_guess_url=url_for("invoice_add", kind=guess) if guess and guess != kind else None,
        existing_url=url_for("invoice_view", inv_id=existing) if existing else None,
    )


@app.route("/<kind>/import", methods=["POST"])
def invoice_import(kind):
    """Add a batch of old invoice PDFs at once, reading the details from each."""
    kind_or_404(kind)
    cfg = db.load_config()
    st = status_from_form("Sent")
    added, incomplete, skipped = [], 0, []
    files = [f for f in request.files.getlist("pdfs") if f and f.filename]
    if not files:
        flash("Choose one or more PDF files to import.", "warn")
        return redirect(url_for("invoice_add", kind=kind))
    for upload in sorted(files, key=lambda u: u.filename):
        content = upload.read()
        name = os.path.basename(upload.filename)
        if not content.startswith(b"%PDF"):
            skipped.append(f"{name} (not a PDF)")
            continue
        data = {"manual": True, "name": "", "number": 0, "ref": "", "inv_date": "",
                "due_date": "", "client": "", "description": "", "subtotal": "", "extra": "",
                "filename": "", "items": []}
        result = fill_from_pdf(kind, data, content, cfg)
        guess = result["kind_guess"]
        if guess and guess != kind:
            skipped.append(f"{name} (looks like a {cfg['types'][guess]['label']} invoice - "
                           f"import it there)")
            continue
        if find_existing(kind, data["ref"], data["number"], data["inv_date"],
                         digest=data["pdf_sha256"]):
            skipped.append(f"{name} (already in the app)")
            continue
        if data["inv_date"]:
            data["due_date"] = due_date(cfg["types"][kind], data) or ""
        else:
            data["inv_date"] = ""
        this_st = dict(st, tags=list(st["tags"]))
        if this_st["status"] == "Paid":
            this_st["paid_date"] = data["inv_date"] or date.today().isoformat()
        save_invoice(kind, data, status=this_st, pdf=(name, content))
        added.append(name)
        if manual_missing(data):
            incomplete += 1
    if added:
        msg = f"Imported {len(added)} invoice{'s' if len(added) != 1 else ''}."
        if incomplete:
            msg += f" {incomplete} need details filling in - they're tagged \"{NEEDS_DETAILS}\"."
        flash(msg, "ok")
    for s_ in skipped:
        flash("Skipped " + s_, "warn")
    if incomplete:
        return redirect(url_for("invoice_list", kind=kind, tag=NEEDS_DETAILS))
    return redirect(url_for("invoice_list", kind=kind))


@app.route("/invoice/<int:inv_id>/edit", methods=["GET", "POST"])
def invoice_edit(inv_id):
    inv = db.get_invoice(inv_id) or abort(404)
    if inv["data"].get("manual"):
        if request.method == "POST":
            data = manual_form_data(inv["kind"])
            pdf = read_pdf_upload()
            if pdf is False:
                flash("That file isn't a PDF - nothing was changed.", "warn")
                return redirect(url_for("invoice_edit", inv_id=inv_id))
            for key in ("pdf_text", "address", "pdf_sha256"):
                if key in inv["data"]:
                    data[key] = inv["data"][key]
            if pdf:
                fill_from_pdf(inv["kind"], data, pdf[1], db.load_config())
            duplicate_number_warning(inv["kind"], data["number"], inv_id)
            save_invoice(inv["kind"], data, inv_id, pdf=pdf,
                         remove_pdf=bool(request.form.get("remove_pdf")) and not pdf)
            flash("Invoice updated.", "ok")
            return redirect(url_for("invoice_view", inv_id=inv_id))
        return render_template("manual.html", kind=inv["kind"], data=inv["data"], inv=inv, st=None,
                               missing=manual_missing(inv["data"]))
    if request.method == "POST":
        data = form_to_data(inv["kind"])
        duplicate_number_warning(inv["kind"], data["number"], inv_id)
        save_invoice(inv["kind"], data, inv_id, bool(request.form.get("refresh_profile")))
        flash("Invoice updated.", "ok")
        return redirect(url_for("invoice_view", inv_id=inv_id))
    return render_template("form.html", kind=inv["kind"], data=inv["data"], inv=inv,
                           suggestions=item_suggestions(inv["kind"]), emails=known_emails())


@app.route("/<kind>/preview", methods=["POST"])
def invoice_preview(kind):
    """Render the form as a PDF without saving it."""
    kind_or_404(kind)
    cfg = db.load_config()
    data = form_to_data(kind)
    inv_id = request.form.get("inv_id", type=int)
    existing = db.get_invoice(inv_id) if inv_id else None
    profile = (existing["profile"] if existing and not request.form.get("refresh_profile")
               else profile_for(cfg, kind))
    pdf = render(kind, data, profile, "Preview")
    return Response(pdf, mimetype="application/pdf",
                    headers={"Content-Disposition": "inline; filename=preview.pdf"})


@app.route("/invoice/<int:inv_id>")
def invoice_view(inv_id):
    inv = db.get_invoice(inv_id) or abort(404)
    return render_template("view.html", inv=inv, kind=inv["kind"], filename=build_filename(inv),
                           calc=invoice_calc(inv["kind"], inv["data"]))


@app.route("/invoice/<int:inv_id>/pdf")
def invoice_pdf(inv_id):
    inv = db.get_invoice(inv_id) or abort(404)
    filename = build_filename(inv)
    if inv["data"].get("manual"):
        att = db.get_attachment(inv_id)
        if not att:
            abort(404, "No PDF has been attached to this invoice.")
        return send_file(io.BytesIO(att["content"]), mimetype="application/pdf",
                         download_name=filename, as_attachment=request.args.get("download") == "1")
    pdf = render(inv["kind"], inv["data"], inv["profile"], filename[:-4])
    return send_file(io.BytesIO(pdf), mimetype="application/pdf", download_name=filename,
                     as_attachment=request.args.get("download") == "1")


def status_from_form(current="Draft"):
    f = request.form
    status = f.get("status") or current
    paid_date = f.get("paid_date") or None
    if status == "Paid" and not paid_date:
        paid_date = date.today().isoformat()
    if status != "Paid":
        paid_date = None
    tags = [t for t in f.getlist("tags") if t.strip()]
    for t in f.get("new_tags", "").split(","):
        if t.strip() and t.strip() not in tags:
            tags.append(t.strip())
    return {"status": status, "paid_date": paid_date, "tags": tags,
            "notes": f.get("notes", "").strip()}


@app.route("/invoice/<int:inv_id>/status", methods=["POST"])
def invoice_status(inv_id):
    inv = db.get_invoice(inv_id) or abort(404)
    st = status_from_form(inv["status"])
    conn = db.connect()
    try:
        conn.execute("UPDATE invoices SET status=?, paid_date=?, tags=?, notes=?, updated_at=? "
                     "WHERE id=?", (st["status"], st["paid_date"], json.dumps(st["tags"]),
                                    st["notes"], db.now(), inv_id))
    finally:
        conn.close()
    flash("Status saved.", "ok")
    return redirect(url_for("invoice_view", inv_id=inv_id))


@app.route("/invoice/<int:inv_id>/quick", methods=["POST"])
def invoice_quick(inv_id):
    """One-click actions from the list: mark paid / sent, toggle a tag."""
    inv = db.get_invoice(inv_id) or abort(404)
    action = request.form.get("action")
    status, paid_date, tags = inv["status"], inv["paid_date"], list(inv["tags"])
    if action == "paid":
        status, paid_date = "Paid", date.today().isoformat()
    elif action == "sent":
        status = "Sent"
    elif action == "tag":
        tag = request.form.get("tag", "").strip()
        if tag:
            tags = [t for t in tags if t != tag] if tag in tags else tags + [tag]
    conn = db.connect()
    try:
        conn.execute("UPDATE invoices SET status=?, paid_date=?, tags=?, updated_at=? WHERE id=?",
                     (status, paid_date, json.dumps(tags), db.now(), inv_id))
    finally:
        conn.close()
    return redirect(safe_next(request.form.get("next"), url_for("invoice_view", inv_id=inv_id)))


@app.route("/invoice/<int:inv_id>/delete", methods=["POST"])
def invoice_delete(inv_id):
    inv = db.get_invoice(inv_id) or abort(404)
    conn = db.connect()
    try:
        conn.execute("DELETE FROM invoices WHERE id=?", (inv_id,))
    finally:
        conn.close()
    flash(f"Deleted invoice {inv['ref'] or inv['number']}.", "ok")
    return redirect(url_for("invoice_list", kind=inv["kind"]))


# ---------------------------------------------------------------- settings

def lines(text):
    return [l.strip() for l in (text or "").splitlines() if l.strip()]


def int_field(name, default, minimum=0):
    try:
        return max(minimum, int(request.form.get(name, default)))
    except (TypeError, ValueError):
        return default


def image_to_data_uri(file_storage):
    from PIL import Image as PILImage
    try:
        img = PILImage.open(file_storage.stream)
        img.load()
    except Exception:
        return None
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGBA")
    img.thumbnail((1000, 1000))
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()


@app.route("/settings", methods=["GET", "POST"])
def settings():
    if request.method == "POST":
        with db.transaction() as conn:
            cfg = db.load_config(conn)
            g = cfg["global"]
            g["currency"] = request.form.get("currency", "£")
            fmt = request.form.get("date_format", "%d/%m/%y").strip() or "%d/%m/%y"
            try:
                date.today().strftime(fmt)
                g["date_format"] = fmt
            except ValueError:
                flash("That date format isn't valid, kept the old one.", "warn")
            statuses = lines(request.form.get("statuses"))
            for required in ("Paid", "Cancelled"):
                if required not in statuses:
                    statuses.append(required)
            g["statuses"] = statuses
            g["tags"] = lines(request.form.get("tags"))
            g["payment_terms"] = lines(request.form.get("payment_terms"))
            db.save_config(cfg, conn)
        flash("Settings saved.", "ok")
        return redirect(url_for("settings"))
    return render_template("settings.html")


@app.route("/settings/<kind>", methods=["GET", "POST"])
def settings_type(kind):
    kind_or_404(kind)
    if request.method == "POST":
        f = request.form
        with db.transaction() as conn:
            cfg = db.load_config(conn)
            t = cfg["types"][kind]
            for key in ("label", "business_name", "business_address", "title", "number_label",
                        "ref_prefix", "filename_pattern", "blank_extra", "footer"):
                t[key] = f.get(key, "").replace("\r\n", "\n")
            t["label"] = t["label"].strip() or kind.title()
            for key, default in (("next_number", 1), ("number_padding", 0), ("next_ref", 1),
                                 ("ref_padding", 0), ("due_days", 0), ("min_rows", 0)):
                t[key] = int_field(key, t.get(key, default))
            t["due_from"] = f.get("due_from") if f.get("due_from") in (
                "invoice", "hire_end", "none") else "invoice"
            for key in list(t["defaults"].keys()):
                t["defaults"][key] = f.get("default." + key, "").replace("\r\n", "\n")
            for key in list(t["labels"].keys()):
                t["labels"][key] = f.get("label." + key, "").strip() or t["labels"][key]
            if kind == "work":
                t["line_types"] = lines(f.get("line_types"))
            if f.get("remove_logo"):
                t["logo"] = ""
            upload = request.files.get("logo")
            if upload and upload.filename:
                uri = image_to_data_uri(upload)
                if uri:
                    t["logo"] = uri
                else:
                    flash("Couldn't read that logo image - use PNG or JPG.", "warn")
            db.save_config(cfg, conn)
        flash(f"{cfg['types'][kind]['label']} settings saved.", "ok")
        return redirect(url_for("settings_type", kind=kind))
    return render_template("settings_type.html", kind=kind)


@app.route("/settings/<kind>/sample.pdf")
def settings_sample(kind):
    kind_or_404(kind)
    cfg = db.load_config()
    data = blank_data(kind, cfg)
    for key, _ in KINDS[kind]["addresses"]:
        data[key] = "Example Customer\n1 Example Street\nTown\nAB1 2CD"
    data.update(company="Example Company", person="Example Person")
    if kind == "work":
        data["items"] = [{"type": "Hourly", "qty": "6H 45M", "price": "20",
                          "comment": "Example shift", "date": date.today().isoformat()}]
    else:
        data["items"] = [{"item": "Example item", "qty": "2", "price": "10",
                          "dates": "01/01/26 – 03/01/26"}]
    pdf = render(kind, data, profile_for(cfg, kind), "Sample")
    return Response(pdf, mimetype="application/pdf")


@app.route("/settings/export")
def settings_export():
    cfg = db.load_config()
    payload = {"format": "invoice-app-template", "version": 1,
               "exported": datetime.now().isoformat(timespec="seconds"), **cfg}
    body = json.dumps(payload, indent=2, ensure_ascii=False)
    return Response(body, mimetype="application/json", headers={
        "Content-Disposition": "attachment; filename=invoice-template.json"})


@app.route("/settings/import", methods=["POST"])
def settings_import():
    upload = request.files.get("template")
    if not upload or not upload.filename:
        flash("Choose a template file to upload.", "warn")
        return redirect(url_for("settings"))
    try:
        incoming = json.loads(upload.read().decode("utf-8-sig"))
        if incoming.get("format") != "invoice-app-template":
            raise ValueError
    except Exception:
        flash("That isn't an invoice template file.", "warn")
        return redirect(url_for("settings"))
    keep_numbers = not request.form.get("import_numbers")
    with db.transaction() as conn:
        current = db.load_config(conn)
        new = merge_config(incoming)
        if keep_numbers:
            for kind in KIND_ORDER:
                for k in ("next_number", "next_ref"):
                    new["types"][kind][k] = current["types"][kind][k]
        db.save_config(new, conn)
    flash("Template imported. Check each section's settings and invoice numbers.", "ok")
    return redirect(url_for("settings"))


@app.route("/settings/backup")
def settings_backup():
    """Download a consistent copy of the whole database."""
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    src = db.connect()
    dst = sqlite3.connect(tmp.name)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    with open(tmp.name, "rb") as fh:
        content = fh.read()
    os.unlink(tmp.name)
    return send_file(io.BytesIO(content), mimetype="application/octet-stream",
                     as_attachment=True,
                     download_name=f"invoices-backup-{date.today().isoformat()}.db")
