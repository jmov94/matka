#!/usr/bin/env python3
"""Väliaikainen työkalu: kunnat, joilta puuttuu pääpysäkki, ja ehdokaspysäkit.

Kirjoittaa tools/paapysakit.json, jota tools/paapysakit.html käyttää. Ehdokkaat:
pysäkit, joiden nimessä on kunnan nimi (myös genetiivinä, esim. "Uuraisten Shell"),
sekä kaikki pysäkit 3 km säteellä niiden mediaanisijainnista.

Aja scripts/build_data.py:n jälkeen:  python3 scripts/main_candidates.py
"""
import json
import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
import sys
sys.path.insert(0, str(ROOT / "scripts"))
from build_data import haversine_km  # noqa: E402


def tokens(name: str) -> list[str]:
    return [t for t in re.split(r"[\s,()/]+", name.casefold()) if t]


def main():
    data = json.loads((ROOT / "data" / "routes.json").read_text(encoding="utf-8"))
    kunnat = json.loads((ROOT / "scripts" / "places.json").read_text(encoding="utf-8"))["kunnat"]
    overrides = json.loads((ROOT / "scripts" / "overrides.json").read_text(encoding="utf-8"))
    stations = data["stations"]
    lines_at = defaultdict(list)
    for l in data["lines"]:
        if l["mode"] == "air":
            continue
        for s in l["stops"] + l["extra"]:
            lines_at[s].append(l["name"])
    out = []
    for k in kunnat:
        kc = k.casefold()
        stem = kc[:max(4, len(kc) - 2)]
        named = []
        for sid, st in stations.items():
            if not lines_at[sid]:
                continue
            t = tokens(st["n"])
            if kc in t or (t[0].startswith(stem) and len(t[0]) <= len(kc) + 2):
                named.append(sid)
        if not named or any(stations[s].get("main") for s in named):
            continue
        lat = sorted(stations[s]["lat"] for s in named)[len(named) // 2]
        lon = sorted(stations[s]["lon"] for s in named)[len(named) // 2]
        centre = {"lat": lat, "lon": lon}
        near = {sid for sid, st in stations.items() if lines_at[sid] and haversine_km(st, centre) <= 3}
        cands = sorted(set(named) | near, key=lambda s: (-len(set(lines_at[s])), haversine_km(stations[s], centre)))
        out.append({"kunta": k, "center": [lat, lon], "candidates": [
            {"id": s, "n": stations[s]["n"], "lat": stations[s]["lat"], "lon": stations[s]["lon"],
             "km": round(haversine_km(stations[s], centre), 1),
             "lines": sorted(set(lines_at[s]))} for s in cands[:15]]})
    path = ROOT / "tools" / "paapysakit.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"kunnat": out, "existing": overrides.get("main_stops", {})},
                               ensure_ascii=False), encoding="utf-8")
    print(f"{len(out)} kuntaa → {path}")


if __name__ == "__main__":
    main()
