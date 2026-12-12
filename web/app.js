"use strict";

// Startseite: Passagensuche, Kapitelübersicht, technischer Zustand. Ohne Build-Schritt, ohne Bibliotheken.
// Text aus der Datenbank wird nur als textContent eingesetzt, nie als HTML.

const de = (n) => n.toLocaleString("de-DE");
const $ = (id) => document.getElementById(id);

function warn(el, text) {
  el.textContent = text;
  el.className = "warn";
}

async function getJson(url) {
  const r = await fetch(url);
  if (!r.ok) {
    let detail = `HTTP ${r.status}`;
    try { detail = (await r.json()).detail || detail; } catch (e) { /* kein JSON */ }
    throw new Error(detail);
  }
  return r.json();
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
    if (!rows.length) {
      emptyRow(body, "Noch kein Kapitel importiert.");
      count.textContent = "· noch leer";
      $("not-imported").hidden = false;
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

const chaptersReady = loadChapters();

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

setupSearch();
loadStatus();
loadImport();
