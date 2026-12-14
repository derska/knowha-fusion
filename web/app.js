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
const POLL_MS = 2000;
let bibleTimer = null;
let bibleWasRunning = false;
let pollCount = 0;
let selectedFigure = null;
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
          text += ` Letzter Lauf${job.focus ? ` (gezielt für ${job.focus})` : ""}: ${de(job.done)} Kapitel gelesen, dabei ${de(job.figures)} Angaben zu Figuren und ` +
            `${de(job.relations)} zu Beziehungen übernommen, ${de(job.dropped)} ohne Beleg verworfen.`;
        }
        state.textContent = text;
      }
      if (bibleWasRunning) {
        bibleWasRunning = false;
        loadFigures();
        fillPersonList();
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
  b.append(top, el("span", where, "figure-meta"));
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
  const params = new URLSearchParams({ status });
  if (chapterSelect.value) params.set("chapter_id", chapterSelect.value);
  const inChapter = chapterSelect.value ? ` in ${chapterSelect.selectedOptions[0].textContent}` : "";
  try {
    const figs = await getJson(`api/figures?${params}`);
    summary.className = "summary";
    summary.textContent = figs.length ? `${de(figs.length)} Figuren${inChapter}, häufige zuerst`
      : status === "open" && !inChapter ? "Noch keine Figuren. Lass die Kapitel oben lesen."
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
  parts.push(decide, msg);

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
}

// --- Ansichten: über die Adresse (#suche, #figuren), damit Zurück und Lesezeichen funktionieren ----

function showView() {
  const view = location.hash === "#figuren" ? "figures" : "search";
  for (const node of document.querySelectorAll("[data-view]")) node.hidden = node.dataset.view !== view;
  for (const a of document.querySelectorAll("[data-nav]")) {
    if (a.dataset.nav === view) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  if (view === "figures") openFigures();
  else clearTimeout(bibleTimer);
}

setupSearch();
setupImport();
setupFigures();
window.addEventListener("hashchange", showView);
showView();
loadStatus();
loadImport();
