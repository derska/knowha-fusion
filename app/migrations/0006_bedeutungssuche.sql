-- Bedeutungssuche (KH-005): Welches Modell den Vektor in chunk.embedding erzeugt hat. Ohne Eintrag oder mit
-- anderem Modell gilt das Stück als noch nicht eingebettet. Vektoren als float16, normiert (app/search/vectors.py).
ALTER TABLE chunk ADD COLUMN embedding_model TEXT;
CREATE INDEX chunk_embedding_model ON chunk (embedding_model);
