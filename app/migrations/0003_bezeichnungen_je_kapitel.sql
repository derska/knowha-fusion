-- Bezeichnungen wie „der Händler“ oder „die Südländer“ meinen in verschiedenen Kapiteln oft verschiedene Figuren.
-- Sie gelten deshalb nur im Kapitel, in dem sie vorkamen (chapter_id gesetzt). Eigennamen gelten überall
-- (chapter_id NULL). Regel in app/bible/quotes.py, is_descriptor.
--
-- SQLite kann die UNIQUE-Bedingung einer Spalte nicht ändern, daher wird die Tabelle neu angelegt.
-- Vorhandene Bezeichnungen (Artikel oder Possessivpronomen am Anfang) werden dem ersten Kapitel zugeordnet,
-- in dem ihre Figur belegt ist. Ohne Beleg bleiben sie allgemein.

CREATE TABLE figure_alias_neu (
    id          INTEGER PRIMARY KEY,
    figure_id   INTEGER NOT NULL REFERENCES figure (id) ON DELETE CASCADE,
    alias       TEXT    NOT NULL,
    alias_key   TEXT    NOT NULL,
    chapter_id  INTEGER REFERENCES chapter (id) ON DELETE CASCADE
);

INSERT INTO figure_alias_neu (id, figure_id, alias, alias_key, chapter_id)
SELECT a.id, a.figure_id, a.alias, a.alias_key,
       CASE WHEN lower(a.alias) LIKE 'der %' OR lower(a.alias) LIKE 'die %' OR lower(a.alias) LIKE 'das %' OR lower(a.alias) LIKE 'den %'
                 OR lower(a.alias) LIKE 'dem %' OR lower(a.alias) LIKE 'des %' OR lower(a.alias) LIKE 'ein %' OR lower(a.alias) LIKE 'eine %'
                 OR lower(a.alias) LIKE 'einer %' OR lower(a.alias) LIKE 'eines %' OR lower(a.alias) LIKE 'einem %' OR lower(a.alias) LIKE 'einen %'
                 OR lower(a.alias) LIKE 'mein %' OR lower(a.alias) LIKE 'meine %' OR lower(a.alias) LIKE 'meiner %' OR lower(a.alias) LIKE 'meinem %'
                 OR lower(a.alias) LIKE 'meinen %' OR lower(a.alias) LIKE 'meines %' OR lower(a.alias) LIKE 'dein %' OR lower(a.alias) LIKE 'deine %'
                 OR lower(a.alias) LIKE 'deiner %' OR lower(a.alias) LIKE 'deinem %' OR lower(a.alias) LIKE 'deinen %' OR lower(a.alias) LIKE 'deines %'
                 OR lower(a.alias) LIKE 'sein %' OR lower(a.alias) LIKE 'seine %' OR lower(a.alias) LIKE 'seiner %' OR lower(a.alias) LIKE 'seinem %'
                 OR lower(a.alias) LIKE 'seinen %' OR lower(a.alias) LIKE 'seines %' OR lower(a.alias) LIKE 'ihr %' OR lower(a.alias) LIKE 'ihre %'
                 OR lower(a.alias) LIKE 'ihrer %' OR lower(a.alias) LIKE 'ihrem %' OR lower(a.alias) LIKE 'ihren %' OR lower(a.alias) LIKE 'ihres %'
                 OR lower(a.alias) LIKE 'unser %' OR lower(a.alias) LIKE 'unsere %' OR lower(a.alias) LIKE 'unserer %' OR lower(a.alias) LIKE 'unserem %'
                 OR lower(a.alias) LIKE 'unseren %' OR lower(a.alias) LIKE 'unseres %' OR lower(a.alias) LIKE 'euer %' OR lower(a.alias) LIKE 'eure %'
                 OR lower(a.alias) LIKE 'eurer %' OR lower(a.alias) LIKE 'eurem %' OR lower(a.alias) LIKE 'euren %' OR lower(a.alias) LIKE 'eures %'
            THEN coalesce(
                (SELECT e.chapter_id FROM evidence e JOIN chapter c ON c.id = e.chapter_id
                 WHERE e.figure_id = a.figure_id ORDER BY c.ordinal LIMIT 1),
                (SELECT e.chapter_id FROM evidence e JOIN chapter c ON c.id = e.chapter_id
                 JOIN relation r ON r.id = e.relation_id
                 WHERE r.from_id = a.figure_id OR r.to_id = a.figure_id ORDER BY c.ordinal LIMIT 1))
       END
FROM figure_alias a;

DROP TABLE figure_alias;
ALTER TABLE figure_alias_neu RENAME TO figure_alias;
CREATE INDEX figure_alias_figure ON figure_alias (figure_id);
-- ein Eigenname gehört zu genau einer Figur, eine Bezeichnung je Kapitel zu genau einer
CREATE UNIQUE INDEX figure_alias_key ON figure_alias (alias_key, coalesce(chapter_id, 0));
