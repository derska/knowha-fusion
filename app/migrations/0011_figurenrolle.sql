-- Rolle einer Figur in der Geschichte, vom Autor gesetzt: haupt (Hauptcharakter), neben (Nebencharakter),
-- sonstige. NULL: noch nicht eingeordnet. Das Modell setzt keine Rolle.
ALTER TABLE figure ADD COLUMN role TEXT CHECK (role IN ('haupt', 'neben', 'sonstige'));
