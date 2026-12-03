#!/usr/bin/env python3
"""Rakentaa data/routes.json -tiedoston GTFS-syötteistä.

Jokaisesta scripts/feeds.json -tiedoston syötteestä:
  * suodatetaan halutut liikennöitsijät ja reittityypit,
  * yhdistetään yksittäiset vuorot "linjoiksi" (sama liikennöitsijä, sama
    junaryhmä ja samat päätepysäkit suunnasta riippumatta),
  * valitaan linjalle edustava pysähdysjärjestys ja reittiviiva (shape),
  * lasketaan vuoromäärät valittuna päivänä.

Käyttö:
  python3 scripts/build_data.py                # lataa syötteet ja rakentaa
  python3 scripts/build_data.py --offline      # käytä vain .cache/-kopioita
  python3 scripts/build_data.py --date 2026-12-09

Vain Pythonin vakiokirjasto, ei riippuvuuksia.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import sys
import urllib.request
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / ".cache"
OUT = ROOT / "data" / "routes.json"


# --------------------------------------------------------------------------
# Apufunktiot
# --------------------------------------------------------------------------

def download(feed: dict, offline: bool) -> Path:
    CACHE.mkdir(exist_ok=True)
    path = CACHE / f"{feed['id']}.zip"
    if offline:
        if not path.exists():
            sys.exit(f"{feed['id']}: välimuistissa ei ole tiedostoa {path}")
        return path
    print(f"[{feed['id']}] ladataan {feed['url']}", file=sys.stderr)
    req = urllib.request.Request(feed["url"], headers=feed.get("headers", {}))
    with urllib.request.urlopen(req, timeout=300) as resp:
        data = resp.read()
    path.write_bytes(data)
    return path


def read_csv(zf: zipfile.ZipFile, name: str):
    if name not in zf.namelist():
        return
    with zf.open(name) as fh:
        yield from csv.DictReader(io.TextIOWrapper(fh, encoding="utf-8-sig"))


def parse_date(s: str) -> dt.date:
    return dt.date(int(s[0:4]), int(s[4:6]), int(s[6:8]))


def service_days(zf: zipfile.ZipFile) -> dict[str, set[dt.date]]:
    """Kaikki päivät, joina kukin service_id on voimassa."""
    days: dict[str, set[dt.date]] = defaultdict(set)
    names = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    for r in read_csv(zf, "calendar.txt"):
        wd = {i for i, n in enumerate(names) if r[n] == "1"}
        d, end = parse_date(r["start_date"]), parse_date(r["end_date"])
        while d <= end:
            if d.weekday() in wd:
                days[r["service_id"]].add(d)
            d += dt.timedelta(days=1)
    for r in read_csv(zf, "calendar_dates.txt"):
        d = parse_date(r["date"])
        if r["exception_type"] == "1":
            days[r["service_id"]].add(d)
        elif r["exception_type"] == "2":
            days[r["service_id"]].discard(d)
    return days


def rdp(points: list[tuple[float, float]], eps: float) -> list[tuple[float, float]]:
    """Ramer–Douglas–Peucker -yksinkertaistus (iteratiivinen)."""
    if len(points) < 3:
        return points
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        (y1, x1), (y2, x2) = points[a], points[b]
        dx, dy = x2 - x1, y2 - y1
        norm = (dx * dx + dy * dy) ** 0.5
        best, idx = -1.0, -1
        for i in range(a + 1, b):
            y0, x0 = points[i]
            if norm == 0:
                d = ((x0 - x1) ** 2 + (y0 - y1) ** 2) ** 0.5
            else:
                d = abs(dy * x0 - dx * y0 + x2 * y1 - y2 * x1) / norm
            if d > best:
                best, idx = d, i
        if best > eps:
            keep[idx] = True
            stack.append((a, idx))
            stack.append((idx, b))
    return [p for p, k in zip(points, keep) if k]


def to_minutes(t: str) -> int:
    h, m, *_ = t.split(":")
    return int(h) * 60 + int(m)


def fmt_minutes(m: int) -> str:
    return f"{(m // 60) % 24:02d}:{m % 60:02d}"


# --------------------------------------------------------------------------
# Syötteen käsittely
# --------------------------------------------------------------------------

def build_feed(feed: dict, zip_path: Path, ref_date: dt.date | None):
    fid = feed["id"]
    zf = zipfile.ZipFile(zip_path)

    feed_info = next(read_csv(zf, "feed_info.txt"), {}) or {}
    if ref_date is None:
        ref_date = default_ref_date(feed_info)

    agencies = {r["agency_id"]: r["agency_name"] for r in read_csv(zf, "agency.txt")}
    wanted_agencies = set(feed.get("agencies") or [])
    route_types = set(feed.get("route_types") or [])
    categories = feed.get("categories", {})

    routes = {}
    for r in read_csv(zf, "routes.txt"):
        agency = agencies.get(r.get("agency_id", ""), next(iter(agencies.values()), ""))
        if wanted_agencies and agency not in wanted_agencies:
            continue
        if route_types and int(r["route_type"]) not in route_types:
            continue
        short = (r.get("route_short_name") or "").strip()
        cat = short.split(" ")[0] if short else r["route_type"]
        routes[r["route_id"]] = {"cat": cat, "short": short}

    trips = {}
    for r in read_csv(zf, "trips.txt"):
        route = routes.get(r["route_id"])
        if not route:
            continue
        trips[r["trip_id"]] = {
            "route": r["route_id"],
            "service": r["service_id"],
            "shape": r.get("shape_id") or None,
            "name": (r.get("trip_short_name") or "").strip() or route["short"],
            "cat": route["cat"],
            "stops": [],
        }
    print(f"[{fid}] {len(routes)} reittiä, {len(trips)} vuoroa", file=sys.stderr)

    parent = {}
    stations = {}
    for r in read_csv(zf, "stops.txt"):
        parent[r["stop_id"]] = r.get("parent_station") or r["stop_id"]
        if not r.get("parent_station"):
            stations[r["stop_id"]] = {
                "n": r["stop_name"],
                "lat": round(float(r["stop_lat"]), 5),
                "lon": round(float(r["stop_lon"]), 5),
            }

    for r in read_csv(zf, "stop_times.txt"):
        trip = trips.get(r["trip_id"])
        if trip is None:
            continue
        if r.get("pickup_type") == "1" and r.get("drop_off_type") == "1":
            continue  # ohittaa pysähtymättä
        trip["stops"].append((int(r["stop_sequence"]), parent[r["stop_id"]],
                              r["departure_time"] or r["arrival_time"]))
    for trip in trips.values():
        trip["stops"].sort()

    svc_days = service_days(zf)
    active = {sid for sid, days in svc_days.items() if ref_date in days}
    min_days = feed.get("min_days", 14)

    # Ryhmittely linjoiksi
    groups = defaultdict(list)
    for tid, trip in trips.items():
        if len(trip["stops"]) < 2:
            continue
        cat_info = categories.get(trip["cat"], {"name": trip["cat"], "group": "Muut"})
        a, b = trip["stops"][0][1], trip["stops"][-1][1]
        key = (cat_info["group"], frozenset((a, b)))
        groups[key].append(tid)

    # Samojen päätepisteiden välillä voi olla eri reittejä (esim. Helsinki–Oulu
    # Tampereen tai Kuopion kautta): jaetaan vuorot reittikäytäviin.
    corridors = {}
    for (group, ends), tids in groups.items():
        for i, sub in enumerate(split_corridors(tids, trips)):
            corridors[(group, ends, i)] = sub

    # Shapet ladataan vain tarvittaville
    lines = []
    needed_shapes = set()
    for (group, ends, _), tids in corridors.items():
        seqs = Counter(tuple(s for _, s, _ in trips[t]["stops"]) for t in tids)
        best_seq = max(seqs.items(), key=lambda kv: (kv[1], len(kv[0])))[0]
        shape_counts = Counter(trips[t]["shape"] for t in tids
                               if tuple(s for _, s, _ in trips[t]["stops"]) == best_seq
                               and trips[t]["shape"])
        shape_id = shape_counts.most_common(1)[0][0] if shape_counts else None
        if shape_id:
            needed_shapes.add(shape_id)
        lines.append({"group": group, "tids": tids, "seq": list(best_seq), "shape": shape_id})

    shapes = defaultdict(list)
    for r in read_csv(zf, "shapes.txt"):
        if r["shape_id"] in needed_shapes:
            shapes[r["shape_id"]].append((int(r["shape_pt_sequence"]),
                                          float(r["shape_pt_lat"]), float(r["shape_pt_lon"])))

    out_lines = []
    used_stations = set()
    for ln in lines:
        run_days = set()
        for t in ln["tids"]:
            run_days |= svc_days.get(trips[t]["service"], set())
        runs_on_ref = any(trips[t]["service"] in active for t in ln["tids"])
        if not runs_on_ref and len(run_days) < min_days:
            continue  # satunnainen poikkeusvariantti (ratatyöt tms.)
        seq = ln["seq"]
        if ln["shape"] and shapes.get(ln["shape"]):
            pts = [(lat, lon) for _, lat, lon in sorted(shapes[ln["shape"]])]
        else:
            pts = [(stations[s]["lat"], stations[s]["lon"]) for s in seq]
        # Suunta: eteläisempi pääte ensin
        if stations[seq[0]]["lat"] > stations[seq[-1]]["lat"]:
            seq = seq[::-1]
            pts = pts[::-1]
        first, last = seq[0], seq[-1]
        pts = [(round(a, 5), round(b, 5)) for a, b in rdp(pts, 0.0004)]

        served = set()
        cats = Counter()
        names = set()
        deps = {"fwd": [], "back": []}
        for t in ln["tids"]:
            trip = trips[t]
            served.update(s for _, s, _ in trip["stops"])
            cats[trip["cat"]] += 1
            names.add(trip["name"])
            if trip["service"] in active:
                direction = "fwd" if trip["stops"][0][1] == first else "back"
                deps[direction].append(to_minutes(trip["stops"][0][2]))
        used_stations.update(served)

        cat_names = []
        for c, _ in cats.most_common():
            name = categories.get(c, {}).get("name", c)
            if name not in cat_names:
                cat_names.append(name)

        out_lines.append({
            "id": f"{fid}:{ln['group']}:{first}-{last}".replace(" ", "_"),
            "op": feed["operator"]["id"],
            "mode": feed.get("mode", "bus"),
            "group": ln["group"],
            "types": cat_names,
            "name": f"{stations[first]['n']} – {stations[last]['n']}",
            "stops": [f"{fid}:{s}" for s in seq],
            "served": sorted(f"{fid}:{s}" for s in served),
            "shape": [list(p) for p in pts],
            "deps": {d: [fmt_minutes(m) for m in sorted(v)] for d, v in deps.items()},
            "days": len(run_days),
            "period": [min(run_days).isoformat(), max(run_days).isoformat()] if run_days else None,
            "trains": sorted(names, key=lambda n: (len(n), n)),
        })

    add_via_names(out_lines, stations, fid)
    out_lines.sort(key=lambda l: (l["group"], -len(l["stops"]), l["name"]))
    out_stations = {f"{fid}:{s}": stations[s] for s in sorted(used_stations)}
    source = {
        "id": fid,
        "attribution": feed.get("attribution", ""),
        "version": feed_info.get("feed_version", ""),
        "validFrom": feed_info.get("feed_start_date", ""),
        "validTo": feed_info.get("feed_end_date", ""),
    }
    print(f"[{fid}] {len(out_lines)} linjaa, {len(out_stations)} asemaa/pysäkkiä", file=sys.stderr)
    return out_lines, out_stations, source, ref_date


def add_via_names(lines: list[dict], stations: dict, fid: str) -> None:
    """Samannimisille linjoille lisätään välietappi ("A – X – B") ja yksilöivä id."""
    hub = Counter(s for ln in lines for s in ln["served"])
    by_name = defaultdict(list)
    for ln in lines:
        by_name[(ln["group"], ln["name"])].append(ln)
    for same in by_name.values():
        if len(same) < 2:
            continue
        for ln in same:
            others = set().union(*(set(o["stops"]) for o in same if o is not ln))
            unique = [s for s in ln["stops"][1:-1] if s not in others]
            if unique:
                via_id = max(unique, key=lambda s: hub[s]).split(":", 1)[1]
                a, b = ln["name"].split(" – ", 1)
                ln["name"] = f"{a} – {stations[via_id]['n']} – {b}"
                ln["id"] += f"-via-{via_id}"
        seen = Counter()
        for ln in same:  # varmistetaan id:iden yksilöllisyys
            seen[ln["id"]] += 1
            if seen[ln["id"]] > 1:
                ln["id"] += f"-{seen[ln['id']]}"


def split_corridors(tids: list[str], trips: dict, threshold: float = 0.6) -> list[list[str]]:
    """Ryhmittelee vuorot reittikäytäviin välipysäkkien päällekkäisyyden mukaan.

    Pikavuoro, joka pysähtyy vain osalla toisen vuoron asemista, kuuluu samaan
    käytävään (päällekkäisyys suhteessa pienempään joukkoon on suuri).
    """
    by_seq = defaultdict(list)
    for t in tids:
        by_seq[tuple(s for _, s, _ in trips[t]["stops"])].append(t)
    # Yleisimmät (ja pisimmät) järjestykset ensin käytävien "siemeniksi"
    ordered = sorted(by_seq.items(), key=lambda kv: (-len(kv[1]), -len(kv[0])))
    clusters: list[tuple[set, list[str]]] = []
    for seq, members in ordered:
        inner = set(seq[1:-1])
        best, best_score = None, -1.0
        for c in clusters:
            if not inner or not c[0]:
                score = 1.0
            else:
                score = len(inner & c[0]) / min(len(inner), len(c[0]))
            if score > best_score:
                best, best_score = c, score
        if best is not None and best_score >= threshold:
            best[1].extend(members)
        else:
            clusters.append((inner, list(members)))
    return [members for _, members in clusters]


def default_ref_date(feed_info: dict) -> dt.date:
    """Seuraava keskiviikko (tavallinen arkipäivä) syötteen voimassaoloajalta."""
    day = dt.date.today() + dt.timedelta(days=1)
    while day.weekday() != 2:
        day += dt.timedelta(days=1)
    if feed_info.get("feed_start_date"):
        start = parse_date(feed_info["feed_start_date"])
        while day < start:
            day += dt.timedelta(days=7)
    return day


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--offline", action="store_true", help="käytä vain .cache/-hakemiston tiedostoja")
    ap.add_argument("--date", help="viitepäivä vuoromäärille (YYYY-MM-DD)")
    ap.add_argument("--only", nargs="*", help="rakenna vain nämä syötteet (id)")
    args = ap.parse_args()

    config = json.loads((ROOT / "scripts" / "feeds.json").read_text(encoding="utf-8"))
    ref_date = dt.date.fromisoformat(args.date) if args.date else None

    result = {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
              "refDate": None, "sources": [], "operators": {}, "stations": {}, "lines": []}
    for feed in config["feeds"]:
        if args.only and feed["id"] not in args.only:
            continue
        zip_path = download(feed, args.offline)
        lines, stations, source, used_date = build_feed(feed, zip_path, ref_date)
        result["refDate"] = result["refDate"] or used_date.isoformat()
        result["operators"][feed["operator"]["id"]] = feed["operator"]
        result["stations"].update(stations)
        result["lines"].extend(lines)
        result["sources"].append(source)

    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Kirjoitettu {OUT} ({OUT.stat().st_size // 1024} kt)", file=sys.stderr)


if __name__ == "__main__":
    main()
