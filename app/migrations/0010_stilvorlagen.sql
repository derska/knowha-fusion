-- Stilvorlagen: Passagen, an deren Stil sich ein Kapitelentwurf ausrichten soll (app/write/styles.py).
-- Der Text ist eine Kopie (aus dem Manuskript übernommen oder eingefügt), damit eine Vorlage auch nach einem neuen
-- Import gleich bleibt. chapter_ordinal und paragraph sagen nur, woher sie stammt.
CREATE TABLE style_template (
    id               INTEGER PRIMARY KEY,
    name             TEXT    NOT NULL,
    note             TEXT    NOT NULL DEFAULT '',
    text             TEXT    NOT NULL,
    chapter_ordinal  INTEGER,
    paragraph        INTEGER,
    created_at       TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at       TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
