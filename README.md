# Matka – Suomen julkisen liikenteen reitit

Kartta Suomen julkisen liikenteen reiteistä. Ensimmäisessä vaiheessa mukana on
kaukoliikenne:

- **VR**: kaukojunat (Pendolino, InterCity, yöjunat) ja taajamajunat
- **OnniBus** ja **FlixBus**
- **Muut kaukobussit**: Matkahuollon kautta myytävät vakiovuorot (Pohjolan Matka,
  Eskelisen Lapin Linjat, Savonlinja, Koiviston Auto, Ingves & Svanbäck ym.), joiden
  reitti ulottuu yli 100 km:n päähän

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
DIGITRANSIT_API_KEY=... python3 scripts/build_data.py
```

Bussidata (`MATKA-gtfs.zip`, Fintrafficin valtakunnallinen koonti) haetaan
Digitransitin routing-data-rajapinnasta, joka vaatii ilmaisen API-avaimen
([rekisteröityminen](https://digitransit.fi/en/developers/apis/)). Avain luetaan
ympäristömuuttujasta `DIGITRANSIT_API_KEY`. VR:n data ei vaadi avainta.

Skripti lataa `scripts/feeds.json`-tiedostossa luetellut GTFS-syötteet, yhdistää
yksittäiset vuorot linjoiksi ja kirjoittaa tuloksen `data/routes.json`-tiedostoon.
Vain Pythonin vakiokirjasto tarvitaan.

- `--offline` käyttää aiemmin ladattuja tiedostoja `.cache/`-hakemistosta
- `--date YYYY-MM-DD` valitsee viitepäivän, jolta vuoromäärät lasketaan
  (oletus: seuraava keskiviikko)
- `--only vr` rakentaa vain valitut syötteet

Datan siivous ja linjojen muodostus:

1. **Junat** ryhmitellään liikennetyypin ja päätepysäkkien mukaan (suunnasta riippumatta),
   ja samojen päätepisteiden vuorot jaetaan reittikäytäviin välipysäkkien perusteella
   (esim. *Helsinki – Tampere – Oulu* ja *Helsinki – Pieksämäki – Oulu*).
2. **Bussit** ryhmitellään liikennöitsijän reittinimen mukaan
   (esim. OB4 *Helsinki – Jyväskylä – Oulu – Rovaniemi*), molemmat suunnat yhdessä.
3. Bussipysäkkien laiturit ja tien eri puolten pysäkit yhdistetään (sama nimi ilman
   laiturinumeroa tai suuntakirjainta, alle 600 m etäisyys).
4. Pysäkkien nimistä puuttuu usein paikkakunta ("Linja-autoasema T"). Se päätellään
   reittien nimistä: päätepysäkit saavat reittinimen mukaisen paikkakunnan ja muut
   pysäkit lähimmän tunnetun pysäkin paikkakunnan (alle 12 km).
5. Linjalle valitaan yleisin pysähdysjärjestys ja sen reittiviiva.
6. Pois jätetään satunnaiset poikkeusvariantit (alle 14 liikennöintipäivää eikä liikennettä
   viitepäivänä) ja liian lyhyet linjat (`min_km`).

### Käsikorjaukset

Pysäkkien nimiä voi korjata tiedostossa `scripts/overrides.json` (`stop_names`).
Avaimena on joko pysäkin id (näkyy osoiterivillä, kun pysäkki on valittuna:
`#station=matka:FSR:StopPlace:48901`) tai muuntimen tuottama nimi. Korjaukset
säilyvät, kun data rakennetaan uudelleen. Muunnin varoittaa korjauksista, joiden
pysäkkiä ei enää löydy.

## Uuden lähteen lisääminen

Lisää `scripts/feeds.json`-tiedostoon uusi syöte: `url`, `route_types` ja `operators`.
Jokaiselle reitille valitaan ensimmäinen liikennöitsijä, jonka `agencies`-lista sisältää
reitin GTFS-liikennöitsijän (`"*"` = kaikki loput). Liikennöitsijäkohtaisesti voi asettaa
`min_km`, `group` (esim. `"Kaukobussit"`) ja `show_agency` (näytä alkuperäinen
liikennöitsijä linjalla). Junille `categories` kertoo lyhytnimen alun perusteella
vuorotyypin.

## Lähteet ja lisenssit

- Junadata: [Fintraffic / Digitraffic](https://www.digitraffic.fi/rautatieliikenne/),
  CC BY 4.0
- Bussidata: Fintraffic (valtakunnallinen koonti) / [Digitransit](https://digitransit.fi/),
  CC BY 4.0
- Taustakartta: © OpenStreetMapin tekijät
- [Leaflet](https://leafletjs.com/) 1.9.4 (BSD-2-Clause), mukana hakemistossa `vendor/leaflet/`
