#!/usr/bin/env python3
"""Väliaikainen työkalu: kunnat, joilta puuttuu pääpysäkki, ja ehdokaspysäkit.

Kirjoittaa tools/paapysakit.json, jota tools/paapysakit.html käyttää. Kunnalta puuttuu
pääpysäkki, jos sen keskuksen (scripts/kunnat_sijainnit.json) lähellä ei ole yhtään.
Ehdokkaat: liikennöidyt pysäkit keskuksen lähellä, eniten linjoja ensin.

Aja scripts/build_data.py:n jälkeen:  python3 scripts/main_candidates.py
"""
import json
import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RADIUS_KM = 6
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
    # Kuntien keskusten sijainnit (Digitransitin paikkahaku, taso localadmin).
    centres = json.loads((ROOT / "scripts" / "kunnat_sijainnit.json").read_text(encoding="utf-8"))
    out = []
    for k in kunnat:
        if k not in centres or k in overrides.get("no_main_kunnat", []):
            continue
        centre = {"lat": centres[k][0], "lon": centres[k][1]}
        near = [(haversine_km(st, centre), sid) for sid, st in stations.items() if lines_at[sid]]
        near = [(d, sid) for d, sid in near if d <= RADIUS_KM]
        if not near or any(stations[sid].get("main") for _, sid in near):
            continue  # pääpysäkki jo lähellä keskustaa tai ei liikennettä
        cands = sorted(near, key=lambda x: (-len(set(lines_at[x[1]])), x[0]))[:15]
        out.append({"kunta": k, "center": centres[k], "candidates": [
            {"id": s, "n": stations[s]["n"], "lat": stations[s]["lat"], "lon": stations[s]["lon"],
             "km": round(d, 1), "lines": sorted(set(lines_at[s]))} for d, s in cands]})
    path = ROOT / "tools" / "paapysakit.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"kunnat": out, "existing": overrides.get("main_stops", {})},
                               ensure_ascii=False), encoding="utf-8")
    print(f"{len(out)} kuntaa → {path}")


if __name__ == "__main__":
    main()
