"""DeepSeek (OpenAI-compatible API) for the hard cases the rule engine cannot settle.

Privacy: only the row number, the code as typed and the address text are sent.
Names, NIN, pension numbers and every other column stay on this computer.
"""
import json
import time

import httpx

SYSTEM = """Tu es un expert du découpage administratif algérien, en particulier de l'ancienne wilaya de Laghouat (03)
qui vient d'être divisée en deux : wilaya de LAGHOUAT et nouvelle wilaya d'AFLOU (loi 26-06 du 4 avril 2026).
Pour chaque enregistrement, tu dois trouver la commune de résidence à partir de l'adresse (souvent mal saisie,
en français ou en arabe, avec fautes, abréviations, noms de quartiers, douars ou lieux-dits).

Règles :
- Le "code_saisi" peut être faux ; l'adresse prime quand elle nomme clairement une commune ou un lieu de cette commune.
- "Laghouat" ou "Aflou" apparaissent souvent comme nom de WILAYA ou de DAÏRA et non comme commune :
  si une autre commune est citée, c'est elle la commune de résidence.
- Utilise tes connaissances des quartiers, douars, ksour et lieux-dits de la région.
- Si tu n'es pas sûr, mets "code": null et une confiance basse. N'invente jamais.
- Réponds UNIQUEMENT en JSON : {"results":[{"i":<numéro>,"code":"03xx" ou null,"confidence":0-100,
  "reason":"explication très courte en français"}]}"""


def _commune_table(reference):
    lines = []
    for c in reference["communes"]:
        lines.append(f'{c["code"]} | {c["name_fr"]} | {c["name_ar"]} | wilaya {c["wilaya"]}')
    return "\n".join(lines)


def _hints(keywords):
    if not keywords:
        return ""
    lines = [f'- "{k["keyword"]}" => {k["code"]}' for k in keywords[:200]]
    return "\nIndications validées par l'agence (lieu => code commune) :\n" + "\n".join(lines)


def classify_batch(settings, reference, keywords, items, timeout=120):
    """items: list of {"i": idx, "code_saisi": str, "adresse": str}. Returns dict idx -> result."""
    key = settings.get("deepseek_api_key")
    if not key:
        raise RuntimeError("Clé API DeepSeek manquante (page Paramètres).")
    valid = {c["code"] for c in reference["communes"]}
    user = (
        "Communes possibles (code | nom | arabe | nouvelle wilaya) :\n" + _commune_table(reference)
        + _hints(keywords)
        + "\n\nEnregistrements :\n" + json.dumps(items, ensure_ascii=False)
    )
    body = {
        "model": settings.get("deepseek_model") or "deepseek-flash",
        "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "stream": False,
    }
    url = (settings.get("deepseek_base_url") or "https://api.deepseek.com").rstrip("/") + "/chat/completions"
    last = None
    for attempt in range(3):
        try:
            r = httpx.post(url, json=body, timeout=timeout,
                           headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
            if r.status_code == 401:
                raise RuntimeError("Clé API DeepSeek refusée (401).")
            if r.status_code == 402:
                raise RuntimeError("Solde DeepSeek insuffisant (402).")
            r.raise_for_status()
            content = r.json()["choices"][0]["message"]["content"]
            data = json.loads(content)
            out = {}
            for res in data.get("results", []):
                try:
                    i = int(res.get("i"))
                except (TypeError, ValueError):
                    continue
                code = res.get("code")
                code = str(code).strip() if code else ""
                if code and len(code) == 3:
                    code = "0" + code
                if code and code not in valid:
                    code = ""
                conf = int(res.get("confidence") or 0) if code else 0
                out[i] = {"code": code, "conf": max(0, min(100, conf)), "reason": str(res.get("reason") or "")[:300]}
            return out
        except RuntimeError:
            raise
        except Exception as e:  # network / JSON issues: retry
            last = e
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"Échec DeepSeek : {last}")


def test_connection(settings):
    ref = {"communes": [{"code": "0319", "name_fr": "Aflou", "name_ar": "أفلو", "wilaya": "AFLOU"},
                        {"code": "0301", "name_fr": "Laghouat", "name_ar": "الأغواط", "wilaya": "LAGHOUAT"}]}
    res = classify_batch(settings, ref, [], [{"i": 1, "code_saisi": "", "adresse": "cite 1er novembre afflou"}],
                         timeout=60)
    return res.get(1)
