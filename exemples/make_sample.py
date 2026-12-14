"""Generate a fake, messy pensioner file to try the app (no real data).

    python exemples/make_sample.py
creates exemples/exemple_pensions.dbf (Arabic Windows cp1256) and exemples/exemple_pensions.xlsx
"""
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.io_files import write_dbf, write_excel  # noqa: E402
from app.reference_default import DEFAULT_COMMUNES  # noqa: E402

random.seed(7)
HERE = Path(__file__).resolve().parent

QUARTIERS_FR = ["Cite 500 logts", "Hai El Nasr", "Rue 1er Novembre", "Cite 20 Aout", "Hai Essalam", "Lot 120",
                "Cite El Badr", "Rue Emir Abdelkader", "Hai 5 Juillet", "Cite des Martyrs", "Bt B N° 12", ""]
QUARTIERS_AR = ["حي النصر", "حي السلام", "شارع أول نوفمبر", "حي 5 جويلية", "حي الشهداء", "حي البدر", ""]
# invented neighbourhood names, each really belonging to one commune -> the app should LEARN them
LOCAL = {"0319": ["Hai Rahmania", "Cite Ain Ezzarga", "Hai Bab Essouk"],
         "0301": ["Hai Gharbi", "Cite Maamoura", "Hai Shab Ennour"],
         "0313": ["Douar Ouled Ziane"], "0310": ["Hai Belghit"], "0306": ["Cite Bel Air HR"]}
NOMS = ["BENSALEM", "HADJ AISSA", "BELKHEIR", "MEKHALFI", "TOUATI", "GHERBI", "BOUZIDI", "KHELIFI", "SAADI", "LAKHDARI"]
PRENOMS = ["Mohamed", "Ahmed", "Fatima", "Khadra", "Abdelkader", "Aicha", "Lakhdar", "Messaouda", "Djelloul", "Zohra"]


def typo(s):
    if len(s) < 5 or random.random() > 0.35:
        return s
    i = random.randrange(1, len(s) - 1)
    op = random.choice(["dup", "drop", "swap"])
    if op == "dup":
        return s[:i] + s[i] + s[i:]
    if op == "drop":
        return s[:i] + s[i + 1:]
    return s[:i] + s[i + 1] + s[i] + s[i + 2:]


def make_row(n):
    code, fr, ar, w, variants = random.choices(DEFAULT_COMMUNES,
                                               weights=[30 if c[0] == "0301" else 18 if c[0] == "0319" else 3
                                                        for c in DEFAULT_COMMUNES])[0]
    arabic = random.random() < 0.3
    name = random.choice([v for v in variants if (any("؀" <= ch <= "ۿ" for ch in v)) == arabic] or [fr])
    name = typo(name) if not arabic else name
    q = random.choice(QUARTIERS_AR if arabic else QUARTIERS_FR)
    if code in LOCAL and random.random() < 0.45:
        q = random.choice(LOCAL[code])
    r = random.random()
    if r < 0.55:
        adr = f"{q} {name}".strip()
    elif r < 0.70:
        adr = f"{q} {name} wilaya de Laghouat".strip() if not arabic else f"{q} {name} ولاية الأغواط"
    elif r < 0.80:
        adr = q or "SDF"                         # commune missing in address
    elif r < 0.88:
        adr = f"{q} {name.upper()} - LAGHOUAT"
    else:
        adr = f"{name}"
    # code commune errors
    c = code
    rr = random.random()
    if rr < 0.06:
        c = ""                                  # missing
    elif rr < 0.10:
        c = "0301"                              # default code typed by agent
    elif rr < 0.12:
        c = random.choice(["0399", "1234", "03"])  # invalid
    elif rr < 0.14:
        c = "1701"                              # moved to Djelfa
    elif rr < 0.30:
        c = c[1:]                               # typed without leading zero
    # paying post office (simulated): usually the commune's own office, sometimes the main office of the new wilaya
    rb = random.random()
    seat = "AFLOU" if w == "AFLOU" else "LAGHOUAT"
    bureau = "" if rb < 0.05 else (f"BP {seat}" if rb < 0.25 else f"BP {fr.upper()}")
    if random.random() < 0.3:
        bureau = bureau.replace("BP ", "B.P ").title()      # inconsistent typing, like real files
    return {
        "NUM_PENS": f"{3000000 + n:09d}",
        "BUREAU": bureau,
        "NOM": random.choice(NOMS), "PRENOM": random.choice(PRENOMS),
        "DATE_NAIS": f"19{random.randint(40, 66)}{random.randint(1, 12):02d}{random.randint(1, 28):02d}",
        "CODE_COM": c, "ADRESSE": adr[:80],
        "MONTANT": f"{random.randint(15000, 90000)}.00",
        "_TRUE": code,
    }


def main(n=3000):
    rows = [make_row(i) for i in range(n)]
    fields = [
        {"name": "NUM_PENS", "type": "C", "length": 12, "decimal": 0},
        {"name": "NOM", "type": "C", "length": 30, "decimal": 0},
        {"name": "PRENOM", "type": "C", "length": 30, "decimal": 0},
        {"name": "DATE_NAIS", "type": "D", "length": 8, "decimal": 0},
        {"name": "CODE_COM", "type": "C", "length": 4, "decimal": 0},
        {"name": "ADRESSE", "type": "C", "length": 80, "decimal": 0},
        {"name": "MONTANT", "type": "N", "length": 10, "decimal": 2},
        {"name": "BUREAU", "type": "C", "length": 30, "decimal": 0},
    ]
    write_dbf(HERE / "exemple_pensions.dbf", fields, rows, encoding="cp1256")
    cols = [f["name"] for f in fields]
    write_excel(HERE / "exemple_pensions.xlsx", [("Pensions", cols, rows, {"CODE_COM", "NUM_PENS"})])
    print(f"{n} lignes -> exemple_pensions.dbf / .xlsx")


if __name__ == "__main__":
    main()
