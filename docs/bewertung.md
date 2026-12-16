# Bewertung der Vorprojekte (Phase 0)

Stand: 2026-12-10 · Grundlage: Code von `chroma-knowha` (Stand 2026-11-16) und `duke-knowha` (Stand 2026-11-27), Auftrag und Antworten des Autors in [intro.md](intro.md).

**Wie geprüft wurde:** Code und Tests gelesen. **Nichts wurde ausgeführt.** Die Vorprojekte sind nur zum Lesen da. `duke-knowha` braucht für die meisten Tests eine Postgres-Instanz in k3s. Aussagen „funktioniert“ heißen hier: Der Code ist dafür vorhanden und schlüssig. Ob er läuft, ist damit nicht belegt.

## Kurzfassung

- **Empfehlung: einen neuen, schlanken Kern bauen und Bausteine aus beiden Projekten übernehmen.** Keines der beiden Projekte taugt als Basis zum Weiterbauen.
- `chroma-knowha` passt fachlich (Romantext, Suche, sehr guter Backlog), ist aber ein kleiner Prototyp ohne Tests, ohne Kapitelstruktur und mit instabilen IDs.
- `duke-knowha` ist handwerklich deutlich reifer (Belegkette, tolerantes Laden, Zitatprüfung, unveränderliches Prüfprotokoll, rund 700 Tests). Es ist aber zu rund 80 % fachgebunden (PMESII, Prognose, Länder, Ground Truth) und hat **gar keine Suche**: Die Vektorspalte `passage.embedding` wird nie befüllt.
- **Speicher: SQLite** (Volltext mit FTS5, Vektoren als BLOB, Story-Bibel als Tabellen) in einer Datei. Kein ChromaDB, kein PostgreSQL.
- **GPU:** strata belegt die GPU vollständig und bietet keine Embeddings. 32.000 Tokens Kontext reichen und sind bei strata resident. Embeddings (bge-m3, quantisiert) laufen auf der CPU, der Reranker erst, wenn der Testkatalog ihn rechtfertigt. Der Arbeitsspeicher ist knapp (≈ 4 GB frei).
- Das ganze Manuskript (ca. 200.000–250.000 Tokens) passt in keinen Kontext. Suche, Zusammenfassungen und Story-Bibel sind deshalb Kern, nicht Zusatz.

---

## 1. Bestandsaufnahme

### chroma-knowha

| | |
|---|---|
| Umfang | Dual-Version: Importer 340 Zeilen, Flask-App 412 Zeilen, Oberfläche 521 Zeilen. Daneben eine ältere Einzelversion (≈500 Zeilen), die nicht mehr gebraucht wird. |
| Tests | keine |
| Historie | 27 Commits |

**Was der Code tatsächlich kann:**
- `.txt`-Dateien eines Ordners einlesen und zweifach zerlegen: Story-Chunks (Absätze bis ≈380 Tokens, Überlappung) und Fakten-Chunks (Fenster aus 2 Sätzen, ≈110 Tokens). Einbettung mit `bge-m3`, Ablage in zwei Chroma-Collections.
- Frage beantworten: Fragetyp per Regex (Fakt oder Story), Kandidaten aus beiden Collections, MMR auf Story-Treffer, Reranking mit `bge-reranker-base` auf der CPU, Prompt mit gekürzten Auszügen, Antwort vom OpenAI-kompatiblen Endpunkt (LM Studio), auch als Stream.
- Deployment in k3s per Kustomize (base + Overlays DEV/PROD).

**Mängel, im Code geprüft:**
- **Keine Kapitel und Szenen.** Fundstelle ist „Datei, Chunk-Nummer“. Frage 1 des Ziels („mit Fundstelle Kapitel, Szene“) ist damit nicht erfüllbar.
- **IDs sind durchnummeriert** (`datei::story::17`). Nach einer Textänderung verschieben sie sich, alte Chunks bleiben, neue werden übersprungen. Die Datenbank veraltet still (so auch in KH-004 beschrieben).
- Der Importer ist Skriptcode auf Modulebene: ohne Funktionen, `main` oder Testbarkeit.
- Fakten-Chunks überlappen doppelt (Satzfenster plus Zeichenüberlappung). Das bläht den Index auf.
- Ins Reranking kommen nur die ersten 40 Kandidaten. Bei Faktenfragen sind das ausschließlich Fakten-Chunks. MMR-Lambda 0,25 gewichtet Vielfalt dreimal stärker als Relevanz (so auch in KH-006 beschrieben).
- Der Gesamtkontext wird hart nach Zeichen abgeschnitten. Dabei kann ein Auszug samt Quellenangabe mitten im Text enden.
- `torch==2.3.1` kann die RTX 5090 nicht nutzen (siehe KH-011).
- Die Fehlerbehebungen aus KH-001 sind laut Code und Commit eingebaut (`import re`, Abfrage der IDs, Dockerfile startet die Dual-App). Im Ticket steht noch „Offen“. Ob Chroma 1.4.1 Listen in Metadaten (`entities`) annimmt, ist ungeprüft.

**Stärke:** Der Backlog (`Tickets/`) ist durchdacht und deckt sich fast vollständig mit dem Ziel. Er ist der wertvollste Teil des Projekts.

### duke-knowha (A.R.G.U.S.)

| | |
|---|---|
| Umfang | Backend ≈10.500 Zeilen Python (FastAPI, SQLAlchemy, Alembic, 16 Migrationen), Oberfläche ≈8.200 Zeilen JS ohne Build-Schritt |
| Tests | ≈700 pytest-Funktionen (≈13.200 Zeilen) und 37 Prüfskripte für die Oberfläche. Nur 9 Testdateien laufen ohne Datenbank. Die ganze Suite dauert laut README über 10 Minuten und ist „nicht nach jeder Änderung gelaufen“. |
| Historie | 1.069 Commits in 5 Tagen (Hackathon) |

**Was der Code tatsächlich kann:**
- Dokumente (PDF mit OCR, DOCX, XLSX) in Abschnitte mit Fundstelle zerlegen und in Teile bis 60.000 Zeichen bündeln (`textextract.py`).
- Pro Teil eine Anfrage an das Modell schicken. Die Rohantwort wird als `llm_call` gespeichert, die Prompt-Version am Lauf vermerkt.
- Antworten tolerant laden: Fehlerhaftes JSON wird Objekt für Objekt gelesen, nur fehlende Klammern werden ergänzt, nichts wird erraten (`lenient_json.py`, gut getestet). Danach Prüfung gegen ein Pydantic-Schema mit Ersatzwerten (`schema.py`).
- **Zitatprüfung:** Jede Aussage muss ein wörtliches Zitat haben, das im Dokument steht. Der Abgleich ist tolerant gegenüber Typografie, Leerraum und Silbentrennung. Ein Zitat an falscher Fundstelle wird umgehängt, ein fehlendes Zitat erzeugt eine Warnung (`load.py`, `quote_forms`/`quote_in_text`). Dieselben Testfälle gelten für Backend und Oberfläche (`zitatabgleich-faelle.json`).
- Namensabgleich über einen normalisierten Schlüssel (Umlaute, Bindestriche, Akzente; `name_key`).
- Muster „Vorschlag → Beleg → Bestätigung“: Status `Proposed`, Prüf-Aktionen (bestätigen, verwerfen, bearbeiten, zusammenführen), Regel-Warnungen (kein Beleg, Widerspruch, geringe Sicherheit). Ein **unveränderliches Prüfprotokoll** (Datenbank-Trigger verbietet UPDATE und DELETE).
- Läufe fortsetzen nach Neustart, Advisory Locks, Abbruch.
- Graphansicht (force-graph 2D/3D, ≈1.000 Zeilen) mit Klick auf Belege.

**Grenzen für knowha-fusion:**
- **Keine Suche, kein RAG.** Es gibt kein Embedding, keine Volltextsuche und keine Frage-Antwort-Funktion. Das Chatfenster zeigt laut README feste Beispielantworten.
- Der größte Teil ist fachgebunden: PMESII-Domänen, Systemelemente nach TOPFAS, Relationsklassen, Prognose und Glaskugel, Länder, Ground Truth, Quellenzuverlässigkeit A–F, OCR.
- Betrieb: PostgreSQL mit pgvector, pgAdmin, Ansible, zwei Container, Nginx. Für einen einzelnen Autor ist das zu viel.
- Modellzugang über T Cloud (externer Dienst, hier ausgeschlossen). `LLMClient` verlangt zwingend einen API-Key.
- Laut eigenem README sind viele Funktionen nur mit Beispieldaten geprüft.

**Codequalität:** hoch für einen Hackathon. Docstrings mit Begründung und Ticketbezug, Konfiguration über `pydantic-settings`, reine Funktionen getrennt von Datenbankzugriff (`plan_document` / `write_plan`), Tests mit erfundenen Daten. Schwächen: sehr große Module (`load.py` 1.092 Zeilen), viel Fachlogik verflochten, Tests hängen überwiegend an Postgres.

## 2. Abgleich mit dem Ziel

| Ziel | chroma-knowha | duke-knowha |
|---|---|---|
| 1 Auskunft mit Fundstelle | **Kern vorhanden:** Dual-Chunking, Vektor-Suche, Reranker, Prompt. Fundstelle nur als Datei und Chunk. | keine Suche. Beiträge: Zitatprüfung (Antwort belegt?), Belegkette, tolerantes Laden für die Story-Bibel |
| 2 Überarbeiten (mit Diff) | nichts | nichts Direktes. Brauchbar: Prompt-Versionierung, `llm_call`-Protokoll, Teilen langer Texte |
| 3 Schreiben | nichts | nichts Direktes. Brauchbar: Muster „Vorschlag, Autor entscheidet“ |
| 4 Unterstützen, nicht ersetzen | – | **passt genau:** Status `Proposed`, Prüf-Aktionen, Prüfprotokoll |
| Story-Bibel (Grundlage für 1 und 3) | Ticket KH-008, kein Code | Extraktion mit Schema und Beleg, Alias-Abgleich, Widerspruchswarnungen, Graphansicht. Das alles für ein anderes Fachmodell, aber das Muster lässt sich übertragen. |

Ergebnis: Für Ziel 1 liefert chroma die Suchlogik, duke die Belegprüfung. Für die Story-Bibel liefert duke das Muster. Für die Ziele 2 und 3 gibt es in keinem Projekt Code. Sie entstehen neu.

## 3. Speicher und Suche

Größenordnung: 830 KB Text ergeben etwa 2.000–2.500 Story-Chunks und 10.000–15.000 Fakten-Chunks. Bei 1.024 Dimensionen (bge-m3) sind das unter 100 MB Vektoren. Eine Brute-Force-Suche über alle Vektoren dauert mit numpy wenige Millisekunden. Ein Vektorindex ist bei dieser Größe nicht nötig.

| Kriterium | ChromaDB | PostgreSQL + pgvector | **SQLite (FTS5 + Vektoren)** |
|---|---|---|---|
| Hybride Suche | nur Vektor. Volltext bräuchte einen zweiten Speicher, der synchron gehalten werden muss (KH-005) | Volltext und Vektor in einer DB. Deutsches Stemming eingebaut. | FTS5 und Vektoren in einer Datei. Stemming in Python (Snowball) in eigener Spalte |
| Story-Bibel mit Beziehungen | ungeeignet: nur Metadaten, keine Relationen | sehr gut | gut: relationale Tabellen, Fremdschlüssel, Trigger für das Prüfprotokoll |
| Betriebsaufwand | eingebettet, aber schwere Abhängigkeiten | eigener Dienst, Passwörter, Backup, Migrationen, in duke mit Ansible | **minimal:** eine Datei, Backup = Datei kopieren |
| Kapitel-Updates | löschen nach Metadaten möglich, aber zwei Speicher | Transaktionen | Transaktionen. Kapitel löschen und neu anlegen ist ein einziger Vorgang |
| Fundstellen | Metadaten | Spalten | Spalten |

**Empfehlung: SQLite.** Eine Datei enthält Text, Chunks, Volltextindex, Vektoren, Zusammenfassungen, Story-Bibel und Protokoll. Vektoren als BLOB, Suche mit numpy. Die Erweiterung `sqlite-vec` erst dann, wenn es nötig wird. PostgreSQL brächte nur dann einen Vorteil, wenn mehrere Prozesse gleichzeitig schreiben. Das ist hier nicht der Fall (Regel 8: ein Werkzeug für einen Autor).

## 4. Was passt in den GPU-Speicher?

**Kontextbedarf** (Annahme: deutscher Text ≈ 1,6 Tokens pro Wort; Kapitelzahl unbekannt, hier 40 Kapitel à ≈3.000 Wörter):

| Aufgabe | Bestandteile | Tokens (geschätzt) |
|---|---|---|
| Auskunft | Systemprompt, 6–12 Auszüge, Story-Bibel-Treffer, Frage, Antwort | 6.000–12.000 |
| Überarbeiten | Kapitel (≈5.000) + Anweisung + Story-Bibel-Auszug + überarbeitetes Kapitel (≈5.000) | 12.000–18.000 |
| Kapitel schreiben | Story-Bibel-Auszug (≈5.000), Zusammenfassungen der relevanten Kapitel (≈6.000), vorheriges Kapitel im Volltext (≈5.000), Vorgaben (≈1.000), Entwurf (≈6.000) | 23.000–28.000 |
| Ganzes Manuskript | – | 200.000–250.000, passt nicht |

**Ziel: 32.000 Tokens Kontext**, besser 48.000–64.000 als Reserve.

**strata, gemessen am 2026-12-10** (`/health`, `/v1/models`, `/metrics` sowie drei Prüfaufrufe mit einem erfundenen Satz):

| Befund | Wert | Folge |
|---|---|---|
| Adresse, Zugang | `http://192.168.1.208:8080/v1`, API-Key nötig | Key in `.env` (`LLM_API_KEY`), von DEV und PROD erreichbar |
| Modell | `qwen3.8-flash-next-iq3_s`, Mixture-of-Experts, 3-Bit (IQ3_S), Version strata 0.1.69 | Qualität beim Schreiben auf Deutsch mit dem Testkatalog prüfen |
| Kontext | 131.072 Tokens, davon 32.768 Tokens KV-Cache resident im GPU-Speicher (int8), Prefill in Blöcken zu 8.192 | Zielwert 32.000 Tokens passt. Darüber ist es möglich, aber vermutlich langsamer |
| Geschwindigkeit | ≈ 230 Tokens/s beim Erzeugen (mit spekulativem Dekodieren), Prefill ≈ 290 Tokens/s gemessen bei sehr kurzem Prompt | Ein Kapitelentwurf (≈ 6.000 Tokens) dauert grob eine halbe Minute plus Denkzeit. Prefill bei langem Kontext erst noch messen |
| Denkphase | Das Modell denkt vor der Antwort (`reasoning_content`). Im Test waren 241 von 340 Ausgabetokens Denktokens. Bei `max_tokens: 200` brach die Antwort ab | `max_tokens` großzügig setzen. Denktokens nie als Antwort anzeigen |
| Strukturierte Ausgabe | `response_format: json_schema` funktioniert. strata hängt das Schema an den Prompt an und prüft die Antwort (Fehler `structured_output_failed` bei Abbruch). Im Test kamen gültiges JSON und wörtliche Zitate | gut für Story-Bibel und Zusammenfassungen. Tolerantes Laden und Zitatprüfung (duke) trotzdem behalten |
| Embeddings, Reranking | **nicht vorhanden** (`/v1/embeddings`, `/v1/rerank` → 404) | eigene Modelle nötig |
| GPU-Speicher | **33,3 von 34,2 GB belegt, ≈ 0,9 GB frei.** strata nutzt den Rest elastisch als Cache für Experten (`expert_cache` ≈ 23 GB) | auf der GPU ist kein Platz für bge-m3 oder einen Reranker |
| Arbeitsspeicher | **≈ 62,8 von 66,8 GB belegt** (strata hält ≈ 47 GB als Arena im RAM) | auch auf der CPU wird es eng, siehe unten |

**Folge für Embeddings und Reranker:** Beide laufen auf der CPU im eigenen Container. Der Speicher reicht dafür nur, wenn sie klein gehalten werden:

- **bge-m3 quantisiert** (ONNX int8, ≈ 0,6 GB statt ≈ 2,3 GB in fp32). Die Abfrage einer einzelnen Frage dauert auf der CPU Millisekunden bis wenige zehntel Sekunden. Der erste Import des ganzen Manuskripts (≈ 15.000 Chunks) dauert auf der CPU geschätzt 10–30 Minuten, danach werden nur geänderte Kapitel neu eingebettet.
- **Reranker zunächst weglassen** und erst mit dem Testkatalog entscheiden, ob er sich lohnt. Die hybride Suche (FTS5 + Vektor) gleicht einen Teil seines Nutzens aus.
- Ob die ≈ 4 GB freier RAM real sind oder ob ein Teil davon Cache ist, den das System freigeben kann, ist mit `free -h` auf dem Server zu prüfen. Falls es zu eng wird: strata die Arena um einige GB verkleinern lassen (Entscheidung des Autors, strata-Einstellung).

**Nachtrag 2026-12-12, strata umgestellt:** Adresse jetzt `http://192.168.1.208:1234/v1`, **ohne API-Key**, Modell `qwen4-35b-a3b-ud-q8_k_xl` (8-Bit). Kontext weiter 131.072 Tokens, davon 32.768 KV-resident (int8). GPU 31,2 von 31,8 GB belegt, RAM 50,5 von 62,2 GB belegt (≈ 11 GB frei, Embeddings auf der CPU passen damit besser als oben befürchtet). Ein Messaufruf (Figuren und Beziehungen aus Kapitel 2 des erfundenen Beispielromans, JSON-Schema): 547 Tokens ein, 1.565 aus (davon ein Großteil Denkphase), **6,1 s**, gültiges JSON beim ersten Versuch, alle 8 Belege wörtlich im Kapiteltext. Beobachtung: Das Modell nennt neben festen Beziehungen auch Handlungen im Moment („bringt Tee“, „schweigt über den Umschlag“). Das Schema der Story-Bibel muss Beziehungen und Ereignisse trennen. **Echter Lauf über das Manuskript (2026-12-14, vom Autor):** rund **1 Minute je Kapitel** (Prompt `figuren-1`, Denkphase eingeschlossen). Befund: Bezeichnungen wie „der Händler“ oder „die Südländer“ meinen in verschiedenen Kapiteln verschiedene Figuren, wurden aber über den Namen zusammengelegt. Abhilfe: Bezeichnungen mit Artikel oder Possessivpronomen gelten nur im eigenen Kapitel (Migration 0003), Beziehungen lassen sich in der Oberfläche korrigieren.

**Kontextbedarf und Modell passen zusammen:** Für Auskunft, Überarbeiten und Schreiben reichen 32.000 Tokens. Das deckt sich mit dem residenten KV-Cache von strata. Die Frage „Was passt zusammen in 32 GB?“ stellt sich damit nicht mehr: Die GPU gehört strata, die Suche läuft auf der CPU.

## 5. Empfehlung

**Neuer Kern, Bausteine übernehmen.**

- **Verschmelzen** hieße, aus duke rund 80 % zu löschen und eine Suche nachzurüsten, die es dort nicht gibt. Dazu käme der Betrieb von Postgres und Ansible für einen Nutzer.
- **chroma weiterbauen** hieße, praktisch alles neu zu schreiben (Kapitel, IDs, Speicher, Tests). Übrig blieben die Ideen und der Backlog.
- **Neuer Kern:** FastAPI + SQLite + statische Oberfläche ohne Build, ein Container. Die Bausteine werden gezielt kopiert und angepasst. Die Herkunft steht im Commit oder in der Doku (Regel 1).

### Bausteine

| Baustein | Herkunft | Umbau |
|---|---|---|
| OpenAI-kompatibler Client mit Wiederholung bei 429, klaren Fehlern, ohne Key im Log | duke `backend/app/llm/client.py` | API-Key optional (strata), Standardwerte auf strata, Streaming ergänzen (SSE-Parser aus chroma `ask_selected_cdb_dual.py`), Temperatur einstellbar |
| Tolerantes JSON-Laden | duke `llm/lenient_json.py` + Tests | erlaubte Listen und Schlüssel als Parameter statt fest (`LISTS`, `TOP_KEYS`) |
| Zitatprüfung | duke `llm/load.py` (`normalize`, `quote_forms`, `quote_in_text`), `tests/data/zitatabgleich-faelle.json` | herauslösen in ein eigenes Modul. OCR-Abgleich entfällt. Neu: für Antworten und Story-Bibel gegen Kapiteltext prüfen |
| Zitat in der Oberfläche markieren | duke `app/ui/quote-match.js` | unverändert, mit gemeinsamen Testfällen |
| Namens- und Alias-Schlüssel | duke `load.py` (`name_key`) | unverändert, für Figuren und Orte |
| Antwortschema mit Pydantic und Ersatzwerten | duke `llm/schema.py` (Muster) | neu schreiben für das Story-Bibel-Schema (Figur, Ort, Fakt, Beziehung, Ereignis) |
| Prompt-Versionierung, Protokoll jedes Modellaufrufs | duke `prompts/`, `llm_call`, `PIPELINE_RUN.prompt_version` | als Tabelle in SQLite |
| Vorschlag → Beleg → Bestätigung, unveränderliches Prüfprotokoll | duke `review_actions.py`, `review_events.py`, Migration 0004 | stark vereinfacht. Trigger in SQLite statt PL/pgSQL. Nur die Entitäten der Story-Bibel |
| Regel-Warnungen → Widersprüche | duke `rule_warnings.py` (Muster) | neu: widersprüchliche Werte desselben Merkmals einer Figur |
| Lange Texte in Teile zerlegen | duke `textextract.py` (`split_parts`, `_split_text`) | für Kapitel, die nicht in einen Aufruf passen |
| Konfiguration aus `.env` | duke `config.py` (Muster, `pydantic-settings`) | neue Variablen (strata-URL, Modell, Kontextgrenzen, Gerät für Embeddings) |
| Story- und Fakten-Chunking | chroma `import_files_in_db_dual.py` | als Funktionen mit Tests. Szenengrenzen einhalten, Abkürzungsliste beim Satz-Split, doppelte Überlappung entfernen |
| Such-Pipeline (Kandidaten, MMR, Reranker, Prompt „sag, was fehlt“) | chroma `app/ask_selected_cdb_dual.py` | Pool anteilig aus Story, Fakten und Volltext (RRF), MMR-Lambda einstellbar, Kontext auszugsweise statt hart abschneiden, Kapitel-Filter („bis Kapitel 9“) |
| k3s-Manifeste (Kustomize, DEV/PROD) | chroma `knowha-k3s/` | ein Deployment, hostPath für die SQLite-Datei, `LMSTUDIO_URL` wird zu `LLM_BASE_URL` |
| Backlog | chroma `Tickets/` | siehe Abschnitt 6 |
| Graphansicht (Beziehungen der Figuren) | duke `app/graph.js`, `app/vendor/force-graph.min.js` (nur als Vorbild) | umgesetzt ohne force-graph: eigenes SVG mit kleiner Kräftesimulation in `web/app.js`. Für einige Dutzend Figuren reicht das, die Bibliothek (≈200 KB, Canvas) wäre schwerer zugänglich (Tastatur, Bildschirmleser) und eine weitere Abhängigkeit. Erst bei Hunderten Figuren neu prüfen |

**Nicht übernommen:** aus duke alles zu PMESII, Systemelementen nach TOPFAS, Prognose und Glaskugel, Ländern, Ground Truth, Quellenzuverlässigkeit, OCR, PDF- und XLSX-Lesen, Postgres, Ansible, pgAdmin, Nginx-Container, Demo-Daten, Manual, Branding. Aus chroma: ChromaDB, die Einzelversion, `naive_entities`, das Regex-Routing der Fragetypen als harte Weiche, die Oberfläche (wird neu gebaut).

## 6. Vorschlag für Aufbau und Datenmodell

### Aufbau

```text
knowha-fusion/
  app/              Python-Paket (FastAPI)
    config.py       Einstellungen aus .env
    db.py           SQLite, Migrationen aus app/migrations/ (nummerierte SQL-Dateien, PRAGMA user_version)
    importer/       Textexport lesen → Kapitel → Szenen → Chunks, Hash je Kapitel
    search/         Embeddings, FTS5, Fusion (RRF), Reranker
    llm/            Client, tolerantes JSON, Zitatprüfung, Prompts laden
    bible/          Story-Bibel: Extraktion, Abgleich, Widersprüche, Prüf-Aktionen
    write/          Überarbeiten und Schreiben, Diff
    api/            Routen
  web/              Oberfläche: HTML, CSS, JS ohne Build, Bibliotheken lokal
  prompts/          versionierte Prompts (<aufgabe>_v<n>.md)
  tests/            pytest, nur erfundene Beispieltexte (tests/data/beispielroman.txt)
  eval/             Auswertungsskript und Vorlage; die echten Testfragen liegen außerhalb des Repos
  deploy/k3s/       Kustomize base + overlays/dev, overlays/prod
  docs/
```

Ein Container: FastAPI mit Uvicorn liefert API und `web/` aus. Die Daten (SQLite-Datei, Modell-Cache, Export) liegen auf einem Volume.

**Wichtig für den Datenschutz (Regel 3):** Auch die Testfragen verraten den Inhalt des Romans („Mara hat grüne Augen, Kapitel 3“). Der echte Katalog liegt deshalb wie das Manuskript außerhalb des Repos (z. B. `/data/eval/testfragen.yaml`). Im Repo steht nur eine Vorlage mit erfundenen Fragen zum Beispielroman.

### Datenmodell (SQLite)

```text
Text
  import_run     id, file_sha256, imported_at, parser_version, embed_model, chunk_params
  chapter        id, ordinal, title, content_hash, text, word_count, updated_at
  scene          id, chapter_id, ordinal, text, par_start, par_end
  chunk          id, chapter_id, scene_id, kind (story|fact), ordinal, text, text_stemmed,
                 par_start, par_end, embedding (BLOB)
  chunk_fts      FTS5 über chunk.text_stemmed (content=chunk)

Überblick
  summary        chapter_id, text, source_hash, prompt_version, edited_by_author, stale

Story-Bibel (alles mit status: proposed | confirmed | rejected)
  entity         id, kind (person|place|object|group), name, description, status
  entity_alias   entity_id, alias, name_key
  fact           id, entity_id, attribute, value, chapter_id, scene_id, quote, quote_found,
                 status, llm_call_id
  relationship   id, source_entity_id, target_entity_id, type, description,
                 chapter_id, quote, status
  event          id, description, chapter_id, scene_id, story_time, status
  event_entity   event_id, entity_id, role
  warning        id, kind (contradiction|no_quote|…), subject_type, subject_id, message, state

Kontrolle
  review_event   id, subject_type, subject_id, action, before, after, created_at
                 (nur anfügen; Trigger verbietet UPDATE und DELETE)
  llm_call       id, purpose, prompt_version, model, input_chars, response_raw,
                 tokens_in, tokens_out, duration_ms, error, created_at

Schreiben
  draft          id, kind (revise|write), chapter_id, instruction, input_text, output_text,
                 model, prompt_version, created_at, decision (open|accepted|rejected)
```

Leitideen:
- **Kapitel-Hash steuert alles.** Ändert sich ein Kapitel, werden seine Szenen und Chunks neu angelegt, die Zusammenfassung wird als `stale` markiert und Fakten aus diesem Kapitel zur erneuten Prüfung vorgemerkt. Vom Autor bearbeitete Einträge werden nie still überschrieben.
- **Jeder Fakt hat Kapitel und Zitat.** Damit lassen sich Fragen wie „Was weiß Anna bis Kapitel 9?“ über einen Kapitelfilter beantworten. Widersprüche („grün in Kap. 3, blau in Kap. 17“) sind eine einfache Abfrage.
- **Entwürfe werden gespeichert.** Der Diff entsteht aus `input_text` und `output_text`. Für den Blindvergleich lassen sich Entwürfe verschiedener Modelle zur selben Anweisung gegenüberstellen.

### Tickets aus dem KH-Backlog

Die Nummern bleiben erhalten, damit die Herkunft nachvollziehbar ist. Die Tickets werden in das neue Repo kopiert und dort angepasst.

| Ticket | Entscheidung | Änderung |
|---|---|---|
| KH-001 Importer-Bugfixes | **streichen** | betrifft Code, der nicht übernommen wird (Fixes sind im Vorprojekt ohnehin eingebaut) |
| KH-002 Testfragen-Katalog | übernehmen, ändern | echter Katalog außerhalb des Repos, Vorlage mit Beispielroman. Neue Kategorie `bis_kapitel`. Baseline nach der ersten Suche (vor der hybriden Suche) |
| KH-003 Papyrus-Export | übernehmen, ändern | Format ist **Text** (Antwort des Autors), DOCX entfällt vorerst. Kapitel nach mehr als zwei Leerzeilen mit kurzer Titelzeile, Szene an einer Trennzeile (`***`), Absatz nach Zeilenumbruch (siehe Offene Punkte). Erkannte Kapitel nach dem Import anzeigen |
| KH-004 Kapitelbasierte Indizierung | übernehmen, ändern | SQLite statt Chroma. Hash je Kapitel, löschen und neu anlegen in einer Transaktion |
| KH-005 Hybride Suche | übernehmen, vereinfachen | FTS5 in derselben Datei. Das Synchronisieren zweier Speicher entfällt |
| KH-006 Retrieval-Pipeline | übernehmen, erweitern | dazu Zitatprüfung der Antwort (duke) und Kapitel-Filter |
| KH-007 Kapitelzusammenfassungen | übernehmen, ändern | in der DB statt als Markdown-Dateien, in der Oberfläche bearbeitbar. Umgesetzt 2026-12-16 (Tabelle `summary`, Ansicht „Kapitel“, als Quelle in den Antworten); das Kriterium „Testkatalog-Kategorie zusammenhang verbessert sich“ entfällt mit dem Katalog |
| KH-008 Story-Bibel | übernehmen, ändern | Muster Vorschlag → Beleg → Bestätigung aus duke. Papyrus-Daten später als optionale Quelle. Teil 2 umgesetzt 2026-12-16: Orte, Ereignisse, Merkmale in einem zweiten Durchgang je Kapitel (`welt-1`, Migration 0008), Widersprüche regelbasiert bei festen Merkmalen von Figuren |
| KH-009 Gesprächsverlauf | übernehmen | unverändert (Could) |
| KH-010 Betrieb, Modelle, GPU | übernehmen, ändern | strata statt LM Studio, Modellwahl mit Katalog, Messwerte für Abschnitt 4 |
| KH-011 DEV/PROD | übernehmen, ändern | Kustomize-Teil ist erledigt und wird übernommen. LM Studio wird zu strata. DEV und PROD nutzen denselben strata-Host. Die Trennung „Antwortqualität nur auf PROD messbar“ entfällt. |
| KH-101 Konzept Schreiben/Überarbeiten | **ersetzen** | Ziele 2 und 3 sind Kern. Statt Konzeptticket zwei Umsetzungstickets: „Kapitel überarbeiten mit Diff“, „Kapitelentwurf aus Vorgaben“, dazu ein Ticket „Blindvergleich von Entwürfen“. „Kapitelentwurf aus Vorgaben“ umgesetzt 2026-12-16 (vor dem Überarbeiten, auf Wunsch des Autors): Ansicht „Schreiben“, Tabelle `draft`, Kontext wie in Abschnitt 4 (Story-Bibel-Auszug, Kapitelübersichten, Ende des vorigen Kapitels, Vorgaben). Dazu Stilvorlagen (Wunsch des Autors): Katalog, je Entwurf bis zu drei zu höchstens 3.000 Zeichen, vom Budget des vorigen Kapitels abgezogen, damit der Prompt bei ≈ 15.000 Tokens bleibt |
| KH-102 Papyrus-Anbindung | übernehmen | Der Autor wünscht die Anbindung, falls sie möglich ist. Erst untersuchen, dann entscheiden |
| KH-103 Passagensuche | übernehmen, vorziehen | kostet nach KH-005 wenig und ist zugleich das beste Werkzeug, um die Suche zu prüfen |
| neu: Grundgerüst | neu | Projektstruktur, Konfiguration, SQLite-Schema, LLM-Client gegen strata, Beispielroman, README mit „Stand“ |

**Reihenfolge:**
1. **Auskunft:** Grundgerüst → KH-003 → KH-004 → KH-002 (Baseline) → KH-005 → KH-006 → KH-103
2. **Überblick:** KH-007 → KH-008 (mit Prüfoberfläche)
3. **Schreiben:** Überarbeiten mit Diff → Kapitelentwurf → Blindvergleich → KH-009
4. **Anbindung:** KH-102

### Bedeutungssuche umgesetzt (2026-12-16)

- **Modell:** `Xenova/bge-m3`, Datei `onnx/model_quantized.onnx` (int8, 570 MB) und `tokenizer.json`, feste Revision, SHA-256 geprüft (`app/search/embed.py`). Dichte Vektoren: CLS-Token, normiert, 1.024 Dimensionen.
- **Neue Abhängigkeiten** (Regel 8): `onnxruntime` (Rechnen auf der CPU), `tokenizers` (Zerlegung in Tokens), `numpy` (Vektoren). Bewusst nicht `sentence-transformers` oder `torch`: mehrere GB, und `torch` 2.3 kann die GPU ohnehin nicht nutzen (KH-011); die GPU gehört strata. Kein `huggingface_hub`-Download im Code, sondern `urllib` mit Prüfsumme.
- **Ablage und Suche** wie in Abschnitt 3 geplant: float16-BLOB in `chunk.embedding`, alle Vektoren als numpy-Matrix im Speicher, Skalarprodukt. Kein `sqlite-vec`, kein Vektorindex.
- **Verschmelzung:** Wortsuche (FTS5, ODER, Absätze mit mehr Fragewörtern zuerst) und Bedeutungssuche (beste 40 Stücke, je Absatz das beste) als zwei Ranglisten, zusammengeführt mit Reciprocal Rank Fusion (k = 60). Reranker weiter nicht.
- **Messung am Beispielroman** (33 Stücke, Windows-Rechner, 2 Threads): Einbetten 3,7 Stücke/s bzw. ≈ 580 Zeichen/s, Modell laden 1,8 s, Frage einbetten 20–30 ms. Ähnlichkeit passender Absätze 0,53–0,67, eines fremden Themas („Zeppelin“) ≤ 0,38; daraus die Mindestähnlichkeit 0,45. „Rettung aus dem Meer?“ findet nur mit Bedeutungssuche die Stelle „aus dem Wasser gezogen“. Für ein Urteil ist der Beispielroman zu klein: Die Wortsuche findet dort fast alles, weil fast jeder Absatz einen der Hauptnamen enthält.
- **Speicher:** App-Prozess mit geladenem Modell ≈ 1,2 GB belegt, ≈ 1,8 GB reserviert. Die Grenze im k3s-Manifest war 1 GiB und ist jetzt 3 GiB. Auf dem Server sind laut Nachtrag oben ≈ 11 GB frei.
- **Offen:** Einbettungsdauer auf dem Server (CPU-Grenze im Pod: 2 Kerne, strata rechnet daneben), Nutzen und Schwelle am echten Manuskript, Bedeutungssuche in der Passagensuche.

## Offene Punkte

- **strata** (geklärt, siehe Abschnitt 4): keine Embeddings, JSON-Schema funktioniert, GPU voll belegt. Offen: Prefill-Geschwindigkeit bei langem Kontext und freier RAM (`free -h`).
- **Export-Format** (festgelegt 2026-12-10 vom Autor): Vor einem neuen Kapitel stehen **5 Leerzeilen**, Szenen sind durch **1 Leerzeile** getrennt, Absätze nur durch einen **Zeilenumbruch**. Ein Kapitel beginnt mit seiner Titelzeile (keine Nummer, kein Schlüsselwort). Regeln für den Importer: mindestens 3 Leerzeilen = neues Kapitel (fängt kleine Abweichungen im Export ab), 1–2 Leerzeilen = neue Szene, Zeilenumbruch = neuer Absatz. Leerzeilen direkt nach der Titelzeile beginnen keine Szene. Der Importer zeigt nach jedem Import die erkannten Titel und ihre Anzahl zum Abgleich mit Papyrus und warnt bei Titeln, die wie ein Satz aussehen.
- **Export-Format, Neufassung** (2026-12-12, nach Tests mit dem echten Export; ersetzt die Regeln oben): Kapitelanfang = mehr als zwei Leerzeilen (oder Textanfang), dann eine Zeile mit weniger als 10 Wörtern (Titel), dann eine Leerzeile, dann Text, der auch mit wörtlicher Rede beginnen darf. Szenenwechsel = Trennzeile aus mindestens 3 Zeichen `* - _ = ~ # •` (Leerzeichen dazwischen erlaubt). Absatz = jede Textzeile, Leerzeilen trennen sonst nur. Text vor dem ersten Kapitel wird nicht übernommen (Warnung). Mehr als zwei Leerzeilen ohne erkannten Titel danach erzeugen eine Warnung. Parser-Version 3, Erkennung rein im Code, ohne Sprachmodell. (Eine Zwischenfassung mit „isolierte Zeile ohne Satzzeichen vor Fließtext“ hat sich nicht bewährt.)
- **DEV** (geklärt 2026-12-10): DEV erreicht den strata-Host, den auch PROD nutzt. Beide Umgebungen sprechen dasselbe Modell an. Damit ist auch die Antwortqualität zwischen DEV und PROD vergleichbar. LM Studio auf dem Windows-Host entfällt.
- **GPU im k3s-Pod** (geklärt 2026-12-10): Funktioniert laut Autor bei anderen Anwendungen. Für knowha-fusion vorerst nicht nötig, weil strata die GPU vollständig belegt und die Suche auf der CPU läuft.
- **Chroma-Listen-Metadaten** (KH-001, Punkt 4): erledigt sich mit dem Wechsel zu SQLite.
