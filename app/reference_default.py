"""
Default reference table for the split of Laghouat (03) into Laghouat + Aflou.

Source of the 12 Aflou communes: loi n° 26-06 du 4 avril 2026 (JORADP n° 25),
article 52 bis 10 of loi 84-09.
Codes are the ONS codes of the former wilaya of Laghouat (0301..0324).

Everything here is editable from the app ("Référentiel" page) and is saved to
data/reference.json; this file is only the starting point.
"""

AFLOU = "AFLOU"
LAGHOUAT = "LAGHOUAT"

# code, French name, Arabic name, destination wilaya, extra spelling variants
DEFAULT_COMMUNES = [
    ("0301", "Laghouat", "الأغواط", LAGHOUAT,
     ["laghouat", "lagouat", "laghwat", "el aghouat", "laghouate", "lghouat", "laghout", "aghouat",
      "الاغواط", "لغواط", "الاغوات"]),
    ("0302", "Ksar El Hirane", "قصر الحيران", LAGHOUAT,
     ["ksar el hirane", "ksar hirane", "ksar el hiran", "kasr el hirane", "ksar elhirane", "k el hirane",
      "kser el hirane", "قصر الحيران", "قصرالحيران"]),
    ("0303", "Benacer Ben Chohra", "بن ناصر بن شهرة", LAGHOUAT,
     ["benacer ben chohra", "ben nacer ben chohra", "benaceur ben chohra", "ben chohra", "benchohra",
      "ben chohra", "bennacer", "بن ناصر بن شهرة", "بن شهرة", "بنناصر"]),
    ("0304", "Sidi Makhlouf", "سيدي مخلوف", LAGHOUAT,
     ["sidi makhlouf", "si makhlouf", "sidi mekhlouf", "sidimakhlouf", "سيدي مخلوف"]),
    ("0305", "Hassi Delaa", "حاسي الدلاعة", LAGHOUAT,
     ["hassi delaa", "hassi dellaa", "hassi dalaa", "hassi delaa", "h delaa", "حاسي الدلاعة", "حاسي دلاعة"]),
    ("0306", "Hassi R'Mel", "حاسي الرمل", LAGHOUAT,
     ["hassi r mel", "hassi rmel", "hassi remel", "hassi ramel", "hassi er rmel", "h rmel", "حاسي الرمل", "حاسي رمل"]),
    ("0307", "Aïn Madhi", "عين ماضي", LAGHOUAT,
     ["ain madhi", "ain madi", "ain madhy", "ain mahdi", "ain madhi", "عين ماضي", "عين ماظي"]),
    ("0308", "Tadjemout", "تاجموت", LAGHOUAT,
     ["tadjemout", "tadjmout", "tajmout", "tadjemoute", "tajemout", "تاجموت"]),
    ("0309", "Kheneg", "الخنق", LAGHOUAT,
     ["kheneg", "el kheneg", "khneg", "khenag", "الخنق", "خنق"]),
    ("0310", "Gueltat Sidi Saad", "قلتة سيدي سعد", AFLOU,
     ["gueltat sidi saad", "gueltet sidi saad", "guelta sidi saad", "gueltat sidi saâd", "gueltat", "gueltet",
      "kelta sidi saad", "gltat sidi saad", "g sidi saad", "قلتة سيدي سعد", "قلتة", "قلتت سيدي سعد"]),
    ("0311", "Aïn Sidi Ali", "عين سيدي علي", AFLOU,
     ["ain sidi ali", "ain s ali", "ain si ali", "ain sidiali", "a sidi ali", "عين سيدي علي"]),
    ("0312", "El Beidha", "البيضاء", AFLOU,
     ["el beidha", "beidha", "el baidha", "beida", "el beida", "elbeidha", "baidha", "البيضاء", "البيضا", "بيضاء"]),
    ("0313", "Brida", "بريدة", AFLOU,
     ["brida", "bridah", "breida", "bourida", "بريدة", "بريده"]),
    ("0314", "El Ghicha", "الغيشة", AFLOU,
     ["el ghicha", "ghicha", "el ghiche", "el guicha", "elghicha", "ghicha", "الغيشة", "غيشة"]),
    ("0315", "Hadj Mechri", "الحاج المشري", AFLOU,
     ["hadj mechri", "hadj mecheri", "haj mechri", "el hadj mechri", "hadjmechri", "hadj mchri", "الحاج المشري",
      "حاج المشري"]),
    ("0316", "Sebgag", "سبقاق", AFLOU,
     ["sebgag", "sebgague", "sabgag", "sebguag", "sebgagu", "سبقاق"]),
    ("0317", "Taouiala", "تاويالة", AFLOU,
     ["taouiala", "taouyala", "tawiala", "taouialla", "taouiela", "tawyala", "تاويالة", "تاويلة"]),
    ("0318", "Tadjrouna", "تاجرونة", LAGHOUAT,
     ["tadjrouna", "tajrouna", "tadjerouna", "tadjrona", "تاجرونة", "تاجرونه"]),
    ("0319", "Aflou", "أفلو", AFLOU,
     ["aflou", "afflou", "aflow", "aflo", "aflu", "afelou", "aflou ville", "أفلو", "آفلو", "افلو"]),
    ("0320", "El Assafia", "العسافية", LAGHOUAT,
     ["el assafia", "assafia", "el asafia", "el assafiya", "assafiya", "العسافية", "عسافية"]),
    ("0321", "Oued Morra", "وادي مرة", AFLOU,
     ["oued morra", "oued mora", "oued moura", "o morra", "oued morrah", "وادي مرة", "واد مرة"]),
    ("0322", "Oued M'Zi", "وادي مزي", AFLOU,
     ["oued m zi", "oued mzi", "oued mezi", "oued m'zi", "o mzi", "oued mezzi", "وادي مزي", "واد مزي", "وادي امزي"]),
    ("0323", "El Haouaita", "الحويطة", LAGHOUAT,
     ["el haouaita", "haouaita", "el houaita", "houaita", "el haouita", "الحويطة", "حويطة"]),
    ("0324", "Sidi Bouzid", "سيدي بوزيد", AFLOU,
     ["sidi bouzid", "si bouzid", "sidi bouzide", "sidibouzid", "سيدي بوزيد"]),
]

# New numbering after the split (wilaya 59). Provided by the agency, editable in
# the "Référentiel" page: verify against the Journal officiel before relying on it.
NEW_CODES = {"0319": "5901", "0310": "5902", "0311": "5903", "0312": "5904", "0313": "5905", "0314": "5906",
             "0315": "5907", "0316": "5908", "0317": "5909", "0321": "5910", "0322": "5911", "0324": "5912"}
DAIRAS = {"0319": "Aflou", "0316": "Aflou", "0324": "Aflou",
          "0313": "Brida", "0315": "Brida", "0317": "Brida",
          "0310": "Gueltat Sidi Saad", "0311": "Gueltat Sidi Saad", "0312": "Gueltat Sidi Saad",
          "0321": "Oued Morra", "0322": "Oued Morra",
          "0314": "El Ghicha"}

# City name as written in the application's VILLE field (15 characters max). Editable in Référentiel;
# when the imported file has a city column, the spelling the application already uses wins.
VILLES = {"0301": "LAGHOUAT", "0302": "KSAR EL HIRANE", "0303": "BENACER BCHOHRA", "0304": "SIDI MAKHLOUF",
          "0305": "HASSI DELAA", "0306": "HASSI R'MEL", "0307": "AIN MADHI", "0308": "TADJEMOUT", "0309": "KHENEG",
          "0310": "GUELTAT S SAAD", "0311": "AIN SIDI ALI", "0312": "EL BEIDHA", "0313": "BRIDA",
          "0314": "EL GHICHA", "0315": "HADJ MECHRI", "0316": "SEBGAG", "0317": "TAOUIALA", "0318": "TADJROUNA",
          "0319": "AFLOU", "0320": "EL ASSAFIA", "0321": "OUED MORRA", "0322": "OUED M'ZI", "0323": "EL HAOUAITA",
          "0324": "SIDI BOUZID"}

# Names that very often appear in an address as the WILAYA (or daïra), not the
# commune of residence. When another commune is also found in the same address,
# these lose.
WEAK_NAMES = {"0301", "0319"}


def default_reference():
    return {
        "communes": [
            {
                "code": code,
                "alt_codes": [],          # other codes your system uses for this commune
                "name_fr": fr,
                "name_ar": ar,
                "wilaya": w,
                "new_code": NEW_CODES.get(code, ""),   # code after the split
                "daira": DAIRAS.get(code, ""),
                "ville": VILLES.get(code, ""),
                "variants": variants,
                "weak": code in WEAK_NAMES,
                "lat": None,
                "lng": None,
            }
            for code, fr, ar, w, variants in DEFAULT_COMMUNES
        ],
        "wilaya_codes": {AFLOU: "59", LAGHOUAT: "03"},
    }
