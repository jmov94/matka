#!/usr/bin/env python3
"""Rakentaa data/routes.json -tiedoston GTFS-syötteistä.

Jokaisesta scripts/feeds.json -tiedoston syötteestä:
  * suodatetaan halutut liikennöitsijät ja reittityypit,
  * yhdistetään yksittäiset vuorot "linjoiksi" (sama liikennöitsijä, sama
    junaryhmä ja samat päätepysäkit suunnasta riippumatta),
  * valitaan linjalle edustava pysähdysjärjestys ja reittiviiva (shape),
  * tallennetaan lähtöajat jokaiselle aikaikkunan päivälle (oletus 4 viikkoa
    maanantaista alkaen; erilaiset aikataulut vain kerran).

Käyttö:
  python3 scripts/build_data.py                # lataa syötteet ja rakentaa
  python3 scripts/build_data.py --offline      # käytä vain .cache/-kopioita
  python3 scripts/build_data.py --date 2026-12-07 --weeks 4

Vain Pythonin vakiokirjasto, ei riippuvuuksia.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import zlib
import math
import os
import re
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
    headers = dict(feed.get("headers", {}))
    key_env = feed.get("api_key_env")
    if key_env and os.environ.get(key_env):
        headers[feed["api_key_header"]] = os.environ[key_env]
    req = urllib.request.Request(feed["url"], headers=headers)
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

def haversine_km(a: dict, b: dict) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a["lat"], a["lon"], b["lat"], b["lon"]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


# Laiturinumerot ja suuntakirjaimet (I/L/P/E = itään/länteen/pohjoiseen/etelään, T = tulo jne.)
PLATFORM_SUFFIX = re.compile(r"(\s+(\d{1,2}[a-zA-Z]?|[A-ZÅÄÖ]\d?|laituri\s*\d+|lait\.?\s*\d+)|,?\s+(tulolaituri|saapuvat|lähtevät))$",
                             re.IGNORECASE)
CODE_PREFIX = re.compile(r"^\d{3,5}[A-Z]?\s+")  # esim. FlixBusin "3001 Helsinki - Vaasa"


def merge_stops(used: set[str], stations: dict, radius_km: float = 0.6) -> tuple[dict, dict]:
    """Yhdistää saman nimiset lähekkäiset pysäkit (laiturit, tien eri puolet).

    Palauttaa (vanha id -> uusi id, uudet pysäkit).
    """
    by_name = defaultdict(list)
    for sid in sorted(used):
        base = stations[sid]["n"]
        for _ in range(2):
            base = PLATFORM_SUFFIX.sub("", base).strip(" ,") or base
        # Avaimessa ei välitetä kirjainkoosta eikä välilyönneistä ("MaskuVT" = "Masku VT").
        by_name[base.casefold().replace(" ", "")].append((sid, base))
    mapping, merged = {}, {}
    for entries in by_name.values():
        names = Counter(n for _, n in entries)
        # Näytettävä nimi: luettavin (eniten välilyöntejä), sitten yleisin kirjoitusasu.
        base = max(names, key=lambda n: (n.count(" "), names[n]))
        sids = [sid for sid, _ in entries]
        clusters: list[list[str]] = []
        for sid in sids:
            for c in clusters:
                if haversine_km(stations[c[0]], stations[sid]) <= radius_km:
                    c.append(sid)
                    break
            else:
                clusters.append([sid])
        for c in clusters:
            cid = c[0]
            merged[cid] = {
                "n": base,
                "lat": round(sum(stations[x]["lat"] for x in c) / len(c), 5),
                "lon": round(sum(stations[x]["lon"] for x in c) / len(c), 5),
            }
            for x in c:
                mapping[x] = cid
    return mapping, merged


# Pääpysäkki: pelkkä paikkakunnan nimi tai paikkakunta + linja-autoasema/matkakeskus.
STATION_WORDS = {"las", "l-as", "linja-autoasema", "matkakeskus", "mh", "matkahuolto"}
MAIN_STOP_SUFFIX = re.compile(r"[\s,]+(las|l-as|linja-autoasema|matkakeskus|mh|matkahuolto)$", re.IGNORECASE)


def main_places() -> set[str]:
    data = json.loads((ROOT / "scripts" / "places.json").read_text(encoding="utf-8"))
    return {p.casefold() for key in ("kunnat", "muut_taajamat") for p in data.get(key, [])}


# Sanat, jotka tekevät "Kunnan ..."-alkuisesta pysäkistä pääpysäkin. Asemasanat ovat varmoja;
# keskustasanoille tarkistetaan lisäksi etäisyys paikkakunnan muihin pysäkkeihin.
STATION_TOKENS = {"las", "l-as", "linja-autoasema", "matkakeskus", "mh", "matkahuolto", "matkahuolto-asiamies"}
CENTRE_TOKENS = {"keskusta", "kk", "kirkonkylä", "kuntakeskus", "tori"}


def is_main_stop(name: str, places: set[str]) -> tuple[str | None, bool]:
    """Tunnistaa pääpysäkin nimestä. Palauttaa (paikkakunta, varma) tai (None, False).

    - "Kunta", "Kunta las", "Kunta, linja-autoasema" (paikkakunta sellaisenaan)
    - "Kunnan linja-autoasema", "Muonion Matkahuolto", "Närpiön MH/linja-autoasema" (varma)
    - "Rääkkylä keskusta", "Toholampi Tori", "Asikkala kk." (keskustasana)
    """
    name = name.strip()
    core = MAIN_STOP_SUFFIX.sub("", name).strip(" ,").casefold()
    if core in places:
        return core, MAIN_STOP_SUFFIX.search(name) is not None
    # Asemasana missä tahansa nimessä ("Nummela, linja-autoasema", "Ekenäs busstation",
    # "Lopen linja-autoasema", "Nuorgam MH") tekee pysäkistä aseman, ellei se ole tienhaara
    # tai entinen asema. ("as" jätetään pois: se voi tarkoittaa myös rautatieasemaa.)
    all_tokens = {t.strip(".") for t in re.split(r"[\s,()/]+", name.casefold())}
    if all_tokens & (STATION_TOKENS | {"busstation", "busstationen"}) and not all_tokens & {"th", "tienhaara", "ex", "vanha"}:
        return name.casefold(), True
    head = name.split(",")[0].casefold()
    tokens = [t.strip(".") for t in re.split(r"[\s()/]+", head) if t.strip(".")]
    if len(tokens) < 2:
        return None, False
    rest = set(tokens[1:])
    if rest & {"th", "tienhaara", "liittymä", "ramppi", "vanha"}:
        return None, False  # tienhaara tai vanha asema, ei keskustan pysäkki
    station, centre = bool(rest & STATION_TOKENS), bool(rest & CENTRE_TOKENS)
    if not (station or centre):
        return None, False
    first = tokens[0]
    # Taivutusmuodot: Hyvinkää → Hyvinkään, Kangasniemi → Kangasniemen, Kristiinankaupunki → -kaupungin
    match = [p for p in places if " " not in p and len(first) <= len(p) + 2
             and first.startswith(p[:max(4, len(p) - 2)])]
    if not match:
        return None, False
    return max(match, key=len), station


def label_towns(trips: dict, stations: dict, radius_km: float = 12.0) -> None:
    """Lisää bussipysäkkien nimiin paikkakunnan, jos se puuttuu.

    GTFS-pysäkeillä ei ole kuntatietoa, mutta reittien nimet kertovat
    päätepisteiden paikkakunnat ("Kajaani - Oulu"). Päätepysäkit saavat
    reitin nimen mukaisen paikkakunnan, muut lähimmän nimetyn pysäkin.
    """
    # Osa liikennöitsijöistä käyttää samaa reittinimeä molempiin suuntiin.
    # Sellaiset reitit eivät kerro, kumpi pää on kumpi, joten ne ohitetaan.
    by_route = defaultdict(list)
    for trip in trips.values():
        if len(trip["route"]["parts"]) >= 2 and len(trip["stops"]) >= 2:
            by_route[id(trip["route"])].append(trip)
    votes = defaultdict(Counter)
    for rtrips in by_route.values():
        starts = [stations[t["stops"][0][1]] for t in rtrips]
        ends = [stations[t["stops"][-1][1]] for t in rtrips]
        if any(haversine_km(a, b) < 5 for a in starts for b in ends):
            continue  # reittiä ajetaan molempiin suuntiin samalla nimellä
        for trip in rtrips:
            parts = trip["route"]["parts"]
            votes[trip["stops"][0][1]][parts[0]] += 1
            votes[trip["stops"][-1][1]][parts[-1]] += 1
    # Ulkomaiset päätepaikkakunnat (Tromsø, Karasjok) eivät ole Suomen puoleisten pysäkkien paikkakuntia:
    # datassa rajan yli kulkevat linjat päättyvät Suomen viimeiselle pysäkille.
    foreign = {p.casefold() for p in json.loads((ROOT / "scripts" / "places.json").read_text(encoding="utf-8")).get("ulkomaat", [])}
    towns = {sid: town for sid, c in votes.items()
             if (town := next((t for t, _ in c.most_common() if t.casefold() not in foreign), None))}
    anchors = [(stations[sid], town) for sid, town in towns.items()]
    places = main_places()
    # Paikkakuntien likimääräiset sijainnit reittien päätepysäkeistä (reittinimen mukaan).
    by_town = defaultdict(list)
    for st, town in anchors:
        by_town[town.casefold()].append(st)
    used = {s for t in trips.values() for _, s, _ in t["stops"]}
    for sid in used:
        st = stations[sid]
        town = towns.get(sid)
        core, explicit = is_main_stop(st["n"], places)
        if core:
            # Kunnan niminen kylä tai pysäkki muualla (esim. "Lapinjärvi" Kaavilla) ei ole
            # pääpysäkki: hylätään, jos paikkakunnan nimellä tunnetut päätepysäkit ovat kaikki yli 40 km päässä.
            # Asemasanalliset nimet ("X linja-autoasema") ovat aina asemia.
            known = by_town.get(core)
            if explicit or not known or min(haversine_km(st, k) for k in known) <= 40:
                st["main"] = True
        if town is None:
            best = min(anchors, key=lambda a: haversine_km(st, a[0]), default=None)
            if best and haversine_km(st, best[0]) <= radius_km:
                town = best[1]
        if town:
            st["town"] = town
            if st["n"].casefold() in STATION_WORDS:
                st["main"] = True  # "Linja-autoasema T" ilman paikkakuntaa
            stem = town.split()[0].casefold()
            stem = stem[:max(4, len(stem) - 2)]  # sallii taivutusmuodot (Kuusamo → Kuusamon)
            if len(st["n"]) <= 2:
                st["n"] = town  # lähdedatassa pelkkä laiturikirjain
            elif stem not in st["n"].casefold() and not any(f in st["n"].casefold() for f in foreign if len(f) >= 6):
                st["n"] = f"{st['n']}, {town}"


def resolve_operator(feed: dict, agency: str) -> dict | None:
    for op in feed["operators"]:
        agencies = op.get("agencies", "*")
        if agencies == "*" or agency in agencies:
            return op
    return None


class SegmentIndex:
    """Pysäkkivälien geometriat vuoroista, joilla on reittiviiva (shape).

    Osalta liikennöitsijöistä reittiviivat puuttuvat, jolloin linja piirtyisi suorina
    janoina pysäkiltä toiselle. Väli lainataan toiselta vuorolta vain, kun se ajaa
    täsmälleen samalta laiturilta suoraan samalle seuraavalle laiturille samaan suuntaan
    (alkuperäiset GTFS-laiturit, ei yhdistettyjä pysäkkejä). Silloin reitti on käytännössä
    varmasti sama. Muuten väli piirretään suorana: kaupungeissa seutu- ja pikavuorot
    ajavat usein eri katuja, joten väljempi päättely veisi linjoja vääriin paikkoihin."""

    MAX_SNAP = 0.005  # laiturin enimmäisetäisyys reittiviivasta asteina (~500 m)

    def __init__(self, trips: dict, coords: dict, shapes: dict):
        self.coords = coords  # alkuperäinen laituri-id -> (lat, lon)
        self.shapes = {sid: [(la, lo) for _, la, lo in sorted(pts)] for sid, pts in shapes.items()}
        self.patterns: dict[tuple, tuple] = {}
        self.edge: dict[tuple, tuple] = {}
        self.proj: dict[tuple, list] = {}
        for t in trips.values():
            if not t["shape"] or t["shape"] not in self.shapes:
                continue
            stops = tuple(t.get("raw") or (s for _, s, _ in t["stops"]))
            key = (t["shape"], stops)
            if key in self.patterns:
                continue
            self.patterns[key] = stops
            for i, (a, b) in enumerate(zip(stops, stops[1:])):
                if a != b:
                    self.edge.setdefault((a, b), (key, i))

    def _project(self, key: tuple) -> list:
        """Laitureiden indeksit reittiviivalla (järjestyksessä eteenpäin)."""
        if key in self.proj:
            return self.proj[key]
        pts = self.shapes[key[0]]
        out, j = [], 0
        for sid in self.patterns[key]:
            la0, lo0 = self.coords[sid]
            cl = math.cos(math.radians(la0))
            best, bd = None, float("inf")
            for k in range(j, len(pts)):
                dy, dx = pts[k][0] - la0, (pts[k][1] - lo0) * cl
                d = dy * dy + dx * dx
                if d < bd:
                    best, bd = k, d
                elif d > (math.sqrt(bd) + 0.02) ** 2:
                    break  # yli 2 km kauempana kuin paras: ohitettu
            if best is None or bd > self.MAX_SNAP ** 2:
                out.append(None)
            else:
                out.append(best)
                j = best
        self.proj[key] = out
        return out

    def segment(self, a: str, b: str) -> list | None:
        if (a, b) not in self.edge:
            return None
        key, i = self.edge[(a, b)]
        idx = self._project(key)
        i0, i1 = idx[i], idx[i + 1]
        if i0 is None or i1 is None or i1 < i0:
            return None
        return self.shapes[key[0]][i0:i1 + 1]

    def path(self, seq: list, raw: list) -> tuple[list, bool]:
        """Linjan reittiviiva (seq = yhdistetyt pysäkit, raw = samat alkuperäisinä laitureina).

        Palauttaa (pisteet, lainattiinko vähintään yksi väli)."""
        pts, used = [self.coords[raw[0]]], False
        for a, b in zip(raw, raw[1:]):
            piece = self.segment(a, b)
            if piece:
                used = True
                pts.extend(piece)
            pts.append(self.coords[b])
        return pts, used


def build_feed(feed: dict, zip_path: Path, start: dt.date, n_days: int):
    """Rakentaa syötteen linjat. Aikataulut tallennetaan päiville start ... start + n_days - 1."""
    fid = feed["id"]
    zf = zipfile.ZipFile(zip_path)
    window = [start + dt.timedelta(days=i) for i in range(n_days)]
    feed_info = next(read_csv(zf, "feed_info.txt"), {}) or {}

    agencies = {}
    for r in read_csv(zf, "agency.txt"):
        agencies[r["agency_id"]] = r["agency_name"]
        # Liikennöitsijän lippu- tai kotisivu (linjan tiedoissa). Rekisterin virhesivu ei kelpaa.
        url = (r.get("agency_fare_url") or r.get("agency_url") or "").strip()
        if url.startswith("http") and "virhe" not in url:
            AGENCY_URLS.setdefault(r["agency_name"], url)
    route_types = set(feed.get("route_types") or [])
    categories = feed.get("categories", {})

    routes = {}
    for r in read_csv(zf, "routes.txt"):
        agency = agencies.get(r.get("agency_id", ""), next(iter(agencies.values()), ""))
        if route_types and int(r["route_type"]) not in route_types:
            continue
        op = resolve_operator(feed, agency)
        if op is None:
            continue
        short = (r.get("route_short_name") or "").strip()
        type_cat = feed.get("type_categories", {}).get(r["route_type"])
        if type_cat:
            # Esim. lähijunat (reittityyppi 109): linjat kirjaintunnuksen mukaan (R, H, Z ...).
            cat_info = {**type_cat, "by_short": True}
        elif categories:
            cat = short.split(" ")[0] if short else r["route_type"]
            cat_info = categories.get(cat, {"name": cat, "group": "Muut"})
        else:
            cat_info = {"name": op.get("type", ""), "group": op.get("group", "Muut")}
        long_name = CODE_PREFIX.sub("", (r.get("route_long_name") or "").strip())
        # "Länsilinjat / Tampere" -> "Tampere" (liikennöitsijän nimi reittinimen osana)
        long_name = re.sub(r"(^|(?<=-\s))[^/\-]+?\s/\s*", "", long_name)
        parts = tuple(p.strip() for p in re.split(r"\s+[-–]\s+|(?<=\w)-(?=[A-ZÅÄÖ])", long_name) if p.strip())
        routes[r["route_id"]] = {"op": op, "agency": agency, "cat": cat_info, "short": short, "parts": parts}

    trips = {}
    for r in read_csv(zf, "trips.txt"):
        route = routes.get(r["route_id"])
        if not route:
            continue
        trips[r["trip_id"]] = {
            "route": route,
            "service": r["service_id"],
            "shape": r.get("shape_id") or None,
            "name": route["short"] if route["cat"].get("by_short")
            else (r.get("trip_short_name") or "").strip() or route["short"],
            "stops": [],
        }
    print(f"[{fid}] {len(routes)} reittiä, {len(trips)} vuoroa", file=sys.stderr)

    parent = {}
    stations = {}
    for r in read_csv(zf, "stops.txt"):
        parent[r["stop_id"]] = r.get("parent_station") or r["stop_id"]
        if not r.get("parent_station"):
            stations[r["stop_id"]] = {
                "n": r["stop_name"].strip(),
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

    raw_coords = {sid: (st["lat"], st["lon"]) for sid, st in stations.items()}  # ennen yhdistämistä
    if feed.get("merge_stops"):
        used = {s for t in trips.values() for _, s, _ in t["stops"]}
        mapping, stations = merge_stops(used, stations)
        for trip in trips.values():
            merged, raw = [], []
            for seq, s, time in trip["stops"]:
                orig, s = s, mapping[s]
                if merged and merged[-1][1] == s:
                    continue  # saman pysäkin peräkkäiset laiturit
                merged.append((seq, s, time))
                raw.append(orig)
            trip["stops"] = merged
            trip["raw"] = raw  # alkuperäiset laiturit (reittiviivojen lainaukseen)

    svc_days = service_days(zf)
    min_days = feed.get("min_days", 14)

    by_route_name = feed.get("group_by") == "route_name"
    if by_route_name:
        label_towns(trips, stations)
    else:
        # Junat: asema on pääasema, jos sen nimi on paikkakunta (Tampere, Seinäjoki ...).
        places = main_places()
        for sid in {s for t in trips.values() for _, s, _ in t["stops"]}:
            core = is_main_stop(stations[sid]["n"], places)[0]
            if core:
                stations[sid]["main"] = True
                name = stations[sid]["n"]
                stations[sid]["town"] = name if name.casefold() == core else core.title()

    # Ryhmittely linjoiksi. Junat: liikennöitsijä, ryhmä ja päätepysäkit.
    # Bussit: liikennöitsijän reitin nimi (esim. "Helsinki - Jyväskylä - Oulu").
    foreign = {p.casefold() for p in json.loads((ROOT / "scripts" / "places.json").read_text(encoding="utf-8")).get("ulkomaat", [])}
    ext_path = ROOT / "scripts" / "abroad.json"
    extended = {e["place"].casefold() for e in json.loads(ext_path.read_text(encoding="utf-8"))["extensions"]} if ext_path.exists() else set()
    groups = defaultdict(list)
    for tid, trip in trips.items():
        if len(trip["stops"]) < 2:
            continue
        a, b = trip["stops"][0][1], trip["stops"][-1][1]
        route = trip["route"]
        by_short = route["cat"].get("by_short")
        loop = a == b and not by_short
        if loop and not route["op"].get("keep_short"):
            continue  # rengaslinjat eivät ole kaukoliikennettä (lähijunien kehärata on)
        if loop:
            # Rengaslinja (esim. Iisalmen kaupunkipalit): reitin nimen mukaan, lähiliikenteeksi (split_short)
            ends = ("@loop", route["short"]) + (route["parts"] or (a,))
        elif by_short:
            ends = frozenset(("#" + route["short"],))  # lähijunat kirjaintunnuksen mukaan
        elif by_route_name and len(route["parts"]) >= 2:
            # Reittinimen päätepaikkakunnat suunnasta riippumatta. Eri välietappien
            # versiot ("A - B - C", "A - C") erotellaan alla pysäkkien perusteella.
            ends = tuple(sorted((route["parts"][0], route["parts"][-1])))
        else:
            ends = frozenset((a, b))
        groups[(route["op"]["id"], route["cat"]["group"], ends)].append(tid)

    # Samojen päätepisteiden välillä voi olla eri reittejä (esim. Helsinki–Oulu
    # Tampereen tai Kuopion kautta): jaetaan vuorot reittikäytäviin.
    lines = []
    needed_shapes = set()
    for (op_id, group, ends), tids in groups.items():
        subs = split_corridors(tids, trips)
        if isinstance(ends, tuple):
            # Bussit: saman reittinimen käytävät ovat sama linja (esim. pikavuoro ja
            # kaikilla pysäkeillä pysähtyvä vuoro), vaikka pysäkit poikkeavat.
            by_title = defaultdict(list)
            for sub in subs:
                names = Counter(frozenset(trips[t]["route"]["parts"]) for t in sub)
                by_title[names.most_common(1)[0][0]].extend(sub)
            subs = list(by_title.values())
        for sub in subs:
            seqs = Counter(tuple(s for _, s, _ in trips[t]["stops"]) for t in sub)
            if trips[sub[0]]["route"]["cat"].get("by_short"):
                # Lähijuna: koko linja pisimmän vuoron mukaan (lyhyemmät vuorot ovat sen osia)
                best_seq = max(seqs.items(), key=lambda kv: (len(kv[0]), kv[1]))[0]
            else:
                best_seq = max(seqs.items(), key=lambda kv: (kv[1], len(kv[0])))[0]
            rep_trip = next(trips[t] for t in sub if tuple(s for _, s, _ in trips[t]["stops"]) == best_seq)
            op = rep_trip["route"]["op"]
            path_km = sum(haversine_km(stations[a], stations[b]) for a, b in zip(best_seq, best_seq[1:]))
            # Rajan yli kulkevat linjat (esim. Kemi–Tornio–Haaparanta) mukaan lyhyempinäkin. Alle 10 km:n
            # osuus (Kilpisjärvi–Tromsø: datassa vain Suomen puoleiset pysäkit) jätetään pois.
            abroad = {p.casefold() for t in sub[:1] for p in trips[t]["route"]["parts"]} & foreign
            short = path_km < op.get("min_km", 0) and not (abroad and (path_km >= 10 or abroad & extended))
            loop = isinstance(ends, tuple) and ends[0] == "@loop"
            if short and not op.get("keep_short"):
                continue  # keep_short: lyhyet linjat lähi-/koulu-/lyhyiksi linjoiksi (split_short)
            shape_counts = Counter(trips[t]["shape"] for t in sub
                                   if tuple(s for _, s, _ in trips[t]["stops"]) == best_seq
                                   and trips[t]["shape"])
            shape_id = shape_counts.most_common(1)[0][0] if shape_counts else None
            if shape_id:
                needed_shapes.add(shape_id)
            if isinstance(ends, tuple):
                # Nimeksi käytävän yleisin reittinimi, kirjoitettuna edustavan vuoron suuntaan
                names = Counter(trips[t]["route"]["parts"] for t in sub)
                title = list(max(names, key=lambda n: (names[n], len(n))))
                if title[0] != rep_trip["route"]["parts"][0]:
                    title.reverse()
            else:
                title = None
            lines.append({"op": op, "group": group, "tids": sub, "seq": list(best_seq), "rep": rep_trip,
                          "shape": shape_id, "title": title, "is_short": short, "loop": loop,
                          "short": rep_trip["route"]["short"] if rep_trip["route"]["cat"].get("by_short") else None})

    # Reittiviivattomille linjoille lainataan geometria muilta vuoroilta (borrow_shapes),
    # joten ladataan kaikki vuorojen käyttämät reittiviivat.
    borrow = feed.get("borrow_shapes", False)
    if borrow:
        needed_shapes |= {t["shape"] for t in trips.values() if t["shape"]}
    shapes = defaultdict(list)
    for r in read_csv(zf, "shapes.txt"):
        if r["shape_id"] in needed_shapes:
            shapes[r["shape_id"]].append((int(r["shape_pt_sequence"]),
                                          float(r["shape_pt_lat"]), float(r["shape_pt_lon"])))
    segments = SegmentIndex(trips, raw_coords, shapes) if borrow else None
    borrowed = 0

    out_lines = []
    used_stations = set()
    for ln in lines:
        run_days = set()
        for t in ln["tids"]:
            run_days |= svc_days.get(trips[t]["service"], set())
        # Harvinainen linja (esim. konserttibussi tai ratatöiden poikkeusvariantti) jätetään pois,
        # ellei se liikennöi aikaikkunassa toistuvasti.
        if len(run_days) < min_days and sum(d in run_days for d in window[:28]) < feed.get("min_window_days", 3):
            continue  # satunnainen poikkeusvariantti (ratatyöt tms.)
        seq = ln["seq"]
        if ln["shape"] and shapes.get(ln["shape"]):
            pts = [(lat, lon) for _, lat, lon in sorted(shapes[ln["shape"]])]
        elif segments:
            pts, ok = segments.path(seq, ln["rep"].get("raw") or seq)
            borrowed += ok
        else:
            pts = [(stations[s]["lat"], stations[s]["lon"]) for s in seq]
        # Suunta: eteläisempi pääte ensin
        title = ln["title"]
        if stations[seq[0]]["lat"] > stations[seq[-1]]["lat"]:
            seq = seq[::-1]
            pts = pts[::-1]
            if title:
                title = title[::-1]
        if title and (stations[seq[0]].get("town") == title[-1]
                      or stations[seq[-1]].get("town") == title[0]):
            title = title[::-1]  # reittinimi on kirjoitettu vastakkaiseen suuntaan
        first, last = seq[0], seq[-1]
        length_km = sum(haversine_km({"lat": a[0], "lon": a[1]}, {"lat": b[0], "lon": b[1]})
                        for a, b in zip(pts, pts[1:]))
        pts = [(round(a, 4), round(b, 4)) for a, b in rdp(pts, feed.get("simplify", 0.0004))]

        served = set()
        cats = Counter()
        names = set()
        agencies_used = Counter()
        dep_trips = []  # (lähtöminuutti, suunta, liikennöintipäivät, pysähdyskaava)
        patterns = {}  # pysähdyskaava: ((pysäkki, minuuttia lähdöstä), ...) → indeksi
        for t in ln["tids"]:
            trip = trips[t]
            served.update(s for _, s, _ in trip["stops"])
            if trip["route"]["cat"]["name"]:
                cats[trip["route"]["cat"]["name"]] += 1
            if trip["name"]:
                names.add(trip["name"])
            agencies_used[trip["route"]["agency"]] += 1
            origin = stations[trip["stops"][0][1]]
            direction = 0 if haversine_km(origin, stations[first]) <= haversine_km(origin, stations[last]) else 1
            t0 = to_minutes(trip["stops"][0][2])
            pat = tuple((f"{fid}:{s}", to_minutes(tm) - t0) for _, s, tm in trip["stops"])
            dep_trips.append((t0, direction, svc_days.get(trip["service"], set()),
                              patterns.setdefault(pat, len(patterns))))
        used_stations.update(served)

        # Aikataulut päivittäin. Eri aikataulut tallennetaan kerran ("tt"), ja "cal" kertoo
        # kunkin päivän aikataulun indeksin (-1 = ei vuoroja). Useimmat päivät toistuvat.
        timetables, cal = {}, []
        for day in window:
            tt = ([], [])
            for minute, direction, days, pat in dep_trips:
                if day in days:
                    tt[direction].append((minute, pat))
            key = (tuple(sorted(tt[0])), tuple(sorted(tt[1])))
            cal.append(timetables.setdefault(key, len(timetables)) if tt[0] or tt[1] else -1)

        op = ln["op"]
        line = {
            "id": (f"{fid}:{op['id']}:{ln['group']}:{first}-{last}"
                   + (f":{ln['rep']['route']['short'] or zlib.crc32(' '.join(title or []).encode()):}" if ln.get("loop") else "")
                   ).replace(" ", "_"),
            "op": op["id"],
            "mode": feed.get("mode", "bus"),
            "group": ln["group"],
            "types": [c for c, _ in cats.most_common()],
            "name": " – ".join(title) if title else local_train_name(ln["short"], seq, stations) if ln["short"]
            else f"{stations[first]['n']} – {stations[last]['n']}",
            "stops": [f"{fid}:{s}" for s in seq],
            "extra": sorted(f"{fid}:{s}" for s in served - set(seq)),
            "shape": [list(p) for p in pts],
            "tt": [[[fmt_minutes(m) for m, _ in d] for d in key] for key in timetables],
            # Pysäkkikohtaiset ajat (extract_times siirtää ne data/times.json-tiedostoon)
            "_pat": list(patterns),
            "_tp": [[[p for _, p in d] for d in key] for key in timetables],
            "cal": encode_cal(cal),
            "km": round(length_km),
            "density": round(len(seq) / length_km, 3) if length_km else 0,
            "days": len(run_days),
            "period": [min(run_days).isoformat(), max(run_days).isoformat()] if run_days else None,
            "codes": sorted(names, key=lambda n: (len(n), n)),
        }
        # Kun linjan aikataulutieto loppuu, selain näyttää viimeisimmän viikon vuorot arviona
        # (liikennöitsijät julkaisevat aikataulut kausi kerrallaan). Ei kuitenkaan selville
        # kausilinjoille: tulevaisuudessa alkaville (esim. kesälinjat) ja hyvin harvoin ajaville.
        if run_days and len(run_days) >= min_days and min(run_days) < start + dt.timedelta(days=14):
            line["open"] = True
        main_agency = agencies_used.most_common(1)[0][0]
        if op.get("show_agency"):
            line["agency"] = main_agency
        line["_agency"] = main_agency  # luokituspoikkeuksia varten, poistetaan ennen tallennusta
        # Lyhyt linja ja päätepysäkkien paikkakunnat (split_short), poistetaan ennen tallennusta
        line["_short"] = ln.get("is_short", False) or ln.get("loop", False)
        line["_loop"] = ln.get("loop", False)
        line["_towns"] = [stations[seq[0]].get("town"), stations[seq[-1]].get("town")]
        # Ulkomainen pääte, jonka pysäkit puuttuvat datasta (esim. Tromsø): selain kertoo sen.
        abroad = [p for p in re.split(r"\s+–\s+", line["name"]) if p.casefold() in foreign
                  and not any(f in stations[x]["n"].casefold() for f in foreign if len(f) >= 6 for x in seq)]
        if abroad:
            line["abroad"] = abroad
        out_lines.append(line)

    if segments:
        print(f"[{fid}] reittiviiva lainattu {borrowed} linjalle muiden vuorojen reiteistä", file=sys.stderr)
    add_via_names(out_lines, stations, fid)
    seen_ids = Counter()
    for line in out_lines:  # yksilölliset id:t (eri reiteillä voi olla samat päätepysäkit)
        seen_ids[line["id"]] += 1
        if seen_ids[line["id"]] > 1:
            line["id"] += f"-{seen_ids[line['id']]}"
    out_lines.sort(key=lambda l: (l["group"], -len(l["stops"]), l["name"]))
    # Paikkakunta säilytetään vain pääpysäkeille (selaimen suosituimmat yhteysvälit).
    out_stations = {f"{fid}:{s}": {k: v for k, v in stations[s].items() if k != "town" or stations[s].get("main")}
                    for s in sorted(used_stations)}
    source = {
        "id": fid,
        "name": feed.get("name", fid),
        "attribution": feed.get("attribution", ""),
        "version": feed_info.get("feed_version", ""),
        "validFrom": feed_info.get("feed_start_date", ""),
        "validTo": feed_info.get("feed_end_date", ""),
    }
    print(f"[{fid}] {len(out_lines)} linjaa, {len(out_stations)} asemaa/pysäkkiä", file=sys.stderr)
    return out_lines, out_stations, source


def local_train_name(short: str, seq: list, stations: dict) -> str:
    """Lähijunan nimi: "R Helsinki – Tampere"; kehärata "I Helsinki – Lentoasema – Helsinki"."""
    a, b = seq[0], seq[-1]
    names = [stations[a]["n"], stations[b]["n"]]
    if a == b:
        # Kehärata: välietapiksi lentoasema, jos rata kulkee sen kautta, muuten kaukaisin asema
        far = next((s for s in seq if "lentoasema" in stations[s]["n"].casefold()), None) \
            or max(seq, key=lambda s: haversine_km(stations[s], stations[a]))
        names.insert(1, stations[far]["n"])
    return f"{short} " + " – ".join(names)


def add_via_names(lines: list[dict], stations: dict, fid: str) -> None:
    """Samannimisille linjoille lisätään välietappi ("A – X – B") ja yksilöivä id."""
    hub = Counter(s for ln in lines for s in ln["stops"] + ln["extra"])
    by_name = defaultdict(list)
    for ln in lines:
        by_name[(ln["op"], ln["group"], ln["name"])].append(ln)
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


CAL_CHARS = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"


def encode_cal(cal: list[int]) -> str | list[int]:
    """Päiväkohtaiset aikatauluindeksit merkkijonona ("." = ei vuoroja); harvinaisessa
    tapauksessa, jossa erilaisia aikatauluja on yli 62, lista."""
    if max(cal, default=-1) >= len(CAL_CHARS):
        return cal
    return "".join("." if i < 0 else CAL_CHARS[i] for i in cal)


def default_start(today: dt.date) -> dt.date:
    """Huomisen kalenteriviikon maanantai: sunnuntaina ajettaessa alkava viikko."""
    tomorrow = today + dt.timedelta(days=1)
    return tomorrow - dt.timedelta(days=tomorrow.weekday())


HUB_WORDS = re.compile(r"\b(matkakeskus|rautatieasema|rautatieseisake|asema|as|ras|linja-autoasema|las|l-as|"
                       r"keskusliikenneasema|matkahuolto|resecenter|seisake)\b", re.IGNORECASE)


def merge_hubs(result: dict, rail_mode: str = "rail", near_km: float = 0.15, max_km: float = 0.25) -> None:
    """Yhdistää rautatieaseman viereiset bussipysäkit asemaan (matkakeskukset).

    Alle near_km päässä oleva pysäkki yhdistetään aina; max_km asti, jos sen nimi on
    asemamainen (matkakeskus, linja-autoasema, rautatieasema ...) tai se on pääpysäkki.
    Yhdistetyt pysäkit tallennetaan "aliases"-kenttään, jotta vanhat linkit toimivat."""
    stations = result["stations"]
    rail_ids = {s for l in result["lines"] if l["mode"] == rail_mode for s in l["stops"] + l["extra"]}
    bus_ids = {s for l in result["lines"] if l["mode"] != rail_mode for s in l["stops"] + l["extra"]} - rail_ids
    mapping: dict[str, str] = {}
    for bid in bus_ids:
        b = stations[bid]
        best = None
        for rid in rail_ids:
            r = stations[rid]
            if abs(r["lat"] - b["lat"]) > 0.005:
                continue
            d = haversine_km(r, b)
            if d <= near_km or (d <= max_km and (b.get("main") or HUB_WORDS.search(b["n"]))):
                if best is None or d < best[0]:
                    best = (d, rid)
        if best:
            mapping[bid] = best[1]
    for bid, rid in mapping.items():
        r, b = stations[rid], stations.pop(bid)
        r["main"] = r.get("main", False) or b.get("main", False)
        if "town" not in r and "town" in b:
            r["town"] = b["town"]
        # Bussilaiturien sijainnit ("hub"): sivu piirtää ne lähelle zoomattaessa aseman ympärille.
        bays = r.setdefault("hub", [])
        if haversine_km(r, b) > 0.03 and all(haversine_km({"lat": la, "lon": lo}, b) > 0.03 for la, lo in bays):
            bays.append([round(b["lat"], 5), round(b["lon"], 5)])
        if not bays:
            del r["hub"]
        if "matkakeskus" in b["n"].casefold() and "matkakeskus" not in r["n"].casefold():
            r["n"] = f"{r['n']} matkakeskus"
    for line in result["lines"]:
        stops = []
        for s in (mapping.get(s, s) for s in line["stops"]):
            if not stops or stops[-1] != s:
                stops.append(s)  # esim. "Rautatieasema (itään)" ja "(länteen)" peräkkäin
        line["stops"] = stops
        line["extra"] = sorted({mapping.get(s, s) for s in line["extra"]} - set(stops))
    result["aliases"] = dict(sorted(mapping.items()))
    print(f"Matkakeskukset: {len(mapping)} bussipysäkkiä yhdistetty {len(set(mapping.values()))} rautatieasemaan",
          file=sys.stderr)


def flight_arc(a: dict, b: dict, n: int = 24, bend: float = 0.12) -> list:
    """Lentoreitti kaarena (erottuu maaliikenteen suorista väleistä). Kaari taipuu
    kulkusuunnasta oikealle bend (oletus 12 %) reitin pituudesta."""
    k = math.cos(math.radians((a["lat"] + b["lat"]) / 2))  # pituusasteet lyhyempiä pohjoisessa
    ax, ay, bx, by = a["lon"] * k, a["lat"], b["lon"] * k, b["lat"]
    mx, my = (ax + bx) / 2 + (by - ay) * bend, (ay + by) / 2 - (bx - ax) * bend
    pts = []
    for i in range(n + 1):
        t = i / n
        x = (1 - t) ** 2 * ax + 2 * (1 - t) * t * mx + t * t * bx
        y = (1 - t) ** 2 * ay + 2 * (1 - t) * t * my + t * t * by
        pts.append([round(y, 4), round(x / k, 4)])
    return pts


def add_flights(result: dict) -> None:
    """Kotimaan lentoreitit scripts/flights.json-tiedostosta (vain reitit, ei aikatauluja).
    Kenttä liitetään olemassa olevaan lentoasemapysäkkiin, jos sellainen on lähellä,
    jotta aseman tiedoissa näkyvät myös kentälle kulkevat bussit."""
    path = ROOT / "scripts" / "flights.json"
    if not path.exists():
        return
    cfg = json.loads(path.read_text(encoding="utf-8"))
    stations = result["stations"]
    ids = {}
    for code, ap in cfg["airports"].items():
        near = [(haversine_km(ap, st), sid) for sid, st in stations.items()
                if "lentoasema" in st["n"].split(",")[0].casefold()
                and not st["n"].split(",")[0].casefold().endswith(" th")]
        dist, sid = min(near, default=(99, None))
        if dist > 1.2:
            sid = f"air:{code}"
            stations[sid] = {"n": ap["n"], "lat": ap["lat"], "lon": ap["lon"]}
        if not stations[sid]["n"].startswith(ap["n"]):
            stations[sid]["n"] = ap["n"]  # esim. "Jyväskylä lentoasema, Uurainen" → "Jyväskylän lentoasema"
        stations[sid]["airport"] = code  # ei pääpysäkki: kaupungin pääasema pysyy haussa ja kartalla ensisijaisena
        ids[code] = sid
    def operator(airline):
        return next(op for op in cfg["operators"] if op["airlines"] == "*" or airline in op["airlines"])
    used_ops = {operator(x)["id"] for _, _, airlines in cfg["routes"] for x in airlines}
    for op in cfg["operators"]:  # suodattimiin flights.json-järjestyksessä ("Muut" viimeisenä)
        if op["id"] in used_ops:
            result["operators"].setdefault(op["id"], {k: op[k] for k in ("id", "name", "url", "color") if k in op})
    for a, b, airlines in cfg["routes"]:
        # Jokaiselle liikennöitsijälle oma viiva (esim. Helsinki–Rovaniemi: Finnair ja Norwegian),
        # kaaret hieman eri kaarevuudella, jotta ne erottuvat kartalla.
        by_op = {}
        for airline in airlines:
            by_op.setdefault(operator(airline)["id"], []).append(airline)
        pa, pb = cfg["airports"][a], cfg["airports"][b]
        for k, (op_id, names) in enumerate(by_op.items()):
            op = next(o for o in cfg["operators"] if o["id"] == op_id)
            result["operators"].setdefault(op["id"], {k2: op[k2] for k2 in ("id", "name", "url", "color") if k2 in op})
            line = {"id": f"air:{a}-{b}" + (f":{op_id}" if k else ""), "op": op["id"], "mode": "air", "group": "Lennot",
                    "types": [], "name": f"{pa['town']} – {pb['town']}", "stops": [ids[a], ids[b]], "extra": [],
                    "shape": flight_arc(pa, pb, bend=0.12 + 0.05 * k), "km": round(haversine_km(pa, pb)), "codes": [],
                    "airlines": names, "period": cfg["season"], "season": cfg["season_name"]}
            if op["airlines"] == "*":
                line["agency"] = ", ".join(names)  # suodatettavissa yhtiöittäin lisäasetuksista
            result["lines"].append(line)
    result["sources"].append(cfg["source"])


def apply_overrides(result: dict) -> None:
    """Soveltaa scripts/overrides.json -tiedoston käsikorjaukset."""
    path = ROOT / "scripts" / "overrides.json"
    if not path.exists():
        return
    overrides = json.loads(path.read_text(encoding="utf-8"))
    names = overrides.get("stop_names", {})
    used = set()
    for sid, st in result["stations"].items():
        for key in (sid, st["n"]):
            if key in names:
                used.add(key)
                st["n"] = names[key]
                break
    for key in names.keys() - used:
        print(f"overrides.json: pysäkkiä '{key}' ei löytynyt", file=sys.stderr)
    for sid, note in overrides.get("main_stops", {}).items():
        if sid in result["stations"]:
            result["stations"][sid]["main"] = True
            if ":" in note:  # "Kunta: selite"
                result["stations"][sid]["place"] = note.split(":")[0].strip()
        else:
            print(f"overrides.json: pääpysäkkiä '{sid}' ei löytynyt", file=sys.stderr)
    # Pääpysäkin paikkakunta ("place") selaimen yhteysvälilistaa varten: käsin annettu,
    # nimestä tunnistettu kunta tai viimeisenä reittinimistä päätelty paikkakunta.
    # Myös linjojen päätepysäkeille, jotta yhteysväli löytyy, vaikka päätepysäkki ei ole pääpysäkki.
    places = main_places()
    kunta_of = {k.casefold(): v for k, v in json.loads((ROOT / "scripts" / "places.json").read_text(encoding="utf-8"))
                .get("kunta", {}).items() if not k.startswith("_")}
    ends = {l["stops"][i] for l in result["lines"] for i in (0, -1)}
    for sid, st in result["stations"].items():
        town = st.pop("town", None)
        if not (st.get("main") or sid in ends) or "place" in st:
            continue
        core = is_main_stop(st["n"], places)[0]
        if core in places:
            i = st["n"].casefold().find(core)
            place = st["n"][i:i + len(core)] if i >= 0 else core.title()
        elif town or st.get("main"):
            place = town or st["n"]
        else:
            continue
        # Kunnan osa (taajama, kaupunginosa) → kunta, jotta esim. Tikkurila ja Helsinki-Vantaa ovat Vantaata.
        st["place"] = kunta_of.get(place.casefold(), place)


SCHOOL_WORDS = re.compile(r"koulu|\bskola|lukio|gymnasi|school", re.I)  # \b: ei "Askola"
LOCAL_OUT = ROOT / "data" / "local" / "muut.json"


def split_short(result: dict, config: dict) -> None:
    """Koululinjat omaksi ryhmäkseen; kuntien sisäiset lyhyet linjat lähiliikenteeksi.

    - Koululinjat: linjan nimessä koulu/skola/lukio (kaikki bussilinjat)
    - Lähiliikenne: lyhyt linja (alle liikennöitsijän min_km), jonka molemmat päät ovat samalla
      paikkakunnalla, tai agency_groups-luokitus "Lähiliikenne" (esim. Savonlinnan kaupunki).
      Nämä kirjoitetaan omaan tiedostoonsa data/local/muut.json, jonka selain lataa vasta, kun
      lähiliikenne on valittu (build_local.py lisää sen lähiliikennealueiden hakemistoon).
    - Muut lyhyet linjat: Lyhyet bussilinjat
    """
    cls = config.get("classification", {})
    keep, local = [], []
    mains = [st for st in result["stations"].values() if st.get("main") and st.get("place")]

    def place_of(sid):
        """Pysäkin kunta: oma paikkakunta tai lähimmän pääpysäkin (alle 20 km)."""
        st = result["stations"][sid]
        if st.get("place"):
            return st["place"]
        near = [(haversine_km(st, m), m["place"]) for m in mains
                if abs(m["lat"] - st["lat"]) < 0.2 and abs(m["lon"] - st["lon"]) < 0.4]
        best = min(near, default=None)
        return best[1] if best and best[0] <= 20 else None

    for line in result["lines"]:
        short, towns = line.pop("_short", False), line.pop("_towns", [None, None])
        loop = line.pop("_loop", False)
        if line["mode"] != "bus":
            keep.append(line)
            continue
        places = [place_of(line["stops"][i]) for i in (0, -1)]
        same_town = (places[0] and places[0] == places[1]) or (towns[0] and towns[0] == towns[1]) or loop
        if line.get("fixed_group") == "Lähiliikenne" or (short and same_town and not SCHOOL_WORDS.search(line["name"])):
            line.update(mode="local", group="Lähiliikenne", op="lahi-muut")
            line.pop("fixed_group", None)
            local.append(line)
            continue
        if SCHOOL_WORDS.search(line["name"]):
            line["fixed_group"] = "Koululinjat"
        elif short:
            line["fixed_group"] = "Lyhyet bussilinjat"
        keep.append(line)
    result["lines"] = keep
    used = {s for l in keep for s in l["stops"] + l["extra"]}
    local_ids = {s for l in local for s in l["stops"] + l["extra"]}
    stations = result["stations"]
    # Hubit ja lentoasemat jäävät pääaineistoon; lähiliikenteen omat pysäkit siirtyvät sen tiedostoon.
    local_stations = {s: stations[s] for s in sorted(local_ids)}
    for s in local_ids - used:
        if not stations[s].get("main"):
            del stations[s]
    op = {"id": "lahi-muut", "name": cls.get("local_name", "Muut kunnat"), "color": cls.get("local_color", "#5c7a89")}
    lats = [s["lat"] for s in local_stations.values()]
    lons = [s["lon"] for s in local_stations.values()]
    LOCAL_OUT.parent.mkdir(parents=True, exist_ok=True)
    LOCAL_OUT.write_text(json.dumps({"id": "muut", "operator": op, "stations": local_stations, "lines": local},
                                    ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    meta = {"id": "muut", "name": op["name"], "file": "data/local/muut.json", "lines": len(local),
            "bbox": [min(lats), min(lons), max(lats), max(lons)] if lats else None, "operator": op,
            "attribution": "Fintraffic / Digitransit, CC BY 4.0",
            "kb": LOCAL_OUT.stat().st_size // 1024}
    (LOCAL_OUT.parent / "muut.meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    groups = Counter(l.get("fixed_group") for l in keep if l["mode"] == "bus")
    print(f"Lähiliikenne (muut kunnat): {len(local)} linjaa ({meta['kb']} kt); koululinjat {groups['Koululinjat']}, "
          f"lyhyet {groups['Lyhyet bussilinjat']}", file=sys.stderr)


AGENCY_URLS: dict[str, str] = {}

TIMES_OUT = ROOT / "data" / "times.json"


def extract_times(result: dict) -> None:
    """Vuorojen pysäkkikohtaiset ajat omaan tiedostoonsa data/times.json, jonka selain lataa vasta
    tarvittaessa (vuoron pysäkkiajat, kahden paikan väliset yhteydet).

    Muoto: {linja-id: {"p": [kaava, ...], "t": [[[kaava-indeksi, ...], [...]], ...]}}. Kaava on litteä
    lista [pysäkki-indeksi, minuutit lähdöstä, ...], jossa pysäkki-indeksi viittaa linjan listaan
    stops + extra. "t" vastaa linjan "tt"-listaa: jokaiselle lähtöajalle sen vuoron kaava."""
    aliases = result.get("aliases", {})
    out = {}
    for line in result["lines"]:
        pats, tp = line.pop("_pat", None), line.pop("_tp", None)
        if not pats:
            continue
        index = {sid: i for i, sid in enumerate(line["stops"] + line["extra"])}
        flat = []
        for pat in pats:
            f, prev = [], None
            for sid, off in pat:
                i = index.get(aliases.get(sid, sid))
                if i is None or i == prev:
                    continue  # esim. matkakeskukseen yhdistetty laituri
                f += [i, off]
                prev = i
            flat.append(f)
        out[line["id"]] = {"p": flat, "t": tp}
    TIMES_OUT.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    print(f"Kirjoitettu {TIMES_OUT} ({TIMES_OUT.stat().st_size // 1024} kt)", file=sys.stderr)


def add_abroad(result: dict) -> None:
    """Jatkaa rajan yli kulkevat linjat ulkomaan pysäkeille (scripts/abroad.json)."""
    path = ROOT / "scripts" / "abroad.json"
    if not path.exists():
        return
    cfg = json.loads(path.read_text(encoding="utf-8"))
    stations = result["stations"]
    path_km = lambda pts: sum(haversine_km({"lat": a[0], "lon": a[1]}, {"lat": b[0], "lon": b[1]}) for a, b in zip(pts, pts[1:]))
    used = False
    for ext in cfg["extensions"]:
        origin = {"lat": ext["from"][0], "lon": ext["from"][1]}
        pts = [list(p) for p in ext.get("approx", [])] + [list(p) for p in ext["shape"]]
        for line in result["lines"]:
            if ext["place"] not in line.get("abroad", []):
                continue
            first, last = stations[line["stops"][0]], stations[line["stops"][-1]]
            at_end = haversine_km(last, origin) <= haversine_km(first, origin)
            if min(haversine_km(last, origin), haversine_km(first, origin)) > 15:
                continue
            line["tt_ends"] = [line["stops"][0], line["stops"][-1]]  # lähtöajat Suomen puoleisilta päätteiltä
            ids = [s["id"] for s in ext["stops"]]
            if at_end:
                line["stops"] = line["stops"] + ids
                line["shape"] = line["shape"] + pts
            else:
                line["stops"] = ids[::-1] + line["stops"]
                line["shape"] = pts[::-1] + line["shape"]
            line["km"] = round(line["km"] + path_km(pts))
            line["density"] = round(len(line["stops"]) / line["km"], 3)
            line["abroad"] = [p for p in line["abroad"] if p != ext["place"]]
            if not line["abroad"]:
                del line["abroad"]
            line.setdefault("abroad_ext", []).append(ext["country"])
            used = True
            for st in ext["stops"]:
                stations[st["id"]] = {k: v for k, v in st.items() if k != "id"}
    if used:
        result["sources"].append({"id": "abroad", "name": "Ulkomaan osuudet", "attribution": cfg["attribution"]})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--offline", action="store_true", help="käytä vain .cache/-hakemiston tiedostoja")
    ap.add_argument("--date", help="aikatauluikkunan alku (YYYY-MM-DD, oletus: kuluvan tai sunnuntaina alkavan viikon maanantai)")
    ap.add_argument("--weeks", type=int, default=52,
                    help="montako viikkoa aikatauluja tallennetaan enintään (oletus 52; ikkuna lyhenee "
                         "viimeiseen päivään, jolle on julkaistu vuoroja)")
    ap.add_argument("--only", nargs="*", help="rakenna vain nämä syötteet (id)")
    args = ap.parse_args()

    config = json.loads((ROOT / "scripts" / "feeds.json").read_text(encoding="utf-8"))
    # Sama aikaikkuna kaikille syötteille. Ikkuna alkaa maanantaista, jotta sivu voi näyttää
    # kokonaisia kalenteriviikkoja (ma–su).
    start = dt.date.fromisoformat(args.date) if args.date else default_start(dt.date.today())
    n_days = args.weeks * 7

    result = {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
              "classification": {k: v for k, v in config.get("classification", {}).items()
                                 if not k.startswith("_")},
              "window": {"start": start.isoformat(), "days": n_days}, "sources": [], "operators": {}, "stations": {}, "lines": []}
    for feed in config["feeds"]:
        if args.only and feed["id"] not in args.only:
            continue
        zip_path = download(feed, args.offline)
        lines, stations, source = build_feed(feed, zip_path, start, n_days)
        for op in feed["operators"]:
            if any(l["op"] == op["id"] for l in lines):
                result["operators"].setdefault(op["id"], {
                    k: op[k] for k in ("id", "name", "url", "color") if k in op})
        result["stations"].update(stations)
        result["lines"].extend(lines)
        result["sources"].append(source)

    # Lyhennetään ikkuna viimeiseen päivään, jolle jollain linjalla on vuoroja.
    last = max((i for l in result["lines"] for i, c in enumerate(l["cal"]) if c not in (".", -1)), default=0)
    days = (last // 7 + 1) * 7
    result["window"]["days"] = min(days, n_days)
    for line in result["lines"]:
        line["cal"] = line["cal"][:result["window"]["days"]]
    agency_groups = config.get("classification", {}).get("agency_groups", {})
    for line in result["lines"]:
        agency = line.pop("_agency", None)
        if agency in agency_groups:
            line["fixed_group"] = agency_groups[agency]
    merge_hubs(result)
    apply_overrides(result)
    add_abroad(result)
    add_flights(result)
    extract_times(result)
    used_agencies = {l["agency"] for l in result["lines"] if l.get("agency")}
    result["agency_urls"] = {a: u for a, u in sorted(AGENCY_URLS.items()) if a in used_agencies}
    split_short(result, config)
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Kirjoitettu {OUT} ({OUT.stat().st_size // 1024} kt)", file=sys.stderr)


if __name__ == "__main__":
    main()
