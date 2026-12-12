"use strict";

// Startseite: Passagensuche, Zustand, Kapitelliste. Ohne Build-Schritt, ohne Bibliotheken.
// Text aus der Datenbank wird nur als textContent eingesetzt, nie als HTML.

const de = (n) => n.toLocaleString("de-DE");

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
  const where = document.createElement("div");
  where.className = "where";
  const scene = h.scene ? ` · Szene ${h.scene}` : "";
  where.textContent = `Kapitel ${h.chapter_ordinal} · ${h.chapter_title}${scene} · Absatz ${h.paragraph}`;
  const p = document.createElement("p");
  p.append(markedText(h.text, h.marks));
  li.append(where, p);
  return li;
}

async function runSearch(q, mode, sort) {
  const summary = document.getElementById("search-summary");
  const list = document.getElementById("hits");
  summary.className = "summary";
  summary.textContent = "Suche läuft …";
  list.replaceChildren();
  try {
    const params = new URLSearchParams({ q, mode, sort });
    const r = await getJson(`api/search?${params}`);
    if (!r.total) {
      summary.textContent = "Keine Treffer.";
      return;
    }
    const shown = r.hits.length < r.total ? `, die ersten ${de(r.hits.length)} angezeigt` : "";
    summary.textContent = `${de(r.total)} Treffer${shown}`;
    list.append(...r.hits.map(hitItem));
  } catch (e) {
    warn(summary, `Suche fehlgeschlagen: ${e.message}`);
  }
}

function setupSearch() {
  const form = document.getElementById("search-form");
  const q = document.getElementById("q");
  const mode = document.getElementById("mode");
  const sort = document.getElementById("sort");

  // Suche steht in der Adresse, damit sie sich als Lesezeichen merken und neu laden lässt
  const params = new URLSearchParams(location.search);
  if (params.get("q")) {
    q.value = params.get("q");
    if (params.get("mode")) mode.value = params.get("mode");
    if (params.get("sort")) sort.value = params.get("sort");
    runSearch(q.value, mode.value, sort.value);
  }

  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const query = q.value.trim();
    if (!query) return;
    const next = new URLSearchParams({ q: query, mode: mode.value, sort: sort.value });
    history.replaceState(null, "", `?${next}`);
    runSearch(query, mode.value, sort.value);
  });
  // Sortierung oder Modus ändern: gleiche Suche neu
  for (const el of [mode, sort]) {
    el.addEventListener("change", () => { if (q.value.trim()) form.requestSubmit(); });
  }
}

// --- Zustand und Kapitel ---------------------------------------------------------------------

async function loadStatus() {
  const db = document.getElementById("db");
  const llm = document.getElementById("llm");
  try {
    const h = await getJson("api/health");
    db.textContent = `Schema ${h.db.schema_version}, ${de(h.db.chapters)} Kapitel`;
    if (h.llm.reachable) {
      const ctx = h.llm.max_context ? `, Kontext ${de(h.llm.max_context)} Tokens` : "";
      llm.textContent = `erreichbar, geladen: ${h.llm.loaded_model ?? "unbekannt"}${ctx}`;
    } else {
      warn(llm, "nicht erreichbar");
    }
  } catch (e) {
    warn(db, "Server nicht erreichbar");
    warn(llm, "Server nicht erreichbar");
  }
}

async function loadImport() {
  const el = document.getElementById("import");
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

function emptyRow(body, text, cls) {
  const tr = document.createElement("tr");
  const td = document.createElement("td");
  td.colSpan = 5;
  td.textContent = text;
  if (cls) td.className = cls;
  tr.append(td);
  body.replaceChildren(tr);
}

async function loadChapters() {
  const body = document.getElementById("chapters");
  try {
    const rows = await getJson("api/chapters");
    if (!rows.length) { emptyRow(body, "Noch kein Kapitel importiert."); return; }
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
  } catch (e) {
    emptyRow(body, "Kapitel nicht lesbar", "warn");
  }
}

setupSearch();
loadStatus();
loadImport();
loadChapters();
