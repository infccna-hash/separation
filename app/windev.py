"""Send the corrections back to the WinDev application the file was exported from.

Three files, from the same list of corrections:
  1. *_WINDEV_corrections.csv   — CLE;ANCIEN_CODE;NOUVEAU_CODE;CODE_COMMUNE_59;WILAYA;CODE_WILAYA
                                  (ASCII only, ';' separator, Windows line ends: opens in WinDev, Excel, HFSQL tools)
  2. *_WINDEV_corrections.sql   — one guarded UPDATE per record, for the HFSQL Control Center / WDSQL
  3. *_WINDEV_procedure.txt     — WLanguage procedure that applies the CSV with HLitRecherchePremier/HModifie,
                                  inside a transaction, with a log; a template to test on a copy first

Every update is guarded by the old value: a record whose code was changed in the application since the
export is left alone and reported, so running a script twice changes nothing.
"""
import datetime as dt
import re
from collections import Counter

NUMERIC_TYPES = {"N", "F", "I", "B", "Y"}


def _ident(name, fallback):
    name = (name or "").strip()
    return name if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) else fallback


def _sql_val(v, numeric):
    v = "" if v is None else str(v).strip()
    if numeric:
        if re.fullmatch(r"-?\d+(\.\d+)?", v):
            return str(int(float(v))) if float(v).is_integer() else v
        return "NULL"
    return "'" + v.replace("'", "''") + "'"


def build(job, corrections, reference, opts, outdir, base):
    """corrections: list of dicts with key, old (as typed), code (03xx decided), wilaya (AFLOU/LAGHOUAT).
    opts: table, key, code_field, wilaya_field, target ('old' | 'new'). Returns (files, info)."""
    fields = {f["name"]: f for f in (job.get("fields") or [])}
    table = _ident(opts.get("table"), "PENSION")
    key = _ident(opts.get("key") or job.get("id_col"), "")
    code_field = _ident(opts.get("code_field") or job.get("code_col"), "")
    wil_field = _ident(opts.get("wilaya_field"), "")
    target = opts.get("target", "old")
    if not key or not code_field:
        return [], {"error": "Choisissez la colonne identifiant (clé) et la colonne code commune."}

    key_num = fields.get(job.get("id_col"), {}).get("type") in NUMERIC_TYPES if opts.get("key_numeric") is None \
        else bool(opts.get("key_numeric"))
    code_num = fields.get(job.get("code_col"), {}).get("type") in NUMERIC_TYPES
    by_code = {c["code"]: c for c in reference["communes"]}
    wcodes = reference.get("wilaya_codes") or {}

    rows = []
    for c in corrections:
        cc = by_code.get(c["code"], {})
        new_value = (cc.get("new_code") or c["code"]) if target == "new" else c["code"]
        old = (c.get("old") or "").strip()
        # keep the application's own format: a code typed "319" stays without the leading zero
        if old and re.fullmatch(r"\d{3}", old) and new_value.startswith("0"):
            new_value = new_value[1:]
        rows.append({"CLE": str(c["key"]).strip(), "ANCIEN_CODE": old, "NOUVEAU_CODE": new_value,
                     "CODE_COMMUNE_59": cc.get("new_code", ""), "WILAYA": c["wilaya"],
                     "CODE_WILAYA": wcodes.get(c["wilaya"], "")})

    # the same key twice in the file means the key is not unique: those records are left out of the scripts
    counts = Counter(r["CLE"] for r in rows)
    dup_keys = {k for k, n in counts.items() if n > 1 or not k}
    safe = [r for r in rows if r["CLE"] not in dup_keys]
    skipped = [r for r in rows if r["CLE"] in dup_keys]
    stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    files = []

    # 1) CSV
    p = outdir / f"{base}_WINDEV_corrections.csv"
    cols = ["CLE", "ANCIEN_CODE", "NOUVEAU_CODE", "CODE_COMMUNE_59", "WILAYA", "CODE_WILAYA"]
    lines = [";".join(cols)] + [";".join(r[c].replace(";", ",") for c in cols) for r in safe]
    p.write_bytes(("\r\n".join(lines) + "\r\n").encode("cp1252", errors="replace"))
    files.append(p.name)

    # 2) SQL
    p = outdir / f"{base}_WINDEV_corrections.sql"
    out = [
        f"-- Corrections du code commune ({len(safe)} enregistrements) — générées le {stamp}",
        f"-- Fichier de données : {table}   clé : {key}   rubrique code : {code_field}"
        + (f"   rubrique wilaya : {wil_field}" if wil_field else ""),
        "-- 1. Faites une SAUVEGARDE complète de la base avant toute exécution.",
        "-- 2. Exécutez d'abord sur une copie (Centre de Contrôle HFSQL > Requêtes SQL, ou WDSQL).",
        "-- 3. Chaque ordre ne modifie l'enregistrement que si son code est encore celui de l'export :",
        "--    relancer le script ne change rien, et une fiche corrigée entre-temps n'est pas écrasée.",
    ]
    if skipped:
        out.append(f"-- {len(skipped)} enregistrement(s) exclus : clé vide ou en double (voir le fichier CSV complet).")
    out.append("")
    for r in safe:
        sets = [f"{code_field} = {_sql_val(r['NOUVEAU_CODE'], code_num)}"]
        if wil_field and r["CODE_WILAYA"]:
            sets.append(f"{wil_field} = '{r['CODE_WILAYA']}'")
        if r["ANCIEN_CODE"]:
            guard = f"{code_field} = {_sql_val(r['ANCIEN_CODE'], code_num)}"
        else:
            guard = f"({code_field} IS NULL" + ("" if code_num else f" OR {code_field} = ''") + ")"
        out.append(f"UPDATE {table} SET {', '.join(sets)} WHERE {key} = {_sql_val(r['CLE'], key_num)} AND {guard};")
    p.write_bytes(("\r\n".join(out) + "\r\n").encode("cp1252", errors="replace"))
    files.append(p.name)

    # 3) WLanguage procedure
    key_expr = "Val(sCle)" if key_num else "sCle"
    wil_line = (f"\t\tSI sWilaya <> \"\" ALORS {table}.{wil_field} = sWilaya\r\n" if wil_field else "")
    code_assign = f"{table}.{code_field} = " + ("Val(sNouveau)" if code_num else "sNouveau")
    code_now = f"SansEspace({table}.{code_field})" if not code_num else f"NumériqueVersChaîne({table}.{code_field})"
    old_cmp = "sAncien" if not code_num else "NumériqueVersChaîne(Val(sAncien))"
    wl = f"""// ============================================================================
// Procédure générée par « Séparation Laghouat / Aflou » le {stamp}
// Applique les corrections de code commune du fichier CSV au fichier de données {table}.
//
// AVANT TOUT : sauvegardez les fichiers de données, et testez d'abord sur une copie.
// Modèle à vérifier par le développeur : noms du fichier de données et des rubriques,
// type de la clé ({'numérique' if key_num else 'texte'}), et gestion des transactions selon votre version.
//
// Appel :  AppliquerCorrectionsCommune("C:\\chemin\\{base}_WINDEV_corrections.csv")
// Une fiche n'est modifiée que si son code est encore celui de l'export (ANCIEN_CODE).
// Un journal est écrit à côté du fichier CSV.
// ============================================================================
PROCÉDURE AppliquerCorrectionsCommune(sCheminCSV est une chaîne)

nFic est un entier = fOuvre(sCheminCSV, foLecture)
SI nFic = -1 ALORS
	Erreur("Impossible d'ouvrir le fichier de corrections.", ErreurInfo())
	RETOUR
FIN

nAppliquees, nIntrouvables, nDejaModifiees, nErreurs sont des entiers
sJournal est une chaîne
sLigne est une chaîne = fLitLigne(nFic)		// ligne d'en-tête
sLigne = fLitLigne(nFic)

HTransactionDébut({table})
TANTQUE sLigne <> EOT
	SI SansEspace(sLigne) = "" ALORS
		sLigne = fLitLigne(nFic)
		CONTINUER
	FIN
	sCle est une chaîne = ExtraitChaîne(sLigne, 1, ";")
	sAncien est une chaîne = ExtraitChaîne(sLigne, 2, ";")
	sNouveau est une chaîne = ExtraitChaîne(sLigne, 3, ";")
	sWilaya est une chaîne = ExtraitChaîne(sLigne, 6, ";")

	HLitRecherchePremier({table}, {key}, {key_expr}, hIdentique)
	SI PAS HTrouve({table}) ALORS
		nIntrouvables++
		sJournal += "Introuvable : " + sCle + RC
	SINON SI {code_now} <> {old_cmp} ALORS
		nDejaModifiees++
		sJournal += "Déjà modifié, laissé tel quel : " + sCle + RC
	SINON
		{code_assign}
{wil_line}		SI HModifie({table}) ALORS
			nAppliquees++
		SINON
			nErreurs++
			sJournal += "Erreur sur " + sCle + " : " + HErreurInfo() + RC
		FIN
	FIN
	sLigne = fLitLigne(nFic)
FIN
fFerme(nFic)

SI nErreurs = 0 ALORS
	HTransactionFin({table})
SINON
	HTransactionAnnule({table})		// une erreur : rien n'est enregistré
FIN

fSauveTexte(fExtraitChemin(sCheminCSV, fDisque + fRépertoire) + "corrections_journal.txt", sJournal)
Info("Corrections appliquées : " + nAppliquees, ...
	"Introuvables : " + nIntrouvables, ...
	"Déjà modifiées (non touchées) : " + nDejaModifiees, ...
	"Erreurs : " + nErreurs + (nErreurs > 0 ? " — aucune modification enregistrée" SINON ""))
"""
    p = outdir / f"{base}_WINDEV_procedure.txt"
    p.write_text(wl.replace("\r\n", "\n").replace("\n", "\r\n"), encoding="utf-8-sig")
    files.append(p.name)

    return files, {"applied": len(safe), "skipped_keys": len(skipped), "table": table, "key": key,
                   "code_field": code_field, "wilaya_field": wil_field, "target": target,
                   "key_numeric": key_num, "code_numeric": code_num}
