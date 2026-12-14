-- Eintragungen des Autors zu Beziehungen.
--
-- Zeit einer Beziehung, vom Autor je Kapitel festgelegt. Hat Vorrang vor der Zeit, die das Modell aus den
-- Belegen liest, und überlebt erneutes Lesen (Belege werden dabei ersetzt, diese Tabelle nicht). Auch für Kapitel ohne Beleg.
CREATE TABLE relation_time (
    relation_id  INTEGER NOT NULL REFERENCES relation (id) ON DELETE CASCADE,
    chapter_id   INTEGER NOT NULL REFERENCES chapter (id) ON DELETE CASCADE,
    time_aspect  TEXT    NOT NULL CHECK (time_aspect IN ('besteht', 'frueher', 'beginnt', 'endet')),
    set_at       TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    PRIMARY KEY (relation_id, chapter_id)
);
CREATE INDEX relation_time_chapter ON relation_time (chapter_id);

-- Herkunft einer Beziehung: vom Modell vorgeschlagen oder vom Autor von Hand eingetragen (dann ohne Beleg gültig)
ALTER TABLE relation ADD COLUMN origin TEXT NOT NULL DEFAULT 'modell' CHECK (origin IN ('modell', 'autor'));
