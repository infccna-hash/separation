"""SQLite storage for jobs, rows, keyword rules; JSON files for reference and settings."""
import json
import sqlite3
import threading
from pathlib import Path

from .reference_default import default_reference

BASE = Path(__file__).resolve().parent.parent
DATA = BASE / "data"
UPLOADS = DATA / "uploads"
EXPORTS = DATA / "exports"
for d in (DATA, UPLOADS, EXPORTS):
    d.mkdir(parents=True, exist_ok=True)

DB_PATH = DATA / "app.db"
REF_PATH = DATA / "reference.json"
SETTINGS_PATH = DATA / "settings.json"

_lock = threading.RLock()

DEFAULT_SETTINGS = {
    "deepseek_api_key": "",
    "deepseek_model": "deepseek-flash",
    "deepseek_base_url": "https://api.deepseek.com",
    "ai_batch_size": 40,
    "ai_auto_accept": 90,
    "google_api_key": "",
    "geo_provider": "nominatim",
    "geo_max_km": 45,
    "geo_auto_accept": False,
    "addr_max": 50,           # address item of the WinDev application
    "ville_max": 15,          # city item of the WinDev application
}

ROW_COLS = [
    "job_id", "idx", "data", "code_raw", "address",
    "code_norm", "code_kind", "det_code", "det_method", "det_score", "det_candidates", "det_keyword",
    "status", "final_code", "final_wilaya", "confidence", "needs_review", "decided_by",
    "ai_code", "ai_conf", "ai_reason", "geo_lat", "geo_lng", "geo_code", "geo_label", "geo_dist", "note",
    "addr_norm", "hint_info", "decided_user", "hint_code", "hint_wilaya", "addr_edit", "addr_edit_user",
]


class _WriteConnection(sqlite3.Connection):
    """Takes the write lock when the block starts (BEGIN IMMEDIATE).

    A transaction that reads first and writes later cannot be upgraded once another user has written in
    between: SQLite then answers "database is locked" at once instead of waiting. Starting the write
    transaction up front makes concurrent verifiers queue for a few milliseconds instead of failing."""

    def __enter__(self):
        self.execute("BEGIN IMMEDIATE")
        return self


def _open(factory=sqlite3.Connection):
    con = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30, factory=factory)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    # WAL + NORMAL: no disk flush on every small commit (the slow part on Windows / network disks);
    # the database stays consistent, a power cut can only lose the last second of work.
    con.execute("PRAGMA synchronous=NORMAL")
    con.execute("PRAGMA temp_store=MEMORY")
    return con


def connect():
    """Connection for reading (or for a single write statement)."""
    return _open()


def wconnect():
    """Connection for a block that reads then writes: use as `with wconnect() as con:`."""
    return _open(_WriteConnection)


def init_db():
    with _lock, connect() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS jobs(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT, filename TEXT, path TEXT, ext TEXT, encoding TEXT, sheet TEXT,
            language_driver INTEGER DEFAULT 0,
            columns TEXT, fields TEXT, sheets TEXT,
            code_col TEXT, addr_cols TEXT, id_col TEXT,
            row_count INTEGER DEFAULT 0, analyzed INTEGER DEFAULT 0,
            created TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS rows(
            job_id INTEGER, idx INTEGER, data TEXT, code_raw TEXT, address TEXT,
            code_norm TEXT, code_kind TEXT, det_code TEXT, det_method TEXT, det_score INTEGER,
            det_candidates TEXT, det_keyword TEXT,
            status TEXT, final_code TEXT, final_wilaya TEXT, confidence INTEGER,
            needs_review INTEGER, decided_by TEXT,
            ai_code TEXT, ai_conf INTEGER, ai_reason TEXT,
            geo_lat REAL, geo_lng REAL, geo_code TEXT, geo_label TEXT, geo_dist REAL,
            note TEXT,
            PRIMARY KEY(job_id, idx)
        );
        CREATE INDEX IF NOT EXISTS rows_status ON rows(job_id, status);
        CREATE TABLE IF NOT EXISTS keywords(
            id INTEGER PRIMARY KEY AUTOINCREMENT, keyword TEXT UNIQUE, code TEXT, note TEXT,
            created TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS geocache(query TEXT PRIMARY KEY, result TEXT);
        """)
        # migrations for databases created by earlier versions
        for table, col, typ in (("rows", "addr_norm", "TEXT"), ("rows", "hint_info", "TEXT"),
                                ("rows", "decided_user", "TEXT"), ("rows", "decided_at", "TEXT"),
                                ("rows", "hint_code", "TEXT"), ("rows", "hint_wilaya", "TEXT"),
                                ("rows", "addr_edit", "TEXT"), ("rows", "addr_edit_user", "TEXT"),
                                ("rows", "claimed_by", "TEXT"), ("rows", "claimed_at", "REAL"),
                                ("jobs", "hint_cols", "TEXT"), ("jobs", "hint_stats", "TEXT"),
                                ("jobs", "verify_open", "INTEGER DEFAULT 0"),
                                ("rows", "qc_pending", "INTEGER DEFAULT 0"),
                                ("jobs", "qc_rate", "REAL DEFAULT 0.1")):
            have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
            if col not in have:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
        con.execute("CREATE INDEX IF NOT EXISTS rows_addr ON rows(job_id, addr_norm)")
        # the review queue: records to verify, grouped by identical address
        con.execute("CREATE INDEX IF NOT EXISTS rows_review ON rows(job_id, needs_review, addr_norm)")
        con.execute("CREATE INDEX IF NOT EXISTS rows_qc ON rows(job_id, qc_pending)")
        # everything the summary screen counts, readable without touching the (wide) records
        con.execute("CREATE INDEX IF NOT EXISTS rows_summary ON rows(job_id, needs_review, status, final_wilaya,"
                    " final_code, decided_by, ai_code, geo_code)")


# ------------------------------------------------------------ JSON files
def load_reference():
    if REF_PATH.exists():
        ref = json.loads(REF_PATH.read_text(encoding="utf-8"))
        if _fill_defaults(ref):
            save_reference(ref)
        return ref
    ref = default_reference()
    save_reference(ref)
    return ref


def _fill_defaults(ref):
    """Add values introduced in newer versions (new codes, daïras) where the user left them empty."""
    d = default_reference()
    by = {c["code"]: c for c in d["communes"]}
    changed = False
    for c in ref.get("communes", []):
        dc = by.get(c.get("code"))
        if not dc:
            continue
        for k in ("new_code", "daira", "ville"):
            if not c.get(k) and dc.get(k):
                c[k] = dc[k]
                changed = True
    wc = ref.setdefault("wilaya_codes", {})
    for k, v in d["wilaya_codes"].items():
        if not wc.get(k) and v:
            wc[k] = v
            changed = True
    return changed


def save_reference(ref):
    with _lock:
        REF_PATH.write_text(json.dumps(ref, ensure_ascii=False, indent=2), encoding="utf-8")


def load_settings():
    s = dict(DEFAULT_SETTINGS)
    if SETTINGS_PATH.exists():
        s.update(json.loads(SETTINGS_PATH.read_text(encoding="utf-8")))
    return s


def save_settings(s):
    with _lock:
        SETTINGS_PATH.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")


# ------------------------------------------------------------ helpers
def get_job(job_id):
    with connect() as con:
        r = con.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not r:
        return None
    j = dict(r)
    for k in ("columns", "fields", "sheets", "addr_cols", "hint_cols"):
        j[k] = json.loads(j[k]) if j.get(k) else ([] if k != "fields" else None)
    j["hint_stats"] = json.loads(j["hint_stats"]) if j.get("hint_stats") else {}
    return j


def list_keywords():
    with connect() as con:
        return [dict(r) for r in con.execute("SELECT * FROM keywords ORDER BY keyword")]


def row_to_dict(r):
    d = dict(r)
    d["data"] = json.loads(d["data"]) if d.get("data") else {}
    d["det_candidates"] = json.loads(d["det_candidates"]) if d.get("det_candidates") else []
    d["needs_review"] = bool(d.get("needs_review"))
    return d
