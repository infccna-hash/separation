"""Read DBF / Excel / CSV into plain string rows, and write DBF / Excel back."""
import csv
import datetime as dt
import io
import re
import struct
from pathlib import Path

import pandas as pd

ENCODING_CANDIDATES = ["cp1256", "cp720", "cp864", "cp1252", "cp850", "cp437", "utf-8"]
_AR = re.compile(r"[ء-ي]")
_GOOD = re.compile(r"[A-Za-z0-9ء-ي\s.,'/\-()°:éèêàâçùûôîïëÉÈÀÇ]")


def _score_encoding(samples, enc):
    good = bad = 0
    for b in samples:
        try:
            s = b.decode(enc, errors="strict")
        except (UnicodeDecodeError, LookupError):
            bad += len(b) * 3
            continue
        g = len(_GOOD.findall(s))
        good += g
        bad += len(s) - g
    return good - 2 * bad


def guess_encoding(samples, hint=None):
    high = [b for b in samples if any(x >= 0x80 for x in b)]
    if not high:
        return hint or "cp1252"
    scores = {}
    for enc in ENCODING_CANDIDATES + ([hint] if hint and hint not in ENCODING_CANDIDATES else []):
        sc = _score_encoding(high[:3000], enc)
        if hint and enc == hint:
            sc += 5
        scores[enc] = sc
    return max(scores, key=scores.get)


# ---------------------------------------------------------------- DBF
def _cell_text(v):
    """A parsed DBF value as the text the app stores (and write_dbf can turn back into the field type)."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "T" if v else "F"
    if isinstance(v, dt.datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, dt.date):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, float):
        return ("%.10f" % v).rstrip("0").rstrip(".") if v == v else ""
    if isinstance(v, (bytes, bytearray)):
        return ""
    return str(v)


def _read_dbf(path, encoding="auto"):
    from dbfread import DBF

    # 1) raw pass: guess the encoding of the text fields
    raw = DBF(str(path), raw=True, load=False, ignore_missing_memofile=True)
    fields = [{"name": f.name, "type": f.type, "length": f.length, "decimal": f.decimal_count}
              for f in raw.fields if f.type != "0"]          # '0' = FoxPro hidden null flags
    lang = getattr(raw.header, "language_driver", 0) or 0
    version = getattr(raw.header, "dbversion", 0x03) or 0x03
    if encoding == "auto":
        samples = []
        for i, r in enumerate(raw.records):
            if i >= 5000:
                break
            for f in fields:
                if f["type"] == "C":
                    v = r.get(f["name"])
                    if isinstance(v, (bytes, bytearray)) and v.strip():
                        samples.append(bytes(v.strip()))
        encoding = guess_encoding(samples, raw.encoding if lang else None)

    # 2) typed pass: numbers, dates, integers, currency, date-times parsed properly
    table = DBF(str(path), encoding=encoding, char_decode_errors="replace", load=False,
                ignore_missing_memofile=True)
    rows = []
    for r in table.records:
        rows.append({f["name"]: (_cell_text(r.get(f["name"])).rstrip(" \x00") if f["type"] in ("C", "M")
                                 else _cell_text(r.get(f["name"]))) for f in fields})
    return {"columns": [f["name"] for f in fields], "rows": rows, "fields": fields,
            "encoding": encoding, "language_driver": lang, "dbf_version": version, "sheets": []}


_VFP_TYPES = {"I", "Y", "T", "B"}


def _jd(datestr):
    """'YYYY-MM-DD[ HH:MM:SS]' -> FoxPro (julian day, milliseconds)."""
    m = re.match(r"(\d{4})-?(\d{2})-?(\d{2})(?:[ T](\d{2}):(\d{2}):?(\d{2})?)?", datestr or "")
    if not m:
        return 0, 0
    d = dt.date(int(m[1]), int(m[2]), int(m[3]))
    ms = ((int(m[4] or 0) * 60 + int(m[5] or 0)) * 60 + int(m[6] or 0)) * 1000
    return d.toordinal() + 1721425, ms


def write_dbf(path, fields, rows, encoding="cp1256", language_driver=0):
    """dBase III writer keeping the original structure; Visual FoxPro format when the source used
    FoxPro-only types (integer, currency, date-time, double), so the file opens in the same tools."""
    out_fields = []
    for f in fields:
        t = f["type"]
        if t in ("C", "N", "F", "D", "L") or t in _VFP_TYPES:
            out_fields.append(dict(f))
        else:      # memo, general, picture…: written as text (memo content beyond 254 characters is cut)
            out_fields.append({"name": f["name"], "type": "C", "length": 254, "decimal": 0})
    for f in out_fields:
        t = f["type"]
        if t == "C":
            f["length"] = max(1, min(254, int(f["length"])))
        elif t == "D":
            f["length"] = 8
        elif t == "L":
            f["length"] = 1
        elif t == "I":
            f["length"] = 4
        elif t in ("Y", "T", "B"):
            f["length"] = 8
    vfp = any(f["type"] in _VFP_TYPES for f in out_fields)

    today = dt.date.today()
    n = len(rows)
    header_len = 32 + 32 * len(out_fields) + 1 + (263 if vfp else 0)
    record_len = 1 + sum(f["length"] for f in out_fields)
    buf = io.BytesIO()
    buf.write(struct.pack("<BBBBIHH", 0x30 if vfp else 0x03, today.year - 1900, today.month, today.day, n,
                          header_len, record_len))
    buf.write(b"\x00" * 17 + bytes([language_driver & 0xFF]) + b"\x00" * 2)
    offset = 1
    for f in out_fields:
        name = f["name"].encode("ascii", "ignore")[:10].ljust(11, b"\x00")
        disp = struct.pack("<I", offset) if vfp else b"\x00" * 4
        buf.write(name + f["type"].encode() + disp +
                  bytes([f["length"] & 0xFF, int(f.get("decimal") or 0) & 0xFF]) + b"\x00" * 14)
        offset += f["length"]
    buf.write(b"\x0D")
    if vfp:
        buf.write(b"\x00" * 263)
    for r in rows:
        buf.write(b" ")
        for f in out_fields:
            v = r.get(f["name"], "")
            v = "" if v is None else str(v)
            L, t = f["length"], f["type"]
            if t == "C":
                b = v.encode(encoding, errors="replace")[:L]
                b = b.decode(encoding, errors="ignore").encode(encoding, errors="replace")
                buf.write(b.ljust(L, b" "))
            elif t in ("N", "F"):
                b = v.strip().encode("ascii", "ignore")[:L]
                buf.write(b.rjust(L, b" "))
            elif t == "D":
                d = re.sub(r"\D", "", v)[:8]
                buf.write(d.encode().ljust(8, b" "))
            elif t == "L":
                buf.write((v[:1].upper() if v else "?").encode("ascii", "ignore")[:1] or b"?")
            elif t == "I":
                try:
                    buf.write(struct.pack("<i", int(float(v or 0))))
                except (ValueError, struct.error):
                    buf.write(b"\x00" * 4)
            elif t == "B":
                try:
                    buf.write(struct.pack("<d", float(v or 0)))
                except ValueError:
                    buf.write(b"\x00" * 8)
            elif t == "Y":
                try:
                    buf.write(struct.pack("<q", round(float(v or 0) * 10000)))
                except (ValueError, struct.error):
                    buf.write(b"\x00" * 8)
            elif t == "T":
                jd, ms = _jd(v)
                buf.write(struct.pack("<ii", jd, ms))
    buf.write(b"\x1A")
    Path(path).write_bytes(buf.getvalue())


# ---------------------------------------------------------------- Excel / CSV
def _read_excel(path, sheet=None):
    xl = pd.ExcelFile(path)
    sheets = xl.sheet_names
    sh = sheet if sheet in sheets else sheets[0]
    df = pd.read_excel(xl, sheet_name=sh, dtype=str, keep_default_na=False)
    df.columns = [str(c).strip() or f"COL{i+1}" for i, c in enumerate(df.columns)]
    df = df.fillna("")
    rows = df.astype(str).to_dict(orient="records")
    return {"columns": list(df.columns), "rows": rows, "fields": None, "encoding": "utf-8",
            "language_driver": 0, "sheets": sheets, "sheet": sh}


def _read_csv(path, encoding="auto"):
    data = Path(path).read_bytes()
    encs = ["utf-8-sig", "cp1256", "cp1252"] if encoding == "auto" else [encoding]
    text = None
    for e in encs:
        try:
            text = data.decode(e)
            encoding = e
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text, encoding = data.decode("cp1252", errors="replace"), "cp1252"
    try:
        dialect = csv.Sniffer().sniff(text[:20000], delimiters=";,\t|")
        delim = dialect.delimiter
    except csv.Error:
        delim = ";" if text.count(";") > text.count(",") else ","
    df = pd.read_csv(io.StringIO(text), sep=delim, dtype=str, keep_default_na=False)
    df.columns = [str(c).strip() or f"COL{i+1}" for i, c in enumerate(df.columns)]
    return {"columns": list(df.columns), "rows": df.astype(str).to_dict(orient="records"), "fields": None,
            "encoding": encoding, "language_driver": 0, "sheets": []}


def read_table(path, encoding="auto", sheet=None):
    ext = Path(path).suffix.lower()
    if ext == ".dbf":
        return _read_dbf(path, encoding)
    if ext in (".xlsx", ".xlsm", ".xls"):
        return _read_excel(path, sheet)
    if ext in (".csv", ".txt"):
        return _read_csv(path, encoding)
    raise ValueError(f"Format non supporté : {ext} (DBF, XLSX, XLS ou CSV)")


_ILLEGAL_XL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _xl(v):
    """Excel refuses control characters (frequent in legacy exports): drop them."""
    if v is None:
        return ""
    s = v if isinstance(v, str) else str(v)
    return _ILLEGAL_XL.sub("", s)


def write_excel(path, sheets, progress=None):
    """sheets: list of (title, columns, rows, text_columns). Streaming writer: fast and low on memory."""
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook(write_only=True)
    head_fill = PatternFill("solid", fgColor="E8EEF7")
    for title, columns, rows, _text_cols in sheets:
        ws = wb.create_sheet(re.sub(r"[\[\]:*?/\\]", "_", title)[:31])
        for i, col in enumerate(columns, start=1):
            width = min(60, max(10, len(str(col)) + 2, *(len(_xl(r.get(col, ""))) + 1 for r in rows[:500])))
            ws.column_dimensions[get_column_letter(i)].width = width
        ws.freeze_panes = "A2"
        head = []
        for col in columns:
            c = WriteOnlyCell(ws, value=_xl(col))
            c.font = Font(bold=True)
            c.fill = head_fill
            head.append(c)
        ws.append(head)
        for k, r in enumerate(rows):
            ws.append([_xl(r.get(c, "")) for c in columns])
            if progress and k % 5000 == 0:
                progress(k)
        if rows:
            ws.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{len(rows) + 1}"
    wb.save(path)
