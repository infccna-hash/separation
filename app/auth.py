"""Accounts, sessions and roles.

Two modes:
- local  (default, laptop): no login, everyone is admin. The app only listens on 127.0.0.1.
- server (SEPARATION_MODE=server): login required. Roles:
    admin  — everything (import, analysis, keywords, settings, export, users)
    verif  — only the verification screen (/verifier.html and /api/v/*)
"""
import hashlib
import hmac
import json
import os
import secrets
import time

from .storage import DATA, connect, wconnect

MODE = os.environ.get("SEPARATION_MODE", "local").strip().lower()
SERVER = MODE == "server"
HTTPS = os.environ.get("SEPARATION_HTTPS", "0") == "1"
SESSION_HOURS = float(os.environ.get("SEPARATION_SESSION_HOURS", "12"))
COOKIE = "sep_session"

LOCAL_ADMIN = {"id": 0, "username": "local", "display": "Administrateur (local)", "role": "admin", "communes": []}

_ITER = 200_000
_attempts = {}   # ip -> [timestamps of failed logins]


def init_auth():
    with connect() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS users(
            id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL, display TEXT,
            role TEXT NOT NULL DEFAULT 'verif', pw TEXT NOT NULL, communes TEXT DEFAULT '[]',
            active INTEGER DEFAULT 1, created TEXT DEFAULT CURRENT_TIMESTAMP, last_login TEXT
        );
        CREATE TABLE IF NOT EXISTS sessions(
            token TEXT PRIMARY KEY, user_id INTEGER, expires REAL, ip TEXT
        );
        CREATE TABLE IF NOT EXISTS audit(
            id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER, idx INTEGER, user TEXT, action TEXT,
            code TEXT, wilaya TEXT, prev_code TEXT, prev_wilaya TEXT, prev_status TEXT,
            at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS audit_job ON audit(job_id, user);
        CREATE TABLE IF NOT EXISTS skips(job_id INTEGER, idx INTEGER, user TEXT, PRIMARY KEY(job_id, idx, user));
        CREATE TABLE IF NOT EXISTS qc_checks(
            id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER, idx INTEGER,
            first_user TEXT, first_code TEXT, first_wilaya TEXT,
            second_user TEXT, second_code TEXT, second_wilaya TEXT,
            agree_wilaya INTEGER, agree_commune INTEGER, at TEXT DEFAULT CURRENT_TIMESTAMP,
            arbiter TEXT, arb_code TEXT, arb_wilaya TEXT, arb_at TEXT
        );
        CREATE INDEX IF NOT EXISTS qc_job ON qc_checks(job_id, idx);
        """)
        # quality data on every decision (added after the first server version)
        have = {r[1] for r in con.execute("PRAGMA table_info(audit)")}
        for col, typ in (("secs", "REAL"), ("prev_user", "TEXT"), ("sig_code", "TEXT"), ("sig_addr", "TEXT"),
                         ("sig_ai", "TEXT"), ("sig_hint_w", "TEXT"), ("addr", "TEXT")):
            if col not in have:
                con.execute(f"ALTER TABLE audit ADD COLUMN {col} {typ}")
        if SERVER and not con.execute("SELECT 1 FROM users WHERE role='admin' AND active=1").fetchone():
            pw = os.environ.get("SEPARATION_ADMIN_PASSWORD") or secrets.token_urlsafe(10)
            con.execute("INSERT OR IGNORE INTO users(username, display, role, pw) VALUES('admin','Administrateur','admin',?)",
                        (hash_password(pw),))
            if not os.environ.get("SEPARATION_ADMIN_PASSWORD"):
                (DATA / "admin_password.txt").write_text(
                    f"Compte administrateur : admin\nMot de passe initial : {pw}\n"
                    "Changez-le après la première connexion, puis supprimez ce fichier.\n", encoding="utf-8")
                print(f"\n*** Compte admin créé. Mot de passe initial : {pw}  (aussi dans data/admin_password.txt)\n")


def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, _ITER)
    return f"pbkdf2${_ITER}${salt.hex()}${dk.hex()}"


def check_password(pw: str, stored: str) -> bool:
    try:
        _, it, salt, dk = stored.split("$")
        got = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), int(it))
        return hmac.compare_digest(got.hex(), dk)
    except Exception:  # noqa: BLE001
        return False


def _user_row(r):
    if not r:
        return None
    u = dict(r)
    u.pop("pw", None)
    u["communes"] = json.loads(u.get("communes") or "[]")
    return u


def too_many_attempts(ip):
    now = time.time()
    lst = [t for t in _attempts.get(ip, []) if now - t < 600]
    _attempts[ip] = lst
    return len(lst) >= 8


def login(username, password, ip):
    if too_many_attempts(ip):
        return None, "Trop de tentatives. Réessayez dans 10 minutes."
    with wconnect() as con:
        r = con.execute("SELECT * FROM users WHERE username=? AND active=1", (username.strip().lower(),)).fetchone()
        if not r or not check_password(password, r["pw"]):
            _attempts.setdefault(ip, []).append(time.time())
            return None, "Identifiant ou mot de passe incorrect."
        token = secrets.token_urlsafe(32)
        con.execute("DELETE FROM sessions WHERE expires<?", (time.time(),))
        con.execute("INSERT INTO sessions(token, user_id, expires, ip) VALUES(?,?,?,?)",
                    (token, r["id"], time.time() + SESSION_HOURS * 3600, ip))
        con.execute("UPDATE users SET last_login=CURRENT_TIMESTAMP WHERE id=?", (r["id"],))
    _attempts.pop(ip, None)
    return token, None


def logout(token):
    with connect() as con:
        con.execute("DELETE FROM sessions WHERE token=?", (token,))


def user_from_token(token):
    if not SERVER:
        return LOCAL_ADMIN
    if not token:
        return None
    with connect() as con:
        r = con.execute("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id"
                        " WHERE s.token=? AND s.expires>? AND u.active=1", (token, time.time())).fetchone()
    return _user_row(r)


def list_users():
    with connect() as con:
        return [_user_row(r) for r in con.execute("SELECT * FROM users ORDER BY role, username")]


def save_user(data, user_id=None):
    username = (data.get("username") or "").strip().lower()
    role = data.get("role", "verif")
    if role not in ("admin", "verif"):
        raise ValueError("Rôle invalide.")
    communes = [str(c) for c in data.get("communes") or []]
    with connect() as con:
        if user_id is None:
            if not username or not username.replace(".", "").replace("_", "").replace("-", "").isalnum():
                raise ValueError("Identifiant invalide (lettres, chiffres, . _ -).")
            pw = data.get("password") or ""
            if len(pw) < 8:
                raise ValueError("Mot de passe : 8 caractères minimum.")
            con.execute("INSERT INTO users(username, display, role, pw, communes) VALUES(?,?,?,?,?)",
                        (username, data.get("display") or username, role, hash_password(pw), json.dumps(communes)))
        else:
            con.execute("UPDATE users SET display=?, role=?, communes=?, active=? WHERE id=?",
                        (data.get("display") or username, role, json.dumps(communes),
                         1 if data.get("active", True) else 0, user_id))
            if data.get("password"):
                if len(data["password"]) < 8:
                    raise ValueError("Mot de passe : 8 caractères minimum.")
                con.execute("UPDATE users SET pw=? WHERE id=?", (hash_password(data["password"]), user_id))
                con.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            if not data.get("active", True):
                con.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))


def audit(con, job_id, idx, user, action, code="", wilaya="", prev=None, secs=None, addr=None):
    """Log one action. `prev` = the row as it was: its decision and the evidence shown to the user."""
    prev = prev or {}
    sig_addr = prev.get("det_code") if (prev.get("det_score") or 0) >= 55 else ""
    con.execute("INSERT INTO audit(job_id, idx, user, action, code, wilaya, prev_code, prev_wilaya, prev_status,"
                " secs, prev_user, sig_code, sig_addr, sig_ai, sig_hint_w, addr) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (job_id, idx, user, action, code, wilaya, prev.get("final_code"), prev.get("final_wilaya"),
                 prev.get("status"), secs, prev.get("decided_user") or "", prev.get("code_norm") or "",
                 sig_addr or "", prev.get("ai_code") or "", prev.get("hint_wilaya") or "", addr))
