"""How the application is running inside — what the administrator sees on the « Système » page.

Kept in memory (lost at restart, nothing personal): timings of every request, requests in progress,
who was active in the last minutes, timings measured by the browsers, calls to outside services.
Kept in the database (survive a restart): errors with their technical trace, history of long tasks.
"""
import collections
import hashlib
import os
import platform
import re
import shutil
import sqlite3
import sys
import threading
import time
import traceback
from datetime import datetime

import httpx

from .storage import BASE, DATA, DB_PATH, EXPORTS, UPLOADS, connect

STARTED = time.time()
_lock = threading.Lock()

REQS = collections.deque(maxlen=30000)      # (t, method, route, status, ms, user)
SLOW = collections.deque(maxlen=40)         # slowest recent requests (> SLOW_MS)
SLOW_MS = 1000
ACTIVE = {}                                 # id -> (t0, method, route, user)
SEEN = {}                                   # user -> {"t", "ip", "where", "n"}
RUM = {}                                    # user -> deque of (t, total_ms, server_ms) measured in the browser
EXT = {}                                    # service -> stats of calls to DeepSeek / Google / OpenStreetMap
_seq = [0]


def init():
    with connect() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS errors(
            id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, kind TEXT, place TEXT, user TEXT,
            message TEXT, trace TEXT
        );
        CREATE TABLE IF NOT EXISTS task_log(
            id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER, kind TEXT, started TEXT, ended TEXT,
            secs REAL, state TEXT, total INTEGER, done INTEGER, message TEXT
        );
        """)


# ------------------------------------------------------------------ requests
_ID = re.compile(r"/\d+(?=/|$)")


def route_of(path):
    if path.startswith("/api/download/"):
        return "/api/download/{id}/…"
    if not path.startswith("/api/"):
        return "pages et fichiers" if path != "/" else "/"
    return _ID.sub("/{id}", path)


def begin(method, path, user):
    with _lock:
        _seq[0] += 1
        rid = _seq[0]
        ACTIVE[rid] = (time.time(), method, route_of(path), user)
    return rid


def end(rid, status, ip="", where=""):
    with _lock:
        t0, method, route, user = ACTIVE.pop(rid, (time.time(), "?", "?", ""))
        ms = (time.time() - t0) * 1000
        REQS.append((t0, method, route, status, ms, user))
        if ms > SLOW_MS and route != "pages et fichiers":
            SLOW.append((t0, method, route, status, round(ms), user))
        if user and status not in (401,):
            s = SEEN.setdefault(user, {"n": 0})
            s.update(t=time.time(), ip=ip, n=s["n"] + 1)
            if where:
                s["where"] = where
    return ms


def browser_timing(user, samples):
    """Timings measured in the browser: total time of each request, and the server's share of it."""
    d = RUM.setdefault(user, collections.deque(maxlen=400))
    now = time.time()
    for s in samples[:200]:
        try:
            total, server = float(s[0]), float(s[1])
        except (TypeError, ValueError, IndexError):
            continue
        if 0 <= total < 120000 and 0 <= server < 120000:
            d.append((now, total, min(server, total)))


# ------------------------------------------------------------------ errors and tasks
_SECRET = re.compile(r"(key|token|api_key|password)=([^&\s'\"]+)", re.I)


def _clean(text):
    return _SECRET.sub(r"\1=***", str(text or ""))


def record_error(kind, place, user, exc):
    tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    try:
        with connect() as con:
            con.execute("INSERT INTO errors(at, kind, place, user, message, trace) VALUES(?,?,?,?,?,?)",
                        (datetime.now().isoformat(timespec="seconds"), kind, place, user or "",
                         _clean(f"{type(exc).__name__}: {exc}")[:500], _clean(tb)[-6000:]))
            con.execute("DELETE FROM errors WHERE id <= (SELECT MAX(id) FROM errors) - 500")
    except sqlite3.Error:
        pass


def task_started(job_id, kind):
    with connect() as con:
        return con.execute("INSERT INTO task_log(job_id, kind, started, state) VALUES(?,?,?, 'running')",
                           (job_id, kind, datetime.now().isoformat(timespec="seconds"))).lastrowid


def task_ended(tid, prog, secs):
    try:
        with connect() as con:
            con.execute("UPDATE task_log SET ended=?, secs=?, state=?, total=?, done=?, message=? WHERE id=?",
                        (datetime.now().isoformat(timespec="seconds"), round(secs, 1), prog.get("state"),
                         prog.get("total"), prog.get("done"), _clean(prog.get("message"))[:300], tid))
            con.execute("DELETE FROM task_log WHERE id <= (SELECT MAX(id) FROM task_log) - 300")
    except sqlite3.Error:
        pass


# ------------------------------------------------------------------ outside services
SERVICES = (("deepseek", "DeepSeek (IA)"), ("nominatim", "OpenStreetMap"), ("openstreetmap", "OpenStreetMap"),
            ("googleapis", "Google Maps"))


def _service(url):
    host = httpx.URL(str(url)).host or "?"
    return next((name for k, name in SERVICES if k in host), host)


class TimedHttpx:
    """Stands in for the httpx module inside ai_deepseek / geo_google: same calls, timed and counted."""

    def __getattr__(self, name):
        return getattr(httpx, name)

    def _call(self, fn, url, **kw):
        name = _service(url)
        t0 = time.time()
        st = EXT.setdefault(name, {"calls": 0, "errors": 0, "ms": collections.deque(maxlen=300),
                                   "codes": {}, "last": None, "last_error": None, "last_error_at": None})
        try:
            r = fn(url, **kw)
        except Exception as e:
            st["calls"] += 1
            st["errors"] += 1
            st["last"] = time.time()
            st["last_error"], st["last_error_at"] = _clean(f"{type(e).__name__}: {e}")[:300], time.time()
            raise
        st["calls"] += 1
        st["last"] = time.time()
        st["ms"].append((time.time() - t0) * 1000)
        st["codes"][r.status_code] = st["codes"].get(r.status_code, 0) + 1
        if r.status_code >= 400:
            st["errors"] += 1
            st["last_error"], st["last_error_at"] = _clean(f"HTTP {r.status_code} {r.text[:200]}"), time.time()
        return r

    def get(self, url, **kw):
        return self._call(httpx.get, url, **kw)

    def post(self, url, **kw):
        return self._call(httpx.post, url, **kw)


# ------------------------------------------------------------------ figures
def _pct(xs, p):
    if not xs:
        return None
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))])


def _size(p):
    try:
        return p.stat().st_size
    except OSError:
        return 0


def _dir_size(d):
    n = 0
    for root, _, files in os.walk(d):
        for f in files:
            try:
                n += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return n


def _rss():
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) * 1024
    except OSError:
        pass
    try:      # Windows
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("a", ctypes.c_size_t), ("b", ctypes.c_size_t), ("c", ctypes.c_size_t),
                        ("d", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t), ("e", ctypes.c_size_t)]
        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        if ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.windll.kernel32.GetCurrentProcess(),
                                                    ctypes.byref(pmc), pmc.cb):
            return pmc.WorkingSetSize
    except Exception:  # noqa: BLE001
        pass
    return None


def code_version():
    """Commit if the folder is a git clone; otherwise a fingerprint of the code files (same on two
    installs = same code) and the date of the newest file."""
    out = {"commit": None, "fingerprint": None, "date": None}
    head = BASE / ".git" / "HEAD"
    try:
        ref = head.read_text().strip()
        if ref.startswith("ref:"):
            p = BASE / ".git" / ref.split(" ", 1)[1]
            if p.exists():
                out["commit"] = p.read_text().strip()[:7]
            else:
                packed = (BASE / ".git" / "packed-refs").read_text()
                m = re.search(r"^([0-9a-f]{40}) " + re.escape(ref.split(" ", 1)[1]) + "$", packed, re.M)
                out["commit"] = m.group(1)[:7] if m else None
        else:
            out["commit"] = ref[:7]
    except OSError:
        pass
    h = hashlib.sha1()
    newest = 0
    for folder in ("app", "static"):
        for p in sorted((BASE / folder).rglob("*")):
            if p.is_file() and p.suffix in (".py", ".js", ".html", ".css") and "vendor" not in p.parts:
                h.update(p.name.encode())
                h.update(p.read_bytes())
                newest = max(newest, p.stat().st_mtime)
    out["fingerprint"] = h.hexdigest()[:10]
    out["date"] = datetime.fromtimestamp(newest).isoformat(timespec="minutes") if newest else None
    return out


_VERSION = None


def version():
    global _VERSION
    if _VERSION is None:
        _VERSION = code_version()
    return _VERSION


def requests_view(window=3600):
    now = time.time()
    with _lock:
        recent = [r for r in REQS if r[0] >= now - window]
        active = [{"route": a[2], "method": a[1], "user": a[3], "secs": round(now - a[0], 1)} for a in ACTIVE.values()]
        slow = [{"at": datetime.fromtimestamp(s[0]).isoformat(timespec="seconds"), "method": s[1], "route": s[2],
                 "status": s[3], "ms": s[4], "user": s[5]} for s in list(SLOW)[::-1][:15]]
    by = {}
    for t, method, route, status, ms, user in recent:
        k = (method, route)
        x = by.setdefault(k, {"method": method, "route": route, "n": 0, "err": 0, "denied": 0, "client": 0, "ms": []})
        x["n"] += 1
        x["ms"].append(ms)
        if status >= 500:
            x["err"] += 1
        elif status in (401, 403):
            x["denied"] += 1
        elif status >= 400:
            x["client"] += 1
    routes = []
    for x in by.values():
        ms = x.pop("ms")
        x.update(p50=_pct(ms, 50), p95=_pct(ms, 95), max=round(max(ms)), total_s=round(sum(ms) / 1000, 1))
        routes.append(x)
    routes.sort(key=lambda x: -x["total_s"])
    # requests per minute, last hour
    per_min = [0] * 60
    err_min = [0] * 60
    for t, _, route, status, _, _ in recent:
        k = int((now - t) // 60)
        if 0 <= k < 60:
            per_min[59 - k] += 1
            if status >= 500:
                err_min[59 - k] += 1
    api = [r for r in recent if r[2].startswith("/api/")]
    return {
        "window_min": window // 60, "count": len(recent), "api_count": len(api),
        "api_p50": _pct([r[4] for r in api], 50), "api_p95": _pct([r[4] for r in api], 95),
        "errors_5xx": sum(1 for r in recent if r[3] >= 500), "denied": sum(1 for r in recent if r[3] in (401, 403)),
        "routes": routes[:40], "slow": slow, "active": active, "per_min": per_min, "err_min": err_min,
    }


def people_view(users_by_name):
    now = time.time()
    out = []
    for u, s in SEEN.items():
        if now - s.get("t", 0) > 900:
            continue
        rum = [x for x in RUM.get(u, ()) if now - x[0] < 3600]
        tot = [x[1] for x in rum]
        net = [x[1] - x[2] for x in rum]
        out.append({"user": u, "display": (users_by_name.get(u) or {}).get("display") or u,
                    "role": (users_by_name.get(u) or {}).get("role") or ("admin" if u == "local" else ""),
                    "ago": round(now - s["t"]), "ip": s.get("ip", ""), "where": s.get("where", ""), "requests": s["n"],
                    "rum_n": len(rum), "total_p50": _pct(tot, 50), "total_p95": _pct(tot, 95),
                    "net_p50": _pct(net, 50), "net_p95": _pct(net, 95)})
    out.sort(key=lambda x: x["ago"])
    return out


def external_view():
    out = []
    for name, st in EXT.items():
        ms = list(st["ms"])
        out.append({"service": name, "calls": st["calls"], "errors": st["errors"], "p50": _pct(ms, 50), "p95": _pct(ms, 95),
                    "codes": st["codes"], "last": datetime.fromtimestamp(st["last"]).isoformat(timespec="seconds") if st["last"] else None,
                    "last_error": st["last_error"],
                    "last_error_at": datetime.fromtimestamp(st["last_error_at"]).isoformat(timespec="seconds") if st["last_error_at"] else None})
    return out


def storage_view():
    with connect() as con:
        pragma = {k: con.execute(f"PRAGMA {k}").fetchone()[0]
                  for k in ("page_count", "page_size", "freelist_count", "journal_mode", "synchronous")}
        tables = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                  for t in ("jobs", "rows", "keywords", "audit", "qc_checks", "sessions", "users", "geocache", "errors", "task_log")
                  if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()}
        index_n = con.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='index'").fetchone()[0]
    du = shutil.disk_usage(DATA)
    db = _size(DB_PATH)
    return {
        "data_dir": str(DATA), "db_bytes": db, "wal_bytes": _size(DB_PATH.with_name(DB_PATH.name + "-wal")),
        "uploads_bytes": _dir_size(UPLOADS), "exports_bytes": _dir_size(EXPORTS),
        "disk_free": du.free, "disk_total": du.total,
        "free_pages_pct": round(100 * pragma["freelist_count"] / max(1, pragma["page_count"]), 1),
        "journal_mode": pragma["journal_mode"], "synchronous": {0: "OFF", 1: "NORMAL", 2: "FULL", 3: "EXTRA"}.get(pragma["synchronous"]),
        "tables": tables, "indexes": index_n, "sqlite": sqlite3.sqlite_version,
    }


def process_view(mode, workers=1):
    try:
        load = [round(x, 2) for x in os.getloadavg()]
    except (AttributeError, OSError):
        load = None
    return {
        "mode": mode, "python": platform.python_version(), "platform": platform.platform(terse=True),
        "docker": os.path.exists("/.dockerenv"), "pid": os.getpid(), "started": datetime.fromtimestamp(STARTED).isoformat(timespec="seconds"),
        "uptime_s": round(time.time() - STARTED), "threads": threading.active_count(), "rss": _rss(),
        "cpus": os.cpu_count(), "load": load, "version": version(), "executable": sys.executable,
    }


def disk_probe():
    """Write speed of the disk holding the data: small transactions like a verifier's decisions."""
    p = DATA / "_probe.db"
    out = {}
    try:
        for mode in ("FULL", "NORMAL"):
            con = sqlite3.connect(p, timeout=5, isolation_level=None)
            con.execute("PRAGMA journal_mode=WAL")
            con.execute(f"PRAGMA synchronous={mode}")
            con.execute("CREATE TABLE IF NOT EXISTS t(x)")
            ts = []
            for i in range(30):
                t0 = time.perf_counter()
                con.execute("BEGIN IMMEDIATE")
                con.execute("INSERT INTO t VALUES(?)", (i,))
                con.execute("COMMIT")
                ts.append((time.perf_counter() - t0) * 1000)
            con.close()
            out[mode.lower()] = {"p50": round(sorted(ts)[15], 2), "max": round(max(ts), 1)}
        # read speed of the database file itself
        t0 = time.perf_counter()
        n = 0
        with open(DB_PATH, "rb") as f:
            while n < 64 * 1024 * 1024:
                b = f.read(1024 * 1024)
                if not b:
                    break
                n += len(b)
        out["read_mb_s"] = round(n / 1048576 / max(1e-6, time.perf_counter() - t0))
    finally:
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(str(p) + suffix)
            except OSError:
                pass
    slow = out["full"]["p50"] > 15
    out["verdict"] = ("Disque lent pour une base de données : chaque enregistrement attend le disque. "
                      "Si l'application tourne dans Docker sous Windows avec ./data partagé depuis Windows, "
                      "placez data dans un volume Docker ou lancez l'application sans Docker.") if slow else \
        "Disque rapide : le disque n'est pas la cause d'une lenteur."
    out["slow"] = slow
    return out


def optimize(vacuum=False):
    t0 = time.time()
    con = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
    try:
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        con.execute("ANALYZE")
        con.execute("PRAGMA optimize")
        if vacuum:
            con.execute("VACUUM")
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        con.close()
    return round(time.time() - t0, 1)
