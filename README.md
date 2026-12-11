# Matka – Suomen julkisen liikenteen reitit

Kartta Suomen julkisen liikenteen reiteistä. Mukana ovat:

- **VR**: kaukojunat (Pendolino, InterCity, yöjunat), taajamajunat ja lähijunat
  (kirjaintunnuksittain, esim. "R Helsinki – Tampere")
- **OnniBus** ja **FlixBus**
- **Wiimax** (sisältää syksyllä 2026 ostetun Eskelisen Lapin Linjat), **Pohjolan Matka**,
  **Koiviston Auto** (OnniBusin omistaja, siksi samalla värillä) ja **Savonlinja** omina
  liikennöitsijöinään
- **Muut bussiyhtiöt**: kaikki muut valtakunnallisen koonnin kuntien väliset
  bussilinjat, joiden pituus on yli 30 km (noin 90 yhtiötä). Yksittäisiä yhtiöitä voi
  valita ja piilottaa suodattimen lisäasetusten "Yhtiöt"-listasta.

- **Lähiliikenne** (oletuksena piilossa): 21 kaupunkiseudun bussit, raitiovaunut, metro ja
  lautat Digitransitin alueellisista syötteistä. Lähiliikenteestä näytetään vuoromäärät
  päivittäin; lähtöajat ensimmäiseltä pysäkiltä ladataan, kun linjan avaa
  (`data/local/times/<alue>/<n>.json`, noin 120 kt:n paloina).

## Bussien luokittelu

Datassa ei ole valmista kauko-, seutu- tai paikallisliikenteen luokitusta, eikä
liikennöitsijä kerro sitä (sama yhtiö ajaa usein molempia). Linjat luokitellaan
siksi selaimessa pituuden (tietä pitkin) ja pysäkkitiheyden perusteella:

| Ryhmä | Ehto (oletus) | Esimerkkejä |
|---|---|---|
| Kaukobussit | vähintään 150 km **tai** yhdistää kaksi isoa kaupunkia (`big_cities`) vähintään 60 km:n päästä toisistaan ja enintään 0,6 pysäkkiä/km | OnniBus, FlixBus, Rovaniemi–Ivalo |
| Seutubussit | muut, vähintään 40 km | Jyväskylä–Keuruu, Kajaani–Kuhmo |
| Lyhyet bussilinjat | alle 40 km (oletuksena piilossa) | Mänttä–Keuruu |
| Koululinjat | nimessä koulu, skola tai lukio (oletuksena piilossa) | Haapavesi koulut – Mäyränperä |
| Lähiliikenne (muut kunnat) | alle 30 km ja molemmat päät samassa kunnassa, rengaslinjat (sama alku- ja päätepysäkki) sekä Savonlinnan kaupungin linjat (`agency_groups`) | Hyvinkään, Iisalmen ja Savonlinnan kaupunkilinjat |

Pikavuoro pysähtyy tyypillisesti 0,02–0,25 kertaa kilometrillä, seutuvuoro lähes
joka kilometrillä. Käyttäjä voi säätää rajoja sivun suodattimista
("Bussien luokittelurajat"); valinnat tallentuvat selaimeen. Oletusrajat ovat
`scripts/feeds.json`-tiedoston kohdassa `classification`.

Kohdassa `classification.agency_groups` voi lukita yhtiön kaikki linjat tiettyyn
ryhmään rajoista riippumatta. Näin on tehty esim. kaupunkien palvelu- ja
lähiliikenteelle ja Ahvenanmaan satamabusseille, jotka harvan pysäkkivälinsä takia
näyttäisivät muuten pikavuoroilta.

Sivu on täysin staattinen (`index.html`, `app.js`, `style.css`, `data/routes.json`),
joten sen voi julkaista esim. GitHub Pagesissa sellaisenaan.

## Ominaisuudet

- Kaikki linjat kartalla todellista rataa pitkin (GTFS-shapet), väri liikennöitsijän mukaan
  (VR vihreällä, FlixBus oranssilla, joka erottuu kartan metsistä). Junilla on tumma reunaviiva, joka erottaa ne busseista;
  taajamajunat katkoviivalla
- Haku paikkakunnan, aseman, linjan tai yhtiön nimellä. Haku rajaa myös kartan: useampi
  hakusana näyttää vain linjat, jotka kulkevat kaikkien kautta (esim. "jkl oulu" näyttää
  myös Helsinki–Rovaniemi-junat). Pysäkin nimessä hakusanan pitää olla kokonainen sana;
  pääpysäkeillä riittää sanan alku, jotta "oulu" ei osu "Ouluntie"-pysäkkeihin. Paikkakunnan pääasema/-pysäkki tulee ensimmäisenä.
  Lyhenteet: VR:n asemakoodit (esim. "tpe", "jy") ja puhekieliset lyhenteet
  `SEARCH_ALIASES`-taulukosta (app.js), esim. "jkl"
- Suodatus liikennöitsijän ja liikennetyypin mukaan painikkeilla (kaksoisnapsautus näyttää
  vain valitun); kausilinjat voi näyttää tai piilottaa. Lisäasetuksissa yksittäisten
  yhtiöiden valinta ja bussien luokittelurajat. Mobiilissa suodattimet ovat oletuksena kiinni.
- Kotimaan lennot omana liikennetyyppinään (oletuksena piilossa): vain reitit ilman
  aikatauluja, Finavian kausittaisesta reittilistasta (`scripts/flights.json`, päivitetään
  käsin kauden vaihtuessa). Lentoasema yhdistetään lähellä olevaan lentoasemapysäkkiin,
  jolloin aseman tiedoissa näkyvät myös kentälle kulkevat bussit.
- Lähiliikenne: jokainen alue on oma tiedostonsa (`data/local/<alue>.json`), joka ladataan
  vasta, kun Lähiliikenne on valittu ja kartta on zoomattu alueen kohdalle. Raitiovaunut,
  metro ja lautat omilla väreillään; pysäkit näkyvät vasta läheltä.
- Oletusnäkymän listassa valitun päivän suosituimmat yhteysvälit (paikkakuntaparit, yli 60 km
  välein; vain kaukojunat, taajamajunat ja kaukobussit). Napsautus näyttää välin linjat.
- Esc sulkee valitun linjan tai aseman
- Päivävalitsin: lähtöajat ja vuoromäärät valitulle päivälle noin vuodeksi eteenpäin.
  Linja näkyy, jos se liikennöi valitun kalenteriviikon (ma–su) aikana.
- Linjanäkymä: pysähdykset, viikon päivät vuoromäärineen, lähtöajat molempiin suuntiin,
  junanumerot, aikataulutiedon voimassaolo. Lähtöajan napautus näyttää vuoron ajat kaikilla
  pysäkeillä (pysäkkiajat `data/times.json`, ladataan vasta tarvittaessa).
- Kahden paikan haku (esim. `kuopio oulu`): valitun päivän suorat vuorot lähtö- ja
  saapumisaikoineen ja matka-aikoineen; ⇄ vaihtaa suunnan.
- Liput: linkki liikennöitsijän lipunmyyntiin. Lähiliikenteessä kertalipun hinta alueen
  GTFS-lipputiedoista (fare_attributes/fare_rules, vyöhykkeet), kun syöte sisältää ne.
  Kaukoliikenteen hintoja ei näytetä, koska ne vaihtelevat kysynnän mukaan.
- "🚆 Junat nyt": kauko- ja lähijunien reaaliaikaiset sijainnit Digitrafficin avoimesta
  GraphQL-rajapinnasta selaimessa (päivitys 15 s välein, vain kun välilehti on näkyvissä).
  Junaa napauttamalla näkyy reitti, myöhästyminen, nopeus ja seuraava asema.
- Kun linjan julkaistut aikataulut loppuvat (liikennöitsijät julkaisevat ne kausi
  kerrallaan), näytetään viimeisimmän julkaistun viikon vuorot arviona ja varoitus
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
- `--date YYYY-MM-DD` aikaikkunan alku (oletus: kuluvan viikon maanantai, sunnuntaina
  ajettaessa alkavan viikon maanantai)
- `--weeks N` aikaikkunan enimmäispituus viikkoina (oletus 52). Ikkuna päättyy viikkoon,
  jolle viimeksi on julkaistu vuoroja.

Linjalle tallennetaan sen erilaiset aikataulut (`tt`) kerran ja päiväkohtainen kalenteri
(`cal`, merkki per päivä: `.` = ei vuoroja, muuten aikataulun indeksi), joten koko vuoden
data on vain noin 5 % suurempi kuin yhden päivän. `open` merkitsee linjat, joille selain saa
arvioida vuorot julkaistujen aikataulujen jälkeen; selvät kausilinjat (alkavat vasta
myöhemmin tai liikennöivät alle 14 päivää) eivät saa sitä.

### Lähiliikenne

```bash
DIGITRANSIT_API_KEY=... python3 scripts/build_local.py
```

Ajetaan `build_data.py`:n jälkeen (käyttää samaa aikaikkunaa). Alueet luetellaan
`scripts/local_feeds.json`-tiedostossa; tulos on `data/local/<alue>.json` ja hakemisto
`data/local/index.json`. Jokainen GTFS-reitti on yksi linja (yleisin pysähdysjärjestys),
ja sille tallennetaan vuoromäärät suunnittain (`"counts": true`, `tt` = `[meno, paluu]`).
Kutsuliikenne ja koulukuljetukset jätetään pois. `--offline` ja `--only HSL tampere`
toimivat kuten yllä.

### Automaattinen päivitys

GitHub Actions (`.github/workflows/pages.yml`) rakentaa datan uudelleen ja julkaisee sivun
joka sunnuntai-ilta sekä jokaisen pushin yhteydessä. Tuoretta dataa ei commitoida repoon.
Tämä vaatii repon salaisuuden `DIGITRANSIT_API_KEY` (Settings → Secrets and variables →
Actions); ilman sitä julkaistaan repoon tallennettu `data/routes.json`. GitHub keskeyttää
ajastetut työnkulut, jos repossa ei ole ollut toimintaa 60 päivään; ne saa takaisin päälle
Actions-välilehdeltä.
- `--only vr` rakentaa vain valitut syötteet

Datan siivous ja linjojen muodostus:

1. **Junat** ryhmitellään liikennetyypin ja päätepysäkkien mukaan (suunnasta riippumatta),
   ja samojen päätepisteiden vuorot jaetaan reittikäytäviin välipysäkkien perusteella
   (esim. *Helsinki – Tampere – Oulu* ja *Helsinki – Pieksämäki – Oulu*).
2. **Bussit** ryhmitellään liikennöitsijän reittinimen päätepaikkakuntien mukaan
   (molemmat suunnat yhdessä) ja jaetaan reittikäytäviin kuten junat. Saman reittinimen
   versiot, esim. pikavuoro ja kaikilla pysäkeillä pysähtyvä vuoro, ovat yksi linja.
3. Bussipysäkkien laiturit ja tien eri puolten pysäkit yhdistetään (sama nimi ilman
   laiturinumeroa tai suuntakirjainta, alle 600 m etäisyys).
4. Pysäkkien nimistä puuttuu usein paikkakunta ("Linja-autoasema T"). Se päätellään
   reittien nimistä: päätepysäkit saavat reittinimen mukaisen paikkakunnan ja muut
   pysäkit lähimmän tunnetun pysäkin paikkakunnan (alle 12 km).
5. Linjalle valitaan yleisin pysähdysjärjestys ja sen reittiviiva. Osalta yhtiöistä
   reittiviivat puuttuvat (noin 40 % bussivuoroista). Silloin pysäkkiväli lainataan
   toiselta vuorolta (`borrow_shapes`), mutta vain jos se ajaa täsmälleen samalta
   laiturilta suoraan samalle seuraavalle laiturille samaan suuntaan. Muut välit
   piirretään suorina: kaupungeissa seutu- ja pikavuorot ajavat usein eri katuja, joten
   väljempi päättely veisi linjoja vääriin paikkoihin.
6. Pois jätetään satunnaiset poikkeusvariantit ja kertaluonteiset vuorot (alle 14
   liikennöintipäivää ja alle 3 päivää neljän ensimmäisen viikon aikana) ja liian lyhyet
   linjat (`min_km`, mitattuna pysäkkien kautta).
7. Pääpysäkit merkitään: pysäkki, jonka nimi on pelkkä paikkakunta tai paikkakunta +
   "las", "linja-autoasema", "matkakeskus" tai "MH" (esim. "Kaavi MH", "Iisalmi,
   linja-autoasema"). Paikkakunnat ovat tiedostossa `scripts/places.json` (kunnat ja
   muut tärkeät taajamat). Pitkien linjojen pysäkkilistassa näytetään ensin vain pääpysäkit.
8. Matkakeskukset: rautatieaseman viereiset bussipysäkit yhdistetään asemaan, jotta
   asemalta näkee sekä junat että bussit. Alle 150 m päässä oleva pysäkki yhdistetään
   aina, 150–250 m päässä oleva, jos sen nimi on asemamainen (matkakeskus,
   linja-autoasema, rautatieasema …) tai se on pääpysäkki. Esim. Helsingin Kamppi
   (470 m) ja Turun linja-autoasema (330 m) jäävät erillisiksi. Yhdistetyt pysäkit ovat
   `aliases`-kentässä, joten niiden vanhat linkit ohjautuvat asemalle.
   Lähelle zoomattaessa (taso 13) bussilaiturit näkyvät pieninä harmaina pisteinä, jotka
   on yhdistetty asemaan katkoviivalla.
9. Jokaiselle linjalle tallennetaan pituus tietä pitkin (`km`) ja pysäkkitiheys
   (`density`) selaimen luokittelua varten.

### Käsikorjaukset

Pysäkkien nimiä voi korjata tiedostossa `scripts/overrides.json` (`stop_names`).
Avaimena on joko pysäkin id (näkyy osoiterivillä, kun pysäkki on valittuna:
`#station=matka:FSR:StopPlace:48901`) tai muuntimen tuottama nimi. Korjaukset
säilyvät, kun data rakennetaan uudelleen. Muunnin varoittaa korjauksista, joiden
pysäkkiä ei enää löydy.

Pääpysäkit, joita nimisääntö ei tunnista, lisätään samaan tiedostoon (`main_stops`:
avaimena pysäkin id, arvona selite). Samalla kunnalla voi olla useampi pääpysäkki.

## Uuden lähteen lisääminen

Lisää `scripts/feeds.json`-tiedostoon uusi syöte: `url`, `route_types` ja `operators`.
Jokaiselle reitille valitaan ensimmäinen liikennöitsijä, jonka `agencies`-lista sisältää
reitin GTFS-liikennöitsijän (`"*"` = kaikki loput). Liikennöitsijäkohtaisesti voi asettaa
`min_km`, `group` (esim. `"Kaukobussit"`) ja `show_agency` (näytä alkuperäinen
liikennöitsijä linjalla). Junille `categories` kertoo lyhytnimen alun perusteella
vuorotyypin, ja `type_categories` GTFS-reittityypin perusteella (lähijunat).
Lähiliikennealue lisätään `scripts/local_feeds.json`-tiedostoon Digitransitin syötteen
tunnuksella.

### Lyhyet linjat

Muiden bussiyhtiöiden alle 30 km:n linjat (`keep_short`) otetaan mukaan: kuntien sisäiset
lähiliikenteenä omaan tiedostoonsa `data/local/muut.json` (ladataan Lähiliikenne-valinnan
mukana kuten kaupunkiseutujen alueet), muut lyhyinä bussilinjoina. Linjan kunta päätellään
päätepysäkin tai lähimmän pääpysäkin paikkakunnasta (`kunta` tiedostossa `scripts/places.json`).

### Rajan yli kulkevat linjat

Suomen aikataulukoonnissa on vain Suomen puoleiset pysäkit. Linjat, joiden reittinimessä on
ulkomainen paikkakunta (`ulkomaat` tiedostossa `scripts/places.json`), otetaan mukaan
lyhyempinäkin. `scripts/abroad.json` jatkaa niitä ulkomaan pysäkeille (nyt Tromsø ja
Karasjok); pysäkit ja reittiviivat ovat Norjan avoimesta joukkoliikennedatasta (Entur),
ja lähtöajat näytetään Suomen puoleisilta pysäkeiltä. Skibotn–Kilpisjärvi on likimääräinen.

## Lähteet ja lisenssit

- Junadata: [Fintraffic / Digitraffic](https://www.digitraffic.fi/rautatieliikenne/),
  CC BY 4.0
- Bussidata: Fintraffic (valtakunnallinen koonti) / [Digitransit](https://digitransit.fi/),
  CC BY 4.0
- Norjan osuudet (Tromsø, Karasjok): [Entur](https://developer.entur.org/), NLOD
- Taustakartta: © OpenStreetMapin tekijät
- [Leaflet](https://leafletjs.com/) 1.9.4 (BSD-2-Clause), mukana hakemistossa `vendor/leaflet/`
