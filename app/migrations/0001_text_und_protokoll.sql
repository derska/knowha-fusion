-- Schema Teil 1: Manuskripttext, Chunks mit Volltextindex, Protokoll der Modellaufrufe.
-- Story-Bibel, Zusammenfassungen, Prüfprotokoll und Entwürfe folgen in eigenen Migrationen (docs/bewertung.md, Abschnitt 6).

-- Ein Import eines Textexports
CREATE TABLE import_run (
    id                  INTEGER PRIMARY KEY,
    file_name           TEXT    NOT NULL,
    file_sha256         TEXT    NOT NULL,
    parser_version      TEXT    NOT NULL,
    imported_at         TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    chapters_new        INTEGER NOT NULL DEFAULT 0,
    chapters_changed    INTEGER NOT NULL DEFAULT 0,
    chapters_unchanged  INTEGER NOT NULL DEFAULT 0,
    chapters_removed    INTEGER NOT NULL DEFAULT 0
);

-- Kapitel mit vollem Text. content_hash entscheidet, ob ein Kapitel neu verarbeitet wird.
CREATE TABLE chapter (
    id            INTEGER PRIMARY KEY,
    ordinal       INTEGER NOT NULL,
    title         TEXT    NOT NULL,
    content_hash  TEXT    NOT NULL,
    text          TEXT    NOT NULL,
    word_count    INTEGER NOT NULL,
    updated_at    TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX chapter_ordinal ON chapter (ordinal);

-- Szene innerhalb eines Kapitels; Absätze von par_start bis par_end (gezählt ab 1 im Kapitel)
CREATE TABLE scene (
    id          INTEGER PRIMARY KEY,
    chapter_id  INTEGER NOT NULL REFERENCES chapter (id) ON DELETE CASCADE,
    ordinal     INTEGER NOT NULL,
    par_start   INTEGER NOT NULL,
    par_end     INTEGER NOT NULL,
    UNIQUE (chapter_id, ordinal)
);

-- Suchbare Textstücke: story (Absätze bis zur Szenengrenze) und fact (wenige Sätze)
CREATE TABLE chunk (
    id            INTEGER PRIMARY KEY,
    chapter_id    INTEGER NOT NULL REFERENCES chapter (id) ON DELETE CASCADE,
    scene_id      INTEGER REFERENCES scene (id) ON DELETE CASCADE,
    kind          TEXT    NOT NULL CHECK (kind IN ('story', 'fact')),
    ordinal       INTEGER NOT NULL,
    text          TEXT    NOT NULL,
    text_stemmed  TEXT    NOT NULL,
    par_start     INTEGER NOT NULL,
    par_end       INTEGER NOT NULL,
    embedding     BLOB
);
CREATE INDEX chunk_chapter ON chunk (chapter_id);

-- Volltextindex über die gestemmte Fassung; wird per Trigger mit chunk synchron gehalten
CREATE VIRTUAL TABLE chunk_fts USING fts5 (
    text_stemmed,
    content = 'chunk',
    content_rowid = 'id',
    tokenize = 'unicode61'
);

CREATE TRIGGER chunk_ai AFTER INSERT ON chunk BEGIN
    INSERT INTO chunk_fts (rowid, text_stemmed) VALUES (new.id, new.text_stemmed);
END;
CREATE TRIGGER chunk_ad AFTER DELETE ON chunk BEGIN
    INSERT INTO chunk_fts (chunk_fts, rowid, text_stemmed) VALUES ('delete', old.id, old.text_stemmed);
END;
CREATE TRIGGER chunk_au AFTER UPDATE OF text_stemmed ON chunk BEGIN
    INSERT INTO chunk_fts (chunk_fts, rowid, text_stemmed) VALUES ('delete', old.id, old.text_stemmed);
    INSERT INTO chunk_fts (rowid, text_stemmed) VALUES (new.id, new.text_stemmed);
END;

-- Jeder Aufruf des Sprachmodells mit Rohantwort oder Fehler (Muster aus duke-knowha, Tabelle llm_call)
CREATE TABLE llm_call (
    id              INTEGER PRIMARY KEY,
    purpose         TEXT    NOT NULL,
    prompt_version  TEXT,
    model           TEXT    NOT NULL,
    input_chars     INTEGER NOT NULL,
    response_text   TEXT,
    reasoning_text  TEXT,
    finish_reason   TEXT,
    tokens_in       INTEGER,
    tokens_out      INTEGER,
    duration_ms     INTEGER,
    error           TEXT,
    created_at      TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
