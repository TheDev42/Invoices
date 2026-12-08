import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime

from .kinds import merge_config

DATA_DIR = os.environ.get("DATA_DIR", "/data")
DB_PATH = os.path.join(DATA_DIR, "invoices.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS invoices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    number INTEGER NOT NULL,
    ref TEXT NOT NULL DEFAULT '',
    inv_date TEXT,
    due_date TEXT,
    client TEXT NOT NULL DEFAULT '',
    data TEXT NOT NULL,
    profile TEXT NOT NULL,
    subtotal TEXT NOT NULL DEFAULT '0.00',
    total TEXT NOT NULL DEFAULT '0.00',
    status TEXT NOT NULL DEFAULT 'Draft',
    tags TEXT NOT NULL DEFAULT '[]',
    paid_date TEXT,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_invoices_kind ON invoices(kind, number);
CREATE TABLE IF NOT EXISTS attachments (
    invoice_id INTEGER PRIMARY KEY REFERENCES invoices(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    content BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def connect():
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def transaction():
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def init_db():
    conn = connect()
    try:
        conn.executescript(SCHEMA)
    finally:
        conn.close()
    migrate_config()


def migrate_config():
    """One-off upgrades to a stored config. Payment terms became a list in
    settings; when that happens, sales invoices switch to "Before Dispatch"."""
    with transaction() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key='config'").fetchone()
        if not row:
            return
        stored = json.loads(row["value"])
        if "payment_terms" in (stored.get("global") or {}):
            return
        cfg = merge_config(stored)
        cfg["types"]["sales"]["defaults"]["terms"] = "Before Dispatch"
        save_config(cfg, conn)


def now():
    return datetime.now().isoformat(timespec="seconds")


def load_config(conn=None):
    own = conn is None
    conn = conn or connect()
    try:
        row = conn.execute("SELECT value FROM settings WHERE key='config'").fetchone()
        return merge_config(json.loads(row["value"]) if row else None)
    finally:
        if own:
            conn.close()


def save_config(cfg, conn=None):
    own = conn is None
    conn = conn or connect()
    try:
        conn.execute(
            "INSERT INTO settings(key, value) VALUES('config', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (json.dumps(cfg),),
        )
    finally:
        if own:
            conn.close()


def row_to_invoice(row):
    inv = dict(row)
    inv["data"] = json.loads(inv["data"])
    inv["profile"] = json.loads(inv["profile"])
    inv["tags"] = json.loads(inv["tags"])
    return inv


def get_invoice(inv_id):
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM invoices WHERE id=?", (inv_id,)).fetchone()
        return row_to_invoice(row) if row else None
    finally:
        conn.close()


def get_attachment(inv_id):
    conn = connect()
    try:
        return conn.execute("SELECT filename, content FROM attachments WHERE invoice_id=?",
                            (inv_id,)).fetchone()
    finally:
        conn.close()
