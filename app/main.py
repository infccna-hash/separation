"""Séparation Laghouat / Aflou — local web app (FastAPI)."""
import json
import random
import re
import shutil
import threading
import time
import traceback
import zipfile
from datetime import datetime
from pathlib import Path

from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware

from . import ai_deepseek, auth, geo_google, monitor, windev
from .address import AddressFitter, villes_from_data
from .io_files import read_table, write_dbf, write_excel
from .matcher import (CODE_SEUL, CONFIRME, CONFLIT, HORS_WILAYA, INCONNU, MEME_WILAYA, ADRESSE_SEULE, Matcher,
                      apply_hints, frequent_unknown_terms, hint_value, learn_hints, learn_terms)
from .normalize import norm_code, norm_phrase
from .reference_default import AFLOU, LAGHOUAT, default_reference
from .storage import (BASE, DATA as DATA_DIR, EXPORTS, ROW_COLS, UPLOADS, connect, get_job, init_db, list_keywords, load_reference,
                      load_settings, row_to_dict, save_reference, save_settings, wconnect)

app = FastAPI(title="Séparation Laghouat / Aflou", docs_url=None, redoc_url=None, openapi_url=None)
init_db()
auth.init_auth()
app.add_middleware(GZipMiddleware, minimum_size=1024)   # JSON lists and scripts travel 5-8x smaller on the network
monitor.init()
# calls to DeepSeek / Google / OpenStreetMap are timed and counted for the Système page
ai_deepseek.httpx = monitor.TimedHttpx()
geo_google.httpx = monitor.TimedHttpx()

# what a verifier may call; everything else under /api is admin-only
VERIF_OK = (("GET", "/api/me"), ("POST", "/api/logout"), ("GET", "/api/reference"))


@app.middleware("http")
async def access_control(request: Request, call_next):
    path = request.url.path
    request.state.user = auth.LOCAL_ADMIN
    ip = request.client.host if request.client else ""
    rid = monitor.begin(request.method, path, "")
    resp = None
    try:
        if auth.SERVER and path.startswith("/api/") and path != "/api/login":
            user = auth.user_from_token(request.cookies.get(auth.COOKIE))
            if not user:
                resp = JSONResponse({"detail": "Connexion requise."}, status_code=401)
            elif user["role"] != "admin" and not (path.startswith("/api/v/") or (request.method, path) in VERIF_OK):
                resp = JSONResponse({"detail": "Accès réservé à l'administrateur."}, status_code=403)
            else:
                request.state.user = user
        known = path.startswith("/api/") and (not auth.SERVER or request.state.user is not auth.LOCAL_ADMIN)
        monitor.ACTIVE[rid] = monitor.ACTIVE[rid][:3] + (request.state.user["username"] if known else "",)
        if resp is None:
            resp = await call_next(request)
    except Exception as e:  # noqa: BLE001
        # answered here (not re-raised): the browser's connection stays usable and the error is kept for Système
        traceback.print_exc()
        monitor.record_error("requête", f"{request.method} {monitor.route_of(path)}", request.state.user["username"], e)
        resp = JSONResponse({"detail": f"Erreur interne : {e}"}, status_code=500)
    where = "" if path == "/api/v/rum" else "vérification" if path.startswith("/api/v/") else \
        ("administration" if path.startswith("/api/") else "")
    ms = monitor.end(rid, resp.status_code, ip, where)
    resp.headers["Server-Timing"] = f"app;dur={ms:.1f}"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "same-origin"
    if path.startswith("/vendor/"):
        resp.headers["Cache-Control"] = "public, max-age=604800"     # Leaflet, fonts: do not ask again for a week
    return resp


def who(request):
    return request.state.user["username"]


# ------------------------------------------------------------------ accounts
@app.post("/api/login")
def api_login(request: Request, payload: dict = Body(...)):
    if not auth.SERVER:
        return {"ok": True, "user": auth.LOCAL_ADMIN}
    ip = request.client.host if request.client else "?"
    token, err = auth.login(payload.get("username", ""), payload.get("password", ""), ip)
    if not token:
        raise HTTPException(401, err)
    user = auth.user_from_token(token)
    resp = JSONResponse({"ok": True, "user": user})
    resp.set_cookie(auth.COOKIE, token, httponly=True, samesite="strict", secure=auth.HTTPS,
                    max_age=int(auth.SESSION_HOURS * 3600))
    return resp


@app.post("/api/logout")
def api_logout(request: Request):
    auth.logout(request.cookies.get(auth.COOKIE))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE)
    return resp


@app.get("/api/me")
def api_me(request: Request):
    return {"user": request.state.user, "server": auth.SERVER}


@app.get("/api/users")
def users_list():
    return auth.list_users()


@app.post("/api/users")
def users_create(payload: dict = Body(...)):
    try:
        auth.save_user(payload)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e).replace("UNIQUE constraint failed: users.username", "Identifiant déjà utilisé."))
    return {"ok": True}


@app.put("/api/users/{uid}")
def users_update(uid: int, request: Request, payload: dict = Body(...)):
    if uid == request.state.user.get("id") and (payload.get("role") != "admin" or not payload.get("active", True)):
        raise HTTPException(400, "Vous ne pouvez pas retirer vos propres droits d'administrateur.")
    try:
        auth.save_user(payload, uid)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}

TASKS = {}          # job_id -> progress dict
_task_lock = threading.Lock()


_matcher_cache = {"key": None, "m": None}


def matcher():
    """The matching engine, rebuilt only when the reference or the keywords change."""
    from .storage import REF_PATH
    with connect() as con:
        kw = tuple(con.execute("SELECT COUNT(*), COALESCE(MAX(id),0), COALESCE(SUM(LENGTH(keyword)+LENGTH(code)),0)"
                               " FROM keywords").fetchone())
    key = (REF_PATH.stat().st_mtime_ns if REF_PATH.exists() else 0, kw)
    if _matcher_cache["key"] != key:
        _matcher_cache["m"] = Matcher(load_reference(), list_keywords())
        _matcher_cache["key"] = key
    return _matcher_cache["m"]


def start_task(job_id, kind, fn, *args):
    with _task_lock:
        t = TASKS.get(job_id)
        if t and t["state"] == "running":
            raise HTTPException(409, f"Une tâche est déjà en cours ({t['kind']}).")
        TASKS[job_id] = {"kind": kind, "state": "running", "done": 0, "total": 0, "message": "", "started": datetime.now().isoformat()}

    tid = monitor.task_started(job_id, kind)

    def run():
        t0 = time.time()
        try:
            fn(job_id, TASKS[job_id], *args)
            TASKS[job_id]["state"] = "done"
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            TASKS[job_id]["state"] = "error"
            TASKS[job_id]["message"] = str(e)
            monitor.record_error("tâche", f"{kind} · fichier {job_id}", "", e)
        finally:
            monitor.task_ended(tid, TASKS[job_id], time.time() - t0)

    threading.Thread(target=run, daemon=True).start()
    return TASKS[job_id]


# ------------------------------------------------------------------ guessing columns
CODE_NAME = re.compile(r"(code|cod|cde).*(com|cne)|^(com|cne|commune|code_?c|codcom|cod_com|c_com)", re.I)
HINT_NAME = re.compile(r"bureau|poste|code_?post|postal|payeur|agence|agency|ccp|banque|bank|guichet|centre_?pai|bp_|^bp$|مكتب|بريد", re.I)
# a birthplace (LIEUNAIS, LIEU_NAISS…) is not where the pensioner lives: never read it as an address
NOT_ADDR_NAME = re.compile(r"nais|birth|ميلاد|ازدياد|مولد", re.I)
STREET_NAME = re.compile(r"adr|addr|adress|domic|resid|rue|عنوان|سكن", re.I)
CITY_NAME = re.compile(r"ville|commune|localit|city|بلدية|مدينة", re.I)
ADDR_NAME = re.compile(r"adr|addr|adress|address|domic|resid|lieu|عنوان|سكن|commune|localit|ville|quartier", re.I)


def guess_columns(columns, rows, m: Matcher):
    sample = rows[:1500]
    code_scores, addr_scores = {}, {}
    for col in columns:
        vals = [str(r.get(col, "")).strip() for r in sample]
        filled = [v for v in vals if v]
        if not filled:
            continue
        ok = sum(1 for v in filled if m.resolve_code(v)[1] == "ok")
        short_num = sum(1 for v in filled if re.fullmatch(r"\d{3,5}(\.0)?", v))
        code_scores[col] = ok / len(filled) + (0.3 if CODE_NAME.search(col) else 0) + 0.1 * short_num / len(filled)
        letters = sum(1 for v in filled if re.search(r"[A-Za-zء-ي]{3,}", v))
        if letters / len(filled) < 0.3:
            continue
        found = sum(1 for v in filled[:600] if m.detect(v)["code"])
        avg_len = sum(len(v) for v in filled) / len(filled)
        addr_scores[col] = found / min(len(filled), 600) + (0.4 if ADDR_NAME.search(col) else 0) + min(avg_len, 40) / 200
    code_col = max(code_scores, key=code_scores.get) if code_scores and max(code_scores.values()) > 0.3 else ""
    addr = sorted(((s, c) for c, s in addr_scores.items()
                   if c != code_col and s >= 0.35 and not HINT_NAME.search(c) and not NOT_ADDR_NAME.search(c)),
                  reverse=True)
    addr_cols = [c for _, c in addr[:3]]
    hint_cols = []
    for c in columns:
        if c in (code_col, *addr_cols) or not HINT_NAME.search(c):
            continue
        vals = {str(r.get(c, "")).strip() for r in sample}
        vals.discard("")
        dec = sum(1 for v in vals if re.fullmatch(r"-?\d+[.,]\d{2}", v))   # amounts (salaries…) are not hints
        if 1 < len(vals) <= 200 and dec < len(vals) / 2:
            hint_cols.append(c)
    hint_cols = hint_cols[:3]
    id_col = ""
    for col in columns:
        if re.search(r"^(id|num|matric|n_?pens|npens|nss|dossier|ident|code_?pens)", col, re.I) and col != code_col:
            id_col = col
            break
    return code_col, addr_cols, id_col, hint_cols


def job_summary(job):
    # one pass over a covering index (several GROUP BYs over the rows themselves took 3-6x longer)
    stats, wil, communes, by = {}, {}, {}, {}
    ai_pending = geo_pending = 0
    with connect() as con:
        for r in con.execute(
                "SELECT status, needs_review nr, COALESCE(final_wilaya,'') fw, COALESCE(final_code,'') fc,"
                " COALESCE(decided_by,'') db, (ai_code<>'' AND ai_code IS NOT NULL) ai,"
                " (geo_code<>'' AND geo_code IS NOT NULL) geo, COUNT(*) n"
                " FROM rows INDEXED BY rows_summary WHERE job_id=? GROUP BY 1,2,3,4,5,6,7", (job["id"],)):
            n = r["n"]
            stats[r["status"]] = stats.get(r["status"], 0) + n
            w = "A_VERIFIER" if r["nr"] == 1 or not r["fw"] else r["fw"]
            wil[w] = wil.get(w, 0) + n
            if r["nr"] == 0 and r["fc"]:
                communes[r["fc"]] = communes.get(r["fc"], 0) + n
            by[r["db"]] = by.get(r["db"], 0) + n
            if r["nr"] == 1:
                ai_pending += n if r["ai"] else 0
                geo_pending += n if r["geo"] else 0
    return {"status": stats, "wilaya": wil, "communes": [{"code": c, "n": communes[c]} for c in sorted(communes)],
            "decided_by": by, "ai_pending": ai_pending, "geo_pending": geo_pending}


def public_job(job):
    j = {k: v for k, v in job.items() if k != "path"}
    return j


# ------------------------------------------------------------------ upload / jobs
@app.post("/api/upload")
async def upload(file: UploadFile = File(...), encoding: str = Form("auto")):
    name = Path(file.filename or "fichier").name
    ext = Path(name).suffix.lower()
    if ext not in (".dbf", ".xlsx", ".xlsm", ".xls", ".csv", ".txt"):
        raise HTTPException(400, "Formats acceptés : DBF, XLSX, XLS, CSV.")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = UPLOADS / f"{stamp}_{re.sub(r'[^A-Za-z0-9._-]', '_', name)}"
    with dest.open("wb") as f:
        shutil.copyfileobj(file.file, f)
    # DBF memo files (.fpt/.dbt) are not needed for addresses; ignored if absent
    try:
        t = read_table(dest, encoding)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Lecture impossible : {e}")
    m = matcher()
    code_col, addr_cols, id_col, hint_cols = guess_columns(t["columns"], t["rows"], m)
    with connect() as con:
        cur = con.execute(
            "INSERT INTO jobs(name, filename, path, ext, encoding, sheet, language_driver, columns, fields, sheets,"
            " code_col, addr_cols, id_col, row_count, hint_cols) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (Path(name).stem, name, str(dest), ext, t["encoding"], t.get("sheet", ""), t.get("language_driver", 0),
             json.dumps(t["columns"], ensure_ascii=False), json.dumps(t["fields"]) if t["fields"] else None,
             json.dumps(t["sheets"], ensure_ascii=False), code_col, json.dumps(addr_cols, ensure_ascii=False),
             id_col, len(t["rows"]), json.dumps(hint_cols, ensure_ascii=False)))
        job_id = cur.lastrowid
    job = get_job(job_id)
    return {"job": public_job(job), "preview": t["rows"][:15]}


@app.post("/api/jobs/{job_id}/reload")
def reload_file(job_id: int, payload: dict = Body(...)):
    job = _job(job_id)
    enc = payload.get("encoding") or job["encoding"]
    sheet = payload.get("sheet") or job.get("sheet")
    t = read_table(job["path"], enc, sheet)
    m = matcher()
    code_col, addr_cols, id_col, hint_cols = guess_columns(t["columns"], t["rows"], m)
    with connect() as con:
        con.execute("UPDATE jobs SET encoding=?, sheet=?, columns=?, code_col=?, addr_cols=?, id_col=?, row_count=?,"
                    " hint_cols=? WHERE id=?", (t["encoding"], t.get("sheet", ""),
                                                json.dumps(t["columns"], ensure_ascii=False), code_col,
                                                json.dumps(addr_cols, ensure_ascii=False), id_col, len(t["rows"]),
                                                json.dumps(hint_cols, ensure_ascii=False), job_id))
    return {"job": public_job(get_job(job_id)), "preview": t["rows"][:15]}


@app.get("/api/jobs/{job_id}/preview")
def preview(job_id: int):
    job = _job(job_id)
    t = read_table(job["path"], job["encoding"], job.get("sheet") or None)
    return {"job": public_job(job), "preview": t["rows"][:15]}


@app.get("/api/jobs")
def jobs():
    with connect() as con:
        out = [dict(r) for r in con.execute(
            "SELECT id, name, filename, ext, row_count, analyzed, created FROM jobs ORDER BY id DESC")]
    return out


def _job(job_id):
    job = get_job(job_id)
    if not job:
        raise HTTPException(404, "Fichier introuvable.")
    return job


@app.get("/api/jobs/{job_id}")
def job_detail(job_id: int):
    job = _job(job_id)
    return {"job": public_job(job), "summary": job_summary(job) if job["analyzed"] else None,
            "task": TASKS.get(job_id)}


@app.delete("/api/jobs/{job_id}")
def job_delete(job_id: int):
    job = _job(job_id)
    with connect() as con:
        con.execute("DELETE FROM rows WHERE job_id=?", (job_id,))
        con.execute("DELETE FROM jobs WHERE id=?", (job_id,))
    try:
        Path(job["path"]).unlink(missing_ok=True)
    except OSError:
        pass
    shutil.rmtree(EXPORTS / str(job_id), ignore_errors=True)
    return {"ok": True}


@app.get("/api/jobs/{job_id}/task")
def task(job_id: int):
    return TASKS.get(job_id) or {"state": "idle"}


# ------------------------------------------------------------------ analysis
def _addr_of(row, addr_cols):
    parts = [str(row.get(c, "")).strip() for c in addr_cols]
    return " , ".join(p for p in parts if p)


def run_analysis(job_id, prog, code_col, addr_cols, id_col, hint_cols):
    job = get_job(job_id)
    t = read_table(job["path"], job["encoding"], job.get("sheet") or None)
    rows = t["rows"]
    prog["total"] = len(rows) * 2
    m = matcher()

    # pass 1: code + address
    recs = []
    for i, r in enumerate(rows):
        addr = _addr_of(r, addr_cols)
        code_raw = str(r.get(code_col, "")).strip() if code_col else ""
        c = m.classify(code_raw, addr)
        c.update(idx=i, row=r, code_raw=code_raw, address=addr, addr_norm=norm_phrase(addr), hint_info="",
                 hint_code="", hint_wilaya="",
                 hints={h: hint_value(r.get(h, "")) for h in hint_cols})
        recs.append(c)
        if i % 2000 == 0:
            prog["done"] = i

    # pass 2: learn hint columns from the confirmed records, then use them
    learned = learn_hints(recs, hint_cols, m) if hint_cols else {}
    stats = {h: len(v) for h, v in learned.items()}
    if learned:
        prog["message"] = "indices appris : " + ", ".join(f"{h} ({n} valeurs)" for h, n in stats.items())
        for c in recs:
            apply_hints(c, learned, m)

    with wconnect() as con:
        kept = {r["idx"]: dict(r) for r in con.execute(
            "SELECT idx, final_code, final_wilaya, decided_by, ai_code, ai_conf, ai_reason, geo_lat, geo_lng,"
            " geo_code, geo_label, geo_dist, note, decided_user, addr_edit, addr_edit_user FROM rows WHERE job_id=?",
            (job_id,))}
        con.execute("DELETE FROM rows WHERE job_id=?", (job_id,))
        batch = []
        for c in recs:
            i = c["idx"]
            rec = {
                "job_id": job_id, "idx": i, "data": json.dumps(c["row"], ensure_ascii=False),
                "code_raw": c["code_raw"], "address": c["address"],
                "code_norm": c["code_norm"], "code_kind": c["code_kind"], "det_code": c["det_code"],
                "det_method": c["det_method"], "det_score": c["det_score"],
                "det_candidates": json.dumps(c["det_candidates"]), "det_keyword": c["det_keyword"],
                "status": c["status"], "final_code": c["final_code"], "final_wilaya": c["final_wilaya"],
                "confidence": c["confidence"], "needs_review": int(c["needs_review"]), "decided_by": "AUTO",
                "ai_code": "", "ai_conf": None, "ai_reason": "", "geo_lat": None, "geo_lng": None,
                "geo_code": "", "geo_label": "", "geo_dist": None, "note": "",
                "addr_norm": c["addr_norm"], "hint_info": c["hint_info"], "decided_user": "",
                "hint_code": c["hint_code"], "hint_wilaya": c["hint_wilaya"], "addr_edit": None, "addr_edit_user": None,
            }
            k = kept.get(i)
            if k:
                for f in ("ai_code", "ai_conf", "ai_reason", "geo_lat", "geo_lng", "geo_code", "geo_label",
                          "geo_dist", "note", "addr_edit", "addr_edit_user"):
                    rec[f] = k[f] if k[f] is not None else rec[f]
                if k["decided_by"] in ("MANUEL", "IA", "GEO"):
                    rec.update(final_code=k["final_code"], final_wilaya=k["final_wilaya"],
                               decided_by=k["decided_by"], needs_review=0, decided_user=k["decided_user"] or "")
            batch.append(tuple(rec[col] for col in ROW_COLS))
            if len(batch) >= 2000:
                _insert(con, batch)
                batch = []
                prog["done"] = len(rows) + i
        if batch:
            _insert(con, batch)
        prog["done"] = prog["total"]
        con.execute("UPDATE jobs SET code_col=?, addr_cols=?, id_col=?, hint_cols=?, hint_stats=?, analyzed=1,"
                    " row_count=? WHERE id=?",
                    (code_col, json.dumps(addr_cols, ensure_ascii=False), id_col,
                     json.dumps(hint_cols, ensure_ascii=False),
                     json.dumps({h: {"count": len(v), "values": sorted(
                         ({"value": k, **x} for k, x in v.items()), key=lambda z: -z["support"])[:60]}
                         for h, v in learned.items()}, ensure_ascii=False),
                     len(rows), job_id))


def _insert(con, batch):
    con.executemany(f"INSERT INTO rows({','.join(ROW_COLS)}) VALUES({','.join('?' * len(ROW_COLS))})", batch)


@app.post("/api/jobs/{job_id}/analyze")
def analyze(job_id: int, payload: dict = Body(...)):
    job = _job(job_id)
    code_col = payload.get("code_col", job["code_col"]) or ""
    addr_cols = payload.get("addr_cols", job["addr_cols"]) or []
    id_col = payload.get("id_col", job["id_col"]) or ""
    hint_cols = payload.get("hint_cols", job.get("hint_cols") or []) or []
    if not code_col and not addr_cols:
        raise HTTPException(400, "Choisissez au moins la colonne code commune ou une colonne adresse.")
    hint_cols = [h for h in hint_cols if h not in (code_col, id_col, *addr_cols)]
    for c in [code_col, id_col, *addr_cols, *hint_cols]:
        if c and c not in job["columns"]:
            raise HTTPException(400, f"Colonne inconnue : {c}")
    return start_task(job_id, "analyse", run_analysis, code_col, addr_cols, id_col, hint_cols)


# ------------------------------------------------------------------ rows / review
FILTERS = {
    "review": "needs_review=1",
    "aflou": "needs_review=0 AND final_wilaya='AFLOU'",
    "laghouat": "needs_review=0 AND final_wilaya='LAGHOUAT'",
    "autre": "needs_review=0 AND final_wilaya='AUTRE'",
    "ai": "needs_review=1 AND ai_code<>'' AND ai_code IS NOT NULL",
    "geo": "needs_review=1 AND geo_code<>'' AND geo_code IS NOT NULL",
    "manual": "decided_by IN ('MANUEL','IA','GEO')",
    "desaccord": "needs_review=1 AND note LIKE 'Désaccord%'",
    "all": "1=1",
}


# records still to verify per identical address, computed once per request (was one count per record)
GROUPS = ("WITH g AS (SELECT addr_norm an, COUNT(*) c FROM rows"
          " WHERE job_id=? AND needs_review=1 AND addr_norm<>'' GROUP BY addr_norm)")


@app.get("/api/jobs/{job_id}/rows")
def rows(job_id: int, view: str = "review", status: str = "", commune: str = "", q: str = "",
         page: int = 1, size: int = 50, sort: str = "idx"):
    _job(job_id)
    where = ["job_id=?", FILTERS.get(view, "1=1")]
    args = [job_id]
    if status:
        where.append("status=?")
        args.append(status)
    if commune:
        where.append("(final_code=? OR code_norm=? OR det_code=?)")
        args += [commune] * 3
    if q:
        where.append("(address LIKE ? OR code_raw LIKE ? OR data LIKE ?)")
        args += [f"%{q}%"] * 3
    size = max(10, min(500, size))
    w = " AND ".join(where)
    order = "same_count DESC, addr_norm, idx" if sort == "group" else "idx"
    with connect() as con:
        total = con.execute(f"SELECT COUNT(*) FROM rows WHERE {w}", args).fetchone()[0]
        items = [row_to_dict(r) for r in con.execute(
            f"{GROUPS} SELECT rows.*, COALESCE(g.c, 0) AS same_count FROM rows LEFT JOIN g ON g.an=rows.addr_norm"
            f" WHERE {w} ORDER BY {order} LIMIT ? OFFSET ?",
            [job_id] + args + [size, (page - 1) * size])]
    return {"total": total, "page": page, "size": size, "items": items, "addr_max": _addr_max()}


@app.post("/api/jobs/{job_id}/decide")
def decide(job_id: int, request: Request, payload: dict = Body(...)):
    _job(job_id)
    idxs = [int(i) for i in payload.get("idxs", [])]
    code = (payload.get("code") or "").strip()
    if payload.get("same_address") and idxs and code != "RESET":
        # one decision for every undecided record whose address reads the same
        with connect() as con:
            q = ",".join("?" * len(idxs))
            norms = [r[0] for r in con.execute(
                f"SELECT DISTINCT addr_norm FROM rows WHERE job_id=? AND idx IN ({q}) AND addr_norm<>''",
                [job_id, *idxs])]
            if norms:
                qn = ",".join("?" * len(norms))
                extra = [r[0] for r in con.execute(
                    f"SELECT idx FROM rows WHERE job_id=? AND needs_review=1 AND addr_norm IN ({qn})",
                    [job_id, *norms])]
                idxs = sorted(set(idxs) | set(extra))
    note = payload.get("note")
    ref = load_reference()
    by_code = {c["code"]: c for c in ref["communes"]}
    if code == "AUTRE":
        wil = "AUTRE"
        code = ""
    elif code == "RESET":
        with connect() as con:
            con.executemany("UPDATE rows SET decided_by='AUTO', needs_review=CASE WHEN status IN ('CONFLIT','INCONNU')"
                            " THEN 1 ELSE needs_review END WHERE job_id=? AND idx=?", [(job_id, i) for i in idxs])
        return {"updated": len(idxs)}
    elif code in by_code:
        wil = by_code[code]["wilaya"]
    else:
        raise HTTPException(400, "Commune inconnue.")
    with wconnect() as con:
        for i in idxs:
            prev = con.execute("SELECT * FROM rows WHERE job_id=? AND idx=?", (job_id, i)).fetchone()
            con.execute("UPDATE rows SET final_code=?, final_wilaya=?, decided_by='MANUEL', needs_review=0,"
                        " confidence=100, note=COALESCE(?, note), decided_user=?, decided_at=CURRENT_TIMESTAMP,"
                        " qc_pending=0 WHERE job_id=? AND idx=?", (code, wil, note, who(request), job_id, i))
            auth.audit(con, job_id, i, who(request), "decide", code, wil, dict(prev) if prev else None)
            con.execute("UPDATE qc_checks SET arbiter=?, arb_code=?, arb_wilaya=?, arb_at=CURRENT_TIMESTAMP"
                        " WHERE job_id=? AND idx=? AND agree_wilaya=0 AND arbiter IS NULL",
                        (who(request), code, wil, job_id, i))
    return {"updated": len(idxs)}


@app.post("/api/jobs/{job_id}/address")
def set_address(job_id: int, request: Request, payload: dict = Body(...)):
    _job(job_id)
    idx = int(payload.get("idx", -1))
    raw = payload.get("address")
    new_addr = _clean_edit(raw, _addr_max()) if raw not in (None, "") else None
    with connect() as con:
        n = con.execute("UPDATE rows SET addr_edit=?, addr_edit_user=? WHERE job_id=? AND idx=?",
                        (new_addr, who(request) if new_addr else None, job_id, idx)).rowcount
        if n:
            auth.audit(con, job_id, idx, who(request), "address", addr=new_addr or "")
    if not n:
        raise HTTPException(404, "Ligne introuvable.")
    return {"ok": True, "address": new_addr}


@app.post("/api/jobs/{job_id}/accept")
def accept(job_id: int, payload: dict = Body(...)):
    """Bulk-accept suggestions: source = ai | geo | code | address."""
    _job(job_id)
    source = payload.get("source")
    min_conf = int(payload.get("min_conf", 80))
    ref = load_reference()
    wil = {c["code"]: c["wilaya"] for c in ref["communes"]}
    n = 0
    with wconnect() as con:
        if source == "ai":
            rs = con.execute("SELECT idx, ai_code c FROM rows WHERE job_id=? AND needs_review=1 AND ai_code<>''"
                             " AND ai_conf>=?", (job_id, min_conf)).fetchall()
            tag = "IA"
        elif source == "geo":
            rs = con.execute("SELECT idx, geo_code c FROM rows WHERE job_id=? AND needs_review=1 AND geo_code<>''",
                             (job_id,)).fetchall()
            tag = "GEO"
        elif source == "code":
            rs = con.execute("SELECT idx, code_norm c FROM rows WHERE job_id=? AND needs_review=1 AND code_norm<>''",
                             (job_id,)).fetchall()
            tag = "MANUEL"
        elif source == "address":
            rs = con.execute("SELECT idx, det_code c FROM rows WHERE job_id=? AND needs_review=1 AND det_code<>''"
                             " AND det_score>=?", (job_id, min_conf)).fetchall()
            tag = "MANUEL"
        else:
            raise HTTPException(400, "Source inconnue.")
        for r in rs:
            if r["c"] in wil:
                con.execute("UPDATE rows SET final_code=?, final_wilaya=?, decided_by=?, needs_review=0"
                            " WHERE job_id=? AND idx=?", (r["c"], wil[r["c"]], tag, job_id, r["idx"]))
                n += 1
    return {"updated": n}


# ------------------------------------------------------------------ AI
def run_ai(job_id, prog, scope, limit):
    s = load_settings()
    ref = load_reference()
    kws = list_keywords()
    cond = {"review": "needs_review=1 AND (ai_code IS NULL OR ai_code='') AND (ai_conf IS NULL)",
            "review_all": "needs_review=1"}[scope]
    with connect() as con:
        rs = [dict(r) for r in con.execute(
            f"SELECT idx, code_raw, address FROM rows WHERE job_id=? AND {cond} AND address<>'' ORDER BY idx LIMIT ?",
            (job_id, limit))]
    groups = {}
    for r in rs:
        groups.setdefault((norm_phrase(r["address"]), norm_code(r["code_raw"])), []).append(r)
    uniq = list(groups.values())
    prog["total"] = len(rs)
    prog["message"] = f"{len(uniq)} adresses distinctes pour {len(rs)} lignes"
    bs = max(5, min(80, int(s.get("ai_batch_size") or 40)))
    auto = int(s.get("ai_auto_accept") or 101)
    wil = {c["code"]: c["wilaya"] for c in ref["communes"]}
    done = 0
    for k in range(0, len(uniq), bs):
        chunk = uniq[k:k + bs]
        items = [{"i": g[0]["idx"], "code_saisi": g[0]["code_raw"], "adresse": g[0]["address"][:300]} for g in chunk]
        res = ai_deepseek.classify_batch(s, ref, kws, items)
        with wconnect() as con:
            for g in chunk:
                a_ = res.get(g[0]["idx"]) or {"code": "", "conf": 0, "reason": "pas de réponse"}
                for r in g:
                    con.execute("UPDATE rows SET ai_code=?, ai_conf=?, ai_reason=? WHERE job_id=? AND idx=?",
                                (a_["code"], a_["conf"], a_["reason"], job_id, r["idx"]))
                    if a_["code"] and a_["conf"] >= auto:
                        con.execute("UPDATE rows SET final_code=?, final_wilaya=?, decided_by='IA', needs_review=0"
                                    " WHERE job_id=? AND idx=? AND decided_by NOT IN ('MANUEL')",
                                    (a_["code"], wil[a_["code"]], job_id, r["idx"]))
                done += len(g)
        prog["done"] = done


@app.post("/api/jobs/{job_id}/ai")
def ai(job_id: int, payload: dict = Body(default={})):
    _job(job_id)
    if not load_settings().get("deepseek_api_key"):
        raise HTTPException(400, "Ajoutez d'abord votre clé DeepSeek dans Paramètres.")
    scope = payload.get("scope", "review")
    if scope not in ("review", "review_all"):
        scope = "review"
    limit = int(payload.get("limit", 2000))
    return start_task(job_id, "ia", run_ai, scope, limit)


# ------------------------------------------------------------------ geocoding (Nominatim / Google Maps)
def _geo_provider(s=None):
    return ((s if s is not None else load_settings()).get("geo_provider") or "nominatim")


def run_geo(job_id, prog, limit):
    s = load_settings()
    key = s.get("google_api_key")
    prov = _geo_provider(s)
    ref = load_reference()
    if any(c.get("lat") is None for c in ref["communes"]):
        prog["message"] = "Localisation des centres de communes…"
        geo_google.ensure_centroids(ref, key, provider=prov)
        save_reference(ref)
    m = Matcher(ref, list_keywords())
    with connect() as con:
        rs = [dict(r) for r in con.execute(
            "SELECT idx, address FROM rows WHERE job_id=? AND needs_review=1 AND geo_lat IS NULL AND address<>''"
            " ORDER BY idx LIMIT ?", (job_id, limit))]
    prog["total"] = len(rs)
    prog["message"] = ""
    wil = {c["code"]: c["wilaya"] for c in ref["communes"]}
    auto = bool(s.get("geo_auto_accept"))
    err_streak = 0
    for i, r in enumerate(rs):
        try:
            g = geo_google.locate(r["address"], ref, m, key, float(s.get("geo_max_km") or 45), provider=prov)
        except Exception as e:  # noqa: BLE001
            err_streak += 1
            with connect() as con:
                con.execute("UPDATE rows SET geo_code='', geo_label=? WHERE job_id=? AND idx=?",
                            ("erreur : " + str(e)[:160], job_id, r["idx"]))
            prog["done"] = i + 1
            if err_streak >= 3:
                raise RuntimeError("Géocodage interrompu : " + str(e)[:200])
            continue
        err_streak = 0
        with connect() as con:
            if g:
                con.execute("UPDATE rows SET geo_lat=?, geo_lng=?, geo_code=?, geo_label=?, geo_dist=? WHERE job_id=? AND idx=?",
                            (g["lat"], g["lng"], g["code"], f'{g["label"]} — {g["how"]}', g["dist"], job_id, r["idx"]))
                if auto and g["code"] and g["how"].startswith(("Google:", "OSM:")):
                    con.execute("UPDATE rows SET final_code=?, final_wilaya=?, decided_by='GEO', needs_review=0"
                                " WHERE job_id=? AND idx=? AND decided_by<>'MANUEL'",
                                (g["code"], wil[g["code"]], job_id, r["idx"]))
            else:
                con.execute("UPDATE rows SET geo_lat=0, geo_lng=0, geo_code='', geo_label='introuvable'"
                            " WHERE job_id=? AND idx=?", (job_id, r["idx"]))
        prog["done"] = i + 1


@app.post("/api/jobs/{job_id}/geo")
def geo(job_id: int, payload: dict = Body(default={})):
    _job(job_id)
    s = load_settings()
    if _geo_provider(s) == "google" and not s.get("google_api_key"):
        raise HTTPException(400, "Ajoutez d'abord votre clé Google Maps dans Paramètres.")
    return start_task(job_id, "geo", run_geo, int(payload.get("limit", 1000)))


@app.get("/api/jobs/{job_id}/map")
def map_points(job_id: int):
    with connect() as con:
        pts = [dict(r) for r in con.execute(
            "SELECT idx, address, geo_lat lat, geo_lng lng, geo_code, final_code, final_wilaya, needs_review"
            " FROM rows WHERE job_id=? AND geo_lat IS NOT NULL AND geo_lat<>0 LIMIT 5000", (job_id,))]
    ref = load_reference()
    return {"points": pts, "communes": [{k: c[k] for k in ("code", "name_fr", "wilaya", "lat", "lng")}
                                         for c in ref["communes"]]}


# ------------------------------------------------------------------ patterns / keywords
@app.get("/api/jobs/{job_id}/learn")
def learn(job_id: int, min_support: int = 3, min_purity: float = 0.9):
    _job(job_id)
    m = matcher()
    with connect() as con:
        rs = [(r["address"], r["final_code"], r["status"]) for r in con.execute(
            "SELECT address, final_code, status FROM rows WHERE job_id=? AND needs_review=0 AND"
            " (status='CONFIRME' OR decided_by='MANUEL')", (job_id,))]
        pending = [r["address"] for r in con.execute(
            "SELECT address FROM rows WHERE job_id=? AND needs_review=1", (job_id,))]
    sugg = learn_terms(rs, m, min_support=min_support, min_purity=min_purity)
    # how many rows to review each suggestion would solve
    from .normalize import norm_phrase
    pend_norm = [" " + norm_phrase(a) + " " for a in pending]
    for s in sugg:
        t = " " + s["term"] + " "
        s["would_fix"] = sum(1 for p in pend_norm if t in p)
    sugg.sort(key=lambda s: (-s["would_fix"], -s["support"]))
    job = get_job(job_id)
    return {"suggestions": sugg[:150], "unknown": frequent_unknown_terms(pending, m, 40),
            "hints": job.get("hint_stats") or {}}


@app.get("/api/keywords")
def keywords_get():
    return list_keywords()


@app.post("/api/keywords")
def keywords_add(payload: dict = Body(...)):
    ref = load_reference()
    codes = {c["code"] for c in ref["communes"]}
    items = payload.get("items") or [payload]
    n = 0
    with connect() as con:
        for it in items:
            kw = (it.get("keyword") or "").strip()
            code = (it.get("code") or "").strip()
            if not kw or code not in codes:
                continue
            con.execute("INSERT INTO keywords(keyword, code, note) VALUES(?,?,?) ON CONFLICT(keyword) DO UPDATE"
                        " SET code=excluded.code, note=excluded.note", (kw, code, it.get("note", "")))
            n += 1
    return {"added": n}


@app.delete("/api/keywords")
def keywords_clear(learned_only: bool = True):
    with connect() as con:
        n = con.execute("DELETE FROM keywords WHERE note LIKE 'appris%'" if learned_only
                        else "DELETE FROM keywords").rowcount
    return {"deleted": n}


@app.delete("/api/keywords/{kid}")
def keywords_del(kid: int):
    with connect() as con:
        con.execute("DELETE FROM keywords WHERE id=?", (kid,))
    return {"ok": True}


@app.post("/api/test-address")
def test_address(payload: dict = Body(...)):
    m = matcher()
    r = m.classify(payload.get("code", ""), payload.get("address", ""))
    return r


# ------------------------------------------------------------------ reference & settings
@app.get("/api/reference")
def reference_get():
    return load_reference()


@app.put("/api/reference")
def reference_put(ref: dict = Body(...)):
    if not isinstance(ref.get("communes"), list) or not ref["communes"]:
        raise HTTPException(400, "Référentiel invalide.")
    for c in ref["communes"]:
        if c.get("wilaya") not in (AFLOU, LAGHOUAT):
            raise HTTPException(400, f"Wilaya invalide pour {c.get('code')}")
        c["code"] = norm_code(c["code"])
        c["ville"] = (c.get("ville") or "").strip()
        if len(c["ville"]) > 15:
            raise HTTPException(400, f"Ville trop longue pour {c['code']} : « {c['ville']} » ({len(c['ville'])} > 15 caractères).")
        c["variants"] = [v.strip() for v in c.get("variants", []) if v and v.strip()]
        c["alt_codes"] = [a.strip() for a in c.get("alt_codes", []) if a and a.strip()]
    save_reference(ref)
    return {"ok": True}


@app.post("/api/reference/reset")
def reference_reset():
    save_reference(default_reference())
    return {"ok": True}


@app.post("/api/reference/centroids")
def reference_centroids():
    s = load_settings()
    ref = load_reference()
    n = geo_google.ensure_centroids(ref, s.get("google_api_key"), force=True, provider=_geo_provider(s))
    save_reference(ref)
    return {"updated": n}


def _mask(k):
    return (k[:4] + "…" + k[-4:]) if k and len(k) > 10 else ("•••" if k else "")


@app.get("/api/settings")
def settings_get():
    s = load_settings()
    out = dict(s)
    out["deepseek_api_key"] = _mask(s["deepseek_api_key"])
    out["google_api_key"] = _mask(s["google_api_key"])
    out["has_deepseek"] = bool(s["deepseek_api_key"])
    out["has_google"] = bool(s["google_api_key"])
    return out


@app.put("/api/settings")
def settings_put(payload: dict = Body(...)):
    s = load_settings()
    for k in s:
        if k not in payload:
            continue
        v = payload[k]
        if k in ("deepseek_api_key", "google_api_key"):
            if v is None or "…" in str(v) or v == "•••":
                continue  # unchanged masked value
            v = str(v).strip()
        s[k] = v
    save_settings(s)
    return settings_get()


@app.post("/api/settings/test")
def settings_test(payload: dict = Body(...)):
    s = load_settings()
    which = payload.get("which")
    try:
        if which == "deepseek":
            r = ai_deepseek.test_connection(s)
            return {"ok": bool(r and r.get("code") == "0319"), "detail": r}
        if which == "google":
            prov = _geo_provider(s)
            g = geo_google.geocode("Aflou, Algérie", s.get("google_api_key"), provider=prov)
            return {"ok": bool(g), "detail": g, "provider": prov}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": str(e)}
    raise HTTPException(400, "?")


# ------------------------------------------------------------------ export
NEW_FIELDS = [("NV_WILAYA", 10), ("NV_CODE", 6), ("NV_COMMUN", 30), ("NV_CODOFF", 8), ("NV_DAIRA", 20),
              ("VERIF_PAR", 20),
              ("STATUT", 14), ("DECIDE_PAR", 8), ("CONFIANCE", 3)]


def _new_values(r, by_code, fix_code):
    c = by_code.get(r["final_code"])
    wil = "A_VERIFIER" if r["needs_review"] else (r["final_wilaya"] or "A_VERIFIER")
    return {
        "NV_WILAYA": wil,
        "NV_CODE": r["final_code"] or "",
        "NV_COMMUN": c["name_fr"] if c else "",
        "NV_CODOFF": (c.get("new_code") or "") if c else "",
        "NV_DAIRA": (c.get("daira") or "") if c else "",
        "VERIF_PAR": r.get("decided_user") or "",
        "STATUT": r["status"],
        "DECIDE_PAR": r["decided_by"] or "",
        "CONFIANCE": str(r["confidence"] if r["confidence"] is not None else ""),
    }


def run_export(job_id, prog, payload):
    job = get_job(job_id)
    fmt = payload.get("formats") or (["dbf", "xlsx"] if job["ext"] == ".dbf" else ["xlsx"])
    fix_code = bool(payload.get("fix_code"))
    ref = load_reference()
    by_code = {c["code"]: c for c in ref["communes"]}
    outdir = EXPORTS / str(job_id)
    shutil.rmtree(outdir, ignore_errors=True)
    outdir.mkdir(parents=True)

    prog["message"] = "lecture des décisions"
    with connect() as con:
        all_rows = [row_to_dict(r) for r in con.execute("SELECT * FROM rows WHERE job_id=? ORDER BY idx", (job_id,))]

    # address and city fitted to the WinDev application's field sizes
    wd_opts = payload.get("windev") or {}
    settings = load_settings()
    addr_len = max(10, min(254, int(wd_opts.get("address_len") or settings.get("addr_max") or 50)))
    ville_len = max(5, min(254, int(wd_opts.get("ville_len") or settings.get("ville_max") or 15)))
    cols = job["columns"]
    addr_src = wd_opts.get("address_field") if wd_opts.get("address_field") in cols else _addr_col(job)
    ville_src = wd_opts.get("ville_field") if wd_opts.get("ville_field") in cols else next(
        (c for c in cols if re.search(r"^(ville|localite|lib_?com|commune_?lib|nom_?com)", c, re.I)
         and c != job.get("code_col")), "")
    prog["message"] = "adresses et villes"
    m = matcher()
    fitter = AddressFitter(m, addr_len, bool(wd_opts.get("drop_commune")))
    from_data = villes_from_data(((r["final_code"], r["data"].get(ville_src, "")) for r in all_rows
                                  if r["status"] == "CONFIRME"), ville_src, m, ville_len)
    ville_of = {c["code"]: (from_data.get(c["code"]) or c.get("ville") or c["name_fr"].upper())[:ville_len]
                for c in ref["communes"]}
    fit_stats = {"changed": 0, "truncated": 0, "source": addr_src, "ville_source": ville_src,
                 "villes_from_data": len(from_data)}
    cut_rows = []
    for r in all_rows:
        src = str(r["data"].get(addr_src, "")) if addr_src else ""
        decided = r["final_code"] and not r["needs_review"]
        if r.get("addr_edit"):
            a, cut_ = r["addr_edit"][:addr_len], len(r["addr_edit"]) > addr_len
            info = {"changed": a != src.strip(), "truncated": cut_, "steps": ["saisie"]}
            fit_stats["edited"] = fit_stats.get("edited", 0) + 1
        elif decided:
            a, info = fitter.fit(src, r["final_code"])
        else:
            a, info = fitter.fit(src, "")
        r["nv_adresse"] = a
        r["nv_ville"] = ville_of.get(r["final_code"], "") if decided else ""
        fit_stats["changed"] += int(info["changed"])
        if info["truncated"]:
            fit_stats["truncated"] += 1
            cut_rows.append({"LIGNE": r["idx"] + 1,
                             "IDENTIFIANT": r["data"].get(job.get("id_col") or "", "") if job.get("id_col") else "",
                             "ADRESSE_ORIGINE": src, "ADRESSE_%d" % addr_len: a, "COMMUNE": r["nv_ville"]})

    groups = {"AFLOU": [], "LAGHOUAT": [], "A_VERIFIER": [], "AUTRE": []}
    code_col = job["code_col"]
    for r in all_rows:
        data = dict(r["data"])
        nv = _new_values(r, by_code, fix_code)
        nv["NV_ADRESSE"] = r["nv_adresse"]
        nv["NV_VILLE"] = r["nv_ville"]
        if fix_code and code_col and r["final_code"] and not r["needs_review"]:
            orig = str(data.get(code_col, "")).strip()
            newc = r["final_code"]
            if orig and len(re.sub(r"\D", "", orig)) == 3:
                newc = newc.lstrip("0") or newc
            data[code_col] = newc
        data.update(nv)
        data["_ADRESSE_LUE"] = r["address"]
        data["_SUGG_IA"] = f'{r["ai_code"]} ({r["ai_conf"]}%) {r["ai_reason"]}'.strip() if r.get("ai_code") else ""
        data["_SUGG_GEO"] = r["geo_code"] or ""
        groups[nv["NV_WILAYA"] if nv["NV_WILAYA"] in groups else "A_VERIFIER"].append(data)

    base = re.sub(r"[^A-Za-z0-9_-]", "_", job["name"])[:40] or "fichier"
    files = []
    orig_cols = job["columns"]
    new_fields = NEW_FIELDS[:5] + [("NV_ADRESSE", addr_len), ("NV_VILLE", ville_len)] + NEW_FIELDS[5:]
    new_names = [n for n, _ in new_fields]
    xl_cols = orig_cols + [c for c in new_names if c not in orig_cols] + ["_ADRESSE_LUE", "_SUGG_IA", "_SUGG_GEO"]
    text_cols = set(new_names) | ({code_col} if code_col else set())
    nonempty = [g for g, v in groups.items() if v]
    n_dbf = len(nonempty) if ("dbf" in fmt and job["fields"]) else 0
    n_xl = len(nonempty) if "xlsx" in fmt else 0
    # progress counted in rows written, over every file
    prog["total"] = (n_dbf + n_xl) and sum(len(groups[g]) for g in nonempty) * ((1 if n_dbf else 0) + (1 if n_xl else 0))
    prog["total"] = max(1, prog["total"]) + 3
    prog["done"] = 0

    if n_dbf:
        fields = list(job["fields"])
        existing = {f["name"].upper() for f in fields}
        for n, L in new_fields:
            if n not in existing:
                fields.append({"name": n, "type": "N" if n == "CONFIANCE" else "C", "length": L, "decimal": 0})
        for g in nonempty:
            prog["message"] = f"{base}_{g}.dbf"
            p = outdir / f"{base}_{g}.dbf"
            write_dbf(p, fields, groups[g], encoding=job["encoding"], language_driver=job.get("language_driver") or 0)
            files.append(p.name)
            prog["done"] += len(groups[g])

    if n_xl:
        for g in nonempty:
            prog["message"] = f"{base}_{g}.xlsx"
            start = prog["done"]
            p = outdir / f"{base}_{g}.xlsx"
            write_excel(p, [(g, xl_cols, groups[g], text_cols)],
                        progress=lambda k, start=start: prog.__setitem__("done", start + k))
            files.append(p.name)
            prog["done"] = start + len(groups[g])

    # corrections to report back to the source database: every decided record whose code changes
    prog["message"] = "fichier des corrections"
    id_col = job.get("id_col") or ""
    corr = []
    want_addr = bool((wd_opts.get("address_field") or "").strip())
    want_ville = bool((wd_opts.get("ville_field") or "").strip())
    for r in all_rows:
        if r["needs_review"] or not r["final_code"]:
            continue
        src_addr = str(r["data"].get(addr_src, "")).strip() if addr_src else ""
        src_ville = str(r["data"].get(ville_src, "")).strip() if ville_src else None
        code_changes = r["final_code"] != r["code_norm"]
        addr_changes = want_addr and r["nv_adresse"] != src_addr
        if r.get("addr_edit") and not want_addr:
            fit_stats["edits_not_sent"] = fit_stats.get("edits_not_sent", 0) + 1
        ville_changes = want_ville and (src_ville is None or r["nv_ville"] != src_ville)
        if not (code_changes or addr_changes or ville_changes):
            continue
        cc = by_code.get(r["final_code"], {})
        corr.append({
            "LIGNE": r["idx"] + 1, "IDENTIFIANT": r["data"].get(id_col, "") if id_col else "",
            "CODE_SAISI": r["code_raw"], "CODE_CORRIGE": r["final_code"], "NOUVEAU_CODE": cc.get("new_code", ""),
            "COMMUNE": cc.get("name_fr", ""), "WILAYA": r["final_wilaya"], "ADRESSE": r["address"],
            "STATUT": r["status"], "DECIDE_PAR": r["decided_by"], "INDICE": r.get("hint_info") or "",
            "NOUVELLE_ADRESSE": r["nv_adresse"], "VILLE": r["nv_ville"],
            "CHANGE": "+".join(x for x, y in (("code", code_changes), ("adresse", addr_changes),
                                              ("ville", ville_changes)) if y),
        })
    windev_info = None
    if corr:
        corr.sort(key=lambda x: (x["CODE_SAISI"], x["CODE_CORRIGE"], x["LIGNE"]))
        cp = outdir / f"{base}_CORRECTIONS.xlsx"
        cols = list(corr[0].keys())
        write_excel(cp, [("Corrections", cols, corr, {"IDENTIFIANT", "CODE_SAISI", "CODE_CORRIGE", "NOUVEAU_CODE"})])
        files.append(cp.name)
        # package for the WinDev application the data came from
        if wd_opts.get("enabled", True):
            wfiles, windev_info = windev.build(
                job, [{"key": x["IDENTIFIANT"], "old": x["CODE_SAISI"], "code": x["CODE_CORRIGE"],
                       "wilaya": x["WILAYA"], "address": x["NOUVELLE_ADRESSE"], "ville": x["VILLE"]}
                      for x in corr], ref, {**wd_opts, "address_len": addr_len, "ville_len": ville_len},
                outdir, base)
            files += wfiles
    prog["done"] += 1

    # summary workbook (counts only: the records are in the files above)
    prog["message"] = "rapport"
    summ = job_summary(job)
    sum_rows = []
    for g in ("AFLOU", "LAGHOUAT", "A_VERIFIER", "AUTRE"):
        sum_rows.append({"Rubrique": f"Wilaya {g}", "Nombre": len(groups[g])})
    for st, n in sorted(summ["status"].items()):
        sum_rows.append({"Rubrique": f"Statut {st}", "Nombre": n})
    for c in summ["communes"]:
        cc = by_code.get(c["code"], {})
        sum_rows.append({"Rubrique": f'Commune {c["code"]} {cc.get("name_fr", "")} ({cc.get("wilaya", "")})',
                         "Nombre": c["n"]})
    sum_rows.append({"Rubrique": "Codes à corriger dans l'application", "Nombre": len(corr)})
    sum_rows.append({"Rubrique": f"Adresses modifiées pour tenir en {addr_len} caractères", "Nombre": fit_stats["changed"]})
    sum_rows.append({"Rubrique": "Adresses coupées (à relire)", "Nombre": fit_stats["truncated"]})
    rp = outdir / f"{base}_RAPPORT.xlsx"
    sheets = [("Résumé", ["Rubrique", "Nombre"], sum_rows, set())]
    if cut_rows:
        sheets.append(("Adresses coupées", list(cut_rows[0].keys()), cut_rows, {"IDENTIFIANT"}))
    write_excel(rp, sheets)
    files.append(rp.name)
    prog["done"] += 1

    prog["message"] = "archive zip"
    zp = outdir / f"{base}_TOUT.zip"
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(outdir / f, f)
    files.append(zp.name)
    prog["done"] = prog["total"]
    prog["message"] = ""
    prog["result"] = {"files": files, "counts": {g: len(v) for g, v in groups.items()}, "corrections": len(corr),
                      "windev": windev_info, "fit": {**fit_stats, "address_len": addr_len, "ville_len": ville_len}}


@app.post("/api/jobs/{job_id}/export")
def export(job_id: int, payload: dict = Body(default={})):
    job = _job(job_id)
    if not job["analyzed"]:
        raise HTTPException(400, "Lancez d'abord l'analyse.")
    return start_task(job_id, "export", run_export, payload)


@app.get("/api/download/{job_id}/{name}")
def download(job_id: int, name: str):
    p = (EXPORTS / str(job_id) / Path(name).name)
    if not p.exists():
        raise HTTPException(404, "Fichier introuvable — relancez l'export.")
    return FileResponse(p, filename=p.name)


# ------------------------------------------------------------------ verification by several users
CLAIM_SECONDS = 600
NOT_DIS = " AND (note IS NULL OR note NOT LIKE 'Désaccord%')"


@app.post("/api/jobs/{job_id}/open")
def job_open(job_id: int, payload: dict = Body(...)):
    _job(job_id)
    with connect() as con:
        con.execute("UPDATE jobs SET verify_open=? WHERE id=?", (1 if payload.get("open") else 0, job_id))
    return {"ok": True}


@app.get("/api/jobs/{job_id}/progress")
def job_progress(job_id: int):
    _job(job_id)
    with connect() as con:
        per = [dict(r) for r in con.execute(
            "SELECT user, SUM(CASE WHEN action IN ('decide','decide_same','qc') THEN 1 WHEN action='undo' THEN -1 ELSE 0 END) n,"
            " MAX(at) last FROM audit WHERE job_id=? GROUP BY user ORDER BY n DESC", (job_id,))]
        left = con.execute("SELECT COUNT(*) FROM rows WHERE job_id=? AND needs_review=1", (job_id,)).fetchone()[0]
    return {"per_user": per, "remaining": left}


def _scope_sql(user):
    codes = user.get("communes") or []
    if not codes:
        return "", []
    q = ",".join("?" * len(codes))
    return (f" AND (code_norm IN ({q}) OR det_code IN ({q}) OR ai_code IN ({q}) OR geo_code IN ({q}))",
            codes * 4)


def _open_job(job_id):
    job = get_job(job_id)
    if not job or not job.get("verify_open"):
        raise HTTPException(404, "Ce fichier n'est pas ouvert à la vérification.")
    return job


@app.get("/api/v/jobs")
def v_jobs(request: Request):
    user = request.state.user
    sc, args = _scope_sql(user)
    out = []
    with connect() as con:
        for j in con.execute("SELECT id, name, row_count FROM jobs WHERE verify_open=1 ORDER BY id DESC"):
            left = con.execute(f"SELECT COUNT(*) FROM rows WHERE job_id=? AND needs_review=1{sc}{NOT_DIS}",
                               [j["id"], *args]).fetchone()[0]
            mine = con.execute("SELECT COALESCE(SUM(CASE WHEN action IN ('decide','decide_same','qc') THEN 1 WHEN action='undo' THEN -1"
                               " ELSE 0 END),0) FROM audit WHERE job_id=? AND user=?",
                               (j["id"], user["username"])).fetchone()[0]
            out.append({"id": j["id"], "name": j["name"], "remaining": left, "mine": mine})
    return out


def street_column(cols):
    """Among the address columns, the one holding the street address (not the city), whatever the order."""
    cols = [c for c in (cols or []) if c]
    return (next((c for c in cols if STREET_NAME.search(c)), None)
            or next((c for c in cols if not CITY_NAME.search(c)), None)
            or (cols[0] if cols else ""))


def _addr_col(job):
    """The address column that goes back to the application's address item."""
    return street_column(job.get("addr_cols"))


def _addr_max():
    return max(10, min(254, int(load_settings().get("addr_max") or 50)))


def _clean_edit(value, max_len):
    """A corrected address typed by a person: one line, no control characters, within the item size."""
    if value is None:
        return None
    v = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", str(value))).strip()
    if len(v) > max_len:
        raise HTTPException(400, f"Adresse trop longue : {len(v)} caractères (maximum {max_len}).")
    return v


def _v_item(r, id_col, addr_col="", fitter=None, addr_max=50):
    d = row_to_dict(r)
    app_addr = str(d["data"].get(addr_col, "")) if addr_col else d["address"]
    best = (d["det_candidates"][0][0] if d["det_candidates"] else "") or d["code_norm"] or ""
    suggest = d.get("addr_edit") if (d.get("addr_edit") and not d.get("needs_review")) else None
    if suggest is None:
        suggest = fitter.fit(app_addr, best)[0] if fitter else app_addr[:addr_max]
    return {
        "addr_app": app_addr, "addr_suggest": suggest, "addr_max": addr_max, "addr_col": addr_col,
        "idx": d["idx"], "ident": d["data"].get(id_col, "") if id_col else "", "code_raw": d["code_raw"],
        "code_norm": d["code_norm"], "address": d["address"], "status": d["status"], "candidates": d["det_candidates"],
        "keyword": d["det_keyword"], "hint": d.get("hint_info") or "",
        "hint_code": d.get("hint_code") or "", "hint_wilaya": d.get("hint_wilaya") or "",
        "ai_code": d["ai_code"], "ai_conf": d["ai_conf"], "ai_reason": d["ai_reason"],
        "geo_code": d["geo_code"], "geo_label": d["geo_label"], "same_count": d.get("same_count") or 1,
        "qc": bool(d.get("qc_pending")) and not d.get("needs_review"),
    }


@app.get("/api/v/jobs/{job_id}/next")
def v_next(job_id: int, request: Request, n: int = 5):
    job = _open_job(job_id)
    user = request.state.user
    me = user["username"]
    sc, args = _scope_sql(user)
    n = max(1, min(20, n))
    now = time.time()
    with connect() as con:
        # the next records nobody else is looking at (my own earlier claims are released below)
        rs = con.execute(
            f"{GROUPS} SELECT rows.*, COALESCE(g.c, 1) AS same_count FROM rows LEFT JOIN g ON g.an=rows.addr_norm"
            f" WHERE job_id=? AND needs_review=1{sc}{NOT_DIS}"
            " AND (claimed_by IS NULL OR claimed_by=? OR claimed_at<?)"
            " AND idx NOT IN (SELECT idx FROM skips WHERE job_id=? AND user=?)"
            " ORDER BY same_count DESC, addr_norm, idx LIMIT ?",
            [job_id, job_id, *args, me, now - CLAIM_SECONDS, job_id, me, n * 2]).fetchall()
        # blind double-check: decisions of colleagues drawn for control, never shown with their answer
        qc = con.execute(
            f"SELECT *, 1 AS same_count FROM rows WHERE job_id=? AND qc_pending=1 AND decided_user<>? AND decided_user<>''{sc}"
            " AND (claimed_by IS NULL OR claimed_by=? OR claimed_at<?)"
            " AND idx NOT IN (SELECT idx FROM skips WHERE job_id=? AND user=?)"
            " ORDER BY decided_at LIMIT ?",
            [job_id, me, *args, me, now - CLAIM_SECONDS, job_id, me, max(1, n // 4) if rs else n]).fetchall()
        left = con.execute(f"SELECT COUNT(*) FROM rows WHERE job_id=? AND needs_review=1{sc}{NOT_DIS}",
                           [job_id, *args]).fetchone()[0]
    items = [dict(r) for r in rs]
    qc_items = [dict(q) for q in qc]
    with wconnect() as con:
        # release my old claims, then claim; a record a colleague claimed a moment ago is left to him
        con.execute("UPDATE rows SET claimed_by=NULL WHERE job_id=? AND claimed_by=?", (job_id, me))
        got = []
        for r in items:
            if len(got) >= n - (min(len(qc_items), max(1, n // 4)) if items else 0):
                break
            if con.execute("UPDATE rows SET claimed_by=?, claimed_at=? WHERE job_id=? AND idx=? AND needs_review=1"
                           " AND (claimed_by IS NULL OR claimed_at<?)",
                           (me, now, job_id, r["idx"], now - CLAIM_SECONDS)).rowcount:
                got.append(r)
        got_qc = [q for q in qc_items if con.execute(
            "UPDATE rows SET claimed_by=?, claimed_at=? WHERE job_id=? AND idx=? AND (claimed_by IS NULL OR claimed_at<?)",
            (me, now, job_id, q["idx"], now - CLAIM_SECONDS)).rowcount]
    items = got
    for k, q in enumerate(got_qc):                      # spread them through the batch
        items.insert(min(len(items), 2 + k * 3), q)
    amax = _addr_max()
    fitter = AddressFitter(matcher(), amax)
    return {"items": [_v_item(r, job.get("id_col"), _addr_col(job), fitter, amax) for r in items],
            "remaining": left, "addr_max": amax}


@app.get("/api/v/detect")
def v_detect(text: str = ""):
    """Which commune a corrected address names — lets the verification screen update its proposals."""
    d = matcher().detect(text[:300])
    return {"code": d["code"], "score": d["score"], "candidates": d["candidates"]}


@app.post("/api/v/jobs/{job_id}/decide")
def v_decide(job_id: int, request: Request, payload: dict = Body(...)):
    _open_job(job_id)
    user = request.state.user
    me = user["username"]
    idx = int(payload.get("idx", -1))
    code = (payload.get("code") or "").strip()
    sc, args = _scope_sql(user)
    ref = load_reference()
    wil_of = {c["code"]: c["wilaya"] for c in ref["communes"]}
    with wconnect() as con:
        r = con.execute(f"SELECT * FROM rows WHERE job_id=? AND idx=? AND ((needs_review=1{NOT_DIS}) OR"
                        f" (qc_pending=1 AND decided_user<>? AND decided_user<>'')){sc}",
                        [job_id, idx, me, *args]).fetchone()
        if not r:
            raise HTTPException(409, "Ce dossier a déjà été traité.")
        secs = payload.get("secs")
        secs = round(min(float(secs), 600.0), 1) if isinstance(secs, (int, float)) and secs > 0 else None
        is_qc = bool(r["qc_pending"]) and not r["needs_review"]
        if code == "SKIP":
            con.execute("INSERT OR IGNORE INTO skips(job_id, idx, user) VALUES(?,?,?)", (job_id, idx, me))
            con.execute("UPDATE rows SET claimed_by=NULL WHERE job_id=? AND idx=?", (job_id, idx))
            auth.audit(con, job_id, idx, me, "skip")
            return {"updated": 0}
        if code == "AUTRE":
            fc, fw = "", "AUTRE"
        elif code in wil_of:
            fc, fw = code, wil_of[code]
        else:
            raise HTTPException(400, "Commune inconnue.")
        new_addr = _clean_edit(payload.get("address"), _addr_max())
        if is_qc:
            if new_addr and not r["addr_edit"]:          # a check may also fix the address; a first fix is kept
                con.execute("UPDATE rows SET addr_edit=?, addr_edit_user=? WHERE job_id=? AND idx=?",
                            (new_addr, me, job_id, idx))
            agree_w = int(fw == r["final_wilaya"])
            agree_c = int(fw == r["final_wilaya"] and fc == r["final_code"])
            con.execute("INSERT INTO qc_checks(job_id, idx, first_user, first_code, first_wilaya, second_user,"
                        " second_code, second_wilaya, agree_wilaya, agree_commune) VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (job_id, idx, r["decided_user"], r["final_code"], r["final_wilaya"], me, fc, fw, agree_w, agree_c))
            auth.audit(con, job_id, idx, me, "qc", fc, fw, dict(r), secs, new_addr)
            if agree_w:
                con.execute("UPDATE rows SET qc_pending=0, claimed_by=NULL WHERE job_id=? AND idx=?", (job_id, idx))
            else:
                # two verifiers disagree on the wilaya: the administrator settles it
                first = r["final_code"] or r["final_wilaya"]
                con.execute("UPDATE rows SET qc_pending=0, claimed_by=NULL, needs_review=1, decided_by='AUTO',"
                            " note=? WHERE job_id=? AND idx=?",
                            (f"Désaccord : {r['decided_user']} → {first} / {me} → {fc or fw}", job_id, idx))
            return {"updated": 1}
        qc_rate = float(get_job(job_id).get("qc_rate") or 0)
        targets = [r]
        if payload.get("same_address") and r["addr_norm"]:
            targets += con.execute(
                f"SELECT * FROM rows WHERE job_id=? AND needs_review=1 AND addr_norm=? AND idx<>?{sc}{NOT_DIS}"
                " AND (claimed_by IS NULL OR claimed_by=? OR claimed_at<?)",
                [job_id, r["addr_norm"], idx, *args, me, time.time() - CLAIM_SECONDS]).fetchall()
        for k, t in enumerate(targets):
            control = 1 if (k == 0 and random.random() < qc_rate) else 0
            con.execute("UPDATE rows SET final_code=?, final_wilaya=?, decided_by='MANUEL', needs_review=0,"
                        " confidence=100, decided_user=?, decided_at=CURRENT_TIMESTAMP, claimed_by=NULL, qc_pending=?"
                        " WHERE job_id=? AND idx=?", (fc, fw, me, control, job_id, t["idx"]))
            if new_addr:     # the same corrected address for every record that had the same address
                con.execute("UPDATE rows SET addr_edit=?, addr_edit_user=? WHERE job_id=? AND idx=?",
                            (new_addr, me, job_id, t["idx"]))
            auth.audit(con, job_id, t["idx"], me, "decide" if k == 0 else "decide_same", fc, fw, dict(t),
                       secs if k == 0 else None, new_addr)
    return {"updated": len(targets)}


@app.get("/api/v/jobs/{job_id}/mine")
def v_mine(job_id: int, request: Request):
    _open_job(job_id)
    me = request.state.user["username"]
    with connect() as con:
        rs = [dict(r) for r in con.execute(
            "SELECT a.idx, a.code, a.wilaya, a.at, COALESCE(NULLIF(r.addr_edit,''), r.address) AS address FROM audit a JOIN rows r ON r.job_id=a.job_id AND r.idx=a.idx"
            " WHERE a.job_id=? AND a.user=? AND a.action='decide' AND r.decided_user=? AND r.needs_review=0"
            " ORDER BY a.id DESC LIMIT 15", (job_id, me, me))]
    seen, out = set(), []
    for r in rs:
        if r["idx"] not in seen:
            seen.add(r["idx"])
            out.append(r)
    return out


@app.post("/api/v/jobs/{job_id}/undo")
def v_undo(job_id: int, request: Request, payload: dict = Body(...)):
    _open_job(job_id)
    me = request.state.user["username"]
    idx = int(payload.get("idx", -1))
    with wconnect() as con:
        r = con.execute("SELECT * FROM rows WHERE job_id=? AND idx=? AND decided_user=? AND decided_by='MANUEL'",
                        (job_id, idx, me)).fetchone()
        if not r:
            raise HTTPException(409, "Vous ne pouvez annuler que vos propres décisions.")
        a = con.execute("SELECT * FROM audit WHERE job_id=? AND idx=? AND user=? AND action='decide' ORDER BY id DESC LIMIT 1",
                        (job_id, idx, me)).fetchone()
        con.execute("UPDATE rows SET addr_edit=NULL, addr_edit_user=NULL WHERE job_id=? AND idx=? AND addr_edit_user=?",
                    (job_id, idx, me))
        con.execute("UPDATE rows SET final_code=?, final_wilaya=?, decided_by='AUTO', needs_review=1, decided_user='',"
                    " qc_pending=0 WHERE job_id=? AND idx=?",
                    ((a["prev_code"] if a else "") or "", (a["prev_wilaya"] if a else "") or "", job_id, idx))
        auth.audit(con, job_id, idx, me, "undo")
    return {"ok": True}


# ------------------------------------------------------------------ statistics per verifier
@app.post("/api/jobs/{job_id}/qc")
def job_qc(job_id: int, payload: dict = Body(...)):
    _job(job_id)
    rate = max(0.0, min(0.5, float(payload.get("rate", 0.1))))
    with connect() as con:
        con.execute("UPDATE jobs SET qc_rate=? WHERE id=?", (rate, job_id))
    return {"rate": rate}


def _median(xs):
    xs = sorted(xs)
    if not xs:
        return None
    m = len(xs) // 2
    return xs[m] if len(xs) % 2 else round((xs[m - 1] + xs[m]) / 2, 1)


def _pct(a, b):
    return round(100 * a / b, 1) if b else None


@app.get("/api/stats/users")
def stats_users(job_id: int = 0):
    where, args = ("WHERE job_id=?", [job_id]) if job_id else ("", [])
    with connect() as con:
        users = {u["username"]: dict(u) for u in con.execute("SELECT username, display, role, active FROM users")}
        admins = {u for u, x in users.items() if x["role"] == "admin"} | {"local"}
        acts = [dict(r) for r in con.execute(f"SELECT * FROM audit {where} ORDER BY id", args)]
        qcs = [dict(r) for r in con.execute(f"SELECT * FROM qc_checks {where}", args)]
        open_dis = con.execute(f"SELECT COUNT(*) FROM rows WHERE needs_review=1 AND note LIKE 'Désaccord%'"
                               + (" AND job_id=?" if job_id else ""), args).fetchone()[0]
        pending_qc = con.execute("SELECT COUNT(*) FROM rows WHERE qc_pending=1" + (" AND job_id=?" if job_id else ""),
                                 args).fetchone()[0]
        qc_rate = (get_job(job_id) or {}).get("qc_rate") if job_id else None

    per = {}

    def u(name):
        return per.setdefault(name, {
            "user": name, "display": users.get(name, {}).get("display") or name,
            "role": users.get(name, {}).get("role", "admin" if name == "local" else "verif"),
            "decisions": 0, "grouped": 0, "checks_done": 0, "skips": 0, "undos": 0, "hors": 0, "addr_edits": 0,
            "_secs": [], "_coh": {"code": [0, 0], "addr": [0, 0], "ai": [0, 0], "hint": [0, 0]},
            "days": {}, "overturned": 0, "last": None,
        })

    for a in acts:
        x = u(a["user"])
        act = a["action"]
        day = (a["at"] or "")[:10]
        x["last"] = a["at"]
        if act in ("decide", "decide_same", "qc"):
            x["days"][day] = x["days"].get(day, 0) + 1
        if act in ("decide", "qc", "address") and a.get("addr"):
            x["addr_edits"] += 1
        if act == "decide":
            x["decisions"] += 1
            if a["wilaya"] == "AUTRE":
                x["hors"] += 1
            # coherence with the evidence shown on screen
            for key, sig, cmp in (("code", a["sig_code"], a["code"]), ("addr", a["sig_addr"], a["code"]),
                                  ("ai", a["sig_ai"], a["code"]), ("hint", a["sig_hint_w"], a["wilaya"])):
                if sig:
                    x["_coh"][key][1] += 1
                    x["_coh"][key][0] += int(sig == cmp)
            # an administrator changed a decision this user had made
            if a["user"] in admins and a["prev_user"] and a["prev_user"] != a["user"] and \
                    (a["code"], a["wilaya"]) != (a["prev_code"], a["prev_wilaya"]):
                u(a["prev_user"])["overturned"] += 1
        elif act == "decide_same":
            x["grouped"] += 1
        elif act == "qc":
            x["checks_done"] += 1
        elif act == "skip":
            x["skips"] += 1
        elif act == "undo":
            x["undos"] += 1
            x["decisions"] -= 1
        if act in ("decide", "qc") and a["secs"]:
            x["_secs"].append(a["secs"])

    # blind double-check: was this user's decision confirmed by a colleague, and who did the arbiter side with?
    for q in qcs:
        f = u(q["first_user"])
        sc = u(q["second_user"])
        f["qc_n"] = f.get("qc_n", 0) + 1
        f["qc_agree"] = f.get("qc_agree", 0) + q["agree_wilaya"]
        f["qc_agree_c"] = f.get("qc_agree_c", 0) + q["agree_commune"]
        for who_, w in ((f, q["first_wilaya"]), (sc, q["second_wilaya"])):
            if q["agree_wilaya"]:
                who_["q_ok"] = who_.get("q_ok", 0) + 1          # two people independently agree
            elif q["arb_wilaya"]:
                good = w == q["arb_wilaya"]
                who_["arb_won" if good else "arb_lost"] = who_.get("arb_won" if good else "arb_lost", 0) + 1
                who_["q_ok" if good else "q_bad"] = who_.get("q_ok" if good else "q_bad", 0) + 1
            else:
                who_["q_wait"] = who_.get("q_wait", 0) + 1      # disagreement not arbitrated yet

    out = []
    for x in per.values():
        if x["role"] == "admin" and not x["decisions"] and not x["checks_done"]:
            continue
        secs = x.pop("_secs")
        coh = x.pop("_coh")
        n_main = max(1, x["decisions"] + x["undos"])
        x["median_secs"] = _median(secs)
        x["fast_pct"] = _pct(sum(1 for t in secs if t < 3), len(secs))
        x["coherence"] = {k: {"pct": _pct(a, b), "n": b} for k, (a, b) in coh.items()}
        x["skip_pct"] = _pct(x["skips"], n_main + x["skips"])
        x["undo_pct"] = _pct(x["undos"], n_main)
        x["qc_n"] = x.get("qc_n", 0)
        x["qc_pct"] = _pct(x.get("qc_agree", 0), x["qc_n"])
        x["qc_commune_pct"] = _pct(x.get("qc_agree_c", 0), x["qc_n"])
        x["arb_won"], x["arb_lost"] = x.get("arb_won", 0), x.get("arb_lost", 0)
        q_ok, q_bad = x.pop("q_ok", 0), x.pop("q_bad", 0)
        x["q_n"], x["q_wait"] = q_ok + q_bad, x.pop("q_wait", 0)
        x["quality"] = _pct(q_ok, q_ok + q_bad) if q_ok + q_bad >= 5 else None
        x["overturn_pct"] = _pct(x["overturned"], x["decisions"])
        x["days"] = [{"day": d, "n": n} for d, n in sorted(x["days"].items())]
        # simple, explainable flags
        flags = []
        if x["quality"] is not None and x["quality"] < 95:
            flags.append(f"qualité {x['quality']} % sur {x['q_n']} décisions contrôlées")
        if x["arb_lost"] >= 3 and x["arb_lost"] > x["arb_won"]:
            flags.append("perd souvent les arbitrages")
        if x["fast_pct"] is not None and len(secs) >= 20 and x["fast_pct"] > 30:
            flags.append(f"décisions très rapides ({x['fast_pct']} % < 3 s)")
        if x["overturn_pct"] and x["decisions"] >= 20 and x["overturn_pct"] > 5:
            flags.append(f"souvent corrigé ({x['overturn_pct']} %)")
        ca = x["coherence"]["addr"]
        if ca["n"] >= 20 and ca["pct"] is not None and ca["pct"] < 50:
            flags.append(f"contredit souvent l'adresse ({ca['pct']} % d'accord)")
        x["flags"] = flags
        out.append(x)
    out.sort(key=lambda x: -(x["decisions"] + x["grouped"] + x["checks_done"]))
    tot_q = sum(x["qc_n"] for x in out)
    return {
        "users": out,
        "team": {
            "decisions": sum(x["decisions"] + x["grouped"] for x in out),
            "checks": len(qcs), "qc_pct": _pct(sum(q["agree_wilaya"] for q in qcs), len(qcs)),
            "open_disagreements": open_dis, "pending_checks": pending_qc, "qc_rate": qc_rate,
            "users_active": sum(1 for x in out if x["decisions"] or x["checks_done"]),
        },
    }


# ------------------------------------------------------------------ Système: how the app runs inside
AUTO_STATUSES = (CONFIRME, CODE_SEUL, MEME_WILAYA, ADRESSE_SEULE, HORS_WILAYA, "INDICE")


@app.get("/api/ping")
def ping():
    return {"ok": True}


@app.get("/api/system/blob")
def system_blob(kb: int = 256):
    """Random bytes (cannot be compressed) to measure the network speed from the browser."""
    from fastapi.responses import Response
    import os as _os
    return Response(_os.urandom(max(16, min(4096, kb)) * 1024), media_type="application/octet-stream",
                    headers={"Cache-Control": "no-store"})


@app.post("/api/v/rum")
def browser_timings(request: Request, payload: dict = Body(...)):
    """Each browser sends the time its requests took, and the server's share of it: the rest is the network."""
    monitor.browser_timing(who(request), payload.get("samples") or [])
    return {"ok": True}


def _warnings(proc, store, reqs, people, ext, tasks):
    w = []   # (level, text)  level: bad | warn | info

    def add(level, text):
        w.append({"level": level, "text": text})

    if store["disk_free"] < 2 * 1024 ** 3 or store["disk_free"] < 0.05 * store["disk_total"]:
        add("bad", f"Espace disque faible : {store['disk_free'] // 1024 ** 2} Mo libres. Supprimez d'anciens exports ou fichiers.")
    if store["wal_bytes"] > 64 * 1024 ** 2:
        add("warn", f"Journal de la base volumineux ({store['wal_bytes'] // 1024 ** 2} Mo) : cliquez « Optimiser la base ».")
    if store["free_pages_pct"] > 25 and store["db_bytes"] > 50 * 1024 ** 2:
        add("info", f"{store['free_pages_pct']} % de la base est de l'espace vide (fichiers supprimés) : « Optimiser » avec compactage le récupère.")
    if reqs["errors_5xx"]:
        add("bad", f"{reqs['errors_5xx']} erreur(s) serveur dans la dernière heure — voir « Erreurs » plus bas.")
    for r in reqs["routes"]:
        if r["n"] >= 10 and r["p95"] and r["p95"] > 1500 and r["route"] != "pages et fichiers":
            add("warn", f"{r['method']} {r['route']} est lent : 95 % des appels sous {r['p95']} ms (médiane {r['p50']} ms, {r['n']} appels).")
    for p_ in people:
        if p_["rum_n"] >= 20 and p_["net_p50"] is not None and p_["net_p50"] > 250:
            add("warn", f"Réseau lent pour {p_['display']} ({p_['ip']}) : {p_['net_p50']} ms de transport par requête en médiane, "
                        "alors que le serveur répond vite. Câble, Wi-Fi ou équipement entre ce poste et le serveur.")
    for e in ext:
        if e["calls"] >= 5 and e["errors"] / e["calls"] > 0.2:
            add("warn", f"{e['service']} : {e['errors']} échecs sur {e['calls']} appels. Dernier : {e['last_error']}")
    if proc["rss"] and proc["rss"] > 1.5 * 1024 ** 3:
        add("warn", f"L'application utilise {proc['rss'] // 1024 ** 2} Mo de mémoire.")
    for t in tasks:
        if t.get("state") == "running" and t.get("secs") and t["secs"] > 1800:
            add("warn", f"La tâche « {t['kind']} » tourne depuis {int(t['secs'] // 60)} min.")
    if auth.SERVER and (DATA_DIR / "admin_password.txt").exists():
        add("bad", "Le fichier data/admin_password.txt (mot de passe initial) existe encore : supprimez-le.")
    if auth.SERVER and not auth.HTTPS:
        add("info", "Connexion sans HTTPS : les mots de passe circulent en clair sur le réseau local (voir Caddy dans le README).")
    if not auth.SERVER:
        add("info", "Mode poste local : pas de connexion, l'application n'est joignable que depuis cet ordinateur.")
    return w


@app.get("/api/system")
def system_view():
    users = {u["username"]: u for u in auth.list_users()} if auth.SERVER else {}
    proc = monitor.process_view("serveur" if auth.SERVER else "poste local")
    store = monitor.storage_view()
    reqs = monitor.requests_view()
    people = monitor.people_view(users)
    ext = monitor.external_view()
    with connect() as con:
        tasks = [dict(r) for r in con.execute(
            "SELECT t.*, j.filename FROM task_log t LEFT JOIN jobs j ON j.id=t.job_id ORDER BY t.id DESC LIMIT 20")]
        errors = [dict(r) for r in con.execute(
            "SELECT id, at, kind, place, user, message FROM errors ORDER BY id DESC LIMIT 30")]
        err24 = con.execute("SELECT COUNT(*) FROM errors WHERE at >= ?",
                            (datetime.fromtimestamp(time.time() - 86400).isoformat(timespec="seconds"),)).fetchone()[0]
        sessions = con.execute("SELECT COUNT(*) FROM sessions WHERE expires>?", (time.time(),)).fetchone()[0] \
            if auth.SERVER else 0
    for t in tasks:
        if t["state"] == "running":
            live = TASKS.get(t["job_id"]) or {}
            t.update(done=live.get("done"), total=live.get("total"), message=live.get("message"),
                     secs=round(time.time() - datetime.fromisoformat(t["started"]).timestamp()))
        if t.get("secs") and t.get("total") and t["kind"] == "analyse":
            t["rate"] = round(t["total"] / 2 / max(0.1, t["secs"]))     # records per second
    return {"process": proc, "storage": store, "requests": reqs, "people": people, "external": ext,
            "tasks": tasks, "errors": errors, "errors_24h": err24, "sessions": sessions,
            "warnings": _warnings(proc, store, reqs, people, ext, tasks)}


@app.get("/api/system/errors/{eid}")
def system_error(eid: int):
    with connect() as con:
        r = con.execute("SELECT * FROM errors WHERE id=?", (eid,)).fetchone()
    if not r:
        raise HTTPException(404, "Erreur introuvable.")
    return dict(r)


@app.delete("/api/system/errors")
def system_errors_clear():
    with connect() as con:
        n = con.execute("DELETE FROM errors").rowcount
    return {"deleted": n}


@app.post("/api/system/probe")
def system_probe():
    return monitor.disk_probe()


@app.post("/api/system/optimize")
def system_optimize(payload: dict = Body(default={})):
    if any(t.get("state") == "running" for t in TASKS.values()):
        raise HTTPException(409, "Une tâche est en cours : réessayez quand elle est finie.")
    return {"secs": monitor.optimize(bool(payload.get("vacuum")))}


@app.get("/api/system/logic")
def system_logic(job_id: int):
    """Is the matching logic doing its job on this file? Compares each signal with what people decided."""
    job = _job(job_id)
    if not job["analyzed"]:
        raise HTTPException(400, "Fichier pas encore analysé.")
    ref = load_reference()
    valid = {c["code"] for c in ref["communes"]}
    with connect() as con:
        total = con.execute("SELECT COUNT(*) FROM rows WHERE job_id=?", (job_id,)).fetchone()[0]
        status = [dict(r) for r in con.execute(
            "SELECT status, COUNT(*) n, SUM(needs_review=1) review, SUM(decided_by='AUTO' AND needs_review=0) auto,"
            " SUM(decided_by='MANUEL') human, SUM(decided_by IN ('IA','GEO')) machine, AVG(confidence) conf"
            " FROM rows WHERE job_id=? GROUP BY status ORDER BY n DESC", (job_id,))]
        methods = [dict(r) for r in con.execute(
            "SELECT COALESCE(NULLIF(det_method,''),'aucune') method, COUNT(*) n FROM rows WHERE job_id=?"
            " GROUP BY 1 ORDER BY n DESC", (job_id,))]
        conf = dict(con.execute(
            "SELECT CASE WHEN confidence>=100 THEN '100' WHEN confidence>=90 THEN '90-99' WHEN confidence>=70 THEN '70-89'"
            " ELSE '<70' END b, COUNT(*) FROM rows WHERE job_id=? AND needs_review=0 AND decided_by='AUTO' GROUP BY b",
            (job_id,)).fetchall())
        human = [dict(r) for r in con.execute(
            "SELECT final_code, final_wilaya, code_norm, det_code, det_keyword, det_method, hint_code, hint_wilaya,"
            " ai_code, geo_code, status FROM rows WHERE job_id=? AND decided_by='MANUEL' AND needs_review=0", (job_id,))]
        kw = [dict(r) for r in con.execute(
            "SELECT det_keyword kw, det_code code, COUNT(*) n, SUM(needs_review=1) review,"
            " SUM(decided_by='MANUEL' AND needs_review=0) checked,"
            " SUM(decided_by='MANUEL' AND needs_review=0 AND final_code<>det_code) overruled"
            " FROM rows WHERE job_id=? AND det_method='mot-cle' AND det_keyword<>'' GROUP BY det_keyword, det_code"
            " ORDER BY overruled DESC, n DESC", (job_id,))]
        groups = [dict(r) for r in con.execute(
            "SELECT addr_norm, MIN(address) sample, COUNT(*) n FROM rows WHERE job_id=? AND needs_review=1 AND addr_norm<>''"
            " GROUP BY addr_norm ORDER BY n DESC LIMIT 50", (job_id,))]
        review = con.execute("SELECT COUNT(*) FROM rows WHERE job_id=? AND needs_review=1", (job_id,)).fetchone()[0]
        # automatic decisions that a person later looked at: how many did they change?
        auto_checked = con.execute(
            "SELECT COUNT(DISTINCT idx), COUNT(DISTINCT CASE WHEN COALESCE(prev_wilaya,'')<>COALESCE(wilaya,'') THEN idx END),"
            " COUNT(DISTINCT CASE WHEN COALESCE(prev_code,'')<>COALESCE(code,'') THEN idx END)"
            f" FROM audit WHERE job_id=? AND action IN ('decide','decide_same') AND prev_status IN ({','.join('?' * len(AUTO_STATUSES))})"
            " AND COALESCE(prev_code,'')<>'' ", (job_id, *AUTO_STATUSES)).fetchone()
        qc = con.execute("SELECT COUNT(*), SUM(agree_wilaya), SUM(agree_commune) FROM qc_checks WHERE job_id=?",
                         (job_id,)).fetchone()
        last_run = con.execute("SELECT secs, total, ended FROM task_log WHERE job_id=? AND kind='analyse' AND state='done'"
                               " ORDER BY id DESC LIMIT 1", (job_id,)).fetchone()

    # each signal against people's decisions
    def sig(name, label, pick, compare="code"):
        n = ok = 0
        for h in human:
            v = pick(h)
            if not v:
                continue
            n += 1
            ok += int((h["final_wilaya"] if compare == "wilaya" else h["final_code"]) == v)
        return {"signal": name, "label": label, "checked": n, "agree": _pct(ok, n)}

    signals = [
        sig("code", "Code commune saisi", lambda h: h["code_norm"] if h["code_norm"] in valid else ""),
        sig("adresse", "Commune lue dans l'adresse", lambda h: h["det_code"] if h["det_method"] != "mot-cle" else ""),
        sig("mot-cle", "Mot-clé", lambda h: h["det_code"] if h["det_method"] == "mot-cle" else ""),
        sig("indice", "Indice (bureau de poste…) → wilaya", lambda h: h["hint_wilaya"], "wilaya"),
        sig("ia", "Suggestion IA", lambda h: h["ai_code"]),
        sig("geo", "Géolocalisation", lambda h: h["geo_code"]),
    ]
    with connect() as con:
        proposed = con.execute(
            "SELECT SUM(code_norm<>''), SUM(det_code<>'' AND det_method<>'mot-cle'), SUM(det_method='mot-cle'),"
            " SUM(hint_wilaya<>''), SUM(ai_code<>''), SUM(geo_code<>'') FROM rows WHERE job_id=?", (job_id,)).fetchone()
    for s_, n in zip(signals, proposed):
        s_["proposed"] = n or 0

    # does the engine still recognise every commune from its own names? (a bad keyword can hijack a name)
    m = matcher()
    self_test = []
    for c in ref["communes"]:
        for text in [c.get("name_fr"), c.get("name_ar"), *(c.get("variants") or [])[:2]]:
            if not text:
                continue
            d = m.detect(text)
            if d["code"] != c["code"]:
                self_test.append({"text": text, "expected": c["code"], "got": d["code"] or "—",
                                  "keyword": d.get("keyword") or "", "method": d["method"]})
    tested = sum(len([t for t in [c.get("name_fr"), c.get("name_ar"), *(c.get("variants") or [])[:2]] if t])
                 for c in ref["communes"])

    top10 = sum(g["n"] for g in groups[:10])
    top50 = sum(g["n"] for g in groups)
    advice = []
    auto_n = sum(x["auto"] or 0 for x in status)
    if total and review / total > 0.25:
        advice.append(("warn", f"{_pct(review, total)} % des dossiers restent à vérifier à la main. Ajoutez des mots-clés "
                               "(onglet 4) ou cochez une colonne indice (bureau de poste) et relancez l'analyse."))
    if top50 and review and top50 / review > 0.3:
        advice.append(("info", f"Les 50 adresses les plus fréquentes couvrent {_pct(top50, review)} % de ce qui reste : "
                               "décidez-les d'abord (une décision vaut pour toutes les lignes identiques)."))
    for s_ in signals:
        if s_["checked"] >= 30 and s_["agree"] is not None and s_["agree"] < 75:
            advice.append(("warn", f"« {s_['label']} » n'est confirmé par les vérificateurs que dans {s_['agree']} % des cas "
                                   f"({s_['checked']} décisions) : ne l'acceptez pas en masse."))
    bad_kw = [k for k in kw if (k["checked"] or 0) >= 3 and k["overruled"] / k["checked"] > 0.3]
    if bad_kw:
        advice.append(("bad", "Mots-clés souvent contredits par les vérificateurs : " +
                       ", ".join(f"« {k['kw']} » → {k['code']} ({k['overruled']}/{k['checked']})" for k in bad_kw[:6]) +
                       ". Corrigez ou supprimez-les puis relancez l'analyse."))
    if self_test:
        advice.append(("bad", f"{len(self_test)} nom(s) de commune ne sont plus reconnus correctement (voir l'autotest) : "
                              "souvent un mot-clé trop large."))
    if auto_checked[0] >= 20 and auto_checked[1] / auto_checked[0] > 0.05:
        advice.append(("warn", f"Sur {auto_checked[0]} décisions automatiques revues par une personne, {auto_checked[1]} ont changé "
                               "de wilaya : vérifiez par sondage les statuts concernés avant l'export."))
    return {
        "job": {"id": job_id, "filename": job["filename"], "rows": total, "review": review, "auto": auto_n,
                "human": len(human), "hint_cols": job.get("hint_cols") or [], "hint_stats": {k: v.get("count") for k, v in (job.get("hint_stats") or {}).items()}},
        "status": status, "methods": methods, "confidence": conf, "signals": signals, "keywords": kw[:40],
        "keywords_total": len(list_keywords()),
        "groups": groups[:15], "groups_top10": top10, "groups_top50": top50,
        "auto_checked": {"n": auto_checked[0], "wilaya_changed": auto_checked[1], "commune_changed": auto_checked[2]},
        "qc": {"n": qc[0], "agree_wilaya": _pct(qc[1] or 0, qc[0]), "agree_commune": _pct(qc[2] or 0, qc[0])},
        "self_test": {"tested": tested, "failures": self_test[:30]},
        "last_run": dict(last_run) if last_run else None,
        "advice": [{"level": a, "text": t} for a, t in advice],
    }


# ------------------------------------------------------------------ static UI
@app.get("/")
def home(request: Request):
    if auth.SERVER:
        user = auth.user_from_token(request.cookies.get(auth.COOKIE))
        if not user:
            return RedirectResponse("/login.html")
        if user["role"] != "admin":
            return RedirectResponse("/verifier.html")
    return FileResponse(BASE / "static" / "index.html")


app.mount("/", StaticFiles(directory=BASE / "static", html=True), name="static")


@app.exception_handler(Exception)
async def all_errors(request, exc):  # noqa: ARG001
    traceback.print_exc()     # also kept for the Système page (recorded by the middleware)
    return JSONResponse({"detail": str(exc)}, status_code=500)
