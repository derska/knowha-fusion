-- Story-Bibel Teil 2: Orte, Ereignisse und Merkmale von Figuren, jede Angabe mit Beleg aus dem Kapiteltext.
-- Gelesen in einem eigenen Durchgang je Kapitel (app/bible/world.py), nach den Figuren, damit Beteiligte und
-- Merkmale bekannten Figuren zugeordnet werden können. Muster wie Teil 1: das Modell schlägt vor, der Autor entscheidet.

CREATE TABLE place (
    id           INTEGER PRIMARY KEY,
    name         TEXT    NOT NULL,
    description  TEXT    NOT NULL DEFAULT '',
    status       TEXT    NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed', 'confirmed', 'rejected')),
    created_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- Namen eines Orts. Bezeichnungen („die Küche“, „der Hafen“) gelten wie bei Figuren nur in ihrem Kapitel.
CREATE TABLE place_alias (
    id          INTEGER PRIMARY KEY,
    place_id    INTEGER NOT NULL REFERENCES place (id) ON DELETE CASCADE,
    alias       TEXT    NOT NULL,
    alias_key   TEXT    NOT NULL,
    chapter_id  INTEGER REFERENCES chapter (id) ON DELETE CASCADE
);
CREATE INDEX place_alias_place ON place_alias (place_id);
CREATE UNIQUE INDEX place_alias_key ON place_alias (alias_key, coalesce(chapter_id, 0));

-- Merkmal einer Figur („Augenfarbe: grün“). Ein Wert je Figur und Merkmal nur einmal; Belege in world_evidence.
CREATE TABLE fact (
    id             INTEGER PRIMARY KEY,
    figure_id      INTEGER NOT NULL REFERENCES figure (id) ON DELETE CASCADE,
    attribute      TEXT    NOT NULL,
    attribute_key  TEXT    NOT NULL,
    value          TEXT    NOT NULL,
    value_key      TEXT    NOT NULL,
    status         TEXT    NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed', 'confirmed', 'rejected')),
    created_at     TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at     TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    UNIQUE (figure_id, attribute_key, value_key)
);

-- Ereignis: gehört zu genau einer Stelle im Buch und trägt seinen Beleg selbst.
-- others: Beteiligte, die (noch) keiner Figur zugeordnet sind, als Text, durch Komma getrennt.
CREATE TABLE event (
    id           INTEGER PRIMARY KEY,
    chapter_id   INTEGER NOT NULL REFERENCES chapter (id) ON DELETE CASCADE,
    paragraph    INTEGER NOT NULL,
    summary      TEXT    NOT NULL,
    summary_key  TEXT    NOT NULL,
    story_time   TEXT    NOT NULL DEFAULT '',
    place_id     INTEGER REFERENCES place (id) ON DELETE SET NULL,
    others       TEXT    NOT NULL DEFAULT '',
    quote        TEXT    NOT NULL,
    status       TEXT    NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed', 'confirmed', 'rejected')),
    llm_call_id  INTEGER REFERENCES llm_call (id) ON DELETE SET NULL,
    created_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX event_chapter ON event (chapter_id);
CREATE INDEX event_place ON event (place_id);

CREATE TABLE event_figure (
    event_id   INTEGER NOT NULL REFERENCES event (id) ON DELETE CASCADE,
    figure_id  INTEGER NOT NULL REFERENCES figure (id) ON DELETE CASCADE,
    PRIMARY KEY (event_id, figure_id)
);
CREATE INDEX event_figure_figure ON event_figure (figure_id);

-- Beleg für einen Ort oder ein Merkmal (wie evidence für Figuren und Beziehungen)
CREATE TABLE world_evidence (
    id           INTEGER PRIMARY KEY,
    chapter_id   INTEGER NOT NULL REFERENCES chapter (id) ON DELETE CASCADE,
    paragraph    INTEGER NOT NULL,
    quote        TEXT    NOT NULL,
    note         TEXT    NOT NULL DEFAULT '',
    place_id     INTEGER REFERENCES place (id) ON DELETE CASCADE,
    fact_id      INTEGER REFERENCES fact (id) ON DELETE CASCADE,
    llm_call_id  INTEGER REFERENCES llm_call (id) ON DELETE SET NULL,
    CHECK ((place_id IS NULL) <> (fact_id IS NULL))
);
CREATE INDEX world_evidence_chapter ON world_evidence (chapter_id);
CREATE INDEX world_evidence_place ON world_evidence (place_id);
CREATE INDEX world_evidence_fact ON world_evidence (fact_id);

-- Lesestand des zweiten Durchgangs, wie bible_reading
CREATE TABLE world_reading (
    chapter_id      INTEGER PRIMARY KEY REFERENCES chapter (id) ON DELETE CASCADE,
    content_hash    TEXT    NOT NULL,
    prompt_version  TEXT    NOT NULL,
    status          TEXT    NOT NULL CHECK (status IN ('ok', 'error')),
    error           TEXT,
    places          INTEGER NOT NULL DEFAULT 0,
    events          INTEGER NOT NULL DEFAULT 0,
    facts           INTEGER NOT NULL DEFAULT 0,
    dropped         INTEGER NOT NULL DEFAULT 0,
    duration_ms     INTEGER,
    read_at         TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- Vom Autor als „kein Widerspruch“ erklärt: gilt für genau diese Werte (values_key). Kommt ein Wert dazu oder
-- fällt einer weg, erscheint die Warnung wieder.
CREATE TABLE contradiction_ok (
    figure_id      INTEGER NOT NULL REFERENCES figure (id) ON DELETE CASCADE,
    attribute_key  TEXT    NOT NULL,
    values_key     TEXT    NOT NULL,
    decided_at     TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    PRIMARY KEY (figure_id, attribute_key)
);
