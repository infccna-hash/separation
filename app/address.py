"""Fit addresses and city names to the WinDev application's field sizes.

Address (default 50 characters), in this order, stopping as soon as it fits:
  1. always: remove control characters and extra spaces; remove the wilaya / daïra mention
     ("wilaya de Laghouat", "W. Laghouat", "ولاية الأغواط", "daira d'Aflou") — after the split it is
     wrong for Aflou records, and the wilaya has its own field; remove a trailing "Laghouat" / "Aflou"
     that names the old wilaya when another commune is the residence
  2. optional (always when still too long): remove the commune name, which goes to the VILLE field
  3. if still too long: standard abbreviations (LOGEMENTS → LOGTS, BATIMENT → BT, …)
  4. if still too long: cut at the last whole word, and flag the record for a human to check

City (default 15 characters): the spelling the application already uses most for that commune when the file
has such a column, otherwise the short name from the reference table.
"""
import re
from collections import Counter, defaultdict

from .normalize import CONTEXT_WORDS, tokens

_CTRL = re.compile(r"[\x00-\x1f\x7f]+")
_SEP = " ,;:-/.\\|_"
ABBREVIATIONS = [
    (r"\bLOGEMENTS?\b", "LOGTS"), (r"\bB[AÂ]TIMENTS?\b", "BT"), (r"\bNUM[EÉ]RO\b", "N°"),
    (r"\bAVENUE\b", "AV"), (r"\bBOULEVARD\b", "BD"), (r"\bLOTISSEMENT\b", "LOT"), (r"\bQUARTIER\b", "QRT"),
    (r"\bROUTE\b", "RTE"), (r"\bIMMEUBLE\b", "IMM"), (r"\bAPPARTEMENT\b", "APPT"), (r"\bESCALIER\b", "ESC"),
    (r"\bCOOP[EÉ]RATIVE\b", "COOP"), (r"\bR[EÉ]SIDENCE\b", "RES"), (r"\bCOMMUNE\b", "CNE"),
    (r"\bPROMOTION\b", "PROMO"), (r"\bCENTRE\b", "CTRE"),
]


def fit_words(text, max_len):
    """Cut at the last whole word that fits. Returns (text, was_cut)."""
    if len(text) <= max_len:
        return text, False
    cut = text[:max_len + 1]
    sp = cut.rfind(" ")
    out = (cut[:sp] if sp > max_len // 2 else text[:max_len]).rstrip(_SEP)
    return out[:max_len], True


class AddressFitter:
    def __init__(self, matcher, max_len=50, drop_commune=False):
        self.max_len = max_len
        self.drop_commune = drop_commune
        self.weak = set(matcher.weak)
        self.wilaya_of = matcher.wilaya_of
        self.fuzzy = matcher._fuzzy               # same spelling tolerance as the analysis (Afflou, ALOU…)
        self.by_first = defaultdict(list)
        for sub, code in matcher.phrase_list:            # longest first
            self.by_first[sub[0]].append((sub, code))
        self.ctx = set(CONTEXT_WORDS)

    # --- matching on normalized words, mapped back to the original words ---
    def _seq(self, words):
        seq = []                                          # (normalized word, index of original word, is context)
        for i, w in enumerate(words):
            for t, ctx in tokens(w, keep_stopwords=True):
                if t:
                    seq.append((t, i, ctx or t in self.ctx))
        return seq

    def _match(self, norms, k):
        if k >= len(norms):
            return None
        for sub, code in self.by_first.get(norms[k], ()):
            if tuple(norms[k:k + len(sub)]) == sub:
                return len(sub), code
        # misspelled name: two words, then one word, compared like the analysis does
        for n in (2, 1):
            words = norms[k:k + n]
            if len(words) < n or any(w.isdigit() or len(w) < 3 for w in words):
                continue
            text = " ".join(words)
            if len(text) < 4:
                continue
            r = self.fuzzy(text)
            if r:
                return n, r[0]
        return None

    def _parts(self, seq):
        """Commune names in the address: (word positions, code, kind) — kind 'ctx' after wilaya/daïra, else 'name'."""
        norms = [x[0] for x in seq]
        parts = []
        j = 0
        while j < len(seq):
            if seq[j][2]:
                k = j + 1
                while k < len(seq) and seq[k][2]:
                    k += 1
                m = self._match(norms, k)
                if m:
                    parts.append((set(range(j, k + m[0])), m[1], "ctx"))
                    j = k + m[0]
                    continue
                j += 1
                continue
            m = self._match(norms, j)
            if m:
                parts.append((set(range(j, j + m[0])), m[1], "name"))
                j += m[0]
                continue
            j += 1
        return parts

    def _removals(self, parts, final_code, level):
        """level 1: only wrong mentions; 2: every wilaya/daïra mention; 3: also the commune itself."""
        wil = self.wilaya_of(final_code)
        own = [min(p[0]) for p in parts if p[2] == "name" and p[1] == final_code]
        remove = set()
        for pos, code, kind in parts:
            old_wilaya = kind == "ctx" or (code in self.weak and code != final_code and own and min(pos) > own[0])
            if old_wilaya:
                wrong = self.wilaya_of(code) != wil
                if wrong or level >= 2:
                    remove |= pos
            elif level >= 3 and code == final_code:
                remove |= pos
        return remove

    def _rebuild(self, words, seq, remove):
        has = defaultdict(list)
        for n, (t, i, _) in enumerate(seq):
            has[i].append(n in remove)
        dropped = [bool(has[i]) and all(has[i]) for i in range(len(words))]
        # a word with no letters of its own ("de", "-", "d'") goes with its neighbours
        for i in range(len(words)):
            if has[i]:
                continue
            left = next((dropped[k] for k in range(i - 1, -1, -1) if has[k]), None)
            right = next((dropped[k] for k in range(i + 1, len(words)) if has[k]), None)
            if (left or left is None) and (right or right is None) and (left or right):
                dropped[i] = True
        out = " ".join(w for w, d in zip(words, dropped) if not d)
        out = re.sub(r"\s*([,;/-])(\s*[,;/-])+", r"\1", out)
        out = re.sub(r"\s+([,;])", r"\1", out)
        return out.strip(_SEP + " ")

    def fit(self, text, final_code):
        """Returns (address, info) — info: changed, truncated, steps."""
        original = text or ""
        clean = re.sub(r"\s+", " ", _CTRL.sub(" ", original)).strip()
        words = clean.split(" ") if clean else []
        seq = self._seq(words)
        parts = self._parts(seq)
        steps = []
        out = clean
        labels = {1: "wilaya erronée retirée", 2: "wilaya/daïra retirée", 3: "commune retirée (dans VILLE)"}
        for level in (1, 2, 3):
            if level >= 2 and len(out) <= self.max_len and not (level == 3 and self.drop_commune):
                continue
            cand = self._rebuild(words, seq, self._removals(parts, final_code, level))
            if cand and cand != out:              # never leave an empty address
                out = cand
                steps.append(labels[level])
        if len(out) > self.max_len:
            ab = out
            for pat, rep in ABBREVIATIONS:
                ab = re.sub(pat, rep, ab, flags=re.I)
                if len(ab) <= self.max_len:
                    break
            if ab != out:
                out = ab
                steps.append("abrégée")
        out, cut = fit_words(out, self.max_len)
        if cut:
            steps.append("coupée")
        return out, {"changed": out != original.strip(), "truncated": cut, "steps": steps}


def villes_from_data(rows, ville_col, matcher, max_len):
    """The spelling the application already uses for each commune, when it fits the field."""
    if not ville_col:
        return {}
    seen = defaultdict(Counter)
    for code, value in rows:
        v = re.sub(r"\s+", " ", _CTRL.sub(" ", value or "")).strip()
        if code and v and len(v) <= max_len and matcher.detect(v)["code"] == code:
            seen[code][v] += 1
    return {code: cnt.most_common(1)[0][0] for code, cnt in seen.items() if cnt}
