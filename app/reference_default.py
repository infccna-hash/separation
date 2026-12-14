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
                "new_code": "",           # official code after the split, once published
                "variants": variants,
                "weak": code in WEAK_NAMES,
                "lat": None,
                "lng": None,
            }
            for code, fr, ar, w, variants in DEFAULT_COMMUNES
        ],
        "wilaya_codes": {AFLOU: "", LAGHOUAT: "03"},
    }
