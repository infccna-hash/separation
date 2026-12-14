"""Google Maps Geocoding: place an address on the map and find the nearest commune.

Only the address text is sent to Google. Results are cached in the local database,
so the same address is never paid for twice.
"""
import json
import math

import httpx

from .storage import connect

URL = "https://maps.googleapis.com/maps/api/geocode/json"
VAGUE_TYPES = {"country", "administrative_area_level_1"}


def _cached(query):
    with connect() as con:
        r = con.execute("SELECT result FROM geocache WHERE query=?", (query,)).fetchone()
    return json.loads(r["result"]) if r else None


def _store(query, result):
    with connect() as con:
        con.execute("INSERT OR REPLACE INTO geocache(query, result) VALUES(?,?)",
                    (query, json.dumps(result, ensure_ascii=False)))


def geocode(query, key, timeout=20):
    c = _cached(query)
    if c is not None:
        return c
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
    out = None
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
    _store(query, out)
    return out


def haversine(lat1, lng1, lat2, lng2):
    R = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def ensure_centroids(reference, key, force=False):
    """Geocode each commune once to get its approximate centre. Returns number updated."""
    base = geocode("Laghouat, Algérie", key)
    n = 0
    for c in reference["communes"]:
        if c.get("lat") and c.get("lng") and not force:
            continue
        for q in (f"{c['name_fr']}, Laghouat, Algérie", f"{c['name_fr']}, Aflou, Algérie", f"{c['name_fr']}, Algérie"):
            g = geocode(q, key)
            if not g or set(g["types"]) & VAGUE_TYPES:
                continue
            if base and haversine(base["lat"], base["lng"], g["lat"], g["lng"]) > 300:
                continue
            c["lat"], c["lng"] = round(g["lat"], 6), round(g["lng"], 6)
            n += 1
            break
    return n


def locate(address, reference, matcher, key, max_km=45):
    """Return dict(code, lat, lng, label, dist, how) or None."""
    if not address or not address.strip():
        return None
    g = geocode(f"{address}, Algérie", key)
    if not g or set(g["types"]) & VAGUE_TYPES:
        return None
    # 1) Google's own locality names, read with our matcher
    for comp in g["components"]:
        det = matcher.detect(comp)
        if det["code"] and det["score"] >= 90:
            c = matcher.communes[det["code"]]
            dist = haversine(g["lat"], g["lng"], c["lat"], c["lng"]) if c.get("lat") else None
            return {"code": det["code"], "lat": g["lat"], "lng": g["lng"], "label": g["label"],
                    "dist": dist, "how": f"Google: {comp}"}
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
