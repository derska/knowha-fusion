"use strict";

// Startseite: Passagensuche, Kapitelübersicht, Import, Figuren, technischer Zustand.
// Ohne Build-Schritt, ohne Bibliotheken.
// Text aus der Datenbank wird nur als textContent eingesetzt, nie als HTML.

const de = (n) => n.toLocaleString("de-DE");
const $ = (id) => document.getElementById(id);

function warn(el, text) {
  el.textContent = text;
  el.className = "warn";
}

async function responseError(r) {
  let detail = `HTTP ${r.status}`;
  try {
    const body = await r.json();
    if (typeof body.detail === "string") detail = body.detail;
    else if (Array.isArray(body.detail)) detail = "Eingabe ungültig";
  } catch (e) { /* kein JSON */ }
  return new Error(detail);
}

async function getJson(url) {
  const r = await fetch(url);
  if (!r.ok) throw await responseError(r);
  return r.json();
}

async function sendJson(url, method, body) {
  const init = { method };
  if (body !== undefined) {
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify(body);
  }
  const r = await fetch(url, init);
  if (!r.ok) throw await responseError(r);
  return r.json();
}

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = text;
  if (className) node.className = className;
  return node;
}

// Technische Probleme sammeln und in der Fußzeile kurz anzeigen, ohne die Suche zu stören
const problems = new Set();
function reportProblem(text) {
  problems.add(text);
  warn($("status-flag"), `· ${[...problems].join(", ")}`);
}

// --- Kapitel: zugleich die Antwort auf „ist überhaupt etwas importiert?“ -----------------------

function emptyRow(body, text, cls) {
  const tr = document.createElement("tr");
  const td = document.createElement("td");
  td.colSpan = 5;
  td.textContent = text;
  if (cls) td.className = cls;
  tr.append(td);
  body.replaceChildren(tr);
}

// Liefert die Anzahl der Kapitel, oder null, wenn sie nicht lesbar war
async function loadChapters() {
  const body = $("chapters");
  const count = $("chapters-count");
  try {
    const rows = await getJson("api/chapters");
    $("not-imported").hidden = rows.length > 0;
    if (!rows.length) {
      emptyRow(body, "Noch kein Kapitel importiert.");
      count.textContent = "· noch leer";
      $("import-panel").open = true;
      return 0;
    }
    count.textContent = `· ${de(rows.length)} Kapitel`;
    body.replaceChildren();
    for (const c of rows) {
      const tr = document.createElement("tr");
      for (const [value, cls] of [[c.ordinal, ""], [c.title, ""], [c.scenes, "num"], [c.paragraphs, "num"],
                                  [de(c.word_count), "num"]]) {
        const td = document.createElement("td");
        td.textContent = value;
        if (cls) td.className = cls;
        tr.append(td);
      }
      body.append(tr);
    }
    return rows.length;
  } catch (e) {
    emptyRow(body, "Kapitel nicht lesbar", "warn");
    reportProblem("Kapitel nicht lesbar");
    return null;
  }
}

let chaptersReady = loadChapters();

// --- Passagensuche ---------------------------------------------------------------------------

// Absatz mit hervorgehobenen Stellen; marks: [[start, ende], …] aufsteigend, gezählt in Zeichen wie in Python.
// JavaScript zählt in UTF-16-Einheiten; Array.from zerlegt in ganze Zeichen, damit Emoji o. Ä. nichts verschieben.
function markedText(text, marks) {
  const chars = Array.from(text);
  const part = (a, b) => chars.slice(a, b).join("");
  const frag = document.createDocumentFragment();
  let pos = 0;
  for (const [start, end] of marks) {
    if (start < pos) continue;
    frag.append(part(pos, start));
    const m = document.createElement("mark");
    m.textContent = part(start, end);
    frag.append(m);
    pos = end;
  }
  frag.append(part(pos));
  return frag;
}

function hitItem(h) {
  const li = document.createElement("li");
  const where = document.createElement("p");
  where.className = "where";
  const scene = h.scene ? ` · Szene ${h.scene}` : "";
  where.textContent = `Kapitel ${h.chapter_ordinal} · ${h.chapter_title}${scene} · Absatz ${h.paragraph}`;
  const p = document.createElement("p");
  p.className = "text";
  p.append(markedText(h.text, h.marks));
  const take = el("button", "als Stilvorlage", "link-btn small-text");
  take.type = "button";
  take.title = "Diesen Absatz und die folgenden (bis zur Größe einer Stilvorlage) als neue Stilvorlage übernehmen";
  take.addEventListener("click", () => styleFromPassage(h.chapter_ordinal, h.paragraph));
  where.append(" · ", take);
  li.append(where, p);
  return li;
}

async function runSearch(q, mode, sort) {
  const summary = $("search-summary");
  const list = $("hits");
  const sortBox = $("sort");
  summary.className = "summary";
  summary.textContent = "Suche läuft …";
  list.replaceChildren();
  list.setAttribute("aria-busy", "true");
  try {
    const params = new URLSearchParams({ q, mode, sort });
    const r = await getJson(`api/search?${params}`);
    sortBox.hidden = r.total < 2;
    if (!r.total) {
      const chapters = await chaptersReady;
      summary.textContent = chapters === 0
        ? "Keine Treffer, weil noch kein Manuskript importiert ist (siehe Hinweis oben)."
        : "Keine Treffer. Vielleicht ohne Häkchen bei „genauer Wortlaut“ oder mit weniger Wörtern versuchen.";
      return;
    }
    const shown = r.hits.length < r.total ? `, die ersten ${de(r.hits.length)} werden angezeigt` : "";
    summary.textContent = `${de(r.total)} Treffer${shown}`;
    list.append(...r.hits.map(hitItem));
  } catch (e) {
    sortBox.hidden = true;
    warn(summary, `Suche fehlgeschlagen: ${e.message}`);
  } finally {
    list.removeAttribute("aria-busy");
  }
}

function setupSearch() {
  const form = $("search-form");
  const q = $("q");
  const exact = $("exact");
  const currentMode = () => (exact.checked ? "exact" : "words");
  const currentSort = () => document.querySelector('input[name="sort"]:checked')?.value || "relevance";
  const setSort = (value) => {
    const radio = document.querySelector(`input[name="sort"][value="${value === "book" ? "book" : "relevance"}"]`);
    radio.checked = true;
  };

  // Suche steht in der Adresse, damit sie sich als Lesezeichen merken und neu laden lässt
  const params = new URLSearchParams(location.search);
  if (params.get("q")) {
    q.value = params.get("q");
    exact.checked = params.get("mode") === "exact";
    setSort(params.get("sort"));
    runSearch(q.value, currentMode(), currentSort());
  }

  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const query = q.value.trim();
    if (!query) return;
    const next = new URLSearchParams({ q: query, mode: currentMode(), sort: currentSort() });
    history.replaceState(null, "", `?${next}`);
    runSearch(query, currentMode(), currentSort());
  });

  // Häkchen oder Reihenfolge ändern: gleiche Suche neu
  const rerun = () => { if (q.value.trim()) form.requestSubmit(); };
  exact.addEventListener("change", rerun);
  $("sort").addEventListener("change", rerun);
}

// --- Technischer Zustand (Fußzeile, eingeklappt) ---------------------------------------------

async function loadStatus() {
  const db = $("db");
  const llm = $("llm");
  try {
    const h = await getJson("api/health");
    db.textContent = `Schema ${h.db.schema_version}, ${de(h.db.chapters)} Kapitel`;
    if (h.llm.reachable) {
      const ctx = h.llm.max_context ? `, Kontext ${de(h.llm.max_context)} Tokens` : "";
      llm.textContent = `erreichbar, geladen: ${h.llm.loaded_model ?? "unbekannt"}${ctx}`;
    } else {
      warn(llm, "nicht erreichbar");
      reportProblem("Sprachmodell nicht erreichbar");
    }
  } catch (e) {
    warn(db, "Server nicht erreichbar");
    warn(llm, "Server nicht erreichbar");
    reportProblem("Server nicht erreichbar");
  }
}

async function loadImport() {
  const el = $("import");
  try {
    const run = await getJson("api/imports/latest");
    if (!run) { el.textContent = "noch keiner"; return; }
    const when = new Date(run.imported_at).toLocaleString("de-DE");
    el.textContent = `${when}, ${run.file_name}: neu ${run.chapters_new}, geändert ${run.chapters_changed}, ` +
      `unverändert ${run.chapters_unchanged}, entfernt ${run.chapters_removed}`;
  } catch (e) {
    warn(el, "nicht lesbar");
  }
}

// --- Manuskript einlesen (Hochladen mit Vorschau) ----------------------------------------------

const MAX_UPLOAD_MB = 20;  // wie MAX_UPLOAD_BYTES in app/main.py

async function postExport(file, dryRun) {
  const params = new URLSearchParams({ filename: file.name, dry_run: dryRun ? "true" : "false" });
  const r = await fetch(`api/import?${params}`, {
    method: "POST", body: file, headers: { "Content-Type": "text/plain" },
  });
  if (!r.ok) {
    let detail = `HTTP ${r.status}`;
    try { detail = (await r.json()).detail || detail; } catch (e) { /* kein JSON */ }
    throw new Error(detail);
  }
  return r.json();
}

function countsText(s) {
  return [
    [s.new.length, "neu"], [s.changed.length, "geändert"],
    [s.unchanged.length, "unverändert"], [s.removed.length, "entfernt"],
  ];
}

function fillList(el, items) {
  el.replaceChildren(...items.map((t) => {
    const li = document.createElement("li");
    li.textContent = t;
    return li;
  }));
  el.hidden = items.length === 0;
}

function setupImport() {
  const input = $("import-file");
  const status = $("import-status");
  const preview = $("import-preview");
  const apply = $("import-apply");
  const cancel = $("import-cancel");
  let file = null;

  const reset = () => {
    file = null;
    input.value = "";
    preview.hidden = true;
  };

  const busy = (on) => {
    input.disabled = apply.disabled = cancel.disabled = on;
  };

  input.addEventListener("change", async () => {
    preview.hidden = true;
    file = input.files[0] || null;
    if (!file) return;
    status.className = "summary";
    if (file.size > MAX_UPLOAD_MB * 2 ** 20) {
      warn(status, `Die Datei ist größer als ${MAX_UPLOAD_MB} MB.`);
      reset();
      return;
    }
    status.textContent = `${file.name} wird geprüft …`;
    busy(true);
    try {
      const s = await postExport(file, true);
      const changes = s.new.length + s.changed.length + s.removed.length;
      status.textContent = `${file.name}: ${de(s.titles.length)} Kapitel erkannt.` +
        (changes ? " So würde sich der Stand ändern:" : " Keine Änderungen, der Export entspricht dem gespeicherten Stand.");
      fillList($("import-counts"), countsText(s).filter(([n]) => n).map(([n, what]) => `${de(n)} ${what}`));
      const removed = $("import-removed");
      removed.hidden = s.removed.length === 0;
      removed.textContent = s.removed.length
        ? `Achtung: ${de(s.removed.length)} gespeicherte Kapitel kommen in diesem Export nicht vor und würden entfernt: ` +
          s.removed.join(", ")
        : "";
      fillList($("import-warnings"), s.warnings);
      fillList($("import-titles"), s.titles);
      apply.hidden = changes === 0;
      cancel.textContent = changes ? "Abbrechen" : "Schließen";
      preview.hidden = false;
    } catch (e) {
      warn(status, `Prüfen fehlgeschlagen: ${e.message}`);
      reset();
    } finally {
      busy(false);
    }
  });

  apply.addEventListener("click", async () => {
    if (!file) return;
    status.className = "summary";
    status.textContent = `${file.name} wird übernommen …`;
    busy(true);
    try {
      const s = await postExport(file, false);
      const parts = countsText(s).filter(([n]) => n).map(([n, what]) => `${de(n)} ${what}`);
      status.textContent = `Übernommen: ${parts.join(", ")}.`;
      reset();
      chaptersReady = loadChapters();
      chapterList = null;
      chapterOptionsFilled = false;
      $("bible-chapter").length = 1;   // Auswahllisten der Figuren-Ansicht neu füllen
      $("figure-chapter").length = 1;
      loadStatus();
      loadImport();
    } catch (e) {
      warn(status, `Übernehmen fehlgeschlagen: ${e.message}. Der bisherige Stand ist unverändert.`);
    } finally {
      busy(false);
    }
  });

  cancel.addEventListener("click", () => {
    status.textContent = "";
    reset();
  });
}

// --- Figuren und Beziehungen (Story-Bibel) ---------------------------------------------------

const STATUS_LABEL = { proposed: "Vorschlag", confirmed: "bestätigt", rejected: "verworfen" };
const TIME_LABEL = { besteht: "besteht", frueher: "früher", beginnt: "beginnt", endet: "endet" };
const ROLE_LABEL = { haupt: "Hauptcharakter", neben: "Nebencharakter", sonstige: "Sonstige" };
const ROLE_WORDS = {  // Einzahl, Mehrzahl für die Zusammenfassung über der Liste
  "": ["Figur", "Figuren"], haupt: ["Hauptcharakter", "Hauptcharaktere"], neben: ["Nebencharakter", "Nebencharaktere"],
  sonstige: ["sonstige Figur", "sonstige Figuren"], keine: ["nicht eingeordnete Figur", "nicht eingeordnete Figuren"],
};
const POLL_MS = 2000;
let bibleTimer = null;
let bibleWasRunning = false;
let pollCount = 0;
let selectedFigure = null;
let figuresToken = 0;  // schnelle Filterwechsel: nur die Antwort auf die letzte Anfrage zeigen
let chapterOptionsFilled = false;

function badge(status) {
  return el("span", STATUS_LABEL[status] || status, `badge ${status}`);
}

async function fillChapterOptions() {
  if (chapterOptionsFilled) return;
  const select = $("bible-chapter");
  try {
    const rows = await getJson("api/chapters");
    const options = rows.map((c) => {
      const o = el("option", `nur Kapitel ${c.ordinal}: ${c.title}`);
      o.value = String(c.id);
      return o;
    });
    const all = el("option", "alle Kapitel neu");
    all.value = "all";
    select.append(...options, all);
    chapterOptionsFilled = true;
  } catch (e) { /* Auswahl bleibt bei „neue und geänderte Kapitel“ */ }
}

async function loadBible() {
  clearTimeout(bibleTimer);
  const state = $("bible-state");
  const progress = $("bible-progress");
  const start = $("bible-start");
  const stop = $("bible-stop");
  try {
    const b = await getJson("api/bible");
    const job = b.job;
    const ch = b.chapters;
    state.className = "summary";
    if (job.running) {
      const halting = job.stop_requested ? " Hält nach diesem Kapitel an." : "";
      const focus = job.focus ? ` (gezielt für ${job.focus})` : "";
      state.textContent = `Liest ${job.current ?? "…"}${focus}: ${de(job.done)} von ${de(job.total)} Kapiteln fertig.${halting}`;
      progress.hidden = false;
      progress.max = job.total || 1;
      progress.value = job.done;
      start.hidden = true;
      stop.hidden = false;
      stop.disabled = job.stop_requested;
      bibleWasRunning = true;
      pollCount += 1;
      if (pollCount % 3 === 0) loadFigures();
      bibleTimer = setTimeout(loadBible, POLL_MS);
    } else {
      progress.hidden = true;
      start.hidden = false;
      stop.hidden = true;
      start.disabled = ch.total === 0;
      if (!ch.total) {
        state.textContent = "Noch kein Manuskript importiert. Zuerst unter „Stellen suchen“ den Export einlesen.";
      } else {
        const why = [[ch.unread, "noch nie gelesen"], [ch.outdated, "veraltet, weil Kapitel oder Leseanweisung geändert"],
                     [ch.errors, "mit Fehler (siehe unten)"]].filter(([n]) => n).map(([n, t]) => `${de(n)} ${t}`);
        const open = b.to_read ? `. Noch zu lesen: ${why.join(", ")}` : ", alle aktuell";
        let text = `${de(ch.current)} von ${de(ch.total)} Kapiteln gelesen${open}.`;
        if (ch.current) {
          const avg = ch.duration_ms >= 1000 * ch.current ? `, im Schnitt ${de(Math.round(ch.duration_ms / 1000 / ch.current))} s je Kapitel` : "";
          text += ` Bisher ${de(ch.dropped)} Angaben ohne Beleg verworfen${avg}.`;
        }
        if (job.finished_at) {
          const world = job.focus ? "" : `, ${de(job.places)} zu Orten, ${de(job.events)} Ereignisse, ${de(job.facts)} Merkmale`;
          text += ` Letzter Lauf${job.focus ? ` (gezielt für ${job.focus})` : ""}: ${de(job.done)} Kapitel gelesen, dabei ${de(job.figures)} Angaben zu Figuren, ` +
            `${de(job.relations)} zu Beziehungen${world} übernommen, ${de(job.dropped)} ohne Beleg verworfen.`;
        }
        state.textContent = text;
      }
      if (bibleWasRunning) {
        bibleWasRunning = false;
        loadFigures();
        fillPersonList();
        loadContradictions();
        if (selectedFigure) showFigure(selectedFigure, false);
      }
    }
    const errors = job.running ? job.errors
      : b.chapter_errors.map((e) => `Kapitel ${e.ordinal} „${e.title}“: ${e.error}`);
    fillList($("bible-errors"), errors);
  } catch (e) {
    warn(state, `Stand nicht lesbar: ${e.message}`);
  }
}

async function startReading() {
  const value = $("bible-chapter").value;
  const person = $("bible-person").value.trim();
  const params = new URLSearchParams();
  if (person) {
    params.set("name", person);
    if (value && value !== "all") params.set("chapter_id", value);
  } else if (value === "all") {
    if (!confirm("Alle Kapitel neu lesen lassen? Das dauert je Kapitel etwa eine halbe Minute. " +
                 "Bestätigte und verworfene Angaben bleiben erhalten.")) return;
    params.set("everything", "true");
  } else if (value) {
    params.set("chapter_id", value);
  }
  try {
    await sendJson(`api/bible/run?${params}`, "POST");
  } catch (e) {
    warn($("bible-state"), e.message);
    return;
  }
  pollCount = 0;
  bibleWasRunning = true;  // auch ein sehr kurzer Lauf soll danach die Liste auffrischen
  loadBible();
}

function figureItem(f) {
  const li = document.createElement("li");
  const b = el("button", null, "figure-btn");
  b.type = "button";
  b.setAttribute("aria-pressed", String(f.id === selectedFigure));
  b.dataset.id = String(f.id);
  const where = f.chapters ? `${de(f.chapters)} Kap., ab Kap. ${f.first_chapter}` : "ohne eigenen Beleg";
  const top = el("span", null, "figure-top");
  top.append(el("span", f.name, "figure-name"));
  if (f.status !== "proposed") top.append(badge(f.status));
  b.append(top);
  if (f.role) b.append(el("span", ROLE_LABEL[f.role], `role-tag role-${f.role}`));
  b.append(el("span", where, "figure-meta"));
  if (f.aliases.length) b.append(el("span", `auch: ${f.aliases.join(", ")}`, "figure-meta"));
  b.addEventListener("click", () => showFigure(f.id));
  li.append(b);
  return li;
}

function currentFigureFilter() {
  return document.querySelector('input[name="figure-status"]:checked')?.value || "open";
}

async function loadFigures() {
  const list = $("figure-list");
  const summary = $("figures-summary");
  const status = currentFigureFilter();
  const chapterSelect = $("figure-chapter");
  const role = $("figure-role").value;
  const sort = $("figure-sort").value;
  const params = new URLSearchParams({ status, sort });
  if (chapterSelect.value) params.set("chapter_id", chapterSelect.value);
  if (role) params.set("role", role);
  const inChapter = chapterSelect.value ? ` in ${chapterSelect.selectedOptions[0].textContent}` : "";
  const order = { frequency: "häufige zuerst", role: "nach Rolle", name: "nach Name" }[sort];
  const token = ++figuresToken;
  try {
    const figs = await getJson(`api/figures?${params}`);
    if (token !== figuresToken) return;
    summary.className = "summary";
    summary.textContent = figs.length ? `${countWord(figs.length, ...ROLE_WORDS[role])}${inChapter}, ${order}`
      : status === "open" && !inChapter && !role ? "Noch keine Figuren. Lass die Kapitel oben lesen."
      : "Keine Figuren in dieser Auswahl.";
    list.replaceChildren(...figs.map(figureItem));
  } catch (e) {
    warn(summary, `Figuren nicht lesbar: ${e.message}`);
  }
}

function markSelected() {
  for (const b of document.querySelectorAll("#figure-list .figure-btn")) {
    b.setAttribute("aria-pressed", String(Number(b.dataset.id) === selectedFigure));
  }
}

function evidenceList(items) {
  const ol = el("ol", null, "evidence");
  for (const e of items) {
    const li = document.createElement("li");
    const time = e.time ? ` · ${TIME_LABEL[e.time] || e.time}` : "";
    const where = el("p", `Kapitel ${e.chapter_ordinal} · ${e.chapter_title} · Absatz ${e.paragraph}${time}`, "where");
    const link = el("a", "im Text zeigen");
    link.href = `?${new URLSearchParams({ q: e.quote, mode: "exact", sort: "book" })}#suche`;
    where.append(" · ", link);
    li.append(where, el("blockquote", e.quote, "text"));
    if (e.note) li.append(el("p", e.note, "note"));
    ol.append(li);
  }
  return ol;
}

function actionButton(label, onClick, secondary = true) {
  const b = el("button", label, secondary ? "btn secondary small" : "btn small");
  b.type = "button";
  b.addEventListener("click", onClick);
  return b;
}

async function showFigure(id, scroll = true) {
  selectedFigure = id;
  markSelected();
  const box = $("figure-detail");
  box.hidden = false;
  const token = ++renderToken;
  try {
    const f = await getJson(`api/figures/${id}`);
    if (token !== renderToken) return;  // inzwischen andere Figur gewählt
    await renderFigure(f);
    if (scroll) box.scrollIntoView({ block: "start", behavior: "smooth" });
  } catch (e) {
    box.replaceChildren(el("p", `Figur nicht lesbar: ${e.message}`, "warn"));
  }
}

async function figureAction(request, msg) {
  try {
    const f = await request();
    if (f && f.id) {
      selectedFigure = f.id;
      await renderFigure(f);
    }
    loadFigures();
    loadBible();
  } catch (e) {
    warn(msg, e.message);
  }
}

// Auswahl-Einträge für Figuren. Gleiche Namen („der Händler“ aus zwei Kapiteln) bekommen das Kapitel dazu.
function figureLabel(fig, all) {
  const twins = all.filter((o) => o.name === fig.name).length > 1;
  return twins && fig.first_chapter ? `${fig.name} (ab Kap. ${fig.first_chapter})` : fig.name;
}

function figureOptions(list, selectedId) {
  return list.map((o) => {
    const opt = el("option", figureLabel(o, list));
    opt.value = String(o.id);
    if (o.id === selectedId) opt.selected = true;
    return opt;
  });
}

// Formular zum Korrigieren einer Beziehung: Von, Art, Zu. Speichern bestätigt sie zugleich.
function relationEditor(r, f, choices, msg, close) {
  const form = el("form", null, "inline-form relation-edit");
  const fromId = r.direction === "out" ? f.id : r.other.id;
  const toId = r.direction === "out" ? r.other.id : f.id;
  const mk = (label, node, suffix) => {
    node.id = `rel-${r.id}-${suffix}`;
    const l = el("label", label);
    l.htmlFor = node.id;
    return [l, node];
  };
  const from = el("select", null, "field");
  from.append(...figureOptions(choices, fromId));
  const kind = el("input", null, "field kind");
  kind.value = r.kind;
  kind.required = true;
  kind.maxLength = 100;
  const to = el("select", null, "field");
  to.append(...figureOptions(choices, toId));
  const save = el("button", "Speichern und bestätigen", "btn small");
  save.type = "submit";
  const cancel = actionButton("Abbrechen", close);
  form.append(...mk("Von", from, "von"), ...mk("ist", kind, "art"), ...mk("von/zu", to, "zu"), save, cancel);
  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    if (from.value === to.value) {
      warn(msg, "Eine Beziehung braucht zwei verschiedene Figuren.");
      return;
    }
    figureAction(async () => {
      await sendJson(`api/relations/${r.id}`, "PATCH",
        { from_id: Number(from.value), to_id: Number(to.value), kind: kind.value.trim() });
      return getJson(`api/figures/${f.id}`);
    }, msg);
  });
  return form;
}

// Kapitel für Auswahllisten, einmal geladen
let chapterList = null;
async function chapters() {
  if (!chapterList) chapterList = await getJson("api/chapters");
  return chapterList;
}

// Formular: Zeit der Beziehung in einem Kapitel festlegen. „wie gelesen“ hebt die Festlegung auf.
async function timeEditor(r, f, msg, close) {
  const form = el("form", null, "inline-form relation-edit");
  const chapter = el("select", null, "field");
  chapter.id = `time-${r.id}-kapitel`;
  let list = [];
  try { list = await chapters(); } catch (e) { /* leer */ }
  const first = r.timeline[0]?.chapter_id;
  chapter.append(...list.map((c) => {
    const o = el("option", `Kap. ${c.ordinal}: ${c.title}`);
    o.value = String(c.id);
    if (c.id === first) o.selected = true;
    return o;
  }));
  const time = el("select", null, "field");
  time.id = `time-${r.id}-zeit`;
  time.append(...[["", "wie gelesen (Modell)"], ...Object.entries(TIME_LABEL)].map(([v, t]) => {
    const o = el("option", t);
    o.value = v;
    return o;
  }));
  // Vorbelegung: was für das gewählte Kapitel gerade gilt
  const sync = () => {
    const fixed = r.timeline.find((t) => t.chapter_id === Number(chapter.value) && t.by === "autor");
    const read = r.timeline.find((t) => t.chapter_id === Number(chapter.value));
    time.value = fixed ? fixed.time : read ? read.time : "besteht";
  };
  chapter.addEventListener("change", sync);
  sync();
  const lc = el("label", "Kapitel");
  lc.htmlFor = chapter.id;
  const lt = el("label", "Zeit");
  lt.htmlFor = time.id;
  const save = el("button", "Festlegen", "btn small");
  save.type = "submit";
  form.append(lc, chapter, lt, time, save, actionButton("Abbrechen", close),
    el("span", "Festlegen bestätigt die Beziehung. Deine Festlegung gilt vor dem, was das Modell liest.", "hint small"));
  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    figureAction(async () => {
      await sendJson(`api/relations/${r.id}/times/${chapter.value}`, "PUT", { time: time.value || null });
      return getJson(`api/figures/${f.id}`);
    }, msg);
  });
  return form;
}

// Formular: Beziehung von Hand eintragen. Wahlweise mit Kapitel und Zeit; gilt sofort als bestätigt.
async function newRelationForm(f, choices, msg, close) {
  const form = el("form", null, "inline-form relation-edit");
  const field = (label, node, suffix) => {
    node.id = `neu-${f.id}-${suffix}`;
    const l = el("label", label);
    l.htmlFor = node.id;
    return [l, node];
  };
  const from = el("select", null, "field");
  from.append(...figureOptions(choices, f.id));
  const kind = el("input", null, "field kind");
  kind.required = true;
  kind.maxLength = 100;
  kind.placeholder = "z. B. Diener";
  const to = el("select", null, "field");
  to.append(...figureOptions(choices, choices.find((c) => c.id !== f.id)?.id));
  const chapter = el("select", null, "field");
  const none = el("option", "ohne Kapitel");
  none.value = "";
  chapter.append(none);
  try {
    chapter.append(...(await chapters()).map((c) => {
      const o = el("option", `Kap. ${c.ordinal}: ${c.title}`);
      o.value = String(c.id);
      return o;
    }));
  } catch (e) { /* nur „ohne Kapitel“ */ }
  const time = el("select", null, "field");
  time.append(...Object.entries(TIME_LABEL).map(([v, t]) => {
    const o = el("option", t);
    o.value = v;
    return o;
  }));
  const syncTime = () => { time.disabled = !chapter.value; };
  chapter.addEventListener("change", syncTime);
  syncTime();
  const save = el("button", "Eintragen", "btn small");
  save.type = "submit";
  form.append(...field("Von", from, "von"), ...field("ist", kind, "art"), ...field("von/zu", to, "zu"),
    ...field("Kapitel", chapter, "kapitel"), ...field("Zeit", time, "zeit"), save, actionButton("Abbrechen", close),
    el("span", "Von Hand eingetragene Beziehungen gelten als bestätigt und brauchen keinen Beleg.", "hint small"));
  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    if (from.value === to.value) {
      warn(msg, "Eine Beziehung braucht zwei verschiedene Figuren.");
      return;
    }
    const body = { from_id: Number(from.value), to_id: Number(to.value), kind: kind.value.trim() };
    if (chapter.value) Object.assign(body, { chapter_id: Number(chapter.value), time: time.value });
    figureAction(async () => {
      await sendJson("api/relations", "POST", body);
      return getJson(`api/figures/${f.id}`);
    }, msg);
  });
  return form;
}

// Aufteilen: falsch Zusammengeführtes lösen. Gewählte Namen, Kapitel-Belege und Beziehungen wandern in eine
// neue oder eine bestehende Figur.
function splitSection(f, others, msg) {
  const box = el("details", null, "tips split");
  box.append(el("summary", "Aufteilen (falsch Zusammengeführtes lösen)"));
  box.append(el("p", "Wähle, was nicht zu dieser Figur gehört. Es wandert in eine neue oder eine andere Figur. " +
    "Abgetrennte Namen ordnet auch späteres Lesen der neuen Figur zu.", "hint"));
  const form = el("form", null, "split-form");
  let n = 0;
  const group = (legend, items) => {
    const fs = el("fieldset", null, "split-group");
    fs.append(el("legend", legend));
    if (!items.length) fs.append(el("p", "keine", "muted"));
    for (const [value, label, kind] of items) {
      const id = `split-${f.id}-${n++}`;
      const box = el("input");
      box.type = "checkbox";
      box.id = id;
      box.value = String(value);
      box.dataset.kind = kind;
      const l = el("label", label);
      l.htmlFor = id;
      const row = el("div", null, "check-row");
      row.append(box, l);
      fs.append(row);
    }
    return fs;
  };
  const names = f.names.map((a) => [a.id, a.chapter_ordinal ? `${a.alias} (nur Kap. ${a.chapter_ordinal})` : a.alias, "alias"]);
  const byChapter = new Map();
  for (const e of f.evidence) {
    if (!byChapter.has(e.chapter_id)) byChapter.set(e.chapter_id, []);
    byChapter.get(e.chapter_id).push(e);
  }
  const chapters = [...byChapter.values()].map((list) => {
    const e = list[0];
    const quote = e.quote.length > 70 ? `${e.quote.slice(0, 70)} …` : e.quote;
    const count = list.length === 1 ? "1 Beleg" : `${list.length} Belege`;
    return [e.chapter_id, `Kap. ${e.chapter_ordinal} ${e.chapter_title} (${count}): „${quote}“`, "chapter"];
  });
  const relations = f.relations.map((r) => [r.id, r.direction === "out" ? `${f.name} → ${r.other.name}: ${r.kind}`
    : `${r.other.name} → ${f.name}: ${r.kind}`, "relation"]);
  form.append(group("Namen", names), group("Belege nach Kapitel", chapters), group("Beziehungen", relations));

  const target = el("fieldset", null, "split-group");
  target.append(el("legend", "Wohin"));
  const radio = (value, label, checked) => {
    const r = el("input");
    r.type = "radio";
    r.name = `split-target-${f.id}`;
    r.value = value;
    r.checked = checked;
    r.id = `split-${f.id}-ziel-${value}`;
    const l = el("label", label);
    l.htmlFor = r.id;
    return [r, l];
  };
  const [newRadio, newLabel] = radio("new", "neue Figur namens", true);
  const nameInput = el("input", null, "field");
  nameInput.maxLength = 200;
  nameInput.setAttribute("aria-label", "Name der neuen Figur");
  const [oldRadio, oldLabel] = radio("existing", "zu bestehender Figur", false);
  const select = el("select", null, "field");
  select.setAttribute("aria-label", "Bestehende Figur");
  select.append(...figureOptions(others));
  nameInput.addEventListener("focus", () => { newRadio.checked = true; });
  select.addEventListener("focus", () => { oldRadio.checked = true; });
  const r1 = el("div", null, "check-row");
  r1.append(newRadio, newLabel, nameInput);
  const r2 = el("div", null, "check-row");
  r2.append(oldRadio, oldLabel, select);
  target.append(r1, r2);
  const submit = el("button", "Abtrennen", "btn secondary small");
  submit.type = "submit";
  form.append(target, submit);

  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const chosen = (kind) => [...form.querySelectorAll(`input[type=checkbox][data-kind=${kind}]:checked`)]
      .map((c) => Number(c.value));
    const body = { alias_ids: chosen("alias"), chapter_ids: chosen("chapter"), relation_ids: chosen("relation") };
    if (!body.alias_ids.length && !body.chapter_ids.length && !body.relation_ids.length) {
      warn(msg, "Nichts ausgewählt: bitte Namen, Kapitel oder Beziehungen ankreuzen.");
      return;
    }
    let where;
    if (newRadio.checked) {
      body.name = nameInput.value.trim();
      if (!body.name) { warn(msg, "Bitte einen Namen für die neue Figur eingeben."); return; }
      where = `die neue Figur „${body.name}“`;
    } else {
      body.into = Number(select.value);
      where = `„${select.selectedOptions[0]?.textContent}“`;
    }
    const count = body.alias_ids.length + body.chapter_ids.length + body.relation_ids.length;
    if (!confirm(`${count} Auswahl(en) von „${f.name}“ nach ${where} verschieben?`)) return;
    try {
      const target = await sendJson(`api/figures/${f.id}/split`, "POST", body);
      selectedFigure = target.id;
      await renderFigure(target, `Von „${f.name}“ abgetrennt. „${f.name}“ findest du weiter in der Liste.`);
      loadFigures();
      fillPersonList();
    } catch (e) {
      warn(msg, e.message);
    }
  });
  box.append(form);
  return box;
}

// Zählt Darstellungen der Detailansicht: Kommt eine ältere Antwort erst nach einer neueren an, wird sie verworfen
let renderToken = 0;

async function renderFigure(f, notice) {
  const token = ++renderToken;
  const box = $("figure-detail");
  const msg = el("p", notice || null, "summary");
  msg.setAttribute("aria-live", "polite");

  const head = el("div", null, "figure-head");
  head.append(el("h2", f.name), badge(f.status));
  const parts = [head];
  if (f.aliases.length) parts.push(el("p", `Auch genannt: ${f.aliases.join(", ")}`, "muted"));
  if (f.description) parts.push(el("p", f.description, "description"));

  const patch = (body) => () => figureAction(() => sendJson(`api/figures/${f.id}`, "PATCH", body), msg);
  const decide = el("div", null, "actions");
  if (f.status !== "confirmed") decide.append(actionButton("Bestätigen", patch({ status: "confirmed" }), false));
  if (f.status !== "rejected") decide.append(actionButton("Verwerfen", patch({ status: "rejected" })));
  if (f.status !== "proposed") decide.append(actionButton("Wieder als Vorschlag", patch({ status: "proposed" })));
  decide.append(actionButton("Beziehungen suchen lassen", async () => {
    try {
      const job = await sendJson(`api/bible/run?figure_id=${f.id}`, "POST");
      msg.className = "summary";
      msg.textContent = `Gezielter Durchgang für ${f.name} läuft: ${de(job.total)} Kapitel. Fortschritt oben unter „Lesen lassen“.`;
      pollCount = 0;
      bibleWasRunning = true;
      loadBible();
    } catch (e) {
      warn(msg, e.message);
    }
  }));
  const roleRow = el("div", null, "inline-form role-row");
  const roleSelect = el("select", null, "field");
  roleSelect.id = `role-${f.id}`;
  for (const [value, label] of [["keine", "nicht eingeordnet"], ["haupt", "Hauptcharakter"], ["neben", "Nebencharakter"],
                                ["sonstige", "Sonstige"]]) {
    const o = el("option", label);
    o.value = value;
    if ((f.role || "keine") === value) o.selected = true;
    roleSelect.append(o);
  }
  const roleLabel = el("label", "Rolle");
  roleLabel.htmlFor = roleSelect.id;
  roleSelect.addEventListener("change", () => patch({ role: roleSelect.value })());
  roleRow.append(roleLabel, roleSelect);
  parts.push(decide, roleRow, msg);

  // Umbenennen und Zusammenführen: eingeklappt, damit die Entscheidung im Vordergrund steht
  const edit = el("details", null, "tips");
  edit.append(el("summary", "Umbenennen oder zusammenführen"));
  const rename = el("form", null, "inline-form");
  const nameInput = el("input", null, "field");
  nameInput.value = f.name;
  nameInput.id = `rename-${f.id}`;
  const nameLabel = el("label", "Name");
  nameLabel.htmlFor = nameInput.id;
  const renameBtn = el("button", "Umbenennen", "btn secondary small");
  renameBtn.type = "submit";
  rename.append(nameLabel, nameInput, renameBtn);
  rename.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const name = nameInput.value.trim();
    if (name && name !== f.name) patch({ name })();
  });

  const merge = el("form", null, "inline-form");
  const select = el("select", null, "field");
  select.id = `merge-${f.id}`;
  const mergeLabel = el("label", "Dieselbe Figur wie");
  mergeLabel.htmlFor = select.id;
  const mergeBtn = el("button", "Zusammenführen", "btn secondary small");
  mergeBtn.type = "submit";
  merge.append(mergeLabel, select, mergeBtn);
  let choices = [];
  try {
    choices = await getJson("api/figures?status=open");
  } catch (e) { /* Auswahl bleibt leer */ }
  // Figuren, die nicht „offen“ sind (verworfen), trotzdem wählbar halten, wenn sie hier vorkommen
  const known = new Set(choices.map((c) => c.id));
  for (const extra of [f, ...f.relations.map((r) => r.other)]) {
    if (!known.has(extra.id)) { choices.push({ ...extra, first_chapter: null }); known.add(extra.id); }
  }
  choices.sort((a, b) => a.name.localeCompare(b.name, "de") || (a.first_chapter ?? 0) - (b.first_chapter ?? 0));
  const others = choices.filter((o) => o.id !== f.id);
  select.append(...figureOptions(others));
  mergeBtn.disabled = others.length === 0;
  merge.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const target = select.selectedOptions[0];
    if (!target) return;
    if (!confirm(`„${f.name}“ mit „${target.textContent}“ zusammenführen? Namen, Belege und Beziehungen ` +
                 `wandern zu „${target.textContent}“, dieser Eintrag verschwindet.`)) return;
    figureAction(() => sendJson(`api/figures/${f.id}/merge`, "POST", { into: Number(target.value) }), msg);
  });
  edit.append(rename, el("p", "Zusammenführen: Namen, Belege und Beziehungen wandern zur gewählten Figur.", "hint"),
    merge);
  parts.push(edit);
  parts.push(splitSection(f, others, msg));

  parts.push(el("h3", `Beziehungen (${de(f.relations.length)})`));
  if (!f.relations.length) parts.push(el("p", "Keine.", "muted"));
  const rels = el("ul", null, "relations");
  for (const r of f.relations) {
    const li = document.createElement("li");
    const line = el("p", null, "relation-line");
    const other = el("button", r.other.name, "link-btn");
    other.type = "button";
    other.addEventListener("click", () => showFigure(r.other.id));
    const kind = el("strong", r.kind);
    if (r.direction === "out") line.append(`${f.name} → `, other, ": ", kind);
    else line.append(other, ` → ${f.name}: `, kind);
    line.append(" ", badge(r.status));
    if (r.origin === "autor") line.append(" ", el("span", "von Hand", "muted small-text"));
    const course = el("p", r.timeline.map((t) =>
      `Kap. ${t.chapter_ordinal} ${TIME_LABEL[t.time] || t.time}${t.by === "autor" ? " (festgelegt)" : ""}`).join(" · "),
      "timeline");
    course.title = "Verlauf: wie die Beziehung in den Kapiteln steht";
    const act = el("span", null, "relation-actions");
    const setRel = (status) => () => figureAction(async () => {
      await sendJson(`api/relations/${r.id}`, "PATCH", { status });
      return getJson(`api/figures/${f.id}`);
    }, msg);
    if (r.status !== "confirmed") act.append(actionButton("Bestätigen", setRel("confirmed")));
    if (r.status !== "rejected") act.append(actionButton("Verwerfen", setRel("rejected")));
    if (r.status !== "proposed") act.append(actionButton("Wieder als Vorschlag", setRel("proposed")));
    const editBtn = actionButton("Ändern", () => {
      const form = relationEditor(r, f, choices, msg, () => { form.remove(); editBtn.hidden = false; });
      editBtn.hidden = true;
      act.after(form);
      form.querySelector("select").focus();
    });
    act.append(editBtn);
    const timeBtn = actionButton("Zeit festlegen", async () => {
      const form = await timeEditor(r, f, msg, () => { form.remove(); timeBtn.hidden = false; });
      timeBtn.hidden = true;
      act.after(form);
      form.querySelector("select").focus();
    });
    act.append(timeBtn);
    li.append(line);
    if (r.timeline.length) li.append(course);
    li.append(act);
    if (r.evidence.length) {
      const ev = el("details", null, "tips");
      ev.append(el("summary", `Belege (${de(r.evidence.length)})`), evidenceList(r.evidence));
      li.append(ev);
    }
    rels.append(li);
  }
  parts.push(rels);
  const addBtn = actionButton("Beziehung eintragen", async () => {
    const form = await newRelationForm(f, choices, msg, () => { form.remove(); addBtn.hidden = false; });
    addBtn.hidden = true;
    addBtn.after(form);
    form.querySelector("input").focus();
  });
  parts.push(addBtn);

  parts.push(...figureWorldParts(f, msg));

  parts.push(el("h3", `Belege (${de(f.evidence.length)})`));
  parts.push(f.evidence.length ? evidenceList(f.evidence)
    : el("p", "Keine eigenen Belege (mehr). Die Figur bleibt, weil du über sie entschieden hast oder eine Beziehung auf sie verweist.", "muted"));
  if (token !== renderToken) return;
  box.replaceChildren(...parts);
}

function setupFigures() {
  $("bible-start").addEventListener("click", startReading);
  $("bible-stop").addEventListener("click", async () => {
    try { await sendJson("api/bible/stop", "POST"); } catch (e) { /* Stand zeigt es */ }
    loadBible();
  });
  $("figure-filter").addEventListener("change", loadFigures);
  $("figure-chapter").addEventListener("change", loadFigures);
  $("figure-role").addEventListener("change", loadFigures);
  $("figure-sort").addEventListener("change", loadFigures);
}

async function fillChapterFilter() {
  const select = $("figure-chapter");
  if (select.options.length > 1) return;
  try {
    select.append(...(await chapters()).map((c) => {
      const o = el("option", `Kap. ${c.ordinal}: ${c.title}`);
      o.value = String(c.id);
      return o;
    }));
  } catch (e) { /* Filter bleibt bei „alle Kapitel“ */ }
}

// Namen bekannter Figuren als Vorschläge für das Feld „nur für Person“
async function fillPersonList() {
  try {
    const figs = await getJson("api/figures?status=open");
    const names = [...new Set(figs.map((f) => f.name))].sort((a, b) => a.localeCompare(b, "de"));
    $("figure-names").replaceChildren(...names.map((n) => {
      const o = document.createElement("option");
      o.value = n;
      return o;
    }));
  } catch (e) { /* ohne Vorschläge */ }
}

function openFigures() {
  fillChapterOptions();
  fillPersonList();
  fillChapterFilter();
  loadBible();
  loadFigures();
  loadContradictions();
}

// --- Orte, Ereignisse, Merkmale und Widersprüche (Story-Bibel Teil 2) --------------------------

let selectedPlace = null;
let placeToken = 0;
let eventsToken = 0;  // schnelle Filterwechsel: nur die Antwort auf die letzte Anfrage zeigen
let placesToken = 0;
const countWord = (n, one, many) => `${de(n)} ${n === 1 ? one : many}`;

function openFigureFrom(id) {
  location.hash = "#figuren";
  showFigure(id);
}

function statusButtons(status, set) {
  const out = [];
  if (status !== "confirmed") out.push(actionButton("Bestätigen", () => set("confirmed")));
  if (status !== "rejected") out.push(actionButton("Verwerfen", () => set("rejected")));
  if (status !== "proposed") out.push(actionButton("Wieder als Vorschlag", () => set("proposed")));
  return out;
}

function beleg(label, items) {
  const d = el("details", null, "tips");
  d.append(el("summary", `${label} (${de(items.length)})`), evidenceList(items));
  return d;
}

// Nach einer Entscheidung: alles auffrischen, was davon abhängt
function worldChanged() {
  loadContradictions();
  loadBible();
  if (location.hash === "#figuren" && selectedFigure) showFigure(selectedFigure, false);
  if (location.hash === "#orte") { loadPlaces(); if (selectedPlace) showPlace(selectedPlace, false); }
  if (location.hash === "#ereignisse") loadEvents();
}

async function worldAction(request, msg) {
  try {
    await request();
    worldChanged();
  } catch (e) {
    warn(msg, e.message);
  }
}

// Eine Warnung: Figur, Merkmal, die Werte mit Belegen, Entscheidung
function contradictionItem(c, showName = true) {
  const li = el("li", null, "contradiction");
  const msg = el("p", null, "summary");
  const head = el("p", null, "contradiction-head");
  if (showName) {
    const who = el("button", c.figure_name, "link-btn");
    who.type = "button";
    who.addEventListener("click", () => openFigureFrom(c.figure_id));
    head.append(who, ": ");
  }
  head.append(el("strong", c.attribute), ` hat ${de(c.values.length)} Werte, die nicht zueinander passen`);
  const values = el("ul", null, "contradiction-values");
  for (const v of c.values) {
    const item = document.createElement("li");
    const line = el("p", null, "relation-line");
    line.append(el("strong", v.value), " ", badge(v.status));
    const right = actionButton("Das stimmt", () => worldAction(
      () => sendJson(`api/facts/${v.fact_id}/correct`, "POST"), msg));
    right.title = "Diesen Wert bestätigen, die anderen verwerfen";
    line.append(" ", right);
    item.append(line);
    if (v.evidence.length) item.append(evidenceList(v.evidence));
    values.append(item);
  }
  const ok = actionButton("Kein Widerspruch", () => worldAction(
    () => sendJson("api/contradictions/ok", "POST", { figure_id: c.figure_id, attribute: c.attribute }), msg));
  ok.title = "Die Werte passen zusammen. Die Warnung kommt wieder, wenn ein neuer Wert dazukommt.";
  const act = el("div", null, "actions");
  act.append(ok);
  li.append(head, values, act, msg);
  return li;
}

async function loadContradictions() {
  const box = $("contradictions");
  try {
    const items = await getJson("api/contradictions");
    box.hidden = items.length === 0;
    $("contradictions-title").textContent = `Mögliche Widersprüche (${de(items.length)})`;
    $("contradiction-list").replaceChildren(...items.map((c) => contradictionItem(c)));
  } catch (e) {
    box.hidden = false;
    $("contradiction-list").replaceChildren(el("li", `Widersprüche nicht lesbar: ${e.message}`, "warn"));
  }
}

// Merkmale und Ereignisse in der Ansicht einer Figur
function figureWorldParts(f, msg) {
  const parts = [];
  parts.push(el("h3", `Merkmale (${de(f.facts.length)})`));
  if (f.contradictions.length) {
    const ul = el("ul", null, "contradiction-list");
    ul.append(...f.contradictions.map((c) => contradictionItem(c, false)));
    parts.push(ul);
  }
  if (!f.facts.length) parts.push(el("p", "Keine. Merkmale kommen aus dem zweiten Lesedurchgang.", "muted"));
  const list = el("ul", null, "relations");
  for (const x of f.facts) {
    const li = document.createElement("li");
    const line = el("p", null, "relation-line");
    line.append(`${x.attribute}: `, el("strong", x.value), " ", badge(x.status));
    if (x.first_chapter) line.append(" ", el("span", `ab Kap. ${x.first_chapter}`, "muted small-text"));
    if (x.changeable) line.append(" ", el("span", "darf sich ändern", "muted small-text"));
    const act = el("span", null, "relation-actions");
    act.append(...statusButtons(x.status, (status) => worldAction(
      () => sendJson(`api/facts/${x.id}`, "PATCH", { status }), msg)));
    li.append(line, act);
    if (x.evidence.length) li.append(beleg("Belege", x.evidence));
    list.append(li);
  }
  parts.push(list);
  parts.push(el("h3", `Ereignisse (${de(f.events.length)})`));
  if (!f.events.length) parts.push(el("p", "Keine.", "muted"));
  else {
    const ol = el("ol", null, "event-list compact");
    ol.append(...f.events.map((e) => eventItem(e, { compact: true, hideFigure: f.id })));
    parts.push(ol);
  }
  return parts;
}

// --- Ereignisse ---

function eventItem(e, { compact = false, hideFigure = null } = {}) {
  const li = el("li", null, `event ${e.status}`);
  const msg = el("p", null, "summary");
  const where = el("p", `Kap. ${e.chapter_ordinal} · ${e.chapter_title} · Absatz ${e.paragraph}`, "where");
  const link = el("a", "im Text zeigen");
  link.href = `?${new URLSearchParams({ q: e.quote, mode: "exact", sort: "book" })}#suche`;
  where.append(" · ", link);
  const what = el("p", null, "event-summary");
  what.append(el("strong", e.summary));
  if (e.status !== "proposed") what.append(" ", badge(e.status));
  const meta = el("p", null, "event-meta");
  const bits = [];
  if (e.story_time) bits.push(["Zeit: ", e.story_time]);
  if (e.place_name) bits.push(["Ort: ", e.place_name]);
  for (const [label, value] of bits) {
    if (meta.childNodes.length) meta.append(" · ");
    meta.append(label, value);
  }
  const people = e.figures.filter((p) => p.id !== hideFigure);
  if (people.length || e.others.length) {
    if (meta.childNodes.length) meta.append(" · ");
    meta.append("Beteiligt: ");
    people.forEach((p, i) => {
      if (i) meta.append(", ");
      const b = el("button", p.name, "link-btn");
      b.type = "button";
      b.addEventListener("click", () => openFigureFrom(p.id));
      meta.append(b);
    });
    if (e.others.length) meta.append(people.length ? ", " : "", el("span", e.others.join(", "), "muted"));
  }
  li.append(where, what);
  if (meta.childNodes.length) li.append(meta);
  if (compact) return li;
  const quote = el("details", null, "tips");
  quote.append(el("summary", "Beleg"), el("blockquote", e.quote, "text"));
  const act = el("div", null, "actions");
  const set = (status) => worldAction(() => sendJson(`api/events/${e.id}`, "PATCH", { status }), msg);
  act.append(...statusButtons(e.status, set));
  const editBtn = actionButton("Ändern", () => {
    editBtn.hidden = true;
    const form = eventEditor(e, msg, () => { form.remove(); editBtn.hidden = false; });
    act.after(form);
    form.querySelector("input").focus();
  });
  act.append(editBtn);
  li.append(quote, act, msg);
  return li;
}

function eventEditor(e, msg, close) {
  const form = el("form", null, "inline-form event-edit");
  const field = (label, value, suffix, max) => {
    const input = el("input", null, "field");
    input.id = `event-${e.id}-${suffix}`;
    input.value = value;
    input.maxLength = max;
    const l = el("label", label);
    l.htmlFor = input.id;
    form.append(l, input);
    return input;
  };
  const summary = field("Was", e.summary, "summary", 1000);
  const time = field("Zeit", e.story_time, "time", 200);
  const save = el("button", "Speichern", "btn small");
  save.type = "submit";
  const cancel = actionButton("Abbrechen", close);
  form.append(save, cancel);
  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    worldAction(() => sendJson(`api/events/${e.id}`, "PATCH",
      { summary: summary.value, story_time: time.value }), msg);
  });
  return form;
}

async function fillEventFilters() {
  const start = $("event-start");
  if (start.options.length > 1) return;
  try {
    const list = await chapters();
    for (const select of [start, $("event-until")]) {
      select.append(...list.map((c) => {
        const o = el("option", `${c.ordinal}: ${c.title}`);
        o.value = String(c.ordinal);
        return o;
      }));
    }
    const figs = await getJson("api/figures?status=open");
    figs.sort((a, b) => a.name.localeCompare(b.name, "de"));
    $("event-figure").append(...figureOptions(figs));
  } catch (e) { /* Filter bleiben bei „alle“ */ }
}

async function loadEvents() {
  const summary = $("events-summary");
  const params = new URLSearchParams({
    status: document.querySelector('input[name="event-status"]:checked')?.value || "open" });
  for (const [key, id] of [["start", "event-start"], ["until", "event-until"], ["figure_id", "event-figure"]]) {
    if ($(id).value) params.set(key, $(id).value);
  }
  const token = ++eventsToken;
  try {
    const items = await getJson(`api/events?${params}`);
    if (token !== eventsToken) return;
    summary.className = "summary";
    summary.textContent = items.length ? `${countWord(items.length, "Ereignis", "Ereignisse")} in der Reihenfolge des Buchs`
      : "Keine Ereignisse in dieser Auswahl. Gelesen wird unter „Figuren“ mit „Lesen lassen“.";
    $("event-list").replaceChildren(...items.map((e) => eventItem(e)));
  } catch (e) {
    warn(summary, `Ereignisse nicht lesbar: ${e.message}`);
  }
}

// --- Orte ---

function placeItem(p) {
  const li = document.createElement("li");
  const b = el("button", null, "figure-btn");
  b.type = "button";
  b.setAttribute("aria-pressed", String(p.id === selectedPlace));
  b.dataset.id = String(p.id);
  const top = el("span", null, "figure-top");
  top.append(el("span", p.name, "figure-name"));
  if (p.status !== "proposed") top.append(badge(p.status));
  const where = p.chapters ? `${de(p.chapters)} Kap., ab Kap. ${p.first_chapter}` : "ohne Beleg";
  const events = p.events ? ` · ${countWord(p.events, "Ereignis", "Ereignisse")}` : "";
  b.append(top, el("span", where + events, "figure-meta"));
  if (p.aliases.length) b.append(el("span", `auch: ${p.aliases.join(", ")}`, "figure-meta"));
  b.addEventListener("click", () => showPlace(p.id));
  li.append(b);
  return li;
}

async function loadPlaces() {
  const summary = $("places-summary");
  const status = document.querySelector('input[name="place-status"]:checked')?.value || "open";
  const token = ++placesToken;
  try {
    const items = await getJson(`api/places?status=${status}`);
    if (token !== placesToken) return;
    summary.className = "summary";
    summary.textContent = items.length ? `${countWord(items.length, "Ort", "Orte")}, häufige zuerst`
      : status === "open" ? "Noch keine Orte. Gelesen wird unter „Figuren“ mit „Lesen lassen“."
      : "Keine Orte in dieser Auswahl.";
    $("place-list").replaceChildren(...items.map(placeItem));
  } catch (e) {
    warn(summary, `Orte nicht lesbar: ${e.message}`);
  }
}

async function showPlace(id, scroll = true) {
  selectedPlace = id;
  for (const b of document.querySelectorAll("#place-list .figure-btn")) {
    b.setAttribute("aria-pressed", String(Number(b.dataset.id) === id));
  }
  const box = $("place-detail");
  box.hidden = false;
  const token = ++placeToken;
  try {
    const p = await getJson(`api/places/${id}`);
    if (token !== placeToken) return;
    await renderPlace(p);
    if (scroll) box.scrollIntoView({ block: "start", behavior: "smooth" });
  } catch (e) {
    box.replaceChildren(el("p", `Ort nicht lesbar: ${e.message}`, "warn"));
  }
}

async function placeAction(request, msg) {
  try {
    const p = await request();
    selectedPlace = p.id;
    await renderPlace(p);
    loadPlaces();
  } catch (e) {
    warn(msg, e.message);
  }
}

async function renderPlace(p) {
  const token = placeToken;
  const msg = el("p", null, "summary");
  msg.setAttribute("aria-live", "polite");
  const head = el("div", null, "figure-head");
  head.append(el("h2", p.name), badge(p.status));
  const parts = [head];
  if (p.aliases.length) parts.push(el("p", `Auch genannt: ${p.aliases.join(", ")}`, "muted"));
  if (p.description) parts.push(el("p", p.description, "description"));
  const patch = (body) => placeAction(() => sendJson(`api/places/${p.id}`, "PATCH", body), msg);
  const decide = el("div", null, "actions");
  decide.append(...statusButtons(p.status, (status) => patch({ status })));
  parts.push(decide, msg);

  const edit = el("details", null, "tips");
  edit.append(el("summary", "Umbenennen oder zusammenführen"));
  const rename = el("form", null, "inline-form");
  const nameInput = el("input", null, "field");
  nameInput.id = `place-rename-${p.id}`;
  nameInput.value = p.name;
  const nameLabel = el("label", "Name");
  nameLabel.htmlFor = nameInput.id;
  const renameBtn = el("button", "Umbenennen", "btn secondary small");
  renameBtn.type = "submit";
  rename.append(nameLabel, nameInput, renameBtn);
  rename.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const name = nameInput.value.trim();
    if (name && name !== p.name) patch({ name });
  });
  const merge = el("form", null, "inline-form");
  const select = el("select", null, "field");
  select.id = `place-merge-${p.id}`;
  const mergeLabel = el("label", "Derselbe Ort wie");
  mergeLabel.htmlFor = select.id;
  const mergeBtn = el("button", "Zusammenführen", "btn secondary small");
  mergeBtn.type = "submit";
  let others = [];
  try {
    others = (await getJson("api/places?status=open")).filter((o) => o.id !== p.id);
  } catch (e) { /* Auswahl bleibt leer */ }
  others.sort((a, b) => a.name.localeCompare(b.name, "de") || (a.first_chapter ?? 0) - (b.first_chapter ?? 0));
  select.append(...figureOptions(others));
  mergeBtn.disabled = others.length === 0;
  merge.append(mergeLabel, select, mergeBtn);
  merge.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const target = select.selectedOptions[0];
    if (!target) return;
    if (!confirm(`„${p.name}“ mit „${target.textContent}“ zusammenführen? Namen, Belege und Ereignisse ` +
                 `wandern zu „${target.textContent}“, dieser Eintrag verschwindet.`)) return;
    placeAction(() => sendJson(`api/places/${p.id}/merge`, "POST", { into: Number(target.value) }), msg);
  });
  edit.append(rename, merge);
  parts.push(edit);

  parts.push(el("h3", `Ereignisse hier (${de(p.events.length)})`));
  if (!p.events.length) parts.push(el("p", "Keine.", "muted"));
  else {
    const ol = el("ol", null, "event-list compact");
    ol.append(...p.events.map((e) => eventItem(e, { compact: true })));
    parts.push(ol);
  }
  parts.push(el("h3", `Belege (${de(p.evidence.length)})`));
  parts.push(p.evidence.length ? evidenceList(p.evidence)
    : el("p", "Keine eigenen Belege. Der Ort bleibt, weil du über ihn entschieden hast oder ein Ereignis dort spielt.", "muted"));
  if (token !== placeToken) return;
  $("place-detail").replaceChildren(...parts);
}

function setupWorld() {
  $("place-filter").addEventListener("change", loadPlaces);
  for (const id of ["event-start", "event-until", "event-figure", "event-filter"]) {
    $(id).addEventListener("change", loadEvents);
  }
}

function openPlaces() {
  loadPlaces();
  if (selectedPlace) showPlace(selectedPlace, false);
}

async function openEvents() {
  await fillEventFilters();
  loadEvents();
}

// --- Schreiben: Kapitelentwurf aus Vorgaben ------------------------------------------------------

let selectedDraft = null;
let draftTimer = null;
let draftWasRunning = false;
let draftToken = 0;
let draftEditing = false;  // während der Bearbeitung die Ansicht nicht neu zeichnen

const when = (iso) => new Date(iso).toLocaleString("de-DE", { dateStyle: "medium", timeStyle: "short" });

async function fillWriteAfter() {
  const select = $("write-after");
  if (select.options.length) return;
  try {
    const list = await chapters();
    select.append(...list.map((c) => {
      const o = el("option", `${c.ordinal}: ${c.title}`);
      o.value = String(c.ordinal);
      return o;
    }));
    if (list.length) select.value = String(list[list.length - 1].ordinal);
  } catch (e) { /* ohne Auswahl: nach dem letzten Kapitel */ }
}

function readBrief() {
  const after = $("write-after").value;
  return {
    brief: $("write-brief").value,
    title: $("write-title-input").value,
    style: $("write-style").value,
    length: document.querySelector('input[name="write-length"]:checked')?.value || "mittel",
    after: after ? Number(after) : null,
    styles: [...document.querySelectorAll('input[name="write-style"]:checked')].map((c) => Number(c.value)),
  };
}

function fillBrief(b) {
  $("write-brief").value = b.brief || "";
  $("write-title-input").value = b.title || "";
  $("write-style").value = b.style || "";
  const radio = document.querySelector(`input[name="write-length"][value="${b.length || "mittel"}"]`);
  if (radio) radio.checked = true;
  if (b.after != null && [...$("write-after").options].some((o) => o.value === String(b.after))) {
    $("write-after").value = String(b.after);
  }
  const chosen = new Set(b.styles || []);
  for (const c of document.querySelectorAll('input[name="write-style"]')) c.checked = chosen.has(Number(c.value));
  limitStyleChoices();
}

// Was das Modell liest, in Sätzen. info: ctx.info() vom Server (Vorschau oder gespeicherter Kontext)
function contextLines(info) {
  const lines = [];
  const figs = (info.figures || []).map((f) => f.name);
  if (figs.length || (info.places || []).length) {
    const what = [figs.length ? `Figuren ${figs.join(", ")}` : "", (info.places || []).length ? `Orte ${info.places.join(", ")}` : ""]
      .filter(Boolean).join("; ");
    lines.push(`Story-Bibel: ${what} (${de(info.bible_lines || 0)} Zeilen).`);
  } else {
    lines.push("Story-Bibel: keine Figur und kein Ort erkannt. Nenne Figuren mit ihrem Namen, wie er in der Story-Bibel steht.");
  }
  const sums = info.summaries || [];
  if (sums.length) {
    const stale = (info.summaries_stale || []).length ? `, davon ${de(info.summaries_stale.length)} veraltet` : "";
    lines.push(`Kapitelübersichten: Kapitel ${sums[0]}–${sums[sums.length - 1]}${stale}.`);
  } else {
    lines.push("Kapitelübersichten: keine. Unter „Kapitel“ lassen sie sich schreiben; ohne sie kennt das Modell die Handlung nur aus dem vorigen Kapitel.");
  }
  if ((info.summaries_missing || []).length && sums.length) {
    lines.push(`Ohne Übersicht: Kapitel ${info.summaries_missing.join(", ")}.`);
  }
  if ((info.styles || []).length) {
    lines.push(`Stilvorlagen: ${info.styles.map((t) => `${t.name} (${de(t.chars)} Zeichen)`).join(", ")}.`);
  }
  if ((info.styles_missing || []).length) {
    lines.push(`${de(info.styles_missing.length)} gewählte Stilvorlage(n) gibt es nicht mehr.`);
  }
  if (info.previous_paragraphs) {
    lines.push(`Ende von Kapitel ${info.after} „${info.after_title}“ im Originaltext: ${de(info.previous_paragraphs)} Absätze` +
      `${info.previous_cut ? " (der Anfang passt nicht mehr hinein)" : ", das ganze Kapitel"}.`);
  }
  return lines;
}

async function previewContext() {
  const box = $("write-preview");
  box.hidden = false;
  box.replaceChildren(el("p", "Kontext wird zusammengestellt …", "summary"));
  try {
    const info = await sendJson("api/drafts/preview", "POST", readBrief());
    const parts = [el("p", "Das Modell liest:", "summary")];
    const ul = el("ul", null, "context-list");
    ul.append(...contextLines(info).map((t) => el("li", t)));
    parts.push(ul);
    parts.push(el("p", `Zusammen rund ${de(info.prompt_chars)} Zeichen (etwa ${de(Math.round(info.prompt_chars / 4))} Tokens), ` +
      `Ziel etwa ${de(info.target_words)} Wörter.`, "hint small-text"));
    if (info.bible.length) {
      const d = el("details", null, "tips");
      d.append(el("summary", "Story-Bibel, wie das Modell sie liest"), el("pre", info.bible.join("\n"), "bible-lines"));
      parts.push(d);
    }
    box.replaceChildren(...parts);
  } catch (e) {
    box.replaceChildren(el("p", e.message, "warn"));
  }
}

async function startDraft(ev) {
  ev?.preventDefault();
  try {
    const d = await sendJson("api/drafts", "POST", readBrief());
    selectedDraft = d.id;
    draftWasRunning = true;
    loadDrafts();
  } catch (e) {
    warn($("write-state"), e.message);
  }
}

function draftBadge(d) {
  if (d.status === "running") return el("span", "entsteht", "badge");
  if (d.status === "error") return el("span", "Fehler", "badge summary-error");
  if (d.truncated) return el("span", "abgeschnitten", "badge summary-check");
  if (d.edited) return el("span", "bearbeitet", "badge confirmed");
  return null;
}

function draftItem(d) {
  const li = document.createElement("li");
  const b = el("button", null, "figure-btn");
  b.type = "button";
  b.dataset.id = String(d.id);
  b.setAttribute("aria-pressed", String(d.id === selectedDraft));
  const top = el("span", null, "figure-top");
  top.append(el("span", d.title || (d.status === "running" ? "Entwurf entsteht …" : "ohne Titel"), "figure-name"));
  const badge = draftBadge(d);
  if (badge) top.append(badge);
  const size = d.status === "ok" ? ` · ${de(d.words)} Wörter` : "";
  b.append(top, el("span", `nach Kap. ${d.after ?? "–"}${size}`, "figure-meta"), el("span", when(d.created_at), "figure-meta"));
  b.addEventListener("click", () => showDraft(d.id));
  li.append(b);
  return li;
}

async function loadDrafts() {
  clearTimeout(draftTimer);
  const state = $("write-state");
  try {
    const res = await getJson("api/drafts");
    const job = res.job;
    $("write-start").disabled = job.running;
    if (job.running) {
      const secs = Math.max(0, Math.round(Date.now() / 1000 - job.started_at));
      state.className = "summary";
      state.textContent = `Der Entwurf entsteht seit ${de(secs)} s. Je nach Länge dauert das einige Minuten; du kannst die Seite verlassen.`;
      draftWasRunning = true;
      draftTimer = setTimeout(loadDrafts, POLL_MS);
    } else {
      state.textContent = "";
      if (draftWasRunning) {
        draftWasRunning = false;
        if (selectedDraft) showDraft(selectedDraft, false);
      }
    }
    if (!res.drafts.length) {
      $("draft-list").replaceChildren(el("li", "Noch keine Entwürfe.", "muted"));
    } else {
      $("draft-list").replaceChildren(...res.drafts.map(draftItem));
    }
  } catch (e) {
    warn(state, `Entwürfe nicht lesbar: ${e.message}`);
  }
}

async function showDraft(id, scroll = true) {
  if (draftEditing && id === selectedDraft) return;
  draftEditing = false;
  selectedDraft = id;
  for (const b of document.querySelectorAll("#draft-list .figure-btn")) {
    b.setAttribute("aria-pressed", String(Number(b.dataset.id) === id));
  }
  const box = $("draft-detail");
  box.hidden = false;
  const token = ++draftToken;
  try {
    const d = await getJson(`api/drafts/${id}`);
    if (token !== draftToken) return;
    renderDraft(d);
    if (scroll) box.scrollIntoView({ block: "start", behavior: "smooth" });
  } catch (e) {
    box.replaceChildren(el("p", `Entwurf nicht lesbar: ${e.message}`, "warn"));
  }
}

// Text im Exportformat als Absätze zeigen: erste Zeile Titel, *** Szenenwechsel
function draftBody(text) {
  const body = el("div", null, "draft-text");
  for (const line of text.split("\n").slice(1)) {
    if (!line.trim()) continue;
    body.append(line.trim() === "***" ? el("p", "* * *", "scene-break") : el("p", line));
  }
  return body;
}

async function copyText(text, msg) {
  try {
    await navigator.clipboard.writeText(text);
  } catch (e) {  // ohne sicheren Ursprung (http im Netz) gibt es die Zwischenablage-API nicht
    const area = el("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.className = "visually-hidden";
    document.body.append(area);
    area.select();
    const ok = document.execCommand("copy");
    area.remove();
    if (!ok) { warn(msg, "Kopieren ging nicht; bitte „Bearbeiten“ öffnen und den Text von Hand markieren."); return; }
  }
  msg.className = "summary";
  msg.textContent = "In die Zwischenablage kopiert.";
}

function saveFile(d) {
  const name = `entwurf-${d.id}-${(d.title || "ohne-titel").toLowerCase().replace(/[^a-z0-9äöüß]+/g, "-").replace(/^-|-$/g, "")}.txt`;
  const url = URL.createObjectURL(new Blob([d.text + "\n"], { type: "text/plain;charset=utf-8" }));
  const a = el("a");
  a.href = url;
  a.download = name;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function renderDraft(d) {
  const box = $("draft-detail");
  const msg = el("p", null, "summary");
  msg.setAttribute("aria-live", "polite");
  const head = el("div", null, "figure-head");
  head.append(el("h2", d.title || "ohne Titel"));
  const badge = draftBadge(d);
  if (badge) head.append(badge);
  const meta = [`nach Kapitel ${d.after ?? "–"}`, when(d.created_at)];
  if (d.status === "ok") meta.push(`${de(d.words)} von etwa ${de(d.target_words)} Wörtern`);
  if (d.duration_ms) meta.push(`${de(Math.round(d.duration_ms / 1000))} s`);
  const parts = [head, el("p", meta.join(" · "), "muted")];
  if (d.status === "error") parts.push(el("p", `Fehler: ${d.error}`, "warn"));
  if (d.truncated) parts.push(el("p", "Das Modell hat die Längengrenze erreicht; der Entwurf hört mitten drin auf.", "warn"));
  if ((d.context?.copied || []).length) {
    const w = el("div", null, "warn copied");
    w.append(el("p", "Der Entwurf übernimmt wörtlich aus einer Stilvorlage:"));
    const ul = el("ul");
    ul.append(...d.context.copied.map((c) => el("li", `„${c}“`)));
    w.append(ul);
    parts.push(w);
  }

  const brief = el("details", null, "tips");
  brief.append(el("summary", "Vorgaben"));
  const dl = el("dl", null, "brief-list");
  for (const [label, value] of [["Titel", d.brief.title], ["Was geschehen soll", d.brief.brief], ["Stil und Hinweise", d.brief.style],
                                ["Länge", d.brief.length]]) {
    if (!value) continue;
    dl.append(el("dt", label), el("dd", value));
  }
  brief.append(dl);
  parts.push(brief);
  if (d.context && d.context.after !== undefined) {
    const c = el("details", null, "tips");
    const ul = el("ul", null, "context-list");
    ul.append(...contextLines(d.context).map((t) => el("li", t)));
    c.append(el("summary", "Was das Modell gelesen hat"), ul);
    parts.push(c);
  }

  const act = el("div", null, "actions");
  if (d.status === "ok") {
    act.append(actionButton("Kopieren", () => copyText(d.text, msg), false));
    act.append(actionButton("Als Datei speichern", () => saveFile(d)));
    act.append(actionButton("Bearbeiten", () => editDraft(d, body, act, msg)));
  }
  if (d.status !== "running") {
    act.append(actionButton("Noch eine Fassung", async () => {
      try {
        const n = await sendJson(`api/drafts/${d.id}/again`, "POST");
        selectedDraft = n.id;
        draftWasRunning = true;
        loadDrafts();
        msg.className = "summary";
        msg.textContent = "Eine weitere Fassung entsteht; sie erscheint oben in der Liste.";
      } catch (e) { warn(msg, e.message); }
    }));
    act.append(actionButton("Vorgaben übernehmen", () => {
      fillBrief(d.brief);
      $("write-brief").focus();
      $("write-form").scrollIntoView({ block: "start", behavior: "smooth" });
    }));
    act.append(actionButton("Löschen", async () => {
      if (!confirm(`Entwurf „${d.title || "ohne Titel"}“ löschen? Das lässt sich nicht rückgängig machen.`)) return;
      try {
        await sendJson(`api/drafts/${d.id}`, "DELETE");
        selectedDraft = null;
        box.hidden = true;
        box.replaceChildren();
        loadDrafts();
      } catch (e) { warn(msg, e.message); }
    }));
  }
  parts.push(act, msg);
  const body = d.status === "ok" ? draftBody(d.text) : el("p", d.status === "running" ? "Der Entwurf entsteht …" : "", "muted");
  parts.push(body);
  box.replaceChildren(...parts);
}

function editDraft(d, body, act, msg) {
  draftEditing = true;
  const form = el("form", null, "draft-edit");
  const area = el("textarea", null, "field write-area draft-area");
  area.id = `draft-${d.id}-text`;
  area.value = d.text;
  area.rows = 24;
  const label = el("label", "Entwurf (erste Zeile: Titel, je Absatz eine Zeile, Szenenwechsel ***)");
  label.htmlFor = area.id;
  const save = el("button", "Speichern", "btn small");
  save.type = "submit";
  const cancel = actionButton("Abbrechen", () => { draftEditing = false; renderDraft(d); });
  const row = el("div", null, "actions");
  row.append(save, cancel);
  form.append(label, area, row);
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      const saved = await sendJson(`api/drafts/${d.id}`, "PUT", { text: area.value });
      draftEditing = false;
      renderDraft(saved);
      loadDrafts();
    } catch (e) { warn(msg, e.message); }
  });
  act.hidden = true;
  body.replaceWith(form);
  area.focus();
}

// --- Stilvorlagen ---

let styleLimits = { max_chars: 3000, max_styles: 3 };
let styleEditing = null;  // Nummer der Vorlage, die gerade bearbeitet wird; null: neue
let styleSource = { chapter_ordinal: null, paragraph: null };

function limitStyleChoices() {
  const boxes = [...document.querySelectorAll('input[name="write-style"]')];
  const full = boxes.filter((c) => c.checked).length >= styleLimits.max_styles;
  for (const c of boxes) c.disabled = full && !c.checked;
}

function styleSourceText(t) {
  return t.chapter_ordinal ? `aus Kapitel ${t.chapter_ordinal}, ab Absatz ${t.paragraph}` : "eingefügt";
}

function styleItem(t) {
  const li = el("li", null, "style-item");
  const head = el("p", null, "relation-line");
  head.append(el("strong", t.name));
  if (t.note) head.append(` · ${t.note}`);
  head.append(" ", el("span", `${de(t.chars)} Zeichen · ${styleSourceText(t)}`, "muted small-text"));
  const text = el("details", null, "tips");
  text.append(el("summary", "Text"), el("p", t.text, "style-text"));
  const act = el("span", null, "relation-actions");
  act.append(actionButton("Bearbeiten", () => editStyle(t)));
  act.append(actionButton("Löschen", async () => {
    if (!confirm(`Stilvorlage „${t.name}“ löschen? Entwürfe, die sie genutzt haben, bleiben.`)) return;
    try {
      await sendJson(`api/styles/${t.id}`, "DELETE");
      if (styleEditing === t.id) clearStyleForm();
      loadStyles();
    } catch (e) { warn($("style-msg"), e.message); }
  }));
  li.append(head, act, text);
  return li;
}

async function loadStyles() {
  try {
    const res = await getJson("api/styles");
    styleLimits = { max_chars: res.max_chars, max_styles: res.max_styles };
    $("style-max").textContent = de(res.max_chars);
    $("style-catalog-title").textContent = `Stilvorlagen verwalten (${de(res.styles.length)})`;
    $("style-list").replaceChildren(...res.styles.map(styleItem));
    const chosen = new Set([...document.querySelectorAll('input[name="write-style"]:checked')].map((c) => Number(c.value)));
    const choices = $("write-style-choices");
    if (!res.styles.length) {
      choices.replaceChildren(el("p", "Noch keine Stilvorlagen. Unten unter „Stilvorlagen verwalten“ anlegen.", "muted small-text"));
    } else {
      choices.replaceChildren(...res.styles.map((t) => {
        const label = el("label", null, "style-choice");
        const box = el("input");
        box.type = "checkbox";
        box.name = "write-style";
        box.value = String(t.id);
        box.checked = chosen.has(t.id);
        box.addEventListener("change", limitStyleChoices);
        label.append(box, ` ${t.name}`);
        if (t.note) label.append(el("span", ` · ${t.note}`, "muted"));
        return label;
      }));
    }
    limitStyleChoices();
    countStyle();
  } catch (e) {
    warn($("style-msg"), `Stilvorlagen nicht lesbar: ${e.message}`);
  }
}

function countStyle() {
  const n = $("style-text").value.length;
  const out = $("style-count");
  out.textContent = `${de(n)} von ${de(styleLimits.max_chars)} Zeichen`;
  out.className = n > styleLimits.max_chars ? "warn small-text" : "hint small-text";
  $("style-save").disabled = n > styleLimits.max_chars;
}

function clearStyleForm() {
  styleEditing = null;
  styleSource = { chapter_ordinal: null, paragraph: null };
  $("style-form-title").textContent = "Neue Stilvorlage";
  $("style-cancel").textContent = "Leeren";
  for (const id of ["style-name", "style-note", "style-text"]) $(id).value = "";
  $("style-msg").textContent = "";
  countStyle();
}

function editStyle(t) {
  styleEditing = t.id;
  $("style-form-title").textContent = `Stilvorlage „${t.name}“ bearbeiten`;
  $("style-cancel").textContent = "Abbrechen";
  $("style-name").value = t.name;
  $("style-note").value = t.note;
  $("style-text").value = t.text;
  countStyle();
  $("style-catalog").open = true;
  $("style-name").focus();
}

async function saveStyle(ev) {
  ev.preventDefault();
  const body = { name: $("style-name").value, note: $("style-note").value, text: $("style-text").value, ...styleSource };
  try {
    if (styleEditing) await sendJson(`api/styles/${styleEditing}`, "PUT", body);
    else await sendJson("api/styles", "POST", body);
    const name = body.name.trim();
    clearStyleForm();
    $("style-msg").className = "summary";
    $("style-msg").textContent = `Stilvorlage „${name}“ gespeichert.`;
    loadStyles();
  } catch (e) {
    warn($("style-msg"), e.message);
  }
}

// Aus „Stellen suchen“: Treffer und folgende Absätze als neue Vorlage ins Formular
async function styleFromPassage(chapter, paragraph) {
  try {
    const p = await getJson(`api/passage?chapter=${chapter}&paragraph=${paragraph}`);
    location.hash = "#schreiben";
    clearStyleForm();
    styleSource = { chapter_ordinal: p.chapter_ordinal, paragraph: p.paragraph };
    $("style-name").value = `${p.chapter_title}, Absatz ${p.paragraph}`;
    $("style-text").value = p.text;
    countStyle();
    $("style-msg").className = "summary";
    $("style-msg").textContent = `${de(p.paragraphs)} Absätze aus Kapitel ${p.chapter_ordinal} übernommen. Kürze sie auf das, was den Stil zeigt, und speichere.`;
    $("style-catalog").open = true;
    setTimeout(() => { $("style-form").scrollIntoView({ block: "start", behavior: "smooth" }); $("style-name").focus(); }, 100);
  } catch (e) {
    reportProblem(`Stilvorlage: ${e.message}`);
  }
}

function setupWrite() {
  $("write-form").addEventListener("submit", startDraft);
  $("write-preview-btn").addEventListener("click", previewContext);
  $("style-form").addEventListener("submit", saveStyle);
  $("style-cancel").addEventListener("click", clearStyleForm);
  $("style-text").addEventListener("input", countStyle);
}

async function openWrite() {
  await fillWriteAfter();
  loadStyles();
  loadDrafts();
}

// --- Fragen: Antworten mit Fundstelle ----------------------------------------------------------
// Antworten bleiben bis zum Neuladen der Seite untereinander stehen, die neueste oben. Gespeichert wird nur der
// Modellaufruf (llm_call), nicht die Antwort.

let askCount = 0;
let askUntilFilled = false;
const SOURCE_LABEL = { wort: "Wort", bedeutung: "Bedeutung" };
let embedTimer = null;

// Stand der Bedeutungssuche; solange ein Lauf aktiv ist, alle 2 s neu
async function loadEmbeddings() {
  clearTimeout(embedTimer);
  const state = $("embed-state");
  try {
    const e = await getJson("api/embeddings");
    const { done, total, missing } = e.chunks;
    const job = e.job;
    const bar = $("embed-progress");
    if (job.running && job.phase === "download") {
      state.textContent = `Modell wird geladen, ${de(Math.round(job.downloaded / 1e6))} von ${de(Math.round(job.download_total / 1e6))} MB`;
      bar.max = job.download_total; bar.value = job.downloaded; bar.hidden = false;
    } else if (job.running) {
      state.textContent = `wird eingebettet, ${de(job.done)} von ${de(job.total)} Stücken`;
      bar.max = Math.max(1, job.total); bar.value = job.done; bar.hidden = false;
    } else {
      bar.hidden = true;
      if (!total) state.textContent = "noch nichts importiert";
      else if (!done) state.textContent = e.model_present ? "noch nicht eingebettet, nur Wortsuche"
                                                          : "nicht eingerichtet, nur Wortsuche";
      else if (missing) state.textContent = `${de(done)} von ${de(total)} Stücken eingebettet, ${de(missing)} fehlen (neu oder geändert)`;
      else state.textContent = `eingerichtet, alle ${de(total)} Stücke eingebettet`;
    }
    $("embed-start").hidden = job.running;
    $("embed-start").disabled = !job.running && total > 0 && !missing;
    $("embed-stop").hidden = !job.running;
    const errors = $("embed-errors");
    errors.hidden = !job.errors.length;
    errors.replaceChildren(...job.errors.map((t) => el("li", t)));
    if (job.running && !$("view-ask").hidden) embedTimer = setTimeout(loadEmbeddings, 2000);
  } catch (e) {
    warn(state, `nicht lesbar: ${e.message}`);
  }
}

async function fillAskUntil() {
  if (askUntilFilled) return;
  try {
    $("ask-until").append(...(await chapters()).map((c) => {
      const o = el("option", `bis Kapitel ${c.ordinal}: ${c.title}`);
      o.value = String(c.ordinal);
      return o;
    }));
    askUntilFilled = true;
  } catch (e) { /* bleibt bei „ganzes Buch“ */ }
}

// Text mit Verweisen [n] auf die Stellen: die Verweise werden zu Sprungmarken, der Rest bleibt Text
function referencedText(text, anchor) {
  const frag = document.createDocumentFragment();
  let pos = 0;
  for (const m of text.matchAll(/\[(K?\d+)\]/g)) {
    frag.append(text.slice(pos, m.index));
    const a = el("a", m[0], "ref");
    a.href = `#${anchor(m[1])}`;
    a.addEventListener("click", (evt) => {
      evt.preventDefault();  // die Adresse bestimmt die Ansicht, deshalb nicht über den Hash springen
      const target = document.getElementById(anchor(m[1]));
      if (!target) return;
      target.closest("details").open = true;
      target.scrollIntoView({ block: "center", behavior: "smooth" });
      target.classList.add("flash");
      setTimeout(() => target.classList.remove("flash"), 1600);
    });
    frag.append(a);
    pos = m.index + m[0].length;
  }
  frag.append(text.slice(pos));
  return frag;
}

function chapterPlace(ordinal, title, paragraph) {
  return `Kapitel ${ordinal} „${title}“${paragraph ? `, Absatz ${paragraph}` : ""}`;
}

function renderAnswer(res, passagesOnly) {
  const k = ++askCount;
  const anchor = (n) => (String(n).startsWith("K") ? `antwort-${k}-kapitel-${String(n).slice(1)}`
                                                   : `antwort-${k}-stelle-${n}`);
  const box = el("article", null, "answer");
  const head = el("h2", res.question);
  box.append(head);
  if (res.until) box.append(el("p", `Stand bis Kapitel ${res.until}`, "where"));

  if (!res.passages.length && !res.answer) {
    const note = el("div", null, "notice");
    note.append(el("p", "Die Suche hat keine passende Stelle gefunden, das Modell wurde nicht gefragt."),
                el("p", `${res.terms.length ? `Gesucht wurde nach: ${res.terms.join(", ")}. ` : ""}`
                         + "Eine Frage mit den Wörtern, die im Text stehen, findet oft mehr."));
    box.append(note);
    return box;
  }

  if (res.answer) {
    box.append(el("p", null, "answer-text"));
    box.lastChild.append(referencedText(res.answer, anchor));
    if (res.missing) {
      const miss = el("p", null, "answer-missing");
      miss.append(el("strong", "Nicht gefunden: "), res.missing);
      box.append(miss);
    }
    if (res.citations.length) {
      box.append(el("h3", "Belege"));
      const list = el("ol", null, "citations");
      for (const c of res.citations) {
        const li = el("li", null, c.verified ? "verified" : "unverified");
        const where = c.verified
          ? `${chapterPlace(c.chapter_ordinal, c.chapter_title, c.paragraph)} · Stelle [${c.stelle}]`
          : `Nicht im Text gefunden${c.stelle ? ` (angegeben: Stelle [${c.stelle}])` : ""}: Dieses Zitat steht so in keiner der gelesenen Stellen.`;
        const w = el("p", null, "where");
        w.append(c.verified ? referencedText(where, anchor) : where);
        li.append(w, el("blockquote", c.quote, "text"));
        list.append(li);
      }
      box.append(list);
    } else {
      box.append(el("p", "Das Modell hat keine Belege angegeben.", "answer-missing"));
    }
  }

  if (res.facts.length) {
    const facts = el("details", null, "tips");
    facts.append(el("summary", `Aus der Story-Bibel (${res.facts.length})`));
    const ul = el("ul", null, "facts");
    ul.append(...res.facts.map((f) => el("li", f)));
    facts.append(ul);
    box.append(facts);
  }

  if (res.summaries && res.summaries.length && (res.answer || passagesOnly)) {
    const sums = el("details", null, "tips passages");
    sums.append(el("summary", `Kapitelübersicht (${res.summaries.length} Zusammenfassungen)`));
    const list = el("ol", null, "hits passage-list");
    for (const s of res.summaries) {
      const li = el("li");
      li.id = anchor(`K${s.ordinal}`);
      li.append(el("p", `[K${s.ordinal}] Kapitel ${s.ordinal} „${s.title}“${s.stale ? " · Kapitel seither geändert" : ""}`, "where"),
                el("p", s.text, "summary-text"));
      list.append(li);
    }
    sums.append(list);
    box.append(sums);
  }

  if (res.passages.length) {
    const read = el("details", null, "tips passages");
    read.open = passagesOnly;
    read.append(el("summary", `${passagesOnly ? "Gefundene" : "Gelesene"} Stellen (${res.passages.length})`));
    const list = el("ol", null, "hits passage-list");
    for (const p of res.passages) {
      const li = el("li");
      li.id = anchor(p.n);
      const span = p.par_start === p.par_end ? `Absatz ${p.par_start}` : `Absätze ${p.par_start}–${p.par_end}`;
      li.append(el("p", `[${p.n}] Kapitel ${p.chapter_ordinal} „${p.chapter_title}“, ${span}`, "where"));
      p.paragraphs.forEach((text, i) => {
        const n = p.par_start + i;
        const hit = p.hit_paragraphs.includes(n);
        const para = el("p", null, hit ? "text hit" : "text");
        const src = (p.hit_sources || {})[String(n)];
        if (hit && src) para.append(el("span", `${src.map((x) => SOURCE_LABEL[x] || x).join(" + ")} · `, "source"));
        para.append(text);
        li.append(para);
      });
      list.append(li);
    }
    read.append(list);
    box.append(read);
  }

  const meta = [res.terms.length ? `Suchwörter: ${res.terms.join(", ")}` : "keine Suchwörter"];
  meta.push(res.semantic ? "mit Bedeutungssuche" : "nur Wortsuche");
  if (res.truncated) meta.push("weitere Treffer passten nicht mehr in den Umfang");
  if (res.duration_ms) meta.push(`Modell ${de(Math.round(res.duration_ms / 1000))} s`);
  box.append(el("p", meta.join(" · "), "where meta"));
  return box;
}

async function runAsk(passagesOnly) {
  const question = $("ask-question").value.trim();
  const status = $("ask-status");
  if (!question) { $("ask-question").focus(); return; }
  const until = $("ask-until").value;
  const buttons = [$("ask-submit"), $("ask-passages")];
  buttons.forEach((b) => { b.disabled = true; });
  status.className = "summary";
  const started = Date.now();
  const tick = () => {
    const s = Math.round((Date.now() - started) / 1000);
    status.textContent = passagesOnly ? "Suche Stellen …" : `Das Modell liest die Stellen … ${s} s`;
  };
  tick();
  const timer = passagesOnly ? null : setInterval(tick, 1000);
  try {
    const res = await sendJson("api/ask", "POST",
      { question, until: until ? Number(until) : null, passages_only: passagesOnly });
    const box = renderAnswer(res, passagesOnly);
    $("ask-results").prepend(box);
    if (!res.passages.length && !res.answer) status.textContent = "Keine Stelle gefunden.";
    else if (passagesOnly) status.textContent = `${res.passages.length} Stellen gefunden, das Modell wurde nicht gefragt.`;
    else {
      const bad = res.citations.filter((c) => !c.verified).length;
      status.textContent = `Antwort nach ${de(Math.round((Date.now() - started) / 1000))} s`
        + (bad ? `, ${bad} ${bad === 1 ? "Zitat" : "Zitate"} nicht im Text gefunden.` : ".");
    }
    box.querySelector("h2").scrollIntoView({ block: "start", behavior: "smooth" });
  } catch (e) {
    warn(status, `Keine Antwort: ${e.message}`);
  } finally {
    clearInterval(timer);
    buttons.forEach((b) => { b.disabled = false; });
  }
}

function setupAsk() {
  $("embed-start").addEventListener("click", async () => {
    try { await sendJson("api/embeddings/run", "POST"); } catch (e) { warn($("embed-state"), e.message); return; }
    loadEmbeddings();
  });
  $("embed-stop").addEventListener("click", async () => {
    try { await sendJson("api/embeddings/stop", "POST"); } catch (e) { /* Stand zeigt es */ }
    loadEmbeddings();
  });
  $("ask-form").addEventListener("submit", (evt) => { evt.preventDefault(); runAsk(false); });
  $("ask-passages").addEventListener("click", () => runAsk(true));
  $("ask-question").addEventListener("keydown", (evt) => {
    if (evt.key === "Enter" && (evt.ctrlKey || evt.metaKey)) { evt.preventDefault(); runAsk(false); }
  });
}

// --- Kapitel: Zusammenfassungen lesen, bearbeiten, schreiben lassen -----------------------------

const SUMMARY_STATE = {
  missing: "fehlt", current: "aktuell", outdated: "veraltet", check: "prüfen", error: "Fehler",
};
let summaryTimer = null;
let summaryDone = -1;
let summaryEditing = null;  // Kapitel, dessen Zusammenfassung gerade bearbeitet wird: Liste dann nicht neu zeichnen

function summaryBadge(item) {
  const label = item.edited && item.state === "current" ? "deine Fassung" : SUMMARY_STATE[item.state] || item.state;
  return el("span", label, `badge summary-${item.state}${item.edited ? " edited" : ""}`);
}

async function summaryRun(chapterId, force) {
  const params = new URLSearchParams();
  if (chapterId) params.set("chapter_id", chapterId);
  else if ($("summary-what").value === "all") params.set("everything", "true");
  if (force) params.set("force", "true");
  try {
    await sendJson(`api/summaries/run?${params}`, "POST");
  } catch (e) {
    warn($("summary-state"), e.message);
    return;
  }
  loadSummaries();
}

function summaryItem(item) {
  const li = el("li", null, `summary-item state-${item.state}`);
  li.id = `kapitel-${item.ordinal}`;
  const head = el("div", null, "summary-head");
  head.append(el("h2", `Kapitel ${item.ordinal} · ${item.title}`), summaryBadge(item));
  li.append(head);
  const meta = [`${de(item.word_count)} Wörter`];
  if (item.text) meta.push(item.edited ? "von dir bearbeitet" : "vom Modell");
  if (!item.edited && item.duration_ms) meta.push(`${de(Math.round(item.duration_ms / 1000))} s`);
  li.append(el("p", meta.join(" · "), "where"));

  if (item.state === "check") {
    li.append(el("p", "Das Kapitel hat sich geändert, seit du die Zusammenfassung bearbeitet hast. Bitte prüfen.",
                 "answer-missing"));
  } else if (item.state === "outdated") {
    li.append(el("p", "Das Kapitel oder die Leseanweisung hat sich geändert; der nächste Lauf schreibt neu.",
                 "where"));
  }
  if (item.state === "error") li.append(el("p", `Letzter Versuch gescheitert: ${item.error}`, "warn"));

  const body = el("div", null, "summary-body");
  body.append(item.text ? el("p", item.text, "summary-text") : el("p", "Noch keine Zusammenfassung.", "where"));
  li.append(body);

  const actions = el("div", null, "actions");
  if (item.state === "check") {
    actions.append(actionButton("Passt weiter", async () => {
      try { await sendJson(`api/summaries/${item.chapter_id}/checked`, "POST"); } catch (e) { warn($("summary-state"), e.message); }
      loadSummaries(true);
    }, false));
  }
  actions.append(actionButton(item.text ? "Bearbeiten" : "Selbst schreiben", () => editSummary(li, item)));
  actions.append(actionButton(item.text ? "Neu schreiben lassen" : "Schreiben lassen", () => {
    if (item.edited && !window.confirm("Deine Fassung wird durch eine neue des Modells ersetzt. Fortfahren?")) return;
    summaryRun(item.chapter_id, item.edited);
  }));
  li.append(actions);
  return li;
}

function editSummary(li, item) {
  summaryEditing = item.chapter_id;
  const form = el("form", null, "summary-edit");
  const label = el("label", `Zusammenfassung von Kapitel ${item.ordinal}`, "visually-hidden");
  const area = el("textarea", null, "field summary-area");
  area.id = `summary-area-${item.chapter_id}`;
  label.htmlFor = area.id;
  area.value = item.text;
  area.rows = Math.min(24, Math.max(8, item.text.split("\n").length + 4));
  area.maxLength = 20000;
  const msg = el("p", "", "summary");
  const save = el("button", "Speichern", "btn small");
  save.type = "submit";
  const cancel = actionButton("Abbrechen", () => { summaryEditing = null; loadSummaries(true); });
  const actions = el("div", null, "actions");
  actions.append(save, cancel);
  form.append(label, area, actions, msg);
  form.addEventListener("submit", async (evt) => {
    evt.preventDefault();
    try {
      await sendJson(`api/summaries/${item.chapter_id}`, "PUT", { text: area.value });
    } catch (e) {
      warn(msg, `Nicht gespeichert: ${e.message}`);
      return;
    }
    summaryEditing = null;
    loadSummaries(true);
  });
  li.querySelector(".summary-body").replaceChildren(form);
  li.querySelector(".actions:last-child").hidden = true;
  area.focus();
}

async function loadSummaries(redraw = false) {
  clearTimeout(summaryTimer);
  const state = $("summary-state");
  try {
    const data = await getJson("api/summaries");
    const o = data.overview;
    const job = data.job;
    const bar = $("summary-progress");
    state.className = "summary";
    if (job.running) {
      state.textContent = `Fasse zusammen: ${job.current || "…"} (${de(job.done)} von ${de(job.total)})`;
      bar.max = Math.max(1, job.total); bar.value = job.done; bar.hidden = false;
    } else {
      bar.hidden = true;
      const open = o.missing + o.outdated + o.error;
      const parts = [`${de(o.current)} von ${de(o.total)} Kapiteln aktuell`];
      if (open) parts.push(`${de(open)} zu schreiben (fehlend, veraltet oder mit Fehler)`);
      if (o.check) parts.push(`${de(o.check)} von dir bearbeitete zu prüfen`);
      state.textContent = o.total ? parts.join(", ") + "." : "Noch kein Manuskript importiert.";
    }
    $("summary-start").hidden = job.running;
    $("summary-stop").hidden = !job.running;
    const errors = $("summary-errors");
    errors.hidden = !job.errors.length;
    errors.replaceChildren(...job.errors.map((t) => el("li", t)));
    // Liste neu zeichnen, wenn ein Kapitel fertig wurde, aber nie mitten in einer Bearbeitung
    if ((redraw || job.done !== summaryDone || !$("summary-list").children.length) && summaryEditing === null) {
      $("summary-list").replaceChildren(...data.chapters.map(summaryItem));
    }
    summaryDone = job.done;
    if (job.running && !$("view-summaries").hidden) summaryTimer = setTimeout(loadSummaries, POLL_MS);
  } catch (e) {
    warn(state, `Zusammenfassungen nicht lesbar: ${e.message}`);
  }
}

function setupSummaries() {
  $("summary-start").addEventListener("click", () => summaryRun(null, false));
  $("summary-stop").addEventListener("click", async () => {
    try { await sendJson("api/summaries/stop", "POST"); } catch (e) { /* Stand zeigt es */ }
    loadSummaries();
  });
}

// --- Beziehungen als Graph: eigenes SVG mit kleiner Kräftesimulation, ohne Bibliothek ----------
// Positionen bleiben je Figur erhalten, damit der Graph beim Verschieben des Reglers nicht neu springt.

const SVG_NS = "http://www.w3.org/2000/svg";
const GRAPH_W = 1000;
const GRAPH_H = 700;
// moved: der Autor hat selbst verschoben oder gezoomt, dann passt der Graph sich nicht mehr von allein ein
const graph = { data: null, pos: new Map(), view: { x: 0, y: 0, k: 1 }, timer: null, moved: false };

function svg(tag, attrs = {}) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
  return node;
}

const nodeRadius = (n) => 7 + 2.5 * Math.sqrt(n.chapters || 0);

// Neue Figuren starten neben einer schon platzierten Nachbarfigur, sonst auf einer Spirale (reproduzierbar)
function seedPositions(nodes, edges) {
  const neighbours = new Map(nodes.map((n) => [n.id, []]));
  for (const e of edges) {
    neighbours.get(e.source)?.push(e.target);
    neighbours.get(e.target)?.push(e.source);
  }
  let fresh = 0;
  nodes.forEach((n, i) => {
    if (graph.pos.has(n.id)) return;
    fresh++;
    const placed = neighbours.get(n.id).map((id) => graph.pos.get(id)).find(Boolean);
    const angle = i * 2.39996;  // goldener Winkel
    if (placed) {
      graph.pos.set(n.id, { x: placed.x + 40 * Math.cos(angle), y: placed.y + 40 * Math.sin(angle) });
    } else {
      const r = 30 * Math.sqrt(i + 1);
      graph.pos.set(n.id, { x: GRAPH_W / 2 + r * Math.cos(angle), y: GRAPH_H / 2 + r * Math.sin(angle) });
    }
  });
  return fresh;
}

// Abstoßung zwischen allen Figuren, Federn entlang der Beziehungen, leichter Zug zur Mitte
function simulate(nodes, edges, alpha) {
  const p = nodes.map((n) => graph.pos.get(n.id));
  const index = new Map(nodes.map((n, i) => [n.id, i]));
  const links = edges.map((e) => [index.get(e.source), index.get(e.target)]).filter(([a, b]) => a !== b);
  const steps = Math.round(60 + 240 * alpha);
  for (let s = 0; s < steps; s++) {
    const heat = alpha * (1 - s / steps) + 0.02;
    const f = p.map(() => ({ x: 0, y: 0 }));
    for (let i = 0; i < p.length; i++) {
      for (let j = i + 1; j < p.length; j++) {
        let dx = p[i].x - p[j].x, dy = p[i].y - p[j].y;
        let d2 = dx * dx + dy * dy;
        if (d2 < 1) { dx = (i - j) * 0.5 || 0.5; dy = 0.5; d2 = 1; }
        const push = 4000 / d2;
        const d = Math.sqrt(d2);
        f[i].x += push * dx / d; f[i].y += push * dy / d;
        f[j].x -= push * dx / d; f[j].y -= push * dy / d;
      }
    }
    for (const [a, b] of links) {
      const dx = p[b].x - p[a].x, dy = p[b].y - p[a].y;
      const d = Math.sqrt(dx * dx + dy * dy) || 1;
      const pull = (d - 130) * 0.05;
      f[a].x += pull * dx / d; f[a].y += pull * dy / d;
      f[b].x -= pull * dx / d; f[b].y -= pull * dy / d;
    }
    for (let i = 0; i < p.length; i++) {
      f[i].x += (GRAPH_W / 2 - p[i].x) * 0.01;
      f[i].y += (GRAPH_H / 2 - p[i].y) * 0.01;
      const len = Math.hypot(f[i].x, f[i].y);
      const max = 30 * heat;
      const scale = len > max ? max / len : 1;
      p[i].x += f[i].x * scale * heat * 2;
      p[i].y += f[i].y * scale * heat * 2;
    }
  }
}

// Je Figurenpaar eine Linie, gleich wie viele Beziehungen es gibt; Pfeilspitzen an den Enden, auf die eine
// Beziehung zeigt. Gestrichelt nur, wenn alle vergangen sind; blass nur, wenn alle bloß Vorschläge sind.
function bundleEdges(edges) {
  const pairs = new Map();
  for (const e of edges) {
    const [source, target] = e.source < e.target ? [e.source, e.target] : [e.target, e.source];
    const key = `${source}-${target}`;
    if (!pairs.has(key)) pairs.set(key, { key, source, target, forward: false, backward: false, rels: [] });
    const pair = pairs.get(key);
    if (e.source === source) pair.forward = true; else pair.backward = true;
    pair.rels.push(e);
  }
  for (const pair of pairs.values()) {
    pair.rels.sort((x, y) => (x.state === y.state ? 0 : x.state === "aktiv" ? -1 : 1)
                             || (x.status === y.status ? 0 : x.status === "confirmed" ? -1 : 1)
                             || x.kind.localeCompare(y.kind, "de"));
    pair.state = pair.rels.some((e) => e.state === "aktiv") ? "aktiv" : "vergangen";
    pair.proposed = pair.rels.every((e) => e.status === "proposed");
    pair.label = pair.rels.length > 1 ? `${pair.rels[0].kind} +${pair.rels.length - 1}` : pair.rels[0].kind;
  }
  return [...pairs.values()];
}

function lineGeometry(pair, radius) {
  const a = graph.pos.get(pair.source), b = graph.pos.get(pair.target);
  const dx = b.x - a.x, dy = b.y - a.y;
  const d = Math.hypot(dx, dy) || 1;
  const ra = radius.get(pair.source) + (pair.backward ? 3 : 0);
  const rb = radius.get(pair.target) + (pair.forward ? 3 : 0);
  const s = { x: a.x + ra * dx / d, y: a.y + ra * dy / d };
  const t = { x: b.x - rb * dx / d, y: b.y - rb * dy / d };
  return { d: `M${s.x.toFixed(1)},${s.y.toFixed(1)} L${t.x.toFixed(1)},${t.y.toFixed(1)}`,
           mid: { x: (s.x + t.x) / 2, y: (s.y + t.y) / 2 } };
}

function applyView() {
  const { x, y, k } = graph.view;
  $("graph").querySelector(".graph-layer")?.setAttribute("transform", `translate(${x},${y}) scale(${k})`);
}

// Im Vollbild wird der sichtbare Ausschnitt so breit wie der Bildschirm, die Mitte bleibt bei x = 500
function sizeViewBox() {
  const box = $("graph");
  let w = GRAPH_W;
  if ($("graph-stage").classList.contains("is-full") && box.clientHeight > 0) {
    w = Math.min(GRAPH_W * 3, Math.max(GRAPH_W * 0.5, GRAPH_H * box.clientWidth / box.clientHeight));
  }
  box.setAttribute("viewBox", `${((GRAPH_W - w) / 2).toFixed(1)} 0 ${w.toFixed(1)} ${GRAPH_H}`);
}

function fitGraph() {
  const nodes = graph.data?.nodes || [];
  const vb = $("graph").viewBox.baseVal;
  if (!nodes.length) { graph.view = { x: 0, y: 0, k: 1 }; applyView(); return; }
  const xs = nodes.map((n) => graph.pos.get(n.id).x), ys = nodes.map((n) => graph.pos.get(n.id).y);
  const pad = 60;
  const x0 = Math.min(...xs) - pad, x1 = Math.max(...xs) + pad;
  const y0 = Math.min(...ys) - pad, y1 = Math.max(...ys) + pad;
  const k = Math.min(2, vb.width / (x1 - x0), vb.height / (y1 - y0));
  graph.view = { k, x: vb.x + (vb.width - k * (x0 + x1)) / 2, y: vb.y + (vb.height - k * (y0 + y1)) / 2 };
  applyView();
}

// Bildschirmkoordinaten in Koordinaten des SVG (viewBox), vor der Verschiebung/Zoom
function svgPoint(evt) {
  const box = $("graph");
  const pt = box.createSVGPoint();
  pt.x = evt.clientX; pt.y = evt.clientY;
  return pt.matrixTransform(box.getScreenCTM().inverse());
}

// Vollbild über die Fullscreen-API; wo es sie nicht gibt, füllt der Rahmen per CSS das Fenster
function setGraphFull(on) {
  const stage = $("graph-stage");
  if (on && stage.requestFullscreen) {
    stage.requestFullscreen().catch(() => graphFullChanged(true));
    return;
  }
  if (!on && document.fullscreenElement) { document.exitFullscreen().catch(() => {}); return; }
  graphFullChanged(on);
}

function graphFullChanged(on) {
  $("graph-stage").classList.toggle("is-full", on);
  document.body.classList.toggle("graph-full-open", on);
  const b = $("graph-full");
  b.textContent = on ? "Vollbild beenden" : "Vollbild";
  b.setAttribute("aria-pressed", String(on));
  sizeViewBox();
  if (!graph.moved) fitGraph();
}

function openFigureFromGraph(id) {
  if ($("graph-stage").classList.contains("is-full")) setGraphFull(false);
  location.hash = "#figuren";
  showFigure(id);
}

function edgeStateText(e) {
  if (e.last_chapter == null) return "ohne Kapitel, gilt durchgehend";
  const since = e.since != null && e.since !== e.last_chapter ? `seit Kap. ${e.since}, ` : "";
  return `${since}zuletzt Kap. ${e.last_chapter}: ${TIME_LABEL[e.last_time] || e.last_time}`;
}

function drawGraph() {
  const box = $("graph");
  const { nodes, edges } = graph.data;
  const names = new Map(nodes.map((n) => [n.id, n.name]));
  const radius = new Map(nodes.map((n) => [n.id, nodeRadius(n)]));
  const pairs = bundleEdges(edges);
  const showLabels = $("graph-labels").checked;

  const defs = svg("defs");
  const marker = svg("marker", { id: "arrow", viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 10, markerHeight: 10,
                                 orient: "auto-start-reverse", markerUnits: "userSpaceOnUse" });
  marker.append(svg("path", { d: "M0,0 L10,5 L0,10 z", class: "arrow-head" }));
  defs.append(marker);

  const layer = svg("g", { class: "graph-layer" });
  const edgeLayer = svg("g", { class: "edges" });
  const labelLayer = svg("g", { class: "edge-labels" });
  const nodeLayer = svg("g", { class: "nodes" });
  const edgeShapes = [];

  for (const pair of pairs) {
    const geo = lineGeometry(pair, radius);
    const path = svg("path", { d: geo.d, class: `edge ${pair.state} ${pair.proposed ? "vorschlag" : ""}` });
    if (pair.forward) path.setAttribute("marker-end", "url(#arrow)");
    if (pair.backward) path.setAttribute("marker-start", "url(#arrow)");
    const title = svg("title");
    title.textContent = pair.rels.map((e) => `${names.get(e.source)} → ${e.kind} → ${names.get(e.target)}`
      + ` (${e.state === "aktiv" ? "besteht" : "vergangen"}${e.status === "proposed" ? ", Vorschlag" : ""}; ${edgeStateText(e)})`).join("\n");
    path.append(title);
    edgeLayer.append(path);
    let label = null;
    if (showLabels) {
      label = svg("text", { x: geo.mid.x.toFixed(1), y: geo.mid.y.toFixed(1), class: "edge-label" });
      label.textContent = pair.label;
      labelLayer.append(label);
    }
    edgeShapes.push({ e: pair, path, label });
  }

  const redrawEdges = (id) => {
    for (const s of edgeShapes) {
      if (s.e.source !== id && s.e.target !== id) continue;
      const geo = lineGeometry(s.e, radius);
      s.path.setAttribute("d", geo.d);
      if (s.label) { s.label.setAttribute("x", geo.mid.x.toFixed(1)); s.label.setAttribute("y", geo.mid.y.toFixed(1)); }
    }
  };

  const highlight = (id) => {
    const near = new Set([id]);
    for (const e of edges) if (e.source === id || e.target === id) { near.add(e.source); near.add(e.target); }
    layer.classList.toggle("focused", id !== null);
    for (const g of nodeLayer.children) g.classList.toggle("near", id !== null && near.has(Number(g.dataset.id)));
    for (const s of edgeShapes) {
      const on = id !== null && (s.e.source === id || s.e.target === id);
      s.path.classList.toggle("near", on);
      s.label?.classList.toggle("near", on);
    }
  };

  for (const n of nodes) {
    const p = graph.pos.get(n.id);
    const g = svg("g", { class: `node ${n.status === "proposed" ? "vorschlag" : ""}`, tabindex: 0, role: "button",
                         transform: `translate(${p.x.toFixed(1)},${p.y.toFixed(1)})` });
    g.dataset.id = String(n.id);
    const chapters = n.chapters === 1 ? "1 Kapitel" : `${n.chapters} Kapiteln`;
    const rel = n.degree === 1 ? "1 Beziehung" : `${n.degree} Beziehungen`;
    g.setAttribute("aria-label", `${n.name}${n.status === "proposed" ? " (Vorschlag)" : ""}, in ${chapters}, ${rel}. Öffnet die Figur.`);
    g.append(svg("circle", { r: radius.get(n.id).toFixed(1) }));
    const text = svg("text", { y: (radius.get(n.id) + 15).toFixed(1), class: "node-label" });
    text.textContent = n.name;
    g.append(text);

    let drag = null;
    g.addEventListener("pointerdown", (evt) => {
      if (evt.button !== 0) return;
      evt.stopPropagation();
      g.setPointerCapture(evt.pointerId);
      const pt = svgPoint(evt);
      drag = { sx: pt.x, sy: pt.y, px: p.x, py: p.y, moved: false };
    });
    g.addEventListener("pointermove", (evt) => {
      if (!drag) return;
      const pt = svgPoint(evt);
      const dx = (pt.x - drag.sx) / graph.view.k, dy = (pt.y - drag.sy) / graph.view.k;
      if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true;
      p.x = drag.px + dx; p.y = drag.py + dy;
      g.setAttribute("transform", `translate(${p.x.toFixed(1)},${p.y.toFixed(1)})`);
      redrawEdges(n.id);
    });
    g.addEventListener("pointerup", () => {
      const click = drag && !drag.moved;
      drag = null;
      if (click) openFigureFromGraph(n.id);
    });
    g.addEventListener("keydown", (evt) => {
      if (evt.key === "Enter" || evt.key === " ") { evt.preventDefault(); openFigureFromGraph(n.id); }
    });
    g.addEventListener("pointerenter", () => highlight(n.id));
    g.addEventListener("pointerleave", () => highlight(null));
    g.addEventListener("focus", () => highlight(n.id));
    g.addEventListener("blur", () => highlight(null));
    nodeLayer.append(g);
  }

  layer.append(edgeLayer, labelLayer, nodeLayer);
  box.replaceChildren(defs, layer);
  applyView();
}

function fillGraphTable() {
  const { nodes, edges } = graph.data;
  const names = new Map(nodes.map((n) => [n.id, n.name]));
  const body = $("graph-table");
  if (!edges.length) { emptyRow(body, "Keine Beziehungen in diesem Stand."); return; }
  const rows = [...edges].sort((a, b) => names.get(a.source).localeCompare(names.get(b.source), "de")
                                       || names.get(a.target).localeCompare(names.get(b.target), "de"));
  body.replaceChildren(...rows.map((e) => {
    const tr = document.createElement("tr");
    tr.append(el("td", names.get(e.source)), el("td", e.kind), el("td", names.get(e.target)),
              el("td", `${e.state === "aktiv" ? "besteht" : "vergangen"} (${edgeStateText(e)})`),
              el("td", `${STATUS_LABEL[e.status] || e.status}${e.origin === "autor" ? ", von Hand" : ""}`));
    return tr;
  }));
}

function graphSummary() {
  const { nodes, edges, chapters, start, until } = graph.data;
  const chapter = chapters.find((c) => c.ordinal === until);
  const from = chapters.find((c) => c.ordinal === start);
  let where = chapter ? `Bis Kapitel ${until} „${chapter.title}“` : "Ganzes Buch";
  if (chapter && from && from !== chapters[0]) {
    where = start === until ? `Kapitel ${until} „${chapter.title}“` : `Kapitel ${start}–${until} („${from.title}“ bis „${chapter.title}“)`;
  }
  if (!edges.length && !nodes.length) {
    if ($("graph-proposed").checked) return `${where}: keine Beziehungen.`;
    return `${where}: noch keine bestätigten Beziehungen. „auch Vorschläge“ zeigt, was das Modell gefunden hat.`;
  }
  const past = edges.filter((e) => e.state === "vergangen").length;
  const figs = nodes.length === 1 ? "1 Figur" : `${de(nodes.length)} Figuren`;
  const rels = edges.length === 1 ? "1 Beziehung" : `${de(edges.length)} Beziehungen`;
  return `${where}: ${figs}, ${rels}${past ? `, davon ${de(past)} vergangen` : ""}.`;
}

function setChapterSlider(slider, label, chapters, value) {
  slider.min = chapters.length ? String(chapters[0].ordinal) : "1";
  slider.max = chapters.length ? String(chapters[chapters.length - 1].ordinal) : "1";
  slider.value = String(value);
  slider.disabled = chapters.length < 2;
  showChapterLabel(slider, label, chapters);
}

function showChapterLabel(slider, label, chapters) {
  const c = chapters.find((ch) => ch.ordinal === Number(slider.value));
  label.textContent = c ? `${c.ordinal}: ${c.title}` : "–";
  slider.setAttribute("aria-valuetext", c ? `Kapitel ${c.ordinal}, ${c.title}` : "kein Kapitel");
}

async function loadGraph() {
  const params = new URLSearchParams();
  if (graph.data) {
    params.set("start", $("graph-start").value);
    params.set("until", $("graph-until").value);
  }
  if ($("graph-proposed").checked) params.set("proposed", "true");
  if ($("graph-isolated").checked) params.set("isolated", "true");
  try {
    const data = await getJson(`api/graph?${params}`);
    graph.data = data;
    setChapterSlider($("graph-start"), $("graph-start-label"), data.chapters, data.start || 1);
    setChapterSlider($("graph-until"), $("graph-until-label"), data.chapters, data.until || 1);
    const known = graph.pos.size;
    const fresh = seedPositions(data.nodes, data.edges);
    if (fresh) simulate(data.nodes, bundleEdges(data.edges), known ? Math.min(1, 0.3 + fresh / data.nodes.length) : 1);
    drawGraph();
    if (!graph.moved) fitGraph();
    fillGraphTable();
    $("graph-summary").textContent = graphSummary();
    $("graph-summary").className = "summary";
  } catch (e) {
    warn($("graph-summary"), `Graph nicht lesbar: ${e.message}`);
  }
}

function setupGraph() {
  const box = $("graph");
  // Zwei Regler für den Kapitelbereich; wer über den anderen hinaus geschoben wird, nimmt ihn mit
  const range = (moved, other, keepOrder) => {
    $(moved).addEventListener("input", () => {
      if (!graph.data) return;
      const a = $(moved), b = $(other);
      if (keepOrder(Number(a.value), Number(b.value))) b.value = a.value;
      showChapterLabel($("graph-start"), $("graph-start-label"), graph.data.chapters);
      showChapterLabel($("graph-until"), $("graph-until-label"), graph.data.chapters);
      clearTimeout(graph.timer);
      graph.timer = setTimeout(loadGraph, 150);
    });
  };
  range("graph-start", "graph-until", (start, until) => start > until);
  range("graph-until", "graph-start", (until, start) => until < start);
  $("graph-all").addEventListener("click", () => {
    if (!graph.data) return;
    $("graph-start").value = $("graph-start").min;
    $("graph-until").value = $("graph-until").max;
    loadGraph();
  });
  for (const id of ["graph-proposed", "graph-isolated"]) $(id).addEventListener("change", loadGraph);
  $("graph-labels").addEventListener("change", () => graph.data && drawGraph());
  $("graph-fit").addEventListener("click", () => { graph.moved = false; fitGraph(); });
  $("graph-full").addEventListener("click", () => setGraphFull(!$("graph-stage").classList.contains("is-full")));
  document.addEventListener("fullscreenchange", () => graphFullChanged(document.fullscreenElement === $("graph-stage")));
  document.addEventListener("keydown", (evt) => {
    if (evt.key === "Escape" && !document.fullscreenElement && $("graph-stage").classList.contains("is-full")) setGraphFull(false);
  });
  window.addEventListener("resize", () => {
    if (!$("graph-stage").classList.contains("is-full")) return;
    sizeViewBox();
    if (!graph.moved) fitGraph();
  });

  let pan = null;
  box.addEventListener("pointerdown", (evt) => {
    if (evt.button !== 0) return;
    box.setPointerCapture(evt.pointerId);
    const pt = svgPoint(evt);
    pan = { sx: pt.x, sy: pt.y, x: graph.view.x, y: graph.view.y };
    box.classList.add("panning");
  });
  box.addEventListener("pointermove", (evt) => {
    if (!pan) return;
    const pt = svgPoint(evt);
    graph.moved = true;
    graph.view.x = pan.x + pt.x - pan.sx;
    graph.view.y = pan.y + pt.y - pan.sy;
    applyView();
  });
  const endPan = () => { pan = null; box.classList.remove("panning"); };
  box.addEventListener("pointerup", endPan);
  box.addEventListener("pointercancel", endPan);
  box.addEventListener("wheel", (evt) => {
    evt.preventDefault();
    graph.moved = true;
    const pt = svgPoint(evt);
    const { x, y, k } = graph.view;
    const nk = Math.max(0.2, Math.min(4, k * Math.exp(-evt.deltaY * 0.0015)));
    graph.view = { k: nk, x: pt.x - (pt.x - x) * nk / k, y: pt.y - (pt.y - y) * nk / k };
    applyView();
  }, { passive: false });
}

// --- Ansichten: über die Adresse (#suche, #fragen, #kapitel, #figuren, #beziehungen, #orte, #ereignisse, #schreiben), damit Zurück und Lesezeichen funktionieren ----

function showView() {
  const views = { "#fragen": "ask", "#kapitel": "summaries", "#figuren": "figures", "#beziehungen": "graph",
                  "#orte": "places", "#ereignisse": "events", "#schreiben": "write" };
  const view = views[location.hash] || "search";
  for (const node of document.querySelectorAll("[data-view]")) node.hidden = node.dataset.view !== view;
  for (const a of document.querySelectorAll("[data-nav]")) {
    if (a.dataset.nav === view) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  if (view === "figures") openFigures();
  else clearTimeout(bibleTimer);
  if (view === "graph") loadGraph();
  if (view === "places") openPlaces();
  if (view === "events") openEvents();
  if (view === "write") openWrite(); else clearTimeout(draftTimer);
  if (view === "ask") { fillAskUntil(); loadEmbeddings(); } else clearTimeout(embedTimer);
  if (view === "summaries") loadSummaries(true); else clearTimeout(summaryTimer);
}

setupSearch();
setupImport();
setupFigures();
setupGraph();
setupAsk();
setupSummaries();
setupWorld();
setupWrite();
window.addEventListener("hashchange", showView);
showView();
loadStatus();
loadImport();
