-- Zeit einer Beziehung je Beleg, aus Sicht der Handlung im Kapitel: besteht, frueher (ehemalig), beginnt, endet.
-- Die Art der Beziehung bleibt ohne Zeitwort („Diener“), so entsteht über die Kapitel ein Verlauf.
-- Nur bei Belegen für Beziehungen gesetzt; Belege für Figuren haben keine Zeit (NULL).
ALTER TABLE evidence ADD COLUMN time_aspect TEXT CHECK (time_aspect IN ('besteht', 'frueher', 'beginnt', 'endet'));
UPDATE evidence SET time_aspect = 'besteht' WHERE relation_id IS NOT NULL;
