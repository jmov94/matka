# Matka – Suomen julkisen liikenteen reitit

Kartta Suomen julkisen liikenteen reiteistä. Ensimmäisessä vaiheessa mukana on
kaukoliikenne: VR:n kaukojunat (Pendolino, InterCity, yöjunat) ja taajamajunat.
Kaukobussit (Onnibus, Flixbus, Matkahuollon liikennöitsijät) lisätään seuraavaksi.

Sivu on täysin staattinen (`index.html`, `app.js`, `style.css`, `data/routes.json`),
joten sen voi julkaista esim. GitHub Pagesissa sellaisenaan.

## Ominaisuudet

- Kaikki linjat kartalla todellista rataa pitkin (GTFS-shapet), väri liikennöitsijän mukaan,
  taajamajunat katkoviivalla
- Haku paikkakunnan, aseman tai linjan nimellä
- Suodatus liikennöitsijän ja liikennetyypin mukaan; kausilinjat voi näyttää tai piilottaa
- Linjanäkymä: pysähdykset, lähtöajat molempiin suuntiin viitepäivänä, junanumerot,
  liikennöintijakso
- Asemanäkymä: kaikki asemalla pysähtyvät linjat
- Valinta tallentuu osoitteeseen (`#line=…` / `#station=…`), joten näkymän voi jakaa linkkinä

## Datan päivitys

```bash
python3 scripts/build_data.py
```

Skripti lataa `scripts/feeds.json`-tiedostossa luetellut GTFS-syötteet, yhdistää
yksittäiset vuorot linjoiksi ja kirjoittaa tuloksen `data/routes.json`-tiedostoon.
Vain Pythonin vakiokirjasto tarvitaan.

- `--offline` käyttää aiemmin ladattuja tiedostoja `.cache/`-hakemistosta
- `--date YYYY-MM-DD` valitsee viitepäivän, jolta vuoromäärät lasketaan
  (oletus: seuraava keskiviikko)
- `--only vr` rakentaa vain valitut syötteet

Linjojen muodostus:

1. Vuorot ryhmitellään liikennetyypin ja päätepysäkkien mukaan (suunnasta riippumatta).
2. Samojen päätepisteiden vuorot jaetaan reittikäytäviin välipysäkkien perusteella
   (esim. *Helsinki – Tampere – Oulu* ja *Helsinki – Pieksämäki – Oulu*).
3. Linjalle valitaan yleisin pysähdysjärjestys ja sen reittiviiva.
4. Satunnaiset poikkeusvariantit (alle 14 liikennöintipäivää eikä liikennettä viitepäivänä)
   jätetään pois.

## Uuden lähteen lisääminen

Lisää `scripts/feeds.json`-tiedostoon uusi syöte: `url`, suodatettavat `agencies` ja
`route_types` (kaukobussit: GTFS-reittityyppi `3` tai `200–209`), `operator`
(nimi, väri, verkkosivu) ja `categories`, jos lyhytnimen alku kertoo vuorotyypin.
Bussilinjoille sopiva ryhmä on `"Kaukobussit"`.

## Lähteet ja lisenssit

- Junadata: [Fintraffic / Digitraffic](https://www.digitraffic.fi/rautatieliikenne/),
  CC BY 4.0
- Taustakartta: © OpenStreetMapin tekijät
- [Leaflet](https://leafletjs.com/) 1.9.4 (BSD-2-Clause), mukana hakemistossa `vendor/leaflet/`
