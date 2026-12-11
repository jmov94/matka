/* Matka – Suomen kaukoliikenteen reittikartta */
(() => {
  "use strict";

  const GROUP_STYLE = {
    // Linjaryhmän tyyli kartalla. Tuntemattomat ryhmät saavat oletustyylin.
    "Kaukojunat": { weight: 4, dashArray: null },
    "Taajamajunat": { weight: 3, dashArray: "6 6" },
    "Lähijunat": { weight: 2.5, dashArray: null },
    "Kaukobussit": { weight: 3, dashArray: null },
    "Seutubussit": { weight: 2, dashArray: null },
    "Lyhyet bussilinjat": { weight: 1.5, dashArray: null },
    "Koululinjat": { weight: 1.5, dashArray: "2 4" },
    "Lähiliikenne": { weight: 2, dashArray: null },
    "Lennot": { weight: 2, dashArray: null },
  };
  // Ryhmien järjestys suodattimissa. Lyhyet linjat ovat oletuksena piilossa.
  const GROUP_ORDER = ["Kaukojunat", "Taajamajunat", "Lähijunat", "Kaukobussit", "Seutubussit", "Lyhyet bussilinjat",
    "Koululinjat", "Lähiliikenne", "Lennot"];
  const HIDDEN_BY_DEFAULT = new Set(["Lyhyet bussilinjat", "Koululinjat", "Lähiliikenne", "Lennot"]);
  const LOCAL_STOP_ZOOM = 13; // lähiliikenteen pysäkit näkyvät vasta läheltä
  const LOCAL_LOAD_ZOOM = 9; // lähiliikennealueet ladataan vasta, kun kartta on tätä lähempänä
  const CLASS_KEY = "matka.luokittelu";
  const FILTERS_KEY = "matka.suodattimet";
  const LOCAL_ALL_KEY = "matka.lahiliikenneKaikkiZoomit";
  const MODES = [["rail", "Junat"], ["bus", "Bussit"], ["local", "Lähi"], ["air", "Lennot"]];
  const DEFAULT_STYLE = { weight: 3, dashArray: null };
  const MINOR_STOP_ZOOM = 9;
  const STOP_RADIUS = 3.5;
  const MAIN_ZOOM = 7; // tästä lähtien näytetään myös bussilinjojen pääpysäkit
  const HUB_ZOOM = 13; // matkakeskusten bussilaiturit näkyvät tästä lähtien
  // Asemamerkit: pääasemat (paikkakunnan nimiset asemat ja linja-autoasemat) isompina ja tummina.
  const STOP_STYLE = {
    minor: { radius: STOP_RADIUS, color: "#333", weight: 2, fillColor: "#fff" },
    main: { radius: 5, color: "#fff", weight: 2, fillColor: "#1d2329" },
    selected: { radius: 8, color: "#fff", weight: 3, fillColor: "#0b6bcb" },
    bay: { radius: 4.5, color: "#fff", weight: 2, fillColor: "#5f6b76" },
  };
  const CASING = "#1d2329";
  // Kaukaa katsottuna (ja kapealla näytöllä) asemamerkit pienempinä, jotta ne eivät peitä linjoja.
  const SMALL_SCREEN = matchMedia("(max-width: 760px)");
  function stopStyle(kind, zoom) {
    const st = STOP_STYLE[kind];
    let k = zoom <= 5 ? 0.55 : zoom === 6 ? 0.7 : zoom <= 8 ? 0.85 : 1;
    if (SMALL_SCREEN.matches) k *= 0.85;
    if (kind === "selected") k = Math.max(k, 0.8);
    return { ...st, radius: Math.max(2.5, st.radius * k), weight: Math.max(1, st.weight * k) };
  }

  const state = {
    data: null,
    ops: new Set(),
    hiddenAgencies: new Set(), // yksittäiset yhtiöt, jotka käyttäjä on piilottanut
    onlyAgency: null, // "vain"-valinta: näytetään vain tämän yhtiön linjat (ryhmistä riippumatta)
    groups: new Set(),
    onlyRunning: true,
    query: "",
    limits: null, // bussien luokittelurajat (data.classification + käyttäjän muutokset)
    selected: null, // { type: "line"|"station", id }
  };

  const map = L.map("map", { zoomControl: true, preferCanvas: true }).setView([64.5, 26], 5);

  // Kartta koko näytölle: paneeli piiloon ja takaisin (erityisesti puhelimella).
  const MapOnly = L.Control.extend({
    options: { position: "topright" },
    onAdd() {
      const b = L.DomUtil.create("button", "map-only-btn leaflet-bar");
      b.type = "button";
      const set = (on) => {
        document.body.classList.toggle("map-only", on);
        b.textContent = on ? "☰ Näytä paneeli" : "⤢ Vain kartta";
        b.setAttribute("aria-pressed", on);
        b.title = on ? "Näytä haku ja linjat" : "Piilota paneeli ja näytä kartta koko näytöllä";
        map.invalidateSize();
      };
      L.DomEvent.disableClickPropagation(b);
      L.DomEvent.on(b, "click", () => set(!document.body.classList.contains("map-only")));
      setTimeout(() => set(false));
      return b;
    },
  });
  new MapOnly().addTo(map);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 18,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
  }).addTo(map);

  // Junien tumma reunaviiva erottaa ne samanvärisistä busseista. Oma paneeli pitää sen linjojen alla.
  map.createPane("casing").style.zIndex = 390;
  const casingRenderer = L.canvas({ pane: "casing" });
  const casingLayer = L.layerGroup().addTo(map);
  const lineLayer = L.layerGroup().addTo(map);
  const stationLayer = L.layerGroup().addTo(map);
  const polylines = new Map(); // line id -> L.Polyline
  const casings = new Map(); // junalinjan id -> reunaviiva
  const markers = new Map(); // station id -> L.CircleMarker
  const hubLayer = L.layerGroup().addTo(map); // matkakeskusten kävely-yhteydet laitureille
  const hubs = new Map(); // station id -> { links: L.Polyline[], bays: L.CircleMarker[] }

  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  // Puhekieliset paikkakuntalyhenteet (normalisoitu muoto → paikkakunta normalisoituna).
  const SEARCH_ALIASES = {
    tromssa: "tromso", kaarasjoki: "karasjok", haparanda: "haaparanta",
    hki: "helsinki", tre: "tampere", tku: "turku", jkl: "jyvaskyla", lpr: "lappeenranta",
    jns: "joensuu", mkl: "mikkeli", sjk: "seinajoki", kpo: "kuopio", hml: "hameenlinna",
    kok: "kokkola", kaj: "kajaani", pri: "pori",
    // Rovaniemi: VR:n koodi "roi" tulee asemakoodeista; lisäksi lentoaseman IATA-koodi ja puhekieli.
    rvn: "rovaniemi", rollo: "rovaniemi",
  };
  const norm = (s) => s.toLocaleLowerCase("fi").normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/ø/g, "o").replace(/æ/g, "ae");

  // ---------------------------------------------------------------- data

  // Lähiliikenteen alueet (data/local/index.json) ladataan rinnalla; puuttuminen ei estä sivua.
  const localIndex = fetch("data/local/index.json").then((r) => (r.ok ? r.json() : null)).catch(() => null);
  fetch("data/routes.json")
    .then((r) => {
      if (!r.ok) throw new Error(r.status);
      return r.json();
    })
    .then(async (data) => init(data, await localIndex))
    .catch((err) => {
      $("line-list").innerHTML = `<li class="empty">Reittidatan lataus epäonnistui (${esc(err.message)}).</li>`;
    });

  // Linjan esikäsittely (myös myöhemmin ladatuille lähiliikennealueille).
  function prepareLines(lines) {
    const { data } = state;
    for (const l of lines) {
      data.lineById.set(l.id, l);
      l.served = [...l.stops, ...l.extra];
      l.baseGroup = l.group;
      l.group = classify(l);
      l.last = l.period ? Math.min(dayIndex(l.period[1]), data.window.days - 1) : -1;
      for (const s of l.served) {
        if (!data.linesByStation.has(s)) data.linesByStation.set(s, []);
        data.linesByStation.get(s).push(l);
      }
      // Päätepysäkki näytetään kaukaa vain, jos lähellä (alle 3 km) ei ole pääpysäkkiä:
      // esim. Kyrkstad (Virkkala) jää piiloon, kun Virkkalan linja-autoasema näkyy.
      l.ends = [l.stops[0], l.stops[l.stops.length - 1]].filter((id) => data.stations[id].main || !nearMain(data.stations[id]));
    }
  }

  let mains = null;
  function nearMain(s) {
    mains ??= Object.values(state.data.stations).filter((m) => m.main);
    return mains.some((m) => Math.abs(m.lat - s.lat) < 0.03 && Math.abs(m.lon - s.lon) < 0.06
      && map.distance([m.lat, m.lon], [s.lat, s.lon]) < 3000);
  }

  function init(data, local) {
    state.data = data;
    data.lineById = new Map();
    data.linesByStation = new Map();
    state.limits = loadLimits();
    prepareLines(data.lines);
    // Lähiliikennealueet liikennöitsijöiksi (suodattimet), linjat ladataan tarvittaessa.
    state.localAreas = local?.areas || [];
    for (const a of state.localAreas) data.operators[a.operator.id] = { ...a.operator, count: a.lines, mode: "local" };
    const opOrder = Object.keys(data.operators);
    data.lines.sort((a, b) => opOrder.indexOf(a.op) - opOrder.indexOf(b.op)
      || a.group.localeCompare(b.group, "fi") || a.name.localeCompare(b.name, "fi"));
    for (const op of Object.keys(data.operators)) state.ops.add(op);
    for (const g of GROUP_ORDER) if (!HIDDEN_BY_DEFAULT.has(g)) state.groups.add(g);
    for (const l of data.lines) if (!GROUP_ORDER.includes(l.group)) state.groups.add(l.group);
    if (state.localAreas.length) state.hasLocal = true;
    try { state.localAllZoom = localStorage.getItem(LOCAL_ALL_KEY) === "1"; } catch { state.localAllZoom = false; }
    state.defaultGroups = new Set(state.groups);

    state.dayIdx = clampDay(dayIndex(todayIso()));
    computeDay();
    buildDayBar();
    buildFilters();
    drawLines(data.lines);
    drawStations(Object.keys(data.stations));
    map.on("click", (e) => {
      const near = nearestStation(e.containerPoint);
      select(near ? { type: "station", id: near } : null);
    });
    map.on("zoomend", () => state.data && refresh());
    map.on("moveend", () => state.data && loadLocalAreas());
    renderSources();
    readHash();
    refresh();
  }

  // Lähiliikenne: alueen tiedosto ladataan, kun Lähiliikenne on valittuna ja alue näkyy kartalla.
  const localLoads = new Map(); // alueen id -> Promise
  function loadLocalAreas() {
    const on = state.groups.has("Lähiliikenne");
    const tooFar = !state.localAllZoom && map.getZoom() < LOCAL_LOAD_ZOOM;
    $("list-title").classList.toggle("zoomhint", on && tooFar && localLoads.size === 0);
    if (!on || tooFar) return;
    const view = map.getBounds().pad(0.2);
    for (const a of state.localAreas) {
      if (!a.bbox || !state.ops.has(a.operator.id)) continue;
      if (view.intersects(L.latLngBounds([a.bbox[0], a.bbox[1]], [a.bbox[2], a.bbox[3]]))) loadLocalArea(a);
    }
  }

  function loadLocalArea(a) {
    if (localLoads.has(a.id)) return localLoads.get(a.id);
    setLocalStatus(+1);
    const p = fetch(a.file).then((r) => {
      if (!r.ok) throw new Error(r.status);
      return r.json();
    }).then((d) => {
      const { data } = state;
      // Pääaineiston kanssa yhteiset pysäkit (esim. linja-autoasemat) on jo piirretty.
      const fresh = Object.keys(d.stations).filter((id) => !(id in data.stations));
      for (const id of fresh) data.stations[id] = d.stations[id];
      data.lines.push(...d.lines);
      prepareLines(d.lines);
      drawLines(d.lines);
      drawStations(fresh);
      buildAgencyList(); // lähiliikenteen yhtiöt (esim. muiden kuntien liikennöitsijät) listaan
      computeDay();
      refresh();
    }).catch((err) => {
      localLoads.delete(a.id); // yritetään uudelleen seuraavalla kerralla
      console.warn(`Lähiliikenne ${a.id}: ${err.message}`);
    }).finally(() => setLocalStatus(-1));
    localLoads.set(a.id, p);
    return p;
  }

  let localPending = 0;
  function setLocalStatus(delta) {
    localPending += delta;
    $("list-title").classList.toggle("loading", localPending > 0);
  }

  // ------------------------------------------------------ classification

  // Junien ryhmä tulee datasta. Bussit luokitellaan rajojen perusteella:
  // pikavuoromainen (harvat pysäkit) tai hyvin pitkä linja on kaukobussi,
  // muut vähintään seuturajan mittaiset seutubusseja ja loput lyhyitä linjoja.
  function classify(l) {
    if (l.mode !== "bus") return l.baseGroup;
    if (l.fixed_group) return l.fixed_group; // feeds.json: classification.agency_groups
    const c = state.limits;
    if (l.km >= c.long_km || (l.density <= c.express_density && connectsCities(l, c.city_km))) return "Kaukobussit";
    if (l.km >= c.regional_km) return "Seutubussit";
    return "Lyhyet bussilinjat";
  }

  // Lyhyempi kaukobussi yhdistää kaksi eri kaupunkia (feeds.json: classification.big_cities),
  // jotka ovat vähintään minKm päässä toisistaan. Esim. Lahti–Parolannummi ei ole kaukoliikennettä.
  let bigCities = null;
  function connectsCities(l, minKm) {
    const list = state.data.classification?.big_cities;
    if (!list) return true;
    bigCities ??= new Set(list);
    const { stations } = state.data;
    l.cityStops ??= l.stops.map((id) => stations[id]).filter((s) => bigCities.has(s.place));
    const cs = l.cityStops;
    for (let i = 0; i < cs.length; i++) {
      for (let j = i + 1; j < cs.length; j++) {
        if (cs[i].place !== cs[j].place && map.distance([cs[i].lat, cs[i].lon], [cs[j].lat, cs[j].lon]) >= minKm * 1000) return true;
      }
    }
    return false;
  }

  function loadLimits() {
    const defaults = { express_density: 0.6, city_km: 60, long_km: 150, regional_km: 40 };
    for (const k of Object.keys(defaults)) {
      if (typeof state.data.classification?.[k] === "number") defaults[k] = state.data.classification[k];
    }
    try {
      const saved = JSON.parse(localStorage.getItem(CLASS_KEY) || "{}");
      for (const k of Object.keys(defaults)) if (typeof saved[k] === "number") defaults[k] = saved[k];
    } catch { /* virheellinen tallennus: käytetään oletuksia */ }
    return defaults;
  }

  const LIMIT_FIELDS = [
    { key: "city_km", label: "Kaupunkien väli: vähintään", unit: "km", min: 30, max: 150, step: 5,
      help: "Kaukobussi yhdistää kaksi isoa kaupunkia, jotka ovat vähintään näin kaukana toisistaan (linnuntietä)." },
    { key: "express_density", label: "Pysäkkejä enintään", unit: "pysäkkiä/km", min: 0.1, max: 1.5, step: 0.05,
      help: "Tiheämmin pysähtyvät kaupunkien väliset linjat ovat seutubusseja." },
    { key: "long_km", label: "Pitkä linja: vähintään", unit: "km", min: 50, max: 400, step: 10,
      help: "Näin pitkä linja on kaukobussi, vaikka se pysähtyisi usein (esim. Lapin linjat)." },
    { key: "regional_km", label: "Seutulinja: vähintään", unit: "km", min: 30, max: 150, step: 5,
      help: "Lyhyemmät linjat luokitellaan lyhyiksi bussilinjoiksi (oletuksena piilossa)." },
  ];

  function buildLimitControls() {
    const el = $("limit-controls");
    el.innerHTML = LIMIT_FIELDS.map((f) => `
      <label class="limit" title="${esc(f.help)}">
        <span>${esc(f.label)} <output data-out="${f.key}"></output> ${esc(f.unit)}</span>
        <input type="range" data-limit="${f.key}" min="${f.min}" max="${f.max}" step="${f.step}">
      </label>`).join("") + `<p class="note">Rajat tallentuvat tähän selaimeen.
      <button type="button" id="limit-reset" class="linklike">Palauta oletukset</button></p>`;
    syncLimitControls();
    el.addEventListener("input", (e) => {
      const key = e.target.dataset.limit;
      if (!key) return;
      state.limits[key] = Number(e.target.value);
      localStorage.setItem(CLASS_KEY, JSON.stringify(state.limits));
      syncLimitControls();
      reclassify();
    });
    $("limit-reset").addEventListener("click", () => {
      localStorage.removeItem(CLASS_KEY);
      state.limits = loadLimits();
      syncLimitControls();
      reclassify();
    });
  }

  function syncLimitControls() {
    for (const f of LIMIT_FIELDS) {
      document.querySelector(`[data-limit="${f.key}"]`).value = state.limits[f.key];
      document.querySelector(`[data-out="${f.key}"]`).textContent =
        String(state.limits[f.key]).replace(".", ",");
    }
  }

  function reclassify() {
    for (const l of state.data.lines) l.group = classify(l);
    updateGroupCounts();
    refresh();
  }

  function updateGroupCounts() {
    for (const el of document.querySelectorAll("[data-group-count]")) {
      const g = el.dataset.groupCount;
      el.textContent = g === "Lähiliikenne" // alueita ei ole vielä ladattu: koko määrä hakemistosta
        ? state.localAreas.reduce((n, a) => n + a.lines, 0)
        : state.data.lines.filter((l) => l.group === g).length;
    }
  }

  // ------------------------------------------------------------- filters

  function chip(attr, value, label, count, swatch, pressed, title) {
    return `<button type="button" class="chip" ${attr}="${esc(value)}" aria-pressed="${pressed}"
      title="${esc(title)}">${swatch}<span>${esc(label)}</span><span class="n" ${attr}-count="${esc(value)}">${count}</span></button>`;
  }

  function buildFilters() {
    const { data } = state;
    const soloHint = "Kaksoisnapsautus: näytä vain tämä";
    // Liikennöitsijät kulkumuodoittain omille riveilleen (Junat / Bussit / Lennot).
    const opMode = {};
    for (const l of data.lines) opMode[l.op] ??= l.mode;
    for (const op of Object.values(data.operators)) if (op.mode) opMode[op.id] = op.mode; // lähiliikennealueet
    $("operator-filters").innerHTML = MODES.filter(([m]) => Object.values(opMode).includes(m))
      .map(([m, label]) => `<div class="op-row" data-mode="${m}"><span class="mode">${label}</span><div class="chips">${
        Object.values(data.operators).filter((op) => opMode[op.id] === m)
          .map((op) => chip("data-op", op.id, op.name, op.count ?? data.lines.filter((l) => l.op === op.id).length,
            `<span class="dot${m === "rail" ? " rail" : ""}" style="background:${esc(op.color)}"></span>`, true, soloHint))
          .join("")}</div></div>`)
      .join("");
    const present = new Set(data.lines.map((l) => l.baseGroup));
    if (state.hasLocal) present.add("Lähiliikenne");
    const hasBus = data.lines.some((l) => l.mode === "bus");
    const groups = [...GROUP_ORDER.filter((g) => present.has(g) || (hasBus && (g.includes("bus") || g === "Koululinjat"))
      && (g !== "Koululinjat" || data.lines.some((l) => l.fixed_group === g))),
      ...[...present].filter((g) => !GROUP_ORDER.includes(g))];
    $("group-filters").innerHTML = groups
      .map((g) => {
        const st = GROUP_STYLE[g] || DEFAULT_STYLE;
        const sw = `<span class="swatch ${st.dashArray ? "dashed" : ""}" style="height:${Math.max(2, st.weight)}px"></span>`;
        return chip("data-group", g, g, "", sw, state.groups.has(g), soloHint);
      })
      .join("");
    updateGroupCounts();
    syncChips();
    buildAgencyList();
    $("local-section").hidden = !state.hasLocal;
    $("local-all-zoom").checked = state.localAllZoom;
    if (hasBus) buildLimitControls();
    else $("limits").hidden = true;
    // Suodattimet ovat oletuksena kiinni; auki/kiinni-tila muistetaan.
    const setOpen = (open) => {
      $("filters").hidden = !open;
      $("filter-btn").setAttribute("aria-expanded", open);
      try { localStorage.setItem(FILTERS_KEY, open ? "1" : ""); } catch { /* yksityinen tila */ }
    };
    setOpen((() => { try { return localStorage.getItem(FILTERS_KEY) === "1"; } catch { return false; } })());
    $("filter-btn").addEventListener("click", () => setOpen($("filters").hidden));

    const toggle = (set, v, on) => (on ? set.add(v) : set.delete(v));
    $("filters").addEventListener("click", (e) => {
      const b = e.target.closest(".chip");
      if (b) {
        // Yksi napsautus vaihtaa, kaksoisnapsautus näyttää vain tämän (tai taas kaikki).
        const [set, key, all] = b.dataset.op
          ? [state.ops, b.dataset.op, Object.keys(data.operators)]
          : [state.groups, b.dataset.group, groups];
        if (e.detail === 2) {
          toggle(set, key, !set.has(key)); // perutaan kaksoisnapsautuksen ensimmäinen napsautus
          const solo = set.size === 1 && set.has(key);
          set.clear();
          for (const v of solo ? all : [key]) set.add(v);
        } else {
          toggle(set, key, !set.has(key));
        }
        syncChips();
        refresh();
        return;
      }
      const only = e.target.closest("[data-agency-only]");
      if (only || e.target.closest("#agency-only-clear")) {
        const name = only?.dataset.agencyOnly;
        state.onlyAgency = name && state.onlyAgency !== name ? name : null;
        refresh();
        // Kartta yhtiön linjoihin (pieni yhtiö voi olla missä päin Suomea tahansa)
        const shown = state.onlyAgency ? data.lines.filter(isVisible) : [];
        if (shown.length) map.fitBounds(L.latLngBounds(shown.flatMap((l) => l.shape)), { padding: [30, 30], maxZoom: 11 });
        return;
      }
      const all = e.target.closest("[data-agency-all]");
      if (all) {
        const show = all.dataset.agencyAll === "1";
        for (const cb of document.querySelectorAll("#agency-list li:not([hidden]) [data-agency]")) {
          cb.checked = show;
          toggle(state.hiddenAgencies, cb.dataset.agency, !show);
        }
        refresh();
      }
      if (e.target.id === "filter-reset") {
        resetFilters();
      }
    });
    $("filters").addEventListener("change", (e) => {
      const t = e.target;
      if (t.dataset.agency) toggle(state.hiddenAgencies, t.dataset.agency, !t.checked);
      if (t.id === "show-seasonal") state.onlyRunning = !t.checked;
      if (t.id === "local-all-zoom") {
        state.localAllZoom = t.checked;
        try { localStorage.setItem(LOCAL_ALL_KEY, t.checked ? "1" : ""); } catch { /* yksityinen tila */ }
      }
      refresh();
    });
    $("agency-search").addEventListener("input", filterAgencyList);
    $("search").addEventListener("input", (e) => {
      state.query = norm(e.target.value.trim());
      refresh();
    });
  }

  // Yhtiöhaku: hakusanat saavat osua mihin kohtaan nimeä tahansa ("kosonen", "lauhamo oy").
  function filterAgencyList() {
    const words = norm($("agency-search").value.trim()).split(/\s+/).filter(Boolean);
    let head = null, any = false;
    for (const li of $("agency-list").children) {
      if (li.classList.contains("head")) {
        if (head) head.hidden = !any;
        head = li; any = false;
        continue;
      }
      const name = norm(li.dataset.name);
      li.hidden = !words.every((w) => name.includes(w));
      any ||= !li.hidden;
    }
    if (head) head.hidden = !any;
  }

  // Yhtiölista lisäasetuksissa: liikennöitsijät, joiden linjoilla on useita alkuperäisiä yhtiöitä.
  function buildAgencyList() {
    const { data } = state;
    let html = "";
    for (const op of Object.values(data.operators)) {
      const counts = new Map();
      for (const l of data.lines) if (l.op === op.id && l.agency) counts.set(l.agency, (counts.get(l.agency) || 0) + 1);
      if (counts.size < 2) continue;
      const items = [...counts].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], "fi"));
      html += `<li class="head"><span class="dot" style="background:${esc(op.color)}"></span>${esc(op.name)}</li>`
        + items.map(([name, n]) => `<li data-name="${esc(name)}"><label class="check">
          <input type="checkbox" data-agency="${esc(name)}" ${state.hiddenAgencies.has(name) ? "" : "checked"}><span>${esc(name)}</span><span class="note">${n}</span></label>
          <button type="button" class="linklike only" data-agency-only="${esc(name)}" title="Näytä kartalla vain tämän yhtiön linjat">vain</button></li>`).join("");
    }
    $("agency-list").innerHTML = html;
    $("agency-section").hidden = !html;
    filterAgencyList();
  }

  function filtersChanged() {
    const dg = state.defaultGroups;
    return state.ops.size !== Object.keys(state.data.operators).length
      || state.groups.size !== dg.size || [...dg].some((g) => !state.groups.has(g))
      || state.hiddenAgencies.size > 0 || !state.onlyRunning || !!state.onlyAgency;
  }

  function resetFilters() {
    state.ops = new Set(Object.keys(state.data.operators));
    state.groups = new Set(state.defaultGroups);
    state.hiddenAgencies.clear();
    state.onlyAgency = null;
    state.onlyRunning = true;
    $("show-seasonal").checked = false;
    for (const cb of document.querySelectorAll("[data-agency]")) cb.checked = true;
    syncChips();
    refresh();
  }

  function syncChips() {
    for (const b of document.querySelectorAll(".chip[data-op]")) b.setAttribute("aria-pressed", state.ops.has(b.dataset.op));
    for (const b of document.querySelectorAll(".chip[data-group]")) b.setAttribute("aria-pressed", state.groups.has(b.dataset.group));
    // Kulkumuodon liikennöitsijärivi piiloon, kun yksikään sen liikennetyypeistä ei ole valittuna.
    for (const row of document.querySelectorAll(".op-row")) {
      row.hidden = row.dataset.mode === "local" ? !state.groups.has("Lähiliikenne")
        : !state.data.lines.some((l) => l.mode === row.dataset.mode && state.groups.has(l.group));
    }
  }

  function updateFilterSummary(visible) {
    const changed = filtersChanged();
    $("filter-reset").hidden = !changed;
    // Merkki suodatinpainikkeessa: montako asetusta poikkeaa oletuksesta.
    const dg = state.defaultGroups;
    const n = Object.keys(state.data.operators).filter((o) => !state.ops.has(o)).length
      + [...new Set([...dg, ...state.groups])].filter((g) => dg.has(g) !== state.groups.has(g)).length
      + state.hiddenAgencies.size + (state.onlyRunning ? 0 : 1) + (state.onlyAgency ? 1 : 0);
    $("filter-badge").hidden = !n;
    $("filter-badge").textContent = n;
    $("filter-btn").title = n ? `${n} suodatinta muutettu oletuksesta` : "Suodattimet";
    const h = state.hiddenAgencies.size;
    $("filter-summary").textContent = `Näkyvissä ${visible.length}/${state.data.lines.length} linjaa`
      + (state.onlyAgency ? ` · vain ${state.onlyAgency}` : h ? ` · ${h} ${h === 1 ? "yhtiö" : "yhtiötä"} piilotettu` : "");
    $("agency-only").hidden = !state.onlyAgency;
    $("agency-only-name").textContent = state.onlyAgency || "";
  }

  function isVisible(l) {
    if (state.onlyAgency) {
      if (l.agency !== state.onlyAgency) return false;
    } else if (!state.ops.has(l.op) || !state.groups.has(l.group)) return false;
    if (l.agency && state.hiddenAgencies.has(l.agency)) return false;
    if (state.onlyRunning && !l.weekDays.length) return false; // ei liikennettä valitulla viikolla
    return true;
  }

  // ----------------------------------------------------------------- map

  function lineColor(l) {
    return l.color || state.data.operators[l.op].color; // lähiliikenteessä raitiovaunu/metro/lautta omilla väreillään
  }

  function drawLines(lines) {
    // Pitkät linjat ensin, jotta lyhyet jäävät päälle ja ovat klikattavissa.
    const sorted = [...lines].sort((a, b) => b.shape.length - a.shape.length);
    for (const l of sorted) {
      const st = GROUP_STYLE[l.group] || DEFAULT_STYLE;
      const pl = L.polyline(l.shape, {
        color: lineColor(l),
        weight: st.weight,
        dashArray: st.dashArray,
        opacity: 0.85,
      });
      pl.bindTooltip(`${esc(l.name)}<br><span class="note">${esc(metaLine(l))}</span>`, { sticky: true, className: "line-tip" });
      pl.on("click", (e) => {
        L.DomEvent.stopPropagation(e);
        // Lähellä oleva asema voittaa linjan: asemamerkit ovat pieniä ja linjat paksuja.
        const near = nearestStation(e.containerPoint);
        select(near ? { type: "station", id: near } : { type: "line", id: l.id });
      });
      pl.on("mouseover", () => highlightListItem(l.id, true));
      pl.on("mouseout", () => highlightListItem(l.id, false));
      polylines.set(l.id, pl);
      if (l.mode === "rail") {
        casings.set(l.id, L.polyline(l.shape, { color: CASING, weight: st.weight + 3, opacity: 0.85, interactive: false, renderer: casingRenderer }));
      }
    }
  }

  function drawStations(ids) {
    const { data } = state;
    for (const id of ids) {
      const s = data.stations[id];
      const m = L.circleMarker([s.lat, s.lon], { ...(s.main ? STOP_STYLE.main : STOP_STYLE.minor), fillOpacity: 1 });
      m.bindTooltip(s.main ? `<strong>${esc(s.n)}</strong>` : esc(s.n), { direction: "top", offset: [0, s.main ? -6 : -4] });
      m.on("click", (e) => {
        L.DomEvent.stopPropagation(e);
        // Päällekkäisistä merkeistä (esim. rautatieasema ja matkakeskus) valitaan lähin.
        select({ type: "station", id: nearestStation(e.containerPoint) || id });
      });
      m.stationId = id;
      markers.set(id, m);
      if (s.hub) {
        // Matkakeskus: asema on rautatieaseman kohdalla, bussilaiturit sen vieressä.
        const bays = s.hub.map((p) => {
          const b = L.circleMarker(p, { ...STOP_STYLE.bay, fillOpacity: 1 });
          b.bindTooltip(`${esc(s.n)}: bussit`, { direction: "top", offset: [0, -4] });
          b.on("click", (e) => {
            L.DomEvent.stopPropagation(e);
            select({ type: "station", id });
          });
          b.stationId = id;
          return b;
        });
        const links = s.hub.map((p) => L.polyline([[s.lat, s.lon], p], {
          color: "#5f6b76", weight: 2, dashArray: "3 5", opacity: 0.9, interactive: false,
        }));
        hubs.set(id, { links, bays });
      }
    }
  }

  // Lähin näkyvä asema klikkauspisteen lähellä (kosketusnäytöllä väljempi raja).
  const HIT_PX = matchMedia("(pointer: coarse)").matches ? 18 : 12;
  function nearestStation(pt) {
    let best = null, bestD = HIT_PX;
    stationLayer.eachLayer((m) => {
      const d = map.latLngToContainerPoint(m.getLatLng()).distanceTo(pt);
      if (d < bestD) {
        bestD = d;
        best = m.stationId;
      }
    });
    return best;
  }

  // Canvas piirtää tasot lisäysjärjestyksessä; asemat nostetaan aina linjojen päälle.
  function stationsToFront() {
    stationLayer.eachLayer((m) => !state.data.stations[m.stationId].main && m.bringToFront());
    stationLayer.eachLayer((m) => state.data.stations[m.stationId].main && m.bringToFront());
    const sel = state.selected?.type === "station" && markers.get(state.selected.id);
    if (sel) sel.bringToFront();
  }

  function refresh() {
    const { data, selected } = state;
    const zoom = map.getZoom();
    loadLocalAreas();
    // Haku rajaa myös kartan: "jkl oulu" näyttää vain linjat, jotka kulkevat molempien kautta.
    const words = state.query ? queryWords(state.query) : null;
    const visible = data.lines.filter((l) => isVisible(l) && (!words || lineMatches(l, words)));
    const visibleIds = new Set(visible.map((l) => l.id));

    // Linjat kartalla
    const selLine = selected?.type === "line" ? selected.id : null;
    const selStationLines = selected?.type === "station"
      ? new Set((data.linesByStation.get(selected.id) || []).map((l) => l.id))
      : null;
    for (const [id, pl] of polylines) {
      const show = visibleIds.has(id) || id === selLine;
      if (show && !lineLayer.hasLayer(pl)) lineLayer.addLayer(pl);
      if (!show && lineLayer.hasLayer(pl)) lineLayer.removeLayer(pl);
      const cs = casings.get(id);
      if (cs && show !== casingLayer.hasLayer(cs)) show ? casingLayer.addLayer(cs) : casingLayer.removeLayer(cs);
      if (!show) continue;
      const l = data.lineById.get(id);
      const st = GROUP_STYLE[l.group] || DEFAULT_STYLE;
      const focus = selLine ? id === selLine : selStationLines ? selStationLines.has(id) : true;
      pl.setStyle({
        opacity: focus ? 0.9 : 0.15,
        weight: id === selLine ? st.weight + 3 : st.weight,
      });
      if (cs) cs.setStyle({ opacity: focus ? 0.85 : 0.12, weight: (id === selLine ? st.weight + 3 : st.weight) + 3 });
      if (id === selLine) pl.bringToFront();
    }

    // Asemat: näytetään näkyvien linjojen asemat
    const visibleStations = new Set();
    const showMinor = map.getZoom() >= MINOR_STOP_ZOOM;
    const showMain = map.getZoom() >= MAIN_ZOOM;
    const showLocal = map.getZoom() >= LOCAL_STOP_ZOOM;
    for (const l of visible) {
      if (l.mode === "local") {
        if (showLocal) l.stops.forEach((s) => visibleStations.add(s));
      } else if (showMinor || l.mode === "air") l.stops.forEach((s) => visibleStations.add(s));
      else if (showMain && l.mode === "bus") {
        l.stops.forEach((s) => data.stations[s].main && visibleStations.add(s));
        l.ends.forEach((s) => visibleStations.add(s));
      }
      // Kaukaa katsottuna junista vain pääasemat; pikkuasemat näkyvät lähempää kuten bussipysäkit.
      else if (l.mode === "rail") l.stops.forEach((s) => (data.stations[s].main || l.ends.includes(s)) && visibleStations.add(s));
      else if (l.group === "Kaukobussit") l.ends.forEach((s) => visibleStations.add(s));
    }
    if (selLine) data.lineById.get(selLine).stops.forEach((s) => visibleStations.add(s));
    if (selected?.type === "station") visibleStations.add(selected.id);
    const selStops = selLine ? new Set(data.lineById.get(selLine).served) : null;
    for (const [id, m] of markers) {
      const show = visibleStations.has(id);
      if (show && !stationLayer.hasLayer(m)) stationLayer.addLayer(m);
      if (!show && stationLayer.hasLayer(m)) stationLayer.removeLayer(m);
      const isSel = selected?.type === "station" && selected.id === id;
      const dim = selStops && !selStops.has(id);
      const st = stopStyle(isSel ? "selected" : data.stations[id].main ? "main" : "minor", zoom);
      m.setStyle({ ...st, opacity: dim ? 0.25 : 1, fillOpacity: dim ? 0.25 : 1 });
      if (m.getRadius() !== st.radius) m.setRadius(st.radius);
    }
    // Matkakeskusten laiturit lähelle zoomattaessa
    const showBays = map.getZoom() >= HUB_ZOOM;
    for (const [id, h] of hubs) {
      const show = showBays && visibleStations.has(id);
      const dim = selStops && !selStops.has(id);
      for (const b of h.bays) {
        if (show !== stationLayer.hasLayer(b)) show ? stationLayer.addLayer(b) : stationLayer.removeLayer(b);
        b.setStyle({ opacity: dim ? 0.25 : 1, fillOpacity: dim ? 0.25 : 1 });
      }
      for (const k of h.links) {
        if (show !== hubLayer.hasLayer(k)) show ? hubLayer.addLayer(k) : hubLayer.removeLayer(k);
        k.setStyle({ opacity: dim ? 0.25 : 0.9 });
      }
    }
    stationsToFront();

    renderList(visible);
    renderDetail();
    updateFilterSummary(visible);
  }

  // ---------------------------------------------------------------- list

  function renderList(visible) {
    const { data, query } = state;
    const list = $("line-list");
    let html = "";

    if (query) {
      const stations = searchStations(queryWords(query)).slice(0, 6);
      html += stations
        .map(({ id, s, n }) => `<li class="station-item${s.main ? " main" : ""}" data-station="${esc(id)}"><span></span>
            <span class="name">${esc(s.n)}</span>
            <span class="count">${n} linjaa</span></li>`)
        .join("");
    }

    if (!query && !state.showAllLines) {
      // Oletusnäkymä: suosituimmat yhteysvälit valittuna päivänä (napsautus hakee välin linjat).
      const pairs = topPairs(visible);
      $("list-title").textContent = `Suosituimmat yhteysvälit, ${dayLabel(state.dayIdx)}`;
      html += pairs.map((p) => `<li class="pair-item" data-query="${esc(`${p.a} ${p.b}`)}">
          <span class="name">${esc(p.a)} – ${esc(p.b)}</span>
          <span class="count">${p.n} vuoroa</span>
          <span class="meta">${esc(p.parts.join(" · "))} · ${p.lines.size} linjaa</span></li>`).join("");
      html += `<li class="more-item" data-all-lines="1">Näytä kaikki linjat (${visible.length})</li>`;
      list.innerHTML = html;
      return;
    }
    $("list-title").textContent = `Linjat (${visible.length})`;
    if (!query) html += `<li class="more-item" data-all-lines="0">← Suosituimmat yhteysvälit</li>`;
    else html += connectionsHtml(visible, queryWords(query));
    html += visible.map(lineItem).join("");
    list.innerHTML = html || `<li class="empty">Ei osumia.</li>`;
  }

  // Kahden paikan haku ("kuopio oulu"): valitun päivän vuorot ensimmäisestä paikasta toiseen
  // lähtö- ja saapumisaikoineen, kun pysäkkiajat on ladattu.
  const stopHit = (s, alts, l) => {
    const tokens = stationTokens(s);
    return alts.some((w) => tokens.includes(w) || ((s.main || l.mode === "rail") && tokens.some((t) => t.startsWith(w))));
  };
  function connections(visible, [a, b]) {
    const { stations } = state.data;
    const out = [];
    for (const l of visible) {
      const tt = l.today.tt;
      if (!tt || l.counts || !state.times[l.id]) continue;
      for (const dir of [0, 1]) {
        tt[dir].forEach((_, j) => {
          const stops = tripStops(l, l.today.k, dir, j);
          if (!stops) return;
          const i = stops.findIndex((x) => stopHit(stations[x.id], a, l));
          if (i < 0) return;
          let k = -1;
          for (let q = i + 1; q < stops.length && k < 0; q++) if (stopHit(stations[stops[q].id], b, l)) k = q;
          if (k < 0) return;
          // Lähtö viimeiseltä A-paikan pysäkiltä ennen B:tä (esim. Helsinki → Pasila → Tampere: Pasilasta)
          let i2 = i;
          while (i2 + 1 < k && stopHit(stations[stops[i2 + 1].id], a, l)) i2++;
          out.push({ l, dir, j, from: stops[i2], to: stops[k] });
        });
      }
    }
    return out.sort((x, y) => x.from.m - y.from.m || x.to.m - y.to.m);
  }
  function connectionsHtml(visible, words) {
    if (words.length !== 2) return "";
    if (!state.times) {
      ensureTimes();
      return `<li class="empty">Haetaan yhteyksiä…</li>`;
    }
    const { stations } = state.data;
    const rows = connections(visible, words);
    const q = state.query.split(/\s+/).map((w) => w.charAt(0).toUpperCase() + w.slice(1));
    const head = `<li class="conn-head"><strong>Yhteydet ${esc(q[0])} → ${esc(q[1])}, ${esc(dayLabel(state.dayIdx))}</strong>
      <button type="button" class="linklike" data-query="${esc(`${q[1]} ${q[0]}`)}" title="Vaihda suunta">⇄ vaihda suunta</button></li>`;
    if (!rows.length) return `${head}<li class="empty">Ei suoria vuoroja tähän suuntaan valittuna päivänä.</li>`;
    return head + rows.map((c) => `<li class="conn-item" data-line="${esc(c.l.id)}" data-trip="${c.dir}:${c.j}">
        <span class="swatch ${c.l.mode === "rail" ? "rail" : ""}" style="color:${esc(lineColor(c.l))}"></span>
        <span class="name">${fmtMin(c.from.m)} → ${fmtMin(c.to.m)}${c.l.today.est ? " ≈" : ""}</span>
        <span class="count">${fmtDur(c.to.m - c.from.m)}</span>
        <span class="meta">${esc(stations[c.from.id].n)} → ${esc(stations[c.to.id].n)} · ${esc(c.l.name)} · ${esc(state.data.operators[c.l.op].name)}</span></li>`).join("")
      + `<li class="conn-head"><strong>Linjat</strong></li>`;
  }

  // Yhteysväli = kahden eri paikkakunnan pääpysäkit (tai päätepysäkit) samalla linjalla, yli 60 km välein.
  // Vuorot lasketaan linjan päivän vuoromäärästä (molemmat suunnat). Mukana vain kaukoliikenne
  // (kaukojunat, taajamajunat, kaukobussit), jotta seutu- ja lähiliikenne ei peitä kaukoyhteyksiä.
  const PAIR_MIN_KM = 60;
  const PAIR_GROUPS = new Set(["Kaukojunat", "Taajamajunat", "Kaukobussit"]);
  const PAIR_MERGE_KM = 20;
  function topPairs(visible, limit = 25) {
    const { stations } = state.data;
    const pairs = new Map();
    for (const l of visible) {
      if (!l.total || !PAIR_GROUPS.has(l.group)) continue;
      const stops = [];
      const seen = new Set();
      for (const id of l.stops) {
        const s = stations[id];
        const place = s.place || (s.main ? s.n : null);
        if (!place || seen.has(place)) continue;
        seen.add(place);
        // Linjalla alle 20 km edellisestä paikkakunnasta oleva (esim. Tikkurila Helsingin jälkeen)
        // yhdistetään siihen, ettei sama vuoro näy sekä Helsinki–X- että Vantaa–X-välinä.
        if (stops.some((k) => map.distance([k.lat, k.lon], [s.lat, s.lon]) < PAIR_MERGE_KM * 1000)) continue;
        stops.push(s);
      }
      for (let i = 0; i < stops.length; i++) {
        for (let j = i + 1; j < stops.length; j++) {
          const [x, y] = [stops[i], stops[j]];
          if (map.distance([x.lat, x.lon], [y.lat, y.lon]) < PAIR_MIN_KM * 1000) continue;
          const [a, b] = [x.place || x.n, y.place || y.n].sort((p, q) => p.localeCompare(q, "fi"));
          const key = `${a}|${b}`;
          let p = pairs.get(key);
          if (!p) pairs.set(key, (p = { a, b, n: 0, lines: new Set(), modes: {} }));
          p.n += l.total;
          p.lines.add(l.id);
          const m = l.mode === "rail" ? "junat" : "bussit";
          p.modes[m] = (p.modes[m] || 0) + l.total;
        }
      }
    }
    return [...pairs.values()].sort((p, q) => q.n - p.n).slice(0, limit)
      .map((p) => ({ ...p, parts: Object.entries(p.modes).sort((x, y) => y[1] - x[1]).map(([m, n]) => `${m} ${n}`) }));
  }

  // Asemahaku: jokaisen hakusanan pitää osua nimeen. Järjestys: pääasemat ensin, sitten osuman
  // laatu (nimen ensimmäinen sana > nimen alku > muu kokonainen sana > sanan alku > muu),
  // sitten näkyvien linjojen määrä.
  // Lyhenteet: VR:n viralliset asemakoodit (vr:JY → "jy") ja SEARCH_ALIASES-taulukko.
  // Palauttaa jokaiselle hakusanalle vaihtoehdot: [sana, ...laajennokset].
  let codeAliases = null;
  function queryWords(query) {
    if (!codeAliases) {
      codeAliases = {};
      for (const [id, s] of Object.entries(state.data.stations)) {
        if (id.startsWith("vr:") && s.main) codeAliases[norm(id.slice(3))] = norm(s.n).split(/[\s,]+/)[0];
      }
    }
    return query.split(/\s+/).map((w) => {
      const alts = [w, ...(SEARCH_ALIASES[w] ? [SEARCH_ALIASES[w]] : []), ...(codeAliases[w] ? [codeAliases[w]] : [])];
      return [...new Set(alts)];
    });
  }

  // Linja osuu hakuun, kun jokainen hakusana löytyy linjan nimestä, tunnuksista tai
  // liikennöitsijästä TAI jostain sen pysäkistä. Pysäkin nimessä sanan pitää olla kokonainen
  // (esim. ", Kaavi"); pääpysäkeillä riittää sanan alku (taivutusmuodot: "Jyväskylän").
  // Näin "oulu" ei osu Ouluntien pysäkkeihin.
  function lineMatches(l, words) {
    const { stations } = state.data;
    l.meta ??= norm([l.name, ...l.types, ...l.codes, l.agency || "", ...(l.airlines || []), state.data.operators[l.op].name].join(" "));
    return words.every((alts) => alts.some((w) => l.meta.includes(w) || l.served.some((id) => {
      const s = stations[id];
      const tokens = stationTokens(s);
      return tokens.includes(w) || ((s.main || l.mode === "rail") && tokens.some((t) => t.startsWith(w)));
    })));
  }

  // Pysäkin hakusanat: nimi ja pääpysäkeillä myös paikkakunta (esim. Pännäinen → Pedersöre).
  function stationTokens(s) {
    return (s.tokens ??= [...new Set(norm(`${s.n} ${s.place || ""}`).split(/[\s,()/-]+/).filter(Boolean))]);
  }

  function searchStations(words) {
    const out = [];
    for (const [id, s] of Object.entries(state.data.stations)) {
      const name = (s.norm ??= norm(s.n));
      const tokens = stationTokens(s);
      // Useammalla hakusanalla jokaisen pitää osua sanan alkuun ("jkl oulu" ei löydä
      // "Ammattikoulu, Jyväskylä"). Yksittäinen sana saa osua myös keskelle sanaa
      // (esim. "satama" → "Länsisatama"), mutta sellaiset osumat järjestetään viimeisiksi.
      const hit = words.length > 1
        ? (w) => tokens.some((t) => t.startsWith(w))
        : (w) => name.includes(w) || tokens.some((t) => t.startsWith(w));
      if (!words.every((alts) => alts.some(hit))) continue;
      let tier = 0;
      for (const alts of words) {
        // Nimen alku painaa enemmän kuin loppuun lisätty paikkakunta ("Kauppatori, Jyväskylä")
        tier += Math.min(...alts.map((w) => tokens[0] === w ? 0 : name.startsWith(w) ? 1 : tokens.includes(w) ? 2
          : tokens.some((t) => t.startsWith(w)) ? 3 : name.includes(w) ? 4 : 9));
      }
      const n = (state.data.linesByStation.get(id) || []).filter(isVisible).length;
      out.push({ id, s, n, tier });
    }
    // Pääpysäkki ensin (esim. "kittilä" → Hotelli Kittilä ennen Kittilä th:ta), sitten osuman laatu.
    return out.sort((a, b) => (a.n ? 0 : 1) - (b.n ? 0 : 1) || (b.s.main ? 1 : 0) - (a.s.main ? 1 : 0)
      || a.tier - b.tier || b.n - a.n || a.s.n.localeCompare(b.s.n, "fi"));
  }

  function lineItem(l) {
    const st = GROUP_STYLE[l.group] || DEFAULT_STYLE;
    const color = lineColor(l);
    return `<li data-line="${esc(l.id)}">
        <span class="swatch ${st.dashArray ? "dashed" : ""} ${l.mode === "rail" ? "rail" : ""}" style="color:${esc(color)}"></span>
        <span class="name">${esc(l.name)}</span>
        <span class="count">${dayCount(l)}</span>
        <span class="meta">${esc(metaLine(l))}${l.mode === "air" ? "" : ` · ${l.stops.length} pysähdystä`}</span>
      </li>`;
  }

  // Valitun päivän vuoromäärä listaan: "4 vuoroa", arvio "≈ 4 vuoroa", tai liikennöintipäivät.
  function dayCount(l) {
    if (l.mode === "air") return `<span title="Lennoista ei ole aikatauluja">reitti</span>`;
    const day = dayLabel(state.dayIdx);
    if (l.total) {
      return l.today.est
        ? `<span class="est" title="Arvio: aikataulut julkaistu ${esc(fmtDate(l.period[1]))} asti">≈ ${l.total} vuoroa</span>`
        : `${l.total} vuoroa`;
    }
    if (l.weekDays.length) return `<span title="Ei vuoroja ${esc(day)}">${esc(weekText(l))}</span>`;
    return `<span title="Ei liikennettä viikolla ${esc(weekRange())}">kausi</span>`;
  }

  function metaLine(l) {
    if (l.mode === "air") return `${l.airlines.join(", ")} · ${l.km} km`;
    const parts = [l.agency || state.data.operators[l.op].name];
    const types = l.types.filter((t) => t !== parts[0]);
    if (types.length) parts.push(types.join(", "));
    else if (l.codes.length && l.mode !== "rail") parts.push(l.codes.slice(0, 3).join(", "));
    return parts.join(" · ");
  }

  function highlightListItem(id, on) {
    const el = $("line-list").querySelector(`[data-line="${CSS.escape(id)}"]`);
    if (el) el.classList.toggle("hl", on);
  }

  $("line-list").addEventListener("click", (e) => {
    const qb = e.target.closest("[data-query]");
    if (qb && qb.tagName === "BUTTON") {
      $("search").value = qb.dataset.query;
      $("search").dispatchEvent(new Event("input", { bubbles: true }));
      return;
    }
    const li = e.target.closest("li");
    if (!li) return;
    if (li.dataset.trip) {
      const [dir, j] = li.dataset.trip.split(":").map(Number);
      const l = state.data.lineById.get(li.dataset.line);
      state.trip = { line: l.id, dir, j, k: l.today.k };
    }
    if (li.dataset.allLines) {
      state.showAllLines = li.dataset.allLines === "1";
      refresh();
      return;
    }
    if (li.dataset.query) {
      $("search").value = li.dataset.query;
      $("search").dispatchEvent(new Event("input", { bubbles: true }));
      return;
    }
    if (li.dataset.line) select({ type: "line", id: li.dataset.line }, true);
    if (li.dataset.station) select({ type: "station", id: li.dataset.station }, true);
  });
  $("line-list").addEventListener("mouseover", (e) => {
    const li = e.target.closest("li[data-line]");
    if (!li || state.selected) return;
    const pl = polylines.get(li.dataset.line);
    if (pl) pl.setStyle({ weight: (GROUP_STYLE[state.data.lineById.get(li.dataset.line).group] || DEFAULT_STYLE).weight + 3 }).bringToFront();
    stationsToFront();
  });
  $("line-list").addEventListener("mouseout", (e) => {
    const li = e.target.closest("li[data-line]");
    if (!li || state.selected) return;
    const pl = polylines.get(li.dataset.line);
    if (pl) pl.setStyle({ weight: (GROUP_STYLE[state.data.lineById.get(li.dataset.line).group] || DEFAULT_STYLE).weight });
    stationsToFront();
  });

  // -------------------------------------------------------------- detail

  function select(sel, fit = false) {
    state.selected = sel;
    writeHash();
    refresh();
    if (!sel) return;
    if (sel.type === "line") {
      const pl = polylines.get(sel.id);
      if (pl && (fit || !map.getBounds().contains(pl.getBounds()))) map.fitBounds(pl.getBounds(), { padding: [30, 30] });
    } else {
      const s = state.data.stations[sel.id];
      if (s && (fit || !map.getBounds().contains([s.lat, s.lon]))) map.setView([s.lat, s.lon], Math.max(map.getZoom(), 8));
    }
    $("detail").scrollIntoView({ block: "nearest", behavior: "smooth" });
  }

  function renderDetail() {
    const el = $("detail");
    const sel = state.selected;
    if (!sel) {
      el.hidden = true;
      el.innerHTML = "";
      return;
    }
    el.hidden = false;
    el.innerHTML = sel.type === "line" ? lineDetail(state.data.lineById.get(sel.id)) : stationDetail(sel.id);
  }

  function fmtDate(iso) {
    const [y, m, d] = iso.split("-").map(Number);
    return `${d}.${m}.${y}`;
  }

  // ---------------------------------------------------------------- days
  // Data kattaa aikaikkunan (window.start = maanantai, window.days päivää). Linjalla on
  // erilaiset aikataulut (tt: [[menosuunta], [paluusuunta]]) ja päiväkohtainen kalenteri
  // (cal: merkkijono, "." = ei vuoroja, muuten tt-indeksi).

  const WEEKDAYS = ["ma", "ti", "ke", "to", "pe", "la", "su"];
  const CAL_CHARS = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ";
  const DAY_MS = 864e5;
  const isoDate = (iso) => new Date(`${iso}T12:00:00`);
  const pad = (n) => String(n).padStart(2, "0");
  const toIso = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const todayIso = () => toIso(new Date());
  const dayIndex = (iso) => Math.round((isoDate(iso) - isoDate(state.data.window.start)) / DAY_MS);
  const dayIso = (i) => toIso(new Date(isoDate(state.data.window.start).getTime() + i * DAY_MS));
  const clampDay = (i) => Math.max(0, Math.min(state.data.window.days - 1, i));
  const dayLabel = (i) => {
    const d = isoDate(dayIso(i));
    return `${WEEKDAYS[i % 7]} ${d.getDate()}.${d.getMonth() + 1}.`;
  };

  function calAt(l, i) {
    const c = l.cal[i];
    if (typeof c === "number") return c;
    return c === undefined || c === "." ? -1 : CAL_CHARS.indexOf(c);
  }

  // Päivän aikataulu. Kun linjan aikataulutieto on loppunut (open), käytetään viimeisimmän
  // julkaistun viikon samaa viikonpäivää ja merkitään tulos arvioksi.
  function ttAt(l, i) {
    if (l.open && l.last >= 0 && i > l.last) {
      const j = l.last - (((l.last - i) % 7) + 7) % 7;
      const k = calAt(l, j);
      return { tt: k >= 0 ? l.tt[k] : null, est: true, k };
    }
    const k = calAt(l, i);
    return { tt: k >= 0 ? l.tt[k] : null, est: false, k };
  }

  // Vuoromäärä: lähiliikenteessä tallennettu suoraan lukuina ([meno, paluu]), muuten lähtöaikoina.
  function tripCount(l, tt) {
    if (!tt) return 0;
    return l.counts ? tt[0] + tt[1] : tt[0].length + tt[1].length;
  }

  function computeDay() {
    const i = state.dayIdx;
    const monday = i - (i % 7); // ikkuna alkaa maanantaista
    for (const l of state.data.lines) {
      if (!l.tt) {
        // Lennot: vain reitti, ei aikatauluja. Näytetään joka päivä.
        l.today = { tt: null, est: false };
        l.total = 0;
        l.weekDays = [0, 1, 2, 3, 4, 5, 6];
        continue;
      }
      l.today = ttAt(l, i);
      l.total = tripCount(l, l.today.tt);
      l.weekDays = [];
      for (let k = 0; k < 7; k++) if (ttAt(l, monday + k).tt) l.weekDays.push(k);
    }
  }

  function setDay(i) {
    state.dayIdx = clampDay(i);
    computeDay();
    syncDayBar();
    writeHash();
    refresh();
  }

  const MONTHS = ["tammikuu", "helmikuu", "maaliskuu", "huhtikuu", "toukokuu", "kesäkuu",
    "heinäkuu", "elokuu", "syyskuu", "lokakuu", "marraskuu", "joulukuu"];
  const fmtLong = (i) => {
    const d = isoDate(dayIso(i));
    return `${WEEKDAYS[i % 7]} ${d.getDate()}.${d.getMonth() + 1}.${d.getFullYear()}`;
  };

  // ISO-viikkonumero (Suomessa käytetty)
  function isoWeek(d) {
    const t = new Date(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()));
    t.setUTCDate(t.getUTCDate() + 4 - (t.getUTCDay() || 7));
    return Math.ceil(((t - Date.UTC(t.getUTCFullYear(), 0, 1)) / DAY_MS + 1) / 7);
  }

  function buildDayBar() {
    $("day-prev").addEventListener("click", () => setDay(state.dayIdx - 1));
    $("day-next").addEventListener("click", () => setDay(state.dayIdx + 1));
    $("day-today").addEventListener("click", () => setDay(dayIndex(todayIso())));
    $("day-btn").addEventListener("click", () => ($("cal").hidden ? openCal() : closeCal()));
    const cal = $("cal");
    cal.addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (!b || b.disabled) return;
      if (b.dataset.month) {
        state.calMonth += Number(b.dataset.month);
        renderCal();
        cal.querySelector("[data-month]")?.focus();
      } else if (b.dataset.pick) {
        setDay(Number(b.dataset.pick));
        closeCal(true);
      }
    });
    cal.addEventListener("keydown", (e) => {
      const b = e.target.closest("[data-pick]");
      const step = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 }[e.key];
      if (e.key === "Escape") {
        e.stopPropagation();
        closeCal(true);
      } else if (b && step) {
        e.preventDefault();
        focusCalDay(clampDay(Number(b.dataset.pick) + step));
      }
    });
    document.addEventListener("click", (e) => {
      // composedPath: napsautettu nappi voi jo olla poistettu, kun kalenteri piirretään uudelleen
      if (!$("cal").hidden && !e.composedPath().some((el) => el.id === "cal" || el.id === "day-btn")) closeCal();
    });
    syncDayBar();
  }

  function openCal() {
    const d = isoDate(dayIso(state.dayIdx));
    state.calMonth = d.getFullYear() * 12 + d.getMonth();
    $("cal").hidden = false;
    $("day-btn").setAttribute("aria-expanded", "true");
    renderCal();
    $("cal").querySelector(`[data-pick="${state.dayIdx}"]`)?.focus();
  }

  function closeCal(refocus = false) {
    $("cal").hidden = true;
    $("day-btn").setAttribute("aria-expanded", "false");
    if (refocus) $("day-btn").focus();
  }

  function focusCalDay(i) {
    const d = isoDate(dayIso(i));
    const m = d.getFullYear() * 12 + d.getMonth();
    if (m !== state.calMonth) {
      state.calMonth = m;
      renderCal();
    }
    $("cal").querySelector(`[data-pick="${i}"]`)?.focus();
  }

  // Kuukausinäkymä: viikko alkaa maanantaista, vasemmalla viikkonumero.
  function renderCal() {
    const y = Math.floor(state.calMonth / 12), m = state.calMonth % 12;
    const first = new Date(y, m, 1, 12);
    const startIdx = dayIndex(toIso(first)) - ((first.getDay() + 6) % 7); // kuukauden 1. päivän viikon maanantai
    const days = state.data.window.days;
    const todayIdx = dayIndex(todayIso());
    const firstMonth = isoDate(state.data.window.start);
    const lastMonth = isoDate(dayIso(days - 1));
    const canPrev = state.calMonth > firstMonth.getFullYear() * 12 + firstMonth.getMonth();
    const canNext = state.calMonth < lastMonth.getFullYear() * 12 + lastMonth.getMonth();
    let rows = "";
    for (let w = startIdx; ; w += 7) {
      const monday = isoDate(dayIso(w));
      if (w > startIdx && (monday.getMonth() !== m || monday.getFullYear() !== y)) break;
      rows += `<tr><th scope="row" class="wk">${isoWeek(monday)}</th>`;
      for (let k = 0; k < 7; k++) {
        const i = w + k;
        const d = isoDate(dayIso(i));
        const other = d.getMonth() !== m;
        const out = i < 0 || i >= days;
        const cls = [other ? "other" : "", i === todayIdx ? "today" : "", k >= 5 ? "weekend" : ""].join(" ");
        rows += `<td><button type="button" data-pick="${i}" class="${cls}" ${out ? "disabled" : ""}
          ${i === state.dayIdx ? 'aria-current="date"' : ""} tabindex="${i === state.dayIdx ? 0 : -1}"
          aria-label="${esc(fmtLong(i))}${i === todayIdx ? " (tänään)" : ""}">${d.getDate()}</button></td>`;
      }
      rows += "</tr>";
    }
    $("cal").innerHTML = `<div class="cal-head">
        <button type="button" data-month="-1" aria-label="Edellinen kuukausi" ${canPrev ? "" : "disabled"}>‹</button>
        <strong>${MONTHS[m]} ${y}</strong>
        <button type="button" data-month="1" aria-label="Seuraava kuukausi" ${canNext ? "" : "disabled"}>›</button>
      </div>
      <table><thead><tr><th class="wk" title="Viikko">vk</th>${WEEKDAYS.map((d) => `<th>${d}</th>`).join("")}</tr></thead>
      <tbody>${rows}</tbody></table>
      <p class="note">Aikataulut ${esc(fmtDate(state.data.window.start))}–${esc(fmtDate(dayIso(days - 1)))}</p>`;
  }

  function syncDayBar() {
    const i = state.dayIdx;
    $("day-text").textContent = fmtLong(i);
    $("day-prev").disabled = i <= 0;
    $("day-next").disabled = i >= state.data.window.days - 1;
    $("day-today").hidden = i === clampDay(dayIndex(todayIso()));
    $("seasonal-label").textContent = `Näytä myös linjat, jotka eivät liikennöi viikolla ${weekRange()}`;
  }

  // Valitun päivän kalenteriviikko (ma–su), esim. "7.–13.12.2026"
  function weekRange() {
    const mon = state.dayIdx - (state.dayIdx % 7);
    const a = isoDate(dayIso(mon));
    const b = isoDate(dayIso(mon + 6));
    const start = a.getMonth() === b.getMonth() ? `${a.getDate()}.` : `${a.getDate()}.${a.getMonth() + 1}.`;
    return `${start}–${b.getDate()}.${b.getMonth() + 1}.${b.getFullYear()}`;
  }

  // Valitun viikon liikennöintipäivät: "ma, to, pe" tai "joka päivä"
  function weekText(l) {
    if (l.weekDays.length === 7) return "joka päivä";
    return l.weekDays.map((d) => WEEKDAYS[d]).join(", ");
  }

  // Lento: vain reitti (Finavian kausilistasta), ei aikatauluja.
  function flightDetail(l) {
    const op = state.data.operators[l.op];
    const [from, to] = l.period;
    const day = dayIso(state.dayIdx);
    const outside = day < from || day > to;
    return `<button class="close" aria-label="Sulje" data-close>×</button>
      <h3>${esc(l.name)}</h3>
      <div class="tags">
        <span class="tag op-tag" style="background:${esc(op.color)}">${esc(op.name)}</span>
        <span class="tag">${esc(l.group)}</span>
      </div>
      <p>Lentoyhtiö${l.airlines.length > 1 ? "t" : ""}: ${l.airlines.map(esc).join(", ")}<br>
        <span class="note">Linnuntietä ${l.km} km</span></p>
      ${outside ? `<p class="warn">Valittu päivä on ${esc(l.season)} (${esc(fmtDate(from))}–${esc(fmtDate(to))}) ulkopuolella. Seuraavan kauden reittejä ei ole vielä päivitetty, joten reitti näytetään edellisen kauden mukaan.</p>` : ""}
      <p class="note">Lennoista on vain reittitieto, ei aikatauluja. Reitti on Finavian reittilistassa: ${esc(l.season)}, ${esc(fmtDate(from))}–${esc(fmtDate(to))}. Tarkista lennot lentoyhtiöltä.</p>
      <h2>Lentoasemat</h2>
      ${stopList(l, lineColor(l))}
      ${op.url ? `<p><a href="${esc(op.url)}" target="_blank" rel="noopener">Lennot ja liput: ${esc(op.name)} ↗</a></p>` : ""}`;
  }

  // Pysäkkikohtaiset ajat (data/times.json) ladataan vasta, kun niitä tarvitaan:
  // vuoron pysäkkiajat linjan tiedoissa ja kahden paikan väliset yhteydet haussa.
  function ensureTimes() {
    if (state.times !== undefined) return;
    state.times = null;
    fetch("data/times.json").then((r) => (r.ok ? r.json() : {})).catch(() => ({})).then((t) => {
      state.times = t;
      refresh();
    });
  }

  const toMin = (t) => +t.slice(0, 2) * 60 + +t.slice(3, 5);
  const fmtMin = (m) => `${String(Math.floor(m / 60) % 24).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
  const fmtDur = (m) => (m >= 60 ? `${Math.floor(m / 60)} h ${m % 60 ? `${m % 60} min` : ""}` : `${m} min`).trim();

  // Vuoron pysähdykset ja ajat: [{ id, m }] (m = minuutit vuorokauden alusta, voi ylittää 24 h).
  function tripStops(l, k, dir, j) {
    const t = state.times?.[l.id];
    const p = t?.p[t.t[k]?.[dir]?.[j]];
    if (!p) return null;
    const ids = l.stops.concat(l.extra);
    const dep = toMin(l.tt[k][dir][j]);
    const out = [];
    for (let i = 0; i < p.length; i += 2) out.push({ id: ids[p[i]], m: dep + p[i + 1] });
    return out;
  }

  function tripHtml(l, k, dir, j, color) {
    if (!state.times) return `<p class="note">Ladataan pysäkkiaikoja…</p>`;
    const stops = tripStops(l, k, dir, j);
    if (!stops) return `<p class="note">Tälle vuorolle ei ole pysäkkikohtaisia aikoja.</p>`;
    return `<ol class="trip" style="--c:${esc(color)}">${stops.map((x) =>
      `<li${state.data.stations[x.id]?.main ? ' class="main"' : ""}><span class="t">${fmtMin(x.m)}</span> ${stationLink(x.id)}</li>`).join("")}</ol>`;
  }

  // Lähiliikenteen lähtöajat: alueen aikataulupala ladataan, kun linja avataan.
  const localTimeChunks = new Map();
  function localTimes(l) {
    if (l.tf === undefined) return null;
    const file = `data/local/times/${l.id.split(":")[0]}/${l.tf}.json`;
    if (!localTimeChunks.has(file)) {
      localTimeChunks.set(file, null);
      fetch(file).then((r) => (r.ok ? r.json() : {})).catch(() => ({})).then((c) => {
        localTimeChunks.set(file, c);
        if (state.selected?.type === "line") renderDetail();
      });
    }
    return localTimeChunks.get(file)?.[l.id]?.[l.today.k] || null;
  }

  // Tiheä vuoroväli tunneittain: "07 │ 05 11 17 23 …"
  function hourTable(mins) {
    if (!mins.length) return `<p class="times">–</p>`;
    if (mins.length <= 24) return `<p class="times">${mins.map(fmtMin).join(" &nbsp;")}</p>`;
    const hours = new Map();
    for (const m of mins) {
      const h = Math.floor(m / 60) % 24;
      if (!hours.has(h)) hours.set(h, []);
      hours.get(h).push(String(m % 60).padStart(2, "0"));
    }
    return `<table class="hours">${[...hours].map(([h, ms]) =>
      `<tr><th>${String(h).padStart(2, "0")}</th><td>${ms.join(" ")}</td></tr>`).join("")}</table>`;
  }

  const euro = (x) => x.toFixed(2).replace(".", ",") + " €";
  // Liput: lähiliikenteen kertalipun hinta (syötteen lipputiedoista) ja linkit lipunmyyntiin.
  // Kaukoliikenteen hinnat vaihtelevat kysynnän mukaan, joten niistä näytetään vain linkki.
  function ticketHtml(l, op) {
    const links = [];
    if (op.url) links.push(`<a class="ticket" href="${esc(op.url)}" target="_blank" rel="noopener">${l.mode === "local" ? "Liput ja reittiopas" : "Osta lippu"}: ${esc(/matkahuolto/.test(op.url) ? "Matkahuolto" : op.name)} ↗</a>`);
    const au = l.agency && state.data.agency_urls?.[l.agency];
    if (au && au.replace(/\/$/, "") !== (op.url || "").replace(/\/$/, "")) {
      links.push(`<a href="${esc(au)}" target="_blank" rel="noopener">${esc(l.agency)} ↗</a>`);
    }
    let fare = "";
    if (l.fare) {
      const [min, max, zones] = l.fare;
      const z = zones && /^[A-Z]{1,5}$/.test(zones) ? ` (vyöhykkeet ${zones})` : "";
      fare = `<p><strong>Kertalippu ${min === max ? `${euro(min)}${z}` : `${euro(min).slice(0, -2)}–${euro(max)}`}</strong>${min === max ? "" : `<br><span class="note">lyhyt matka ${euro(min)}, koko linja ${euro(max)}${z}</span>`}</p>
        <p class="note">Aikuisen kertalippu alueen aikataulutiedoista. Hinta voi vaihdella maksutavan mukaan (sovellus, matkakortti, maksukortti, kuljettaja); tarkista ajantasainen hinta liikennöitsijältä.</p>`;
    } else if (l.mode !== "local" && l.mode !== "air") {
      fare = `<p class="note">Hinnat vaihtelevat lähtöajan ja kysynnän mukaan, joten niitä ei näytetä.</p>`;
    }
    if (!fare && !links.length) return "";
    return `<h2>Liput</h2>${fare}${links.length ? `<p class="tickets">${links.join("<br>")}</p>` : ""}`;
  }

  function lineDetail(l) {
    if (!l) return "";
    if (l.mode === "air") return flightDetail(l);
    const { data } = state;
    const op = data.operators[l.op];
    const color = lineColor(l);
    // Rajan yli jatketuilla linjoilla lähtöajat ovat Suomen puoleisilta päätepysäkeiltä.
    const [e0, e1] = l.tt_ends || [l.stops[0], l.stops[l.stops.length - 1]];
    const first = data.stations[e0].n;
    const last = data.stations[e1].n;
    const i = state.dayIdx;
    const { tt, est } = l.today;
    // Rengaslinjalla (sama alku- ja päätepysäkki) vain yksi suunta; tyhjä vastasuunta jätetään pois.
    const loop = e0 === e1;
    const dirs = (rows) => (loop ? rows.filter(([, t], k) => k === 0 || (Array.isArray(t) ? t.length : t)) : rows);
    const localTt = tt && l.counts ? localTimes(l) : null;
    const deps = localTt
      ? dirs([[`${first} → ${last}`, localTt[0]], [`${last} → ${first}`, localTt[1]]])
        .map(([label, t]) => `<p><strong>${esc(label)}</strong> (${t.length})</p>${hourTable(t)}`).join("")
        + `<p class="note">Lähdöt linjan ensimmäiseltä pysäkiltä. Muiden pysäkkien ajat löytyvät liikennöitsijän reittioppaasta.</p>`
      : tt && l.counts
      ? `<p>${dirs([[`${first} → ${last}`, tt[0]], [`${last} → ${first}`, tt[1]]])
        .map(([label, n]) => `<strong>${esc(label)}</strong>: ${n} vuoroa`).join("<br>")}</p>
        <p class="note">${l.tf !== undefined ? "Ladataan lähtöaikoja…" : "Lähtöajat löytyvät liikennöitsijän reittioppaasta."}</p>`
      : tt
      ? dirs([[`${first} → ${last}`, tt[0], 0], [`${last} → ${first}`, tt[1], 1]])
        .map(([label, t, d]) => {
          const trip = state.trip?.line === l.id && state.trip.dir === d && state.trip.k === l.today.k ? state.trip.j : -1;
          return `<p><strong>${esc(label)}</strong> (${t.length})<br><span class="times">${t.length
            ? t.map((x, j) => `<button type="button" class="dep" data-dep="${d}:${j}"${j === trip ? ' aria-pressed="true"' : ""}
                title="Näytä vuoron pysäkkiajat">${esc(x)}</button>`).join(" ")
            : "–"}</span></p>${trip >= 0 ? tripHtml(l, l.today.k, d, trip, color) : ""}`;
        }).join("")
        + `<p class="note">Napauta lähtöaikaa nähdäksesi vuoron ajat kaikilla pysäkeillä.</p>`
      : `<p class="note">Ei vuoroja ${esc(dayLabel(i))}${l.weekDays.length ? `; tällä viikolla ${esc(weekText(l))}` : ""}.</p>`;
    const estNote = est
      ? `<p class="warn">Aikataulut on julkaistu ${esc(fmtDate(l.period[1]))} asti. Vuorot ovat arvio viimeisimmän julkaistun viikon perusteella; tarkista ne liikennöitsijältä.</p>`
      : "";
    const period = l.period ? `<p class="note">Aikataulutieto: ${l.days} liikennöintipäivää välillä ${esc(fmtDate(l.period[0]))}–${esc(fmtDate(l.period[1]))}.</p>` : "";
    // Valitun viikon päivät: napsauttamalla vaihtaa päivää
    const monday = i - (i % 7);
    const weekStrip = `<div class="week-strip" role="group" aria-label="Viikonpäivä">${[0, 1, 2, 3, 4, 5, 6].map((k) => {
      const j = monday + k;
      const d = ttAt(l, j);
      const n = tripCount(l, d.tt);
      const out = j < 0 || j >= state.data.window.days;
      return `<button type="button" data-day="${j}" ${j === i ? 'aria-current="date"' : ""} ${out ? "disabled" : ""}
        class="${n ? "" : "none"} ${d.est && n ? "est" : ""}" title="${esc(dayLabel(j))}${d.est ? " (arvio)" : ""}"><span>${WEEKDAYS[k]} ${out ? "" : isoDate(dayIso(j)).getDate() + "."}</span><b>${n || "–"}</b></button>`;
    }).join("")}</div>`;
    const extra = l.extra;
    // Tekstinä rivittyvät linkit (painikkeet rivittyisivät lohkoina ja pilkut jäisivät irralleen)
    const extraLinks = extra.map((s) => `<a class="linklike" href="#station=${encodeURIComponent(s)}" data-station="${esc(s)}">${esc(data.stations[s]?.n || s)}</a>`).join(", ");
    const abroadHtml = l.abroad
      ? `<p class="note">Linja jatkuu rajan yli (${esc(l.abroad.join(", "))}). Aikataulutiedoissa on vain Suomen puoleiset pysäkit; tarkista ulkomaan osuus liikennöitsijältä.</p>`
      : l.abroad_ext
      ? `<p class="note">Linja jatkuu: ${esc(l.abroad_ext.join(", "))}. Ulkomaan pysäkit ja reitti ovat ${esc(l.abroad_ext.join(", "))}n liikennetiedoista (Entur), eivät liikennöitsijän aikataulusta; lähtöajat ovat Suomen puoleisilta pysäkeiltä. Tarkista ulkomaan osuus liikennöitsijältä.</p>`
      : "";
    const extraHtml = !extra.length ? ""
      : extra.length <= 10 ? `<p class="note">Osa vuoroista pysähtyy myös: ${extraLinks}</p>`
      : `<details><summary class="note">Osa vuoroista pysähtyy myös ${extra.length} muulla pysäkillä</summary>
          <p class="note">${extraLinks}</p></details>`;

    return `<button class="close" aria-label="Sulje" data-close>×</button>
      <h3>${esc(l.name)}</h3>
      <div class="tags">
        <span class="tag op-tag" style="background:${esc(op.color)}">${esc(op.name)}</span>
        ${l.agency ? `<span class="tag">${esc(l.agency)}</span>` : ""}
        ${l.types.filter((t) => t !== op.name).map((t) => `<span class="tag">${esc(t)}</span>`).join("")}
        <span class="tag">${esc(l.group)}</span>
      </div>
      <h2>${l.counts ? "Vuorot" : "Lähdöt lähtöasemalta"}, viikko ${esc(weekRange())}</h2>
      ${weekStrip}
      ${estNote}
      ${deps}
      ${period}
      <h2>Pysäkit (tavallisin vuoro, ${l.stops.length})</h2>
      ${stopList(l, color)}
      ${abroadHtml}
      ${extraHtml}
      ${l.codes.length ? `<h2>${l.mode === "rail" ? "Junat" : "Linjatunnukset"}</h2><p class="trains">${l.codes.map(esc).join(", ")}</p>` : ""}
      ${ticketHtml(l, op)}`;
  }

  function stationDetail(id) {
    const { data } = state;
    const s = data.stations[id];
    if (!s) return "";
    const lines = (data.linesByStation.get(id) || []).slice()
      .sort((a, b) => b.total - a.total || b.weekDays.length - a.weekDays.length);
    const shown = lines.filter(isVisible);
    const hidden = lines.length - shown.length;
    return `<button class="close" aria-label="Sulje" data-close>×</button>
      <h3>${esc(s.n)}</h3>
      <p class="note">${shown.length} linjaa${hidden ? `, lisäksi ${hidden} piilotettu suodattimilla` : ""}</p>
      ${groupList(shown)}`;
  }

  // Aseman linjat: matkakeskuksissa junat ja bussit omina ryhminään.
  function groupList(lines) {
    const item = (l) => `<li><button class="linklike" data-line="${esc(l.id)}">${esc(l.name)}</button>
        <span class="note"> · ${esc(metaLine(l))} · ${dayCount(l)}</span></li>`;
    const ul = (ls) => `<ul class="station-lines">${ls.map(item).join("")}</ul>`;
    const parts = [["Junat", "rail"], ["Bussit", "bus"], ["Lähiliikenne", "local"], ["Lennot", "air"]]
      .map(([h, m]) => [h, lines.filter((l) => l.mode === m)]).filter(([, ls]) => ls.length);
    if (parts.length < 2) return ul(lines);
    return parts.map(([h, ls]) => `<h2>${h} (${ls.length})</h2>${ul(ls)}`).join("");
  }

  function stopList(l, color) {
    const list = (stops) => `<ol style="--c:${esc(color)}">${stops.map((s) => `<li${state.data.stations[s]?.main ? ' class="main"' : ""}>${stationLink(s)}</li>`).join("")}</ol>`;
    if (l.stops.length <= 25 || l.mode === "local") return list(l.stops);
    // Pitkillä linjoilla näytetään ensin vain pääpysäkit: päätepysäkit, rautatieasemat ja
    // pysäkit, joiden nimi on kunta tai "kunta las / linja-autoasema / matkakeskus" (data: main).
    const major = l.stops.filter((s, i) => i === 0 || i === l.stops.length - 1
      || l.mode === "rail" || state.data.stations[s].main);
    return `${list(major)}<details><summary class="note">Pääpysäkit yllä. Näytä kaikki ${l.stops.length} pysäkkiä</summary>${list(l.stops)}</details>`;
  }

  function stationLink(id) {
    const s = state.data.stations[id];
    return `<button class="linklike" data-station="${esc(id)}">${esc(s ? s.n : id)}</button>`;
  }

  $("detail").addEventListener("click", (e) => {
    const t = e.target.closest("button, a[data-station]");
    if (!t) return;
    if (t.tagName === "A") e.preventDefault();
    if (t.dataset.dep) {
      const [dir, j] = t.dataset.dep.split(":").map(Number);
      const l = state.data.lineById.get(state.selected.id);
      const same = state.trip?.line === l.id && state.trip.dir === dir && state.trip.j === j && state.trip.k === l.today.k;
      state.trip = same ? null : { line: l.id, dir, j, k: l.today.k };
      if (!same) ensureTimes();
      renderDetail();
      return;
    }
    if (t.hasAttribute("data-close")) select(null);
    else if (t.dataset.line) select({ type: "line", id: t.dataset.line }, true);
    else if (t.dataset.station) select({ type: "station", id: t.dataset.station }, true);
    else if (t.dataset.day) setDay(Number(t.dataset.day));
  });

  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || !state.selected || !$("cal").hidden) return;
    if (e.target.matches?.("input[type=search]") && e.target.value) return; // Esc tyhjentää ensin haun
    select(null);
  });

  // ------------------------------------------------------------- sources

  function renderSources() {
    const { data } = state;
    const items = data.sources.map((s) => {
      const op = data.operators[s.id];
      const valid = s.validFrom ? ` (voimassa ${esc(fmtYmd(s.validFrom))}–${esc(fmtYmd(s.validTo))})` : "";
      return `<p>${esc(s.name || (op ? op.name : s.id))}: ${esc(s.attribution)}${valid}</p>`;
    });
    if (state.localAreas.length) {
      items.push(`<p>Lähiliikenne (${state.localAreas.length} aluetta, vuoromäärät): ${esc(state.localAreas[0].attribution)}</p>`);
    }
    $("sources").innerHTML = `<p><strong>Lähteet</strong></p>${items.join("")}
      <p>Aikataulut ${esc(fmtDate(data.window.start))}–${esc(fmtDate(dayIso(data.window.days - 1)))}. Päivitetty ${esc(new Date(data.generated).toLocaleDateString("fi-FI"))}.</p>`;
  }

  function fmtYmd(s) {
    return s.length === 8 ? `${+s.slice(6, 8)}.${+s.slice(4, 6)}.${s.slice(0, 4)}` : s;
  }

  // ---------------------------------------------------------------- hash

  // Osoite: #line=ID tai #station=ID, valinnaisesti &day=YYYY-MM-DD (jos muu kuin tämä päivä)
  function writeHash() {
    const sel = state.selected;
    const parts = [];
    if (sel) parts.push(`${sel.type}=${encodeURIComponent(sel.id)}`);
    if (state.data && state.dayIdx !== clampDay(dayIndex(todayIso()))) parts.push(`day=${dayIso(state.dayIdx)}`);
    const h = parts.length ? `#${parts.join("&")}` : "";
    if (location.hash !== h) history.replaceState(null, "", h || location.pathname + location.search);
  }

  function readHash() {
    const params = new URLSearchParams(location.hash.slice(1));
    const day = params.get("day");
    if (day && /^\d{4}-\d{2}-\d{2}$/.test(day)) {
      state.dayIdx = clampDay(dayIndex(day));
      computeDay();
      syncDayBar();
    }
    for (const type of ["line", "station"]) {
      let id = params.get(type);
      if (!id) continue;
      if (type === "station") id = state.data.aliases?.[id] || id; // matkakeskukseen yhdistetty pysäkki
      const has = () => (type === "line" ? state.data.lineById.has(id) : id in state.data.stations);
      if (has()) setTimeout(() => select({ type, id }, true), 0);
      else {
        // Lähiliikenteen tunnus "ALUE:..." → ladataan alue ensin
        // Muiden kuntien lähiliikenne (data/local/muut.json) käyttää valtakunnallisen syötteen tunnuksia.
        const area = state.localAreas.find((a) => id.startsWith(`${a.id}:`))
          || (id.startsWith("matka:") && state.localAreas.find((a) => a.id === "muut"));
        if (area) {
          state.groups.add("Lähiliikenne");
          state.ops.add(area.operator.id);
          syncChips();
          loadLocalArea(area).then(() => has() && select({ type, id }, true));
        }
      }
    }
  }
  // ---- Junien reaaliaikaiset sijainnit (Fintraffic / Digitraffic, avoin rajapinta ilman avainta) ----
  const LIVE_API = "https://rata.digitraffic.fi/api/v2/graphql/graphql";
  const LIVE_EVERY = 15000; // ms
  const LIVE_MAX_AGE = 10 * 60000; // vanhempia sijainteja ei näytetä
  map.createPane("live").style.zIndex = 650;
  const liveLayer = L.layerGroup();
  const liveMarkers = new Map(); // "numero/päivä" -> L.Marker
  const live = { on: false, timer: null, busy: false, btn: null, status: null };

  async function liveQuery(query) {
    const r = await fetch(LIVE_API, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query }),
    });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const j = await r.json();
    if (j.errors) throw new Error(j.errors[0]?.message || "virhe");
    return j.data;
  }
  const liveLabel = (t) => t.commuterLineid || `${t.trainType.name} ${t.trainNumber}`;
  const hhmm = (iso) => iso ? new Date(iso).toLocaleTimeString("fi-FI", { hour: "2-digit", minute: "2-digit" }) : "";
  const stName = (s) => s.name.replace(/ asema$/, "");

  async function liveFetch() {
    if (live.busy || !live.on) return;
    live.busy = true;
    try {
      const d = await liveQuery(`{currentlyRunningTrains(where:{or:[
        {trainType:{trainCategory:{name:{equals:"Long-distance"}}}},
        {trainType:{trainCategory:{name:{equals:"Commuter"}}}}]})
        {trainNumber departureDate commuterLineid trainType{name trainCategory{name}}
         trainLocations(orderBy:{timestamp:DESCENDING},take:2){speed timestamp location}}}`);
      if (!live.on) return;
      const now = Date.now(), seen = new Set();
      for (const t of d.currentlyRunningTrains || []) {
        const loc = t.trainLocations?.[0];
        if (!loc || now - Date.parse(loc.timestamp) > LIVE_MAX_AGE) continue;
        const key = `${t.trainNumber}/${t.departureDate}`;
        seen.add(key);
        const ll = [loc.location[1], loc.location[0]];
        let m = liveMarkers.get(key);
        if (!m) {
          const commuter = t.trainType.trainCategory.name === "Commuter";
          m = L.marker(ll, {
            pane: "live",
            keyboard: true,
            title: `${liveLabel(t)}`,
            icon: L.divIcon({
              className: "live-train" + (commuter ? " commuter" : ""),
              html: `<div class="lt"><i class="arr" hidden></i><span>${esc(liveLabel(t))}</span></div>`,
              iconSize: null,
            }),
          });
          m.train = t;
          m.bindPopup("Ladataan…", { className: "live-pop", autoPan: true });
          m.on("popupopen", () => liveDetail(m));
          liveMarkers.set(key, m);
          m.on("add", () => liveArrow(m));
          liveLayer.addLayer(m);
        } else {
          const p0 = map.project(m.getLatLng(), 12), p1 = map.project(ll, 12);
          if (p0.distanceTo(p1) > 2) m.bearing = Math.atan2(p1.x - p0.x, p0.y - p1.y);
          m.setLatLng(ll);
        }
        // Rajapinta ei kerro kulkusuuntaa: lasketaan se kahdesta viimeisimmästä sijainnista.
        const prev = t.trainLocations[1];
        if (m.bearing == null && prev) {
          const p0 = map.project([prev.location[1], prev.location[0]], 12), p1 = map.project(ll, 12);
          if (p0.distanceTo(p1) > 2) m.bearing = Math.atan2(p1.x - p0.x, p0.y - p1.y);
        }
        m.speed = loc.speed;
        liveArrow(m);
        if (m.isPopupOpen()) liveDetail(m);
      }
      for (const [key, m] of liveMarkers) if (!seen.has(key)) { liveLayer.removeLayer(m); liveMarkers.delete(key); }
      live.status = `${seen.size} junaa liikkeellä · päivitetty ${new Date().toLocaleTimeString("fi-FI", { hour: "2-digit", minute: "2-digit", second: "2-digit" })}`;
    } catch (err) {
      live.status = `Junien sijaintien haku epäonnistui (${err.message})`;
    } finally {
      live.busy = false;
      if (live.btn) live.btn.title = live.status || "";
    }
  }

  // Suuntanuoli tunnuksen reunalle kulkusuunnan puolelle (pysähtyneellä junalla ei nuolta).
  function liveArrow(m) {
    const el = m.getElement();
    if (!el) return;
    const arr = el.querySelector(".arr"), box = el.querySelector("span");
    const show = m.bearing != null && m.speed > 0;
    arr.hidden = !show;
    if (!show) return;
    const a = box.offsetWidth / 2, b = box.offsetHeight / 2, th = m.bearing;
    const r = Math.hypot(a * Math.sin(th), b * Math.cos(th)) + 1;
    arr.style.transform = `rotate(${th}rad) translateY(${-r}px)`;
  }

  async function liveDetail(m) {
    const t = m.train;
    try {
      const d = await liveQuery(`{train(trainNumber:${Number(t.trainNumber)},departureDate:"${t.departureDate.replace(/[^0-9-]/g, "")}")
        {timeTableRows{type commercialStop actualTime liveEstimateTime scheduledTime differenceInMinutes station{name}}}}`);
      const rows = (d.train?.[0]?.timeTableRows || []).filter((r) => r.commercialStop);
      if (!rows.length) { m.setPopupContent(`<strong>${esc(liveLabel(t))}</strong>`); return; }
      const first = rows[0], last = rows[rows.length - 1];
      const passed = rows.filter((r) => r.actualTime);
      const next = rows.find((r) => !r.actualTime && r.type === "ARRIVAL");
      const delay = (passed[passed.length - 1] || next)?.differenceInMinutes ?? 0;
      const late = delay >= 1 ? `<span class="late">${delay} min myöhässä</span>` : delay <= -1 ? `${-delay} min etuajassa` : "aikataulussa";
      const name = t.commuterLineid ? `${t.commuterLineid}-juna (${t.trainType.name} ${t.trainNumber})` : `${t.trainType.name} ${t.trainNumber}`;
      m.setPopupContent(`<strong>${esc(name)}</strong><br>
        ${esc(stName(first.station))} ${hhmm(first.scheduledTime)} → ${esc(stName(last.station))} ${hhmm(last.scheduledTime)}<br>
        ${late}${m.speed != null ? ` · ${m.speed} km/h` : ""}
        ${next ? `<br>Seuraavaksi: ${esc(stName(next.station))} ${hhmm(next.liveEstimateTime || next.scheduledTime)}` : ""}
        <br><span class="src">Lähde: Fintraffic / digitraffic.fi, CC BY 4.0</span>`);
    } catch (err) {
      m.setPopupContent(`<strong>${esc(liveLabel(t))}</strong><br>Tietojen haku epäonnistui.`);
    }
  }

  function liveTick() {
    clearTimeout(live.timer);
    if (!live.on) return;
    if (!document.hidden) liveFetch();
    live.timer = setTimeout(liveTick, LIVE_EVERY);
  }
  document.addEventListener("visibilitychange", () => live.on && !document.hidden && liveTick());
  // Kaukaa katsottuna junat pelkkinä pisteinä, lähempänä tunnuksen kanssa.
  const liveZoom = () => {
    map.getContainer().classList.toggle("live-dots", map.getZoom() < 8);
    liveMarkers.forEach(liveArrow);
  };
  map.on("zoomend", liveZoom);
  liveZoom();

  const LiveControl = L.Control.extend({
    options: { position: "topright" },
    onAdd() {
      const b = L.DomUtil.create("button", "map-only-btn live-btn leaflet-bar");
      b.type = "button";
      b.textContent = "🚆 Junat nyt";
      b.setAttribute("aria-pressed", "false");
      b.title = "Näytä junien reaaliaikaiset sijainnit";
      live.btn = b;
      L.DomEvent.disableClickPropagation(b);
      L.DomEvent.on(b, "click", () => {
        live.on = !live.on;
        b.setAttribute("aria-pressed", live.on);
        try { localStorage.setItem("matka.live", live.on ? "1" : ""); } catch {}
        if (live.on) { liveLayer.addTo(map); liveTick(); }
        else { clearTimeout(live.timer); map.removeLayer(liveLayer); liveLayer.clearLayers(); liveMarkers.clear(); b.title = "Näytä junien reaaliaikaiset sijainnit"; }
      });
      try { if (localStorage.getItem("matka.live")) setTimeout(() => b.click()); } catch {}
      return b;
    },
  });
  new LiveControl().addTo(map);
})();
