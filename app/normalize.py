"""Text normalization for messy Algerian addresses (French + Arabic, typos, abbreviations)."""
import re
import unicodedata

_AR_DIACRITICS = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭـ]")
_AR_MAP = str.maketrans({
    "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا",
    "ى": "ي", "ئ": "ي", "ؤ": "و", "ة": "ه", "ۃ": "ه",
    "ڨ": "ق", "گ": "ق", "ڤ": "ف", "پ": "ب",
    "٠": "0", "١": "1", "٢": "2", "٣": "3", "٤": "4", "٥": "5", "٦": "6", "٧": "7", "٨": "8", "٩": "9",
})
_ARABIC_CHAR = re.compile(r"[؀-ۿ]")

# Word-level rewrites applied to Latin tokens (after lowercasing/unaccenting)
_LATIN_TOKEN_MAP = {
    "ayn": "ain", "aine": "ain", "ein": "ain",
    "ouad": "oued", "oud": "oued", "wad": "oued", "o": "oued",
    "si": "sidi", "sid": "sidi", "sdi": "sidi",
    "haj": "hadj", "hadje": "hadj", "hdj": "hadj",
    "oulad": "ouled", "ould": "ouled", "ouleds": "ouled",
    "gueltet": "gueltat", "guelta": "gueltat", "kelta": "gueltat",
    "kasr": "ksar", "kser": "ksar", "qsar": "ksar",
    "cte": "cite", "cit": "cite",
}
# Articles removed for matching ("El Beidha" == "Beidha")
_LATIN_ARTICLES = {"el", "al", "l", "le", "la", "les", "de", "du", "des", "d", "et"}

# Words that only describe the address structure; ignored for commune detection
STOPWORDS = {
    "commune", "cne", "com", "c", "wilaya", "willaya", "wil", "w", "daira", "dra", "dr",
    "rue", "r", "cite", "lot", "lots", "lotissement", "n", "no", "num", "numero", "bp", "bloc", "bt",
    "batiment", "bat", "appt", "app", "apt", "logt", "logts", "logements", "logement", "lgts", "lgt",
    "route", "rte", "avenue", "av", "bd", "boulevard", "quartier", "qrt", "hai", "hay", "centre",
    "ville", "chez", "pres", "village", "douar", "dr", "zone", "z", "ilot", "porte", "lieu", "dit",
    "algerie", "algeria", "dz", "rdc", "etage", "agglomeration", "secteur", "sect",
    "بلدية", "ولاية", "دائره", "دائرة", "حي", "شارع", "نهج", "رقم", "عماره", "عمارة", "مسكن", "مساكن",
    "طريق", "قريه", "قرية", "دوار", "مركز", "تجزئه", "تجزئة", "الجزائر", "مدينه", "مدينة", "قطعه", "قطعة",
}
# Words announcing that the NEXT name is the wilaya / daïra (context, not residence)
CONTEXT_WORDS = {"wilaya", "willaya", "wil", "w", "daira", "dra", "ولايه", "ولاية", "دائره", "دائرة", "ولايت"}


def has_arabic(s: str) -> bool:
    return bool(_ARABIC_CHAR.search(s or ""))


def _unaccent(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def normalize_arabic(s: str) -> str:
    s = _AR_DIACRITICS.sub("", s)
    return s.translate(_AR_MAP)


def _ar_token(tok: str) -> str:
    # strip leading article "ال" (and "وال", "بال", "لل") for comparison
    for pre in ("وال", "بال", "فال", "كال", "لل", "ال"):
        if tok.startswith(pre) and len(tok) - len(pre) >= 2:
            return tok[len(pre):]
    return tok


def tokens(text: str, keep_stopwords: bool = False):
    """Return normalized tokens of an address. Each token is (token, is_context_word)."""
    if text is None:
        return []
    s = str(text)
    s = normalize_arabic(s)
    s = _unaccent(s).lower()
    s = s.replace("'", " ").replace("’", " ").replace("`", " ")
    # split letters from digits: "cite600" -> "cite 600"
    s = re.sub(r"(?<=[a-z؀-ۿ])(?=\d)|(?<=\d)(?=[a-z؀-ۿ])", " ", s)
    raw = re.findall(r"[a-z0-9]+|[ء-ي0-9]+", s)
    out = []
    for t in raw:
        if has_arabic(t):
            if not keep_stopwords and t in STOPWORDS:
                out.append(("", t in CONTEXT_WORDS))
                continue
            out.append((_ar_token(t), t in CONTEXT_WORDS))
        else:
            is_ctx = t in CONTEXT_WORDS
            if t in _LATIN_ARTICLES:
                continue
            t = _LATIN_TOKEN_MAP.get(t, t)
            if not keep_stopwords and t in STOPWORDS:
                out.append(("", is_ctx))
                continue
            out.append((t, is_ctx))
    return out


def norm_phrase(text: str) -> str:
    """Normalized form used for names, variants and keywords (keeps all meaningful words)."""
    toks = [t for t, _ in tokens(text, keep_stopwords=True) if t]
    return " ".join(toks)


def norm_compact(text: str) -> str:
    """Same as norm_phrase but without spaces: catches 'Ainsidiali' vs 'Ain Sidi Ali'."""
    return norm_phrase(text).replace(" ", "")


def norm_code(raw) -> str:
    """Normalize a commune code as typed: 319 -> 0319, '03-19' -> '0319', 319.0 -> 0319."""
    if raw is None:
        return ""
    s = str(raw).strip()
    if not s or s.lower() in ("nan", "none", "null"):
        return ""
    if re.fullmatch(r"\d+\.0+", s):
        s = s.split(".")[0]
    digits = re.sub(r"\D", "", s)
    if not digits:
        return ""
    if len(digits) == 3:
        digits = "0" + digits
    elif len(digits) == 5 and digits.startswith("030"):  # 03019 -> 0319
        digits = "03" + digits[3:]
    return digits
