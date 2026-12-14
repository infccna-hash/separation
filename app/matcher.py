"""Commune detection from address text + decision logic (code vs address)."""
from collections import Counter, defaultdict
from functools import lru_cache

from rapidfuzz import fuzz, process

from .normalize import CONTEXT_WORDS, STOPWORDS, norm_code, norm_compact, norm_phrase, tokens
from .reference_default import AFLOU, LAGHOUAT

# Statuses (shown in the UI, exported in STATUT column)
CONFIRME = "CONFIRME"            # code and address agree
CODE_SEUL = "CODE_SEUL"          # valid code, address says nothing usable
MEME_WILAYA = "MEME_WILAYA"      # code and address disagree but both in the same new wilaya
CONFLIT = "CONFLIT"              # code and address point to different wilayas
ADRESSE_SEULE = "ADRESSE_SEULE"  # code missing/invalid, commune found in address
INCONNU = "INCONNU"              # nothing usable
HORS_WILAYA = "HORS_WILAYA"      # code belongs to another wilaya (not 03)
INDICE = "INDICE"                # settled by a hint column (post office, agency…) learned from the file

REVIEW_STATUSES = {CONFLIT, INCONNU}

FUZZY_CUTOFF = 86


class Matcher:
    def __init__(self, reference: dict, keywords: list):
        self.communes = {c["code"]: c for c in reference["communes"]}
        self.code_index = {}
        for c in reference["communes"]:
            self.code_index[norm_code(c["code"])] = c["code"]
            for alt in [*(c.get("alt_codes") or []), c.get("new_code") or ""]:
                n = norm_code(alt)
                if n:
                    self.code_index[n] = c["code"]
        self.weak = {c["code"] for c in reference["communes"] if c.get("weak")}

        # exact phrases (tuple of tokens) -> code
        self.phrases = {}
        self.compact = {}
        for c in reference["communes"]:
            for v in [c["name_fr"], c["name_ar"], *c.get("variants", [])]:
                p = norm_phrase(v)
                if not p:
                    continue
                self.phrases.setdefault(tuple(p.split()), c["code"])
                comp = p.replace(" ", "")
                if len(comp) >= 5:
                    self.compact.setdefault(comp, c["code"])
        self.phrase_list = sorted(self.phrases.items(), key=lambda kv: -len(kv[0]))
        self.max_len = max((len(k) for k in self.phrases), default=1)
        self.fuzzy_choices = {" ".join(k): v for k, v in self.phrases.items() if len(" ".join(k)) >= 4}
        self._fuzzy_keys = list(self.fuzzy_choices.keys())

        # user keyword rules
        self.keywords = []
        for k in keywords:
            p = norm_phrase(k["keyword"])
            if p and k.get("code") in self.communes:
                self.keywords.append((tuple(p.split()), k["code"], k["keyword"]))
        self.keywords.sort(key=lambda x: -len(x[0]))

        self._fuzzy = lru_cache(maxsize=200_000)(self._fuzzy_uncached)
        self._detect_cache = {}

    # ---------- codes ----------
    def resolve_code(self, raw):
        """Return (commune_code or '', kind) kind in {'ok','vide','hors','invalide'}."""
        n = norm_code(raw)
        if not n:
            return "", "vide"
        if n in self.code_index:
            return self.code_index[n], "ok"
        # another wilaya only if it looks like a real commune code: wilaya 01-69, commune 01-99
        # (0000, 0300, 1700, 9999… are placeholders / typing errors, not another wilaya)
        if len(n) == 4 and n[:2] not in ("03", "59") and 1 <= int(n[:2]) <= 69 and n[2:] != "00":
            return "", "hors"
        return "", "invalide"

    def wilaya_of(self, code):
        c = self.communes.get(code)
        return c["wilaya"] if c else None

    # ---------- detection ----------
    def _fuzzy_uncached(self, s):
        r = process.extractOne(s, self._fuzzy_keys, scorer=fuzz.ratio, score_cutoff=FUZZY_CUTOFF)
        if r:
            return self.fuzzy_choices[r[0]], r[1]
        return None

    @staticmethod
    def _find(seq, sub):
        n, m = len(seq), len(sub)
        return [i for i in range(n - m + 1) if tuple(seq[i:i + m]) == sub]

    def detect(self, address: str):
        key = address or ""
        if key in self._detect_cache:
            return self._detect_cache[key]
        res = self._detect(key)
        if len(self._detect_cache) < 300_000:
            self._detect_cache[key] = res
        return res

    def _detect(self, address: str):
        empty = {"code": "", "method": "aucune", "score": 0, "ambiguous": False, "candidates": [], "keyword": ""}
        full = [(t, c) for t, c in tokens(address, keep_stopwords=True) if t]
        if not full:
            return empty
        seq = [t for t, _ in full]

        # 1) user keyword rules always win
        for sub, code, kw in self.keywords:
            if self._find(seq, sub):
                return {"code": code, "method": "mot-cle", "score": 100, "ambiguous": False,
                        "candidates": [[code, 100]], "keyword": kw}

        def ctx_before(i):
            return i > 0 and (full[i - 1][0] in CONTEXT_WORDS or full[i - 1][1])

        hits = []  # (code, score, ctx, method)
        used = set()
        for sub, code in self.phrase_list:
            for i in self._find(seq, sub):
                span = set(range(i, i + len(sub)))
                if span & used:
                    continue
                used |= span
                hits.append((code, 100, ctx_before(i), "exact"))

        # glued words: "ainsidiali", "ouedmzi" (only on words not already explained)
        for n in range(1, min(4, len(seq)) + 1):
            for i in range(len(seq) - n + 1):
                span = set(range(i, i + n))
                if span & used:
                    continue
                comp = "".join(seq[i:i + n])
                if comp in self.compact:
                    used |= span
                    hits.append((self.compact[comp], 98, ctx_before(i), "colle"))

        # approximate spelling on remaining meaningful words
        filt = [(t, i) for i, (t, _) in enumerate(full)
                if i not in used and t not in STOPWORDS and not t.isdigit()]
        for n in range(min(3, self.max_len), 0, -1):
            for j in range(len(filt) - n + 1):
                grp = filt[j:j + n]
                if grp[-1][1] - grp[0][1] != n - 1:   # only contiguous words
                    continue
                span = {i for _, i in grp}
                if span & used:
                    continue
                s_ = " ".join(t for t, _ in grp)
                if len(s_) < 4:
                    continue
                r = self._fuzzy(s_)
                if r:
                    code, sc = r
                    used |= span
                    hits.append((code, sc - 5, ctx_before(grp[0][1]), "approx"))

        if not hits:
            return empty

        free_codes = {h[0] for h in hits if not h[2]}
        best = defaultdict(float)
        meth = {}
        for code, sc, ctx, m in hits:
            w = self._weight(code, sc, ctx, free_codes)
            if w > best[code]:
                best[code] = w
                meth[code] = m
        ranked = sorted(best.items(), key=lambda kv: -kv[1])
        top_code, top_score = ranked[0]
        ambiguous = len(ranked) > 1 and ranked[1][1] >= top_score - 5
        return {"code": top_code, "method": meth[top_code], "score": round(top_score), "ambiguous": ambiguous,
                "candidates": [[c, round(s)] for c, s in ranked[:4]], "keyword": ""}

    def _weight(self, code, score, ctx, free_codes):
        """free_codes: communes found WITHOUT a 'wilaya/daira' word in front."""
        if ctx:
            # "wilaya de Laghouat", "daira d'Aflou": only context if something else was found
            return score * (0.4 if free_codes else 0.7)
        if code in self.weak and len(free_codes - {code}) > 0:
            if code == "0301" and "0319" in free_codes:
                return score * 0.4      # "Aflou - Laghouat": Laghouat is the (old) wilaya
            return score * 0.6          # Laghouat / Aflou next to another commune name
        return score

    # ---------- decision ----------
    def classify(self, code_raw, address):
        code, kind = self.resolve_code(code_raw)
        det = self.detect(address)
        d = det["code"]
        dscore = det["score"]
        out = {
            "code_norm": code, "code_kind": kind,
            "det_code": d, "det_method": det["method"], "det_score": dscore,
            "det_candidates": det["candidates"], "det_keyword": det["keyword"],
        }

        if kind == "hors":
            if d and dscore >= 85 and not det["ambiguous"]:
                # code of another wilaya but the address clearly names one of ours: let a human decide
                out.update(status=CONFLIT, final_code="", final_wilaya="", confidence=30, needs_review=True)
            else:
                out.update(status=HORS_WILAYA, final_code="", final_wilaya="AUTRE", confidence=90,
                           needs_review=False)
            return out

        if code:
            w_code = self.wilaya_of(code)
            cand = {c_: sc for c_, sc in det["candidates"]}
            if not d or dscore < 50:
                # a bare default code (Laghouat/Aflou) with no commune in the address is less sure
                out.update(status=CODE_SEUL, final_code=code, final_wilaya=w_code,
                           confidence=60 if code in self.weak else 80)
            elif d == code or (det["method"] != "mot-cle" and cand.get(code, 0) >= dscore - 5):
                out.update(status=CONFIRME, final_code=code, final_wilaya=w_code, confidence=99)
            elif self.wilaya_of(d) == w_code:
                out.update(status=MEME_WILAYA, final_code=code, final_wilaya=w_code, confidence=75)
            elif det["method"] == "mot-cle":
                # user rule disagrees with the code: trust the rule but keep it visible
                out.update(status=CONFLIT, final_code=d, final_wilaya=self.wilaya_of(d), confidence=70)
            elif code in self.weak and dscore >= 85:
                # code says Laghouat/Aflou (often typed by default) but address names another commune
                out.update(status=CONFLIT, final_code="", final_wilaya="", confidence=40)
            else:
                out.update(status=CONFLIT, final_code="", final_wilaya="", confidence=30)
        else:
            if d and dscore >= 85 and not det["ambiguous"]:
                out.update(status=ADRESSE_SEULE, final_code=d, final_wilaya=self.wilaya_of(d),
                           confidence=int(min(95, dscore)))
            elif d and dscore >= 55:
                out.update(status=ADRESSE_SEULE, final_code=d, final_wilaya=self.wilaya_of(d),
                           confidence=int(dscore * 0.7))
            else:
                out.update(status=INCONNU, final_code="", final_wilaya="", confidence=0)

        out["needs_review"] = out["status"] in REVIEW_STATUSES or (
            out["status"] == ADRESSE_SEULE and out["confidence"] < 70) or (
            out["status"] == CONFLIT and out["final_wilaya"] == "")
        if out["status"] == CONFLIT:
            out["needs_review"] = True
        return out


# ---------- pattern learning ----------
def _terms(address):
    toks = [t for t, _ in tokens(address, keep_stopwords=False)
            if t and len(t) >= 3 and (not t.isdigit() or len(t) == 5)]   # 5 digits = postal code
    seen = set(toks)
    for a, b in zip(toks, toks[1:]):
        seen.add(f"{a} {b}")
    return seen


def learn_terms(rows, matcher: Matcher, min_support=3, min_purity=0.9, limit=200):
    """Learn neighbourhood / douar names from rows already decided with high confidence.

    rows: iterable of (address, final_code, status). Only CONFIRME / manual rows are used as truth.
    Returns suggestions: term -> commune where term is frequent and almost always in that commune.
    """
    name_tokens = set()
    for sub in matcher.phrases:
        name_tokens.update(sub)
        name_tokens.add(" ".join(sub))
    existing = {" ".join(k[0]) for k in matcher.keywords}

    by_term = defaultdict(Counter)
    for address, code, status in rows:
        if not code:
            continue
        for t in _terms(address):
            if t in name_tokens or t in existing:
                continue
            if any(p in name_tokens for p in t.split()):
                continue
            by_term[t][code] += 1

    out = []
    for term, cnt in by_term.items():
        total = sum(cnt.values())
        if total < min_support:
            continue
        code, n = cnt.most_common(1)[0]
        purity = n / total
        if purity < min_purity:
            continue
        out.append({"term": term, "code": code, "support": total, "purity": round(purity, 3)})
    out.sort(key=lambda x: (-x["support"], -x["purity"]))
    # drop unigrams that are fully covered by a bigram with the same support
    big = {o["term"]: o for o in out if " " in o["term"]}
    final = []
    for o in out:
        if " " not in o["term"] and any(o["term"] in b.split() and big[b]["support"] == o["support"] for b in big):
            continue
        final.append(o)
    return final[:limit]


def frequent_unknown_terms(addresses, matcher: Matcher, limit=100):
    """Most frequent words in addresses still undecided, to help the user write keyword rules."""
    name_tokens = set()
    for sub in matcher.phrases:
        name_tokens.update(sub)
    cnt = Counter()
    for a in addresses:
        for t in _terms(a):
            if t in name_tokens:
                continue
            cnt[t] += 1
    return [{"term": t, "count": c} for t, c in cnt.most_common(limit)]


# ---------- hint columns ----------
def hint_value(v):
    """Normalize a hint cell (post office, agency…): 'B.P. Aflou ' == 'BP AFLOU' == 'bp aflou'."""
    if v in (None, ""):
        return ""
    out, run = [], []
    for t in norm_phrase(v).split():
        if len(t) == 1 and t.isalpha():
            run.append(t)            # spaced initials: b p -> bp, c c p -> ccp
            continue
        if run:
            out.append("".join(run))
            run = []
        out.append(t)
    if run:
        out.append("".join(run))
    return " ".join(out)


def learn_hints(recs, hint_cols, matcher: Matcher, min_support=5, min_purity=0.9):
    """Learn, for each hint column, which value always goes with one commune (or at least one wilaya).

    recs: list of dicts with 'hints' {col: normalized value}, 'status', 'final_code'.
    Only CONFIRME records (code and address agree) are used as truth.
    Returns {col: {value: {"code", "wilaya", "support", "purity", "wpurity"}}}.
    """
    by = {c: defaultdict(Counter) for c in hint_cols}
    for r in recs:
        if r["status"] != CONFIRME or not r["final_code"]:
            continue
        for c in hint_cols:
            v = r["hints"].get(c)
            if v:
                by[c][v][r["final_code"]] += 1
    out = {}
    for c, vals in by.items():
        learned = {}
        for v, cnt in vals.items():
            total = sum(cnt.values())
            if total < min_support:
                continue
            code, n = cnt.most_common(1)[0]
            wcnt = Counter()
            for cc, k in cnt.items():
                wcnt[matcher.wilaya_of(cc)] += k
            wil, wn = wcnt.most_common(1)[0]
            purity, wpurity = n / total, wn / total
            if wpurity < min_purity:
                continue          # value shared by both wilayas: useless
            learned[v] = {"code": code if purity >= min_purity else "", "wilaya": wil,
                          "support": total, "purity": round(purity, 3), "wpurity": round(wpurity, 3)}
        out[c] = learned
    return out


def hint_vote(hints_row, learned):
    """Combine the hint columns of one record. Returns (code, wilaya, label) or (None, None, '')."""
    votes = []
    for c, v in hints_row.items():
        h = learned.get(c, {}).get(v)
        if h:
            votes.append((c, v, h))
    if not votes:
        return None, None, ""
    wils = {h["wilaya"] for _, _, h in votes}
    if len(wils) > 1:
        return None, None, "indices contradictoires"
    codes = {h["code"] for _, _, h in votes if h["code"]}
    code = codes.pop() if len(codes) == 1 else ""
    c, v, h = max(votes, key=lambda x: x[2]["support"])
    return code, h["wilaya"], f"{c}={v} ({h['support']} cas, {int(h['wpurity'] * 100)}%)"


def apply_hints(rec, learned, matcher: Matcher):
    """Use learned hint columns to settle or challenge a record. Mutates and returns rec."""
    code_h, wil_h, label = hint_vote(rec["hints"], learned)
    rec["hint_code"], rec["hint_wilaya"] = code_h or "", wil_h or ""
    if not wil_h:
        return rec
    st = rec["status"]
    code_side = rec["code_norm"]
    addr_side = rec["det_code"] if rec["det_score"] >= 55 else ""

    def settle(code, wil, conf):
        rec.update(status=INDICE, final_code=code or "", final_wilaya=wil, confidence=conf, needs_review=False,
                   hint_info=label)

    if st == INCONNU or (st == ADRESSE_SEULE and rec["needs_review"]):
        if addr_side and matcher.wilaya_of(addr_side) == wil_h:
            settle(addr_side, wil_h, 85)
        elif not addr_side:
            settle(code_h, wil_h, 80 if code_h else 70)
        else:
            rec["hint_info"] = label + " — contredit l'adresse"
    elif st == CONFLIT:
        sides = [x for x in (code_side, addr_side) if x and matcher.wilaya_of(x) == wil_h]
        if sides:
            pick = code_h if code_h in sides else sides[0]
            settle(pick, wil_h, 85)
        else:
            rec["hint_info"] = label + " — ne tranche pas"
    elif st == CODE_SEUL:
        if matcher.wilaya_of(code_side) != wil_h:
            # typical default-code error: 0301 typed, but the post office / agency says Aflou
            rec.update(status=CONFLIT, final_code="", final_wilaya="", confidence=40, needs_review=True,
                       hint_info=label + " — contredit le code")
        else:
            rec["confidence"] = max(rec["confidence"], 85)
            rec["hint_info"] = label
    elif st in (CONFIRME, MEME_WILAYA, ADRESSE_SEULE):
        if rec["final_wilaya"] and rec["final_wilaya"] != wil_h:
            rec["hint_info"] = label + " — autre wilaya (à surveiller)"
        else:
            rec["hint_info"] = label
    return rec
