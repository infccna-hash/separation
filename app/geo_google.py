"""Geocoding: place an address on the map and find the nearest commune.

Two providers, chosen by the `geo_provider` setting:
  - "nominatim": OpenStreetMap Nominatim — free, no key, max 1 request/second.
  - "google":    Google Maps Geocoding — needs a billing-enabled API key.

Only the address text is sent. Results are cached in the local database, so the
same address is never paid for (or rate-limited) twice.
"""
import json
import math
import os
import re
import threading
import time

import httpx

from .storage import connect

URL = "https://maps.googleapis.com/maps/api/geocode/json"
VAGUE_TYPES = {"country", "administrative_area_level_1"}

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
# Nominatim asks for an identifying User-Agent. The contact address is read from the environment
# (SEPARATION_NOMINATIM_CONTACT) so no personal address is ever stored in the source code.
_contact = os.environ.get("SEPARATION_NOMINATIM_CONTACT", "").strip()
NOMINATIM_UA = "SeparationLaghouatAflou/1.0 (+https://github.com/infccna-hash/separation" + (
    f"; contact: {_contact})" if _contact else ")")
NOMINATIM_GAP = 1.1  # seconds between two calls (usage policy: max 1/s)
_nominatim_lock = threading.Lock()
_nominatim_last = [0.0]

# Nominatim place kinds mapped onto the Google vocabulary locate()/ensure_centroids() use.
NOMINATIM_TYPES = {
    "country": "country",
    "state": "administrative_area_level_1",
    "region": "administrative_area_level_1",
    "county": "administrative_area_level_2",
    "state_district": "administrative_area_level_3",
    "city": "locality",
    "town": "locality",
    "village": "locality",
    "municipality": "locality",
    "hamlet": "locality",
    "suburb": "sublocality",
    "quarter": "sublocality",
    "neighbourhood": "sublocality",
    "city_district": "sublocality",
}
NOMINATIM_COMPONENT_KEYS = ("city", "town", "village", "municipality", "hamlet", "county",
                            "state_district", "suburb", "quarter", "neighbourhood", "city_district")

# Words dropped from an address before retrying a geocode that found nothing
# ("Cite 500 logts Ksar El Hirane" -> "ksar el hirane").
NOISE_WORDS = {"cite", "cites", "logts", "logt", "logements", "logement", "bat", "batiment", "bt",
               "bloc", "rue", "avenue", "quartier", "hai", "hay", "lot", "lots",
               "de", "du", "des", "la", "le", "les", "au", "aux", "et"}


def _cached(key):
    with connect() as con:
        r = con.execute("SELECT result FROM geocache WHERE query=?", (key,)).fetchone()
    return json.loads(r["result"]) if r else None


def _store(key, result):
    with connect() as con:
        con.execute("INSERT OR REPLACE INTO geocache(query, result) VALUES(?,?)",
                    (key, json.dumps(result, ensure_ascii=False)))


def _nominatim_wait():
    """Keep at least NOMINATIM_GAP between two Nominatim requests."""
    with _nominatim_lock:
        gap = time.monotonic() - _nominatim_last[0]
        if gap < NOMINATIM_GAP:
            time.sleep(NOMINATIM_GAP - gap)
        _nominatim_last[0] = time.monotonic()


def _nominatim(query, timeout=20):
    r = None
    last = None
    for attempt in range(3):
        _nominatim_wait()
        try:
            r = httpx.get(NOMINATIM_URL,
                          params={"q": query, "format": "jsonv2", "addressdetails": 1,
                                  "countrycodes": "dz", "accept-language": "fr", "limit": 1},
                          headers={"User-Agent": NOMINATIM_UA}, timeout=timeout)
        except (httpx.TimeoutException, httpx.TransportError) as e:
            last = e
            time.sleep(2 + attempt * 3)
            continue
        if r.status_code == 429:
            raise RuntimeError("Nominatim : trop de requêtes (limite 1 par seconde). Réessayez dans une minute.")
        if r.status_code == 403:
            raise RuntimeError("Nominatim a refusé la requête : " + (r.text or "")[:200])
        if r.status_code == 503:
            last = RuntimeError("503 " + (r.text or "")[:120])
            time.sleep(3 + attempt * 4)
            continue
        r.raise_for_status()
        break
    else:
        raise RuntimeError("Nominatim indisponible : " + str(last)[:200])
    res = r.json()
    if not res:
        return None
    g = res[0]
    addr = g.get("address") or {}
    atype = g.get("addresstype") or g.get("type") or ""
    comps = []
    for k in NOMINATIM_COMPONENT_KEYS:
        v = addr.get(k)
        if v and v not in comps:
            comps.append(v)
    return {
        "lat": float(g["lat"]),
        "lng": float(g["lon"]),
        "types": [NOMINATIM_TYPES[atype]] if atype in NOMINATIM_TYPES else [],
        "label": g.get("display_name", ""),
        "partial": False,
        "components": comps,
    }


def geocode(query, key, timeout=20, provider="google"):
    ck = f"{provider}:{query}"
    c = _cached(ck)
    if c is not None:
        return c
    out = None
    if provider == "nominatim":
        out = _nominatim(query, timeout)
        _store(ck, out)
        return out
    if not key:
        raise RuntimeError("Clé API Google Maps manquante (page Paramètres).")
    r = httpx.get(URL, params={"address": query, "components": "country:DZ", "language": "fr",
                               "region": "dz", "key": key}, timeout=timeout)
    r.raise_for_status()
    data = r.json()
    st = data.get("status")
    if st == "REQUEST_DENIED":
        raise RuntimeError("Google a refusé la requête : " + (data.get("error_message") or "clé invalide ou API non activée"))
    if st == "OVER_QUERY_LIMIT":
        raise RuntimeError("Quota Google Maps dépassé.")
    results = data.get("results") or []
    if results:
        g = results[0]
        out = {
            "lat": g["geometry"]["location"]["lat"],
            "lng": g["geometry"]["location"]["lng"],
            "types": g.get("types", []),
            "label": g.get("formatted_address", ""),
            "partial": bool(g.get("partial_match")),
            "components": [c.get("long_name", "") for c in g.get("address_components", [])
                           if set(c.get("types", [])) & {"locality", "administrative_area_level_2",
                                                         "administrative_area_level_3", "sublocality",
                                                         "neighborhood"}],
        }
    _store(ck, out)
    return out


def haversine(lat1, lng1, lat2, lng2):
    R = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def _label(provider):
    return "OSM" if provider == "nominatim" else "Google"


def _commune_queries(c):
    """Geocoding queries for one commune, most specific first (canonical name, then spelling variants)."""
    names = [c["name_fr"]] + [v for v in (c.get("variants") or []) if v and v.isascii()][:4]
    queries = []
    for nm in names:
        if nm == c["name_fr"]:
            queries += [f"{nm}, Laghouat, Algérie", f"{nm}, Aflou, Algérie", f"{nm}, Algérie"]
        else:
            queries += [f"{nm}, Algérie"]
    return queries


def ensure_centroids(reference, key, force=False, provider="google"):
    """Geocode each commune once to get its approximate centre. Returns number updated."""
    base = geocode("Laghouat, Algérie", key, provider=provider)
    n = 0
    for c in reference["communes"]:
        if c.get("lat") and c.get("lng") and not force:
            continue
        for q in _commune_queries(c):
            g = geocode(q, key, provider=provider)
            if not g or set(g["types"]) & VAGUE_TYPES:
                continue
            if base and haversine(base["lat"], base["lng"], g["lat"], g["lng"]) > 300:
                continue
            c["lat"], c["lng"] = round(g["lat"], 6), round(g["lng"], 6)
            n += 1
            break
    return n


def _simplified(address):
    """Address reduced to its meaningful words (no digits, no 'cite/logts/rue/de...')."""
    words = re.findall(r"[^\W\d_]+", (address or "").lower(), flags=re.UNICODE)
    return " ".join(w for w in words if len(w) >= 3 and w not in NOISE_WORDS)


def locate(address, reference, matcher, key, max_km=45, provider="google"):
    """Return dict(code, lat, lng, label, dist, how) or None."""
    if not address or not address.strip():
        return None

    def _clean(x):
        return x if x and not (set(x.get("types") or []) & VAGUE_TYPES) else None

    g = _clean(geocode(f"{address}, Algérie", key, provider=provider))
    if not g:
        # Nominatim often knows the commune but not the quartier words: retry with the bare words.
        simp = _simplified(address)
        if simp and simp != address.strip().lower():
            g = _clean(geocode(f"{simp}, Algérie", key, provider=provider))
    if not g:
        # Last resort: the address names a commune exactly (our matcher already reads it) — geocode its name.
        det = matcher.detect(address)
        if det.get("code") and det.get("score", 0) >= 90:
            for q in _commune_queries(matcher.communes[det["code"]]):
                g = _clean(geocode(q, key, provider=provider))
                if g:
                    break
    if not g:
        return None
    # 1) the provider's own locality names, read with our matcher
    for comp in g["components"]:
        det = matcher.detect(comp)
        if det["code"] and det["score"] >= 90:
            c = matcher.communes[det["code"]]
            dist = haversine(g["lat"], g["lng"], c["lat"], c["lng"]) if c.get("lat") else None
            return {"code": det["code"], "lat": g["lat"], "lng": g["lng"], "label": g["label"],
                    "dist": dist, "how": f"{_label(provider)}: {comp}"}
    # 2) nearest commune centre
    best, bd = None, None
    for c in reference["communes"]:
        if c.get("lat") is None or c.get("lng") is None:
            continue
        d = haversine(g["lat"], g["lng"], c["lat"], c["lng"])
        if bd is None or d < bd:
            best, bd = c, d
    if best is None or bd > max_km:
        return {"code": "", "lat": g["lat"], "lng": g["lng"], "label": g["label"], "dist": bd,
                "how": "hors zone"}
    return {"code": best["code"], "lat": g["lat"], "lng": g["lng"], "label": g["label"], "dist": bd,
            "how": f"centre le plus proche ({bd:.0f} km)"}
