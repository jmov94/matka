#!/usr/bin/env python3
"""Rakentaa lähiliikenteen alueet: data/local/<alue>.json ja data/local/index.json.

Lähteet ovat scripts/local_feeds.json -tiedostossa (Digitransitin alueelliset GTFS-syötteet).
Jokainen GTFS-reitti (linjanumero) on yksi linja; reitiksi valitaan yleisin pysähdysjärjestys.
Lähiliikenteestä tallennetaan vuoromäärät suunnittain päivittäin (ei lähtöaikoja), samassa
aikaikkunassa kuin data/routes.json, jotta selain voi käyttää samaa päivävalintaa.

Käyttö (data/routes.json pitää olla rakennettu ensin):
  python3 scripts/build_local.py               # lataa syötteet ja rakentaa
  python3 scripts/build_local.py --offline     # käytä .cache/local/-kopioita
  python3 scripts/build_local.py --only HSL tampere
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import urllib.request
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_data import (  # noqa: E402
    ROOT, encode_cal, to_minutes, haversine_km, merge_stops, rdp, read_csv, service_days,
)

CONFIG = ROOT / "scripts" / "local_feeds.json"
CACHE = ROOT / ".cache" / "local"
OUT = ROOT / "data" / "local"


def download(cfg: dict, area: dict, offline: bool) -> Path:
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / f"{area['id']}.zip"
    if offline:
        if not path.exists():
            sys.exit(f"{area['id']}: välimuistissa ei ole tiedostoa {path}")
        return path
    url = cfg["url"].format(id=area["id"])
    print(f"[{area['id']}] ladataan {url}", file=sys.stderr)
    headers = {}
    if os.environ.get(cfg["api_key_env"]):
        headers[cfg["api_key_header"]] = os.environ[cfg["api_key_env"]]
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=600) as resp:
        path.write_bytes(resp.read())
    return path


def read_fares(zf: zipfile.ZipFile) -> list[dict]:
    """GTFS-lipputuotteet (fare_attributes + fare_rules). Digitransit käyttää tiedostonimiä
    digitransit_fare_*.txt. Palauttaa [{id, price, zones, routes}]."""
    names = zf.namelist()
    attr = next((n for n in ("fare_attributes.txt", "digitransit_fare_attributes.txt") if n in names), None)
    rules = next((n for n in ("fare_rules.txt", "digitransit_fare_rules.txt") if n in names), None)
    if not attr or not rules:
        return []
    fares = {r["fare_id"]: {"id": r["fare_id"], "price": float(r["price"]), "zones": set(), "routes": set()}
             for r in read_csv(zf, attr) if r.get("price") and (r.get("currency_type") or "EUR") == "EUR"}
    for r in read_csv(zf, rules):
        f = fares.get(r["fare_id"])
        if f is None:
            continue
        if r.get("route_id"):
            f["routes"].add(r["route_id"])
        if r.get("contains_id"):
            f["zones"].add(r["contains_id"])
    return [f for f in fares.values() if f["zones"] or f["routes"]]


def line_fare(fares: list[dict], route_id: str, zones: set[str]) -> list | None:
    """Kertalipun hinta linjalle: [halvin, koko linja, koko linjan lipun tunnus].
    Halvin = lyhin matka yhden vyöhykkeen sisällä; koko linja = lippu, joka kattaa kaikki
    linjan vyöhykkeet. Reittikohtaiset liput (route_id) koskevat vain omia reittejään."""
    usable = [f for f in fares if not f["routes"] or route_id in f["routes"]]
    route_only = [f for f in usable if route_id in f["routes"] and not f["zones"]]
    if route_only:
        p = min(f["price"] for f in route_only)
        return [p, p, ""]
    if not zones:
        return None
    single = [f["price"] for f in usable if f["zones"] & zones]
    whole = [f for f in usable if f["zones"] >= zones]
    if not single or not whole:
        return None
    best = min(whole, key=lambda f: (f["price"], len(f["zones"])))
    return [min(single), best["price"], best["id"]]


def build_area(cfg: dict, area: dict, zip_path: Path, window: list[dt.date]) -> tuple[dict, dict]:
    fid = area["id"]
    zf = zipfile.ZipFile(zip_path)
    skip = {str(t) for t in cfg.get("skip_route_types", [])}
    kinds = cfg["kinds"]
    feed_info = next(read_csv(zf, "feed_info.txt"), {}) if "feed_info.txt" in zf.namelist() else {}

    routes = {}
    for r in read_csv(zf, "routes.txt"):
        if r["route_type"] in skip:
            continue
        short = (r.get("route_short_name") or "").strip()
        long_name = (r.get("route_long_name") or "").strip().replace(" - ", " – ")
        routes[r["route_id"]] = {"short": short, "long": long_name, "type": r["route_type"]}

    trips = {}
    for r in read_csv(zf, "trips.txt"):
        if r["route_id"] in routes:
            trips[r["trip_id"]] = {"route": r["route_id"], "service": r["service_id"],
                                   "shape": r.get("shape_id") or None,
                                   "dir": r.get("direction_id") or "", "stops": []}

    parent, stations, zone = {}, {}, {}
    for r in read_csv(zf, "stops.txt"):
        parent[r["stop_id"]] = r.get("parent_station") or r["stop_id"]
        if r.get("zone_id"):
            zone[r["stop_id"]] = r["zone_id"]
        if not r.get("parent_station"):
            stations[r["stop_id"]] = {"n": r["stop_name"].strip(), "lat": round(float(r["stop_lat"]), 5),
                                      "lon": round(float(r["stop_lon"]), 5)}
    route_zones = defaultdict(set)
    fares = read_fares(zf)
    # Pysäkkijärjestykset ja vuoron lähtöaika ensimmäiseltä pysäkiltä (ei välipysäkkien aikoja).
    for r in read_csv(zf, "stop_times.txt"):
        t = trips.get(r["trip_id"])
        if t is not None:
            z = zone.get(r["stop_id"]) or zone.get(parent[r["stop_id"]])
            if z:
                route_zones[t["route"]].add(z)
            seq = int(r["stop_sequence"])
            t["stops"].append((seq, parent[r["stop_id"]]))
            if "dep" not in t or seq < t["dep"][0]:
                t["dep"] = (seq, r["departure_time"] or r["arrival_time"])
    for t in trips.values():
        t["stops"] = [s for _, s in sorted(t["stops"])]
        t["dep"] = to_minutes(t["dep"][1]) if t.get("dep") else 0

    used = {s for t in trips.values() for s in t["stops"]}
    mapping, stations = merge_stops(used, stations)
    for t in trips.values():
        seq = []
        for s in t["stops"]:
            s = mapping[s]
            if not seq or seq[-1] != s:
                seq.append(s)
        t["stops"] = seq

    svc = service_days(zf)
    by_route = defaultdict(list)
    for tid, t in trips.items():
        if len(t["stops"]) >= 2:
            by_route[t["route"]].append(tid)

    candidates = []
    needed_shapes = set()
    for rid, tids in by_route.items():
        route = routes[rid]
        run_days = set().union(*(svc.get(trips[t]["service"], set()) for t in tids))
        if sum(d in run_days for d in window) < 3:
            continue  # ei liikennettä aikaikkunassa (tai vain yksittäisiä päiviä)
        seqs = Counter(tuple(trips[t]["stops"]) for t in tids)
        best = max(seqs.items(), key=lambda kv: (kv[1], len(kv[0])))[0]
        shapes = Counter(trips[t]["shape"] for t in tids if tuple(trips[t]["stops"]) == best and trips[t]["shape"])
        shape_id = shapes.most_common(1)[0][0] if shapes else None
        if shape_id:
            needed_shapes.add(shape_id)
        candidates.append((rid, route, tids, list(best), shape_id, run_days))

    shape_pts = defaultdict(list)
    for r in read_csv(zf, "shapes.txt"):
        if r["shape_id"] in needed_shapes:
            shape_pts[r["shape_id"]].append((int(r["shape_pt_sequence"]), float(r["shape_pt_lat"]), float(r["shape_pt_lon"])))

    op_id = f"lahi-{fid}"
    lines, used_stations = [], set()
    for rid, route, tids, seq, shape_id, run_days in candidates:
        if shape_id and shape_pts.get(shape_id):
            pts = [(la, lo) for _, la, lo in sorted(shape_pts[shape_id])]
        else:
            pts = [(stations[s]["lat"], stations[s]["lon"]) for s in seq]
        km = sum(haversine_km({"lat": a[0], "lon": a[1]}, {"lat": b[0], "lon": b[1]}) for a, b in zip(pts, pts[1:]))
        pts = [[round(a, 4), round(b, 4)] for a, b in rdp(pts, 0.00015)]
        first, last = seq[0], seq[-1]
        # Suunta: GTFS direction_id, tai lähtöpysäkin läheisyys linjan päätteisiin
        rep_dir = Counter(trips[t]["dir"] for t in tids if trips[t]["stops"] == seq).most_common(1)[0][0]
        counts = []
        for t in tids:
            trip = trips[t]
            if trip["dir"] in ("0", "1") and rep_dir in ("0", "1"):
                d = 0 if trip["dir"] == rep_dir else 1
            else:
                o = stations[trip["stops"][0]]
                d = 0 if haversine_km(o, stations[first]) <= haversine_km(o, stations[last]) else 1
            counts.append((d, svc.get(trip["service"], set()), trip["dep"]))
        # Päivän aikataulut lähtöaikoina; aluetiedostoon tallennetaan vain vuoromäärät ja
        # lähtöajat erillisiin aikataulutiedostoihin (write_times), jotka ladataan linjaa avattaessa.
        tts, cal = {}, []
        for day in window:
            n = ([], [])
            for d, days, dep in counts:
                if day in days:
                    n[d].append(dep)
            key = (tuple(sorted(n[0])), tuple(sorted(n[1])))
            cal.append(tts.setdefault(key, len(tts)) if n[0] or n[1] else -1)
        served = {s for t in tids for s in trips[t]["stops"]}
        used_stations |= served
        kind = kinds.get(route["type"])
        if route["long"]:
            name = f"{route['short']} {route['long']}".strip()
        else:
            name = f"{route['short']} {stations[first]['n']} – {stations[last]['n']}".strip()
        line = {
            "id": f"{fid}:{rid}",
            "op": op_id,
            "mode": "local",
            "group": "Lähiliikenne",
            "types": [kind["name"] if kind else "Bussi"],
            "name": name,
            "stops": [f"{fid}:{s}" for s in seq],
            "extra": sorted(f"{fid}:{s}" for s in served - set(seq)),
            "shape": pts,
            "tt": [[len(k[0]), len(k[1])] for k in tts],
            "_times": [[list(k[0]), list(k[1])] for k in tts],
            "counts": True,
            "cal": encode_cal(cal),
            "km": round(km),
            "days": len(run_days),
            "period": [min(run_days).isoformat(), max(run_days).isoformat()],
            "codes": [route["short"]] if route["short"] else [],
        }
        if kind:
            line["color"] = kind["color"]
        fare = line_fare(fares, rid, route_zones.get(rid, set()))
        if fare:
            line["fare"] = fare
        if len(run_days) >= 14 and min(run_days) < window[0] + dt.timedelta(days=14):
            line["open"] = True
        lines.append(line)

    lines.sort(key=lambda l: (len(l["codes"][0]) if l["codes"] else 99, l["codes"], l["name"]))
    out_stations = {f"{fid}:{s}": stations[s] for s in sorted(used_stations)}
    lats = [s["lat"] for s in out_stations.values()]
    lons = [s["lon"] for s in out_stations.values()]
    operator = {"id": op_id, "name": area["name"], "color": cfg["color"], **({"url": area["url"]} if "url" in area else {})}
    data = {"id": fid, "operator": operator, "stations": out_stations, "lines": lines}
    meta = {
        "id": fid, "name": area["name"], "file": f"data/local/{fid}.json", "lines": len(lines),
        "bbox": [min(lats), min(lons), max(lats), max(lons)] if lats else None,
        "operator": operator,
        "attribution": cfg["attribution"],
        "validFrom": feed_info.get("feed_start_date", ""), "validTo": feed_info.get("feed_end_date", ""),
    }
    print(f"[{fid}] {len(lines)} linjaa, {len(out_stations)} pysäkkiä", file=sys.stderr)
    return data, meta


TIMES_CHUNK = 120_000  # tavoitekoko tavuina: linjan avaus lataa vain yhden palan


def write_times(data: dict) -> None:
    """Lähiliikenteen lähtöajat paloina data/local/times/<alue>/<n>.json ({linja-id: tt}, minuutteina).
    Linjan "tf" kertoo palan numeron."""
    fid = data["id"]
    folder = OUT / "times" / fid
    if folder.exists():
        for f in folder.glob("*.json"):
            f.unlink()
    folder.mkdir(parents=True, exist_ok=True)
    chunk, size, n = {}, 0, 0

    def flush():
        nonlocal chunk, size, n
        if chunk:
            (folder / f"{n}.json").write_text(json.dumps(chunk, separators=(",", ":")), encoding="utf-8")
            chunk, size, n = {}, 0, n + 1

    for line in data["lines"]:
        tt = line.pop("_times")
        part = len(json.dumps(tt, separators=(",", ":")))
        if size and size + part > TIMES_CHUNK:
            flush()
        chunk[line["id"]] = tt
        line["tf"] = n
        size += part
    flush()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--only", nargs="*")
    args = ap.parse_args()
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    routes = json.loads((ROOT / "data" / "routes.json").read_text(encoding="utf-8"))
    start = dt.date.fromisoformat(routes["window"]["start"])
    window = [start + dt.timedelta(days=i) for i in range(routes["window"]["days"])]
    OUT.mkdir(parents=True, exist_ok=True)
    index_path = OUT / "index.json"
    old = {a["id"]: a for a in json.loads(index_path.read_text(encoding="utf-8"))["areas"]} \
        if index_path.exists() and args.only else {}
    areas = []
    for area in cfg["areas"]:
        if args.only and area["id"] not in args.only:
            if area["id"] in old:
                areas.append(old[area["id"]])
            continue
        data, meta = build_area(cfg, area, download(cfg, area, args.offline), window)
        write_times(data)
        (OUT / f"{area['id']}.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        meta["kb"] = (OUT / f"{area['id']}.json").stat().st_size // 1024
        areas.append(meta)
    # build_data.py kirjoittaa kuntien sisäiset lyhyet linjat (muut kunnat) omaksi alueekseen.
    extra = OUT / "muut.meta.json"
    if extra.exists():
        areas = [a for a in areas if a["id"] != "muut"] + [json.loads(extra.read_text(encoding="utf-8"))]
    index = {"window": routes["window"], "areas": areas}
    index_path.write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Kirjoitettu {index_path} ({len(areas)} aluetta, {sum(a['kb'] for a in areas)} kt)", file=sys.stderr)


if __name__ == "__main__":
    main()
