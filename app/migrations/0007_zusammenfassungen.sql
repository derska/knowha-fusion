-- Kapitelzusammenfassungen (KH-007). Eine je Kapitel, vom Modell geschrieben oder vom Autor bearbeitet.
-- source_hash: Kapiteltext, zu dem die Zusammenfassung passt. Weicht er vom aktuellen content_hash ab, ist sie
-- veraltet. Eine vom Autor bearbeitete (edited = 1) wird dann nicht neu geschrieben, sondern zum Prüfen angezeigt.
CREATE TABLE summary (
    chapter_id      INTEGER PRIMARY KEY REFERENCES chapter (id) ON DELETE CASCADE,
    text            TEXT    NOT NULL DEFAULT '',
    source_hash     TEXT    NOT NULL,
    prompt_version  TEXT    NOT NULL,
    status          TEXT    NOT NULL CHECK (status IN ('ok', 'error')),
    error           TEXT,
    edited          INTEGER NOT NULL DEFAULT 0 CHECK (edited IN (0, 1)),
    llm_call_ids    TEXT    NOT NULL DEFAULT '',   -- Aufrufe in llm_call, durch Komma getrennt
    duration_ms     INTEGER,
    updated_at      TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
