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
def _read_dbf(path, encoding="auto"):
    from dbfread import DBF

    table = DBF(str(path), raw=True, load=False, ignore_missing_memofile=True)
    fields = [{"name": f.name, "type": f.type, "length": f.length, "decimal": f.decimal_count}
              for f in table.fields]
    lang = getattr(table.header, "language_driver", 0) or 0
    raw_rows = list(table.records)

    if encoding == "auto":
        samples = []
        for r in raw_rows[:5000]:
            for f in fields:
                if f["type"] in ("C", "M") and isinstance(r.get(f["name"]), (bytes, bytearray)):
                    v = r[f["name"]].strip()
                    if v:
                        samples.append(bytes(v))
        hint = table.encoding if lang else None
        encoding = guess_encoding(samples, hint)

    rows = []
    for r in raw_rows:
        row = {}
        for f in fields:
            v = r.get(f["name"])
            if v is None:
                row[f["name"]] = ""
            elif isinstance(v, (bytes, bytearray)):
                if f["type"] in ("C", "M"):
                    row[f["name"]] = bytes(v).decode(encoding, errors="replace").rstrip(" \x00")
                else:
                    row[f["name"]] = bytes(v).decode("latin-1").strip(" \x00")
            else:
                row[f["name"]] = str(v)
        rows.append(row)
    return {"columns": [f["name"] for f in fields], "rows": rows, "fields": fields,
            "encoding": encoding, "language_driver": lang, "sheets": []}


def write_dbf(path, fields, rows, encoding="cp1256", language_driver=0):
    """Minimal dBase III writer that keeps the original field structure."""
    out_fields = []
    for f in fields:
        t = f["type"]
        if t not in ("C", "N", "F", "D", "L"):
            out_fields.append({"name": f["name"], "type": "C", "length": 254, "decimal": 0})
        else:
            out_fields.append(dict(f))
    for f in out_fields:
        if f["type"] == "C":
            f["length"] = max(1, min(254, int(f["length"])))
        elif f["type"] == "D":
            f["length"] = 8
        elif f["type"] == "L":
            f["length"] = 1

    today = dt.date.today()
    n = len(rows)
    header_len = 32 + 32 * len(out_fields) + 1
    record_len = 1 + sum(f["length"] for f in out_fields)
    buf = io.BytesIO()
    buf.write(struct.pack("<BBBBIHH", 0x03, today.year - 1900, today.month, today.day, n, header_len, record_len))
    buf.write(b"\x00" * 17 + bytes([language_driver & 0xFF]) + b"\x00" * 2)
    for f in out_fields:
        name = f["name"].encode("ascii", "ignore")[:10].ljust(11, b"\x00")
        buf.write(name + f["type"].encode() + b"\x00" * 4 +
                  bytes([f["length"] & 0xFF, int(f.get("decimal") or 0) & 0xFF]) + b"\x00" * 14)
    buf.write(b"\x0D")
    for r in rows:
        buf.write(b" ")
        for f in out_fields:
            v = r.get(f["name"], "")
            v = "" if v is None else str(v)
            L = f["length"]
            if f["type"] == "C":
                b = v.encode(encoding, errors="replace")[:L]
                b = b.decode(encoding, errors="ignore").encode(encoding, errors="replace")
                buf.write(b.ljust(L, b" "))
            elif f["type"] in ("N", "F"):
                b = v.strip().encode("ascii", "ignore")[:L]
                buf.write(b.rjust(L, b" "))
            elif f["type"] == "D":
                d = re.sub(r"\D", "", v)[:8]
                buf.write(d.encode().ljust(8, b" "))
            elif f["type"] == "L":
                buf.write((v[:1].upper() if v else "?").encode("ascii", "ignore")[:1] or b"?")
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


def write_excel(path, sheets):
    """sheets: list of (title, columns, rows, text_columns)."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    wb.remove(wb.active)
    head_fill = PatternFill("solid", fgColor="E8EEF7")
    for title, columns, rows, text_cols in sheets:
        ws = wb.create_sheet(title[:31])
        ws.append(columns)
        for c in ws[1]:
            c.font = Font(bold=True)
            c.fill = head_fill
            c.alignment = Alignment(vertical="center")
        for r in rows:
            ws.append([r.get(c, "") for c in columns])
        for i, col in enumerate(columns, start=1):
            letter = get_column_letter(i)
            width = min(60, max(10, len(str(col)) + 2, *(len(str(r.get(col, ""))) + 1 for r in rows[:500])))
            ws.column_dimensions[letter].width = width
            if col in text_cols:
                for cell in ws[letter][1:]:
                    cell.number_format = "@"
        ws.freeze_panes = "A2"
        if rows:
            ws.auto_filter.ref = ws.dimensions
    wb.save(path)
