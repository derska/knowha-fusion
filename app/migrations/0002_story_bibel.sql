-- Story-Bibel Teil 1: Figuren, ihre Namen und Beziehungen, jede Angabe mit Beleg aus dem Kapiteltext.
-- Das Sprachmodell schlägt vor (status 'proposed'), der Autor bestätigt oder verwirft (docs/bewertung.md, Abschnitt 6).

CREATE TABLE figure (
    id           INTEGER PRIMARY KEY,
    name         TEXT    NOT NULL,
    description  TEXT    NOT NULL DEFAULT '',
    status       TEXT    NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed', 'confirmed', 'rejected')),
    created_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- Alle Namen einer Figur, auch der Hauptname. alias_key (app/bible/quotes.py, name_key) ist über alle Figuren
-- eindeutig: ein Name gehört zu genau einer Figur. So findet ein späteres Kapitel dieselbe Figur wieder.
CREATE TABLE figure_alias (
    id         INTEGER PRIMARY KEY,
    figure_id  INTEGER NOT NULL REFERENCES figure (id) ON DELETE CASCADE,
    alias      TEXT    NOT NULL,
    alias_key  TEXT    NOT NULL UNIQUE
);
CREATE INDEX figure_alias_figure ON figure_alias (figure_id);

-- Dauerhaftes Verhältnis zweier Figuren, gelesen als „von ist <kind> von zu“ (z. B. Jonte ist Nachbar von Ilka)
CREATE TABLE relation (
    id          INTEGER PRIMARY KEY,
    from_id     INTEGER NOT NULL REFERENCES figure (id) ON DELETE CASCADE,
    to_id       INTEGER NOT NULL REFERENCES figure (id) ON DELETE CASCADE,
    kind        TEXT    NOT NULL,
    kind_key    TEXT    NOT NULL,
    status      TEXT    NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed', 'confirmed', 'rejected')),
    created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    UNIQUE (from_id, to_id, kind_key),
    CHECK (from_id <> to_id)
);
CREATE INDEX relation_to ON relation (to_id);

-- Beleg: wörtliches Zitat mit Fundstelle, für genau eine Figur oder eine Beziehung.
-- paragraph zählt wie in der Passagensuche (1 = erster Absatz nach dem Titel).
CREATE TABLE evidence (
    id           INTEGER PRIMARY KEY,
    chapter_id   INTEGER NOT NULL REFERENCES chapter (id) ON DELETE CASCADE,
    paragraph    INTEGER NOT NULL,
    quote        TEXT    NOT NULL,
    note         TEXT    NOT NULL DEFAULT '',
    figure_id    INTEGER REFERENCES figure (id) ON DELETE CASCADE,
    relation_id  INTEGER REFERENCES relation (id) ON DELETE CASCADE,
    llm_call_id  INTEGER REFERENCES llm_call (id) ON DELETE SET NULL,
    CHECK ((figure_id IS NULL) <> (relation_id IS NULL))
);
CREATE INDEX evidence_chapter ON evidence (chapter_id);
CREATE INDEX evidence_figure ON evidence (figure_id);
CREATE INDEX evidence_relation ON evidence (relation_id);

-- Welches Kapitel in welchem Stand gelesen wurde. Weicht content_hash oder prompt_version ab, ist es neu zu lesen.
CREATE TABLE bible_reading (
    chapter_id      INTEGER PRIMARY KEY REFERENCES chapter (id) ON DELETE CASCADE,
    content_hash    TEXT    NOT NULL,
    prompt_version  TEXT    NOT NULL,
    status          TEXT    NOT NULL CHECK (status IN ('ok', 'error')),
    error           TEXT,
    figures         INTEGER NOT NULL DEFAULT 0,
    relations       INTEGER NOT NULL DEFAULT 0,
    dropped         INTEGER NOT NULL DEFAULT 0,  -- Angaben verworfen, weil der Beleg nicht im Kapitel steht
    duration_ms     INTEGER,
    read_at         TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
