-- Kapitelentwürfe aus Vorgaben des Autors (app/write/). Der Entwurf ist ein Vorschlag: Er ändert weder das Manuskript
-- noch Papyrus und wird nicht automatisch übernommen. Mehrere Fassungen derselben Vorgaben stehen nebeneinander.
--
-- after_ordinal: nach welchem Kapitel der Entwurf spielt (Kapitelnummer beim Schreiben; Kapitel können sich durch
-- spätere Importe verschieben, daher keine Fremdschlüssel). brief: Vorgaben als JSON. context: was das Modell gelesen
-- hat, als JSON (Kapitel, Figuren, Zeichenzahlen), damit der Autor es nachvollziehen kann.

CREATE TABLE draft (
    id              INTEGER PRIMARY KEY,
    after_ordinal   INTEGER,
    title           TEXT    NOT NULL DEFAULT '',
    brief           TEXT    NOT NULL,
    prompt_version  TEXT    NOT NULL,
    status          TEXT    NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'ok', 'error')),
    text            TEXT    NOT NULL DEFAULT '',
    truncated       INTEGER NOT NULL DEFAULT 0,  -- an der Längengrenze abgeschnitten, Text ist unvollständig
    edited          INTEGER NOT NULL DEFAULT 0,  -- vom Autor bearbeitet
    error           TEXT,
    context         TEXT    NOT NULL DEFAULT '{}',
    llm_call_id     INTEGER REFERENCES llm_call (id) ON DELETE SET NULL,
    duration_ms     INTEGER,
    created_at      TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at      TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX draft_created ON draft (created_at);
