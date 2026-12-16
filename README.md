# knowha-fusion

Ein lokales Werkzeug, das einen Autor bei der Arbeit an seinem Roman unterstützt: Fragen zum Manuskript mit Fundstelle beantworten, Kapitel überarbeiten und Kapitelentwürfe schreiben. Alles, was das Modell liefert, ist ein Vorschlag. Der Autor entscheidet.

Ziel und Rahmen: [docs/intro.md](docs/intro.md). Warum der Aufbau so ist: [docs/bewertung.md](docs/bewertung.md). Regeln für Coding-Agenten: [AGENTS.md](AGENTS.md).

## Datenschutz

Das Manuskript bleibt privat und lokal. Text, Exporte, Datenbank und der echte Testfragen-Katalog liegen unter `data/` oder auf dem Server, nie im Repo (`.gitignore`). Der Text geht nur an das lokale Modell (strata). Im Repo stehen nur erfundene Beispieltexte (`tests/data/beispielroman.txt`).

## Einrichten (Entwicklung)

Voraussetzung: [uv](https://docs.astral.sh/uv/). uv installiert Python 3.12 selbst.

```bash
uv sync                      # Abhängigkeiten in .venv
cp .env.example .env         # Adresse, Modell und ggf. LLM_API_KEY prüfen
uv run uvicorn app.main:app --reload
```

Danach `http://127.0.0.1:8000/` öffnen. Die Startseite zeigt, ob Datenbank und Sprachmodell erreichbar sind. Die Datenbank entsteht beim ersten Start unter `data/knowha.sqlite`.

## Manuskript importieren

1. In Papyrus den Roman als Text exportieren. Die Originaldatei bleibt unberührt, gelesen wird nur der Export.
2. Auf der Startseite „Manuskript einlesen“ öffnen und die Datei wählen (höchstens 20 MB). Die Anwendung zeigt zuerst eine Vorschau: wie viele Kapitel neu, geändert, unverändert oder entfernt würden, dazu Warnungen und die erkannten Titel. Erst „Übernehmen“ ändert die Datenbank.

Bitte Anzahl, Reihenfolge und Titel mit Papyrus abgleichen. Ein erneuter Import verarbeitet nur geänderte Kapitel. Die hochgeladene Datei wird nicht gespeichert, nur ihr Inhalt in der Datenbank.

Alternativ per Befehl, mit dem Export außerhalb des Repos (z. B. unter `data/`):

```bash
uv run python -m app.importer data/export.txt --probe   # nur Vorschau
uv run python -m app.importer data/export.txt
```

Erkennung im Export:

| Trennung | Regel |
|---|---|
| Kapitel | mehr als zwei Leerzeilen (oder Textanfang), dann eine Zeile mit weniger als 10 Wörtern (der Titel), dann eine Leerzeile, dann Text (auch wörtliche Rede) |
| Szene | Trennzeile aus mindestens 3 Zeichen `*` `-` `_` `=` `~` `#` `•`, z. B. `***` oder `* * *` |
| Absatz | jede Textzeile; Leerzeilen trennen nur |

Text vor dem ersten Kapitel wird nicht übernommen. Stehen mehr als zwei Leerzeilen vor einer Zeile, die kein Titel ist, bleibt sie Absatz, und die Vorschau warnt (mögliche verpasste Kapitelgrenze).

## Installation in k3s

Auf dem Server, zur Installation und bei jedem Update: `bash deploy/deploy.sh prod` (bzw. `dev`). Vorbereitung und Einzelschritte: [docs/deployment.md](docs/deployment.md).

## Konfiguration

Alle Werte kommen aus Umgebungsvariablen bzw. `.env` (Vorlage `.env.example`):

| Variable | Bedeutung | Standard |
|---|---|---|
| `LLM_BASE_URL` | OpenAI-kompatible Adresse von strata, mit `/v1` (derzeit Port 1234) | `http://localhost:8080/v1` |
| `LLM_API_KEY` | API-Key für strata | leer |
| `LLM_MODEL` | Modellname bei strata | leer (Pflicht für Modellaufrufe) |
| `LLM_TIMEOUT_S` | Zeitlimit je Anfrage in Sekunden | `300` |
| `LLM_MAX_ATTEMPTS` | Versuche bei HTTP 429 | `3` |
| `DATA_DIR` | Ablage für Datenbank und Exporte | `data/` im Repo (ignoriert) |
| `EMBED_MODEL_DIR` | Ordner des Embedding-Modells (bge-m3, `model_quantized.onnx` und `tokenizer.json`) | `<DATA_DIR>/models/bge-m3`, beim ersten Einbetten geladen |
| `EMBED_THREADS` | CPU-Threads für das Einbetten | `2` |

## Tests

```bash
uv run pytest
```

Die Tests laufen ohne Netz und ohne strata. Sie nutzen nur erfundene Texte.

## Aufbau

| Pfad | Inhalt |
|---|---|
| `app/main.py` | FastAPI-Anwendung: API unter `/api`, Oberfläche unter `/` |
| `app/config.py` | Einstellungen aus `.env` |
| `app/db.py`, `app/migrations/` | SQLite-Verbindung, nummerierte Schema-Migrationen (`PRAGMA user_version`) |
| `app/llm/client.py` | Aufruf von strata (übernommen aus duke-knowha, angepasst) |
| `app/importer/` | Textexport lesen (`parse.py`), in Stücke zerlegen (`chunking.py`, Idee aus chroma-knowha), mit der Datenbank abgleichen (`sync.py`, auch als Probelauf), Kommandozeile (`__main__.py`); Hochladen über `POST /api/import` in `app/main.py` |
| `app/search/text.py` | Wörter und deutscher Stamm (Snowball) für den Volltextindex |
| `app/search/passages.py` | Passagensuche: Trefferliste je Absatz mit Fundstelle und Hervorhebung |
| `app/search/embed.py`, `vectors.py`, `embed_job.py` | Bedeutungssuche: bge-m3 auf der CPU (Download mit Prüfsumme), Vektoren in `chunk.embedding`, Suche mit numpy, Einbettungslauf im Hintergrund |
| `app/answer/` | Antworten mit Fundstelle: Stellen zur Frage finden (`retrieve.py`), Modell fragen und Zitate prüfen (`ask.py`) |
| `app/write/` | Schreiben: Kontext und Prompt für Kapitelentwürfe, Antwort aufbereiten (`draft.py`), Entwürfe speichern und bearbeiten (`store.py`), Entwurf im Hintergrund (`job.py`), Katalog der Stilvorlagen (`styles.py`) |
| `app/summary/` | Kapitelzusammenfassungen: Prompt, Schema und Teile bei langen Kapiteln (`summarize.py`), Zustand und Bearbeitung durch den Autor (`store.py`), Lauf im Hintergrund (`job.py`) |
| `app/bible/` | Story-Bibel: Figuren und Beziehungen vom Modell vorschlagen lassen (`extract.py`, Prompt und Schema), Zitate prüfen und Namen abgleichen (`quotes.py`, aus duke-knowha), speichern, bestätigen, zusammenführen (`store.py`), Lesedurchgang im Hintergrund (`job.py`), Daten für die Graphansicht (`graph.py`); Teil 2: Orte, Ereignisse und Merkmale vorschlagen lassen (`world.py`), speichern, entscheiden, Widersprüche erkennen (`world_store.py`) |
| `web/` | Oberfläche: HTML, CSS, JS ohne Build-Schritt (`index.html`, `app.js`, `style.css`, `background.jpg` aus chroma-knowha) |
| `.claude/agents/ui-ux-designer.md` | Agent für Gestaltung und Bedienung der Oberfläche (prüft und ändert nur `web/`) |
| `Dockerfile`, `deploy/k3s/` | Image und k3s-Manifeste (Kustomize, Overlays DEV/PROD, aus chroma-knowha übernommen); Anleitung: [docs/deployment.md](docs/deployment.md) |
| `tests/` | pytest, `tests/data/` erfundene Beispieltexte |
| `docs/` | Ausgangslage, Bewertung, Installation in k3s |

## Stand

**Funktioniert**
- Grundgerüst: FastAPI-Anwendung, Konfiguration aus `.env`, SQLite mit Migrationen.
- Schema Teil 1: Kapitel, Szenen, Chunks mit Volltextindex (FTS5, per Trigger synchron), Protokoll der Modellaufrufe.
- LLM-Client für strata: Antwort und Denkphase getrennt, JSON-Schema, Wiederholung bei HTTP 429, Key nie in Fehlermeldungen.
- Startseite und `GET /api/health` zeigen den Zustand von Datenbank und strata (geprüft gegen den echten strata-Host, ohne Modellaufruf).
- Import des Textexports: Kapitel (nach mehr als zwei Leerzeilen eine kurze Titelzeile), Szenen (Trennzeile wie `***`) und Absätze (Parser-Version 3), Fingerabdruck je Kapitel (neu, geändert, unverändert, entfernt, verschoben), Story- und Fakten-Stücke mit Absatznummern, deutscher Volltextindex. Kapitelliste auf der Startseite und unter `GET /api/chapters`.
- Import im Browser: Datei wählen, Vorschau prüfen, übernehmen (`POST /api/import`, mit `dry_run=true` als Probelauf). Leere Dateien, Dateien über 20 MB und Exporte ohne erkanntes Kapitel werden abgelehnt. Auf der Kommandozeile entspricht `--probe` der Vorschau.
- Passagensuche ohne Sprachmodell (KH-103), auf der Startseite und unter `GET /api/search`: Treffer je Absatz mit Kapitel, Szene und Absatznummer, Suchwörter hervorgehoben. Modus „Wörter“ (alle Wörter im selben Absatz, jede Wortform, `*` für Wortanfang) oder „genauer Wortlaut“ (Typografie egal). Sortierung nach Relevanz oder Reihenfolge im Buch. Die Suche steht in der Adresse und lässt sich als Lesezeichen merken.
- Oberfläche: ruhige Startseite über dem Hintergrundbild aus chroma-knowha, Suche als Hauptsache, Treffer lesefreundlich gesetzt. Hinweis auf den Import, solange nichts importiert ist. Kapitelübersicht und technischer Zustand eingeklappt.
- Story-Bibel, Teil 1 (KH-008): Ansicht „Figuren“. Auf Knopfdruck liest das lokale Modell neue und geänderte Kapitel (oder ein einzelnes, oder alle) im Hintergrund und schlägt Figuren mit Aliasen und Beziehungen vor, jede Angabe mit Zitat. Angaben, deren Zitat nicht wörtlich im Kapitel steht, werden verworfen. Eigennamen führen kapitelübergreifend zur selben Figur; Bezeichnungen mit Artikel oder Possessivpronomen („der Händler“, „die Südländer“, „sein Vater“) gelten nur im eigenen Kapitel, weil sie in verschiedenen Kapiteln oft verschiedene Figuren meinen. Der Autor bestätigt, verwirft, benennt um und führt Figuren zusammen; Beziehungen kann er korrigieren (Figur auf jeder Seite, Art), eine Korrektur gilt als bestätigt. Jede Beziehung hat einen Verlauf: Je Beleg hält das Modell fest, ob sie zur Zeit des Kapitels besteht, früher bestand (ehemalig), beginnt oder endet; „ehemaliger Diener“ ist so dieselbe Beziehung „Diener“ mit Zeit „früher“ (Leseanweisung `figuren-2`). Mit „Zeit festlegen“ setzt der Autor die Zeit je Kapitel selbst, auch für Kapitel ohne Beleg; das gilt vor der Lesart des Modells, übersteht erneutes Lesen und bestätigt die Beziehung. Beziehungen lassen sich auch von Hand eintragen (wahlweise mit Kapitel und Zeit); sie gelten als bestätigt, brauchen keinen Beleg und sind als „von Hand“ markiert. Falsch Zusammengeführtes lässt sich mit „Aufteilen“ lösen: Gewählte Namen, die Belege gewählter Kapitel und gewählte Beziehungen wandern in eine neue oder eine bestehende Figur; abgetrennte Namen ordnet auch späteres Lesen der neuen Figur zu. Gezielter Durchgang für eine Person (Name bei „Lesen lassen“ oder „Beziehungen suchen lassen“ an einer Figur): Das Modell liest nur die Kapitel, in denen sie vorkommt (Name oder Alias im Text, Kapitel ihrer Belege), mit dem Auftrag, sie und alle ihre Beziehungen zu erfassen; das ergänzt nur und ändert den Lesestand nicht. Jede Figur lässt sich vom Autor als Hauptcharakter, Nebencharakter oder Sonstige einordnen (sonst „nicht eingeordnet“; das Modell setzt keine Rolle, erneutes Lesen ändert sie nicht, beim Zusammenführen behält das Ziel seine Rolle oder übernimmt die der anderen Figur). Die Figurenliste lässt sich nach Rolle filtern und nach Häufigkeit, Rolle oder Name sortieren. Die Figurenliste lässt sich nach Kapitel filtern: Sie zeigt dann die Figuren mit Beleg im Kapitel, mit einer dort belegten Beziehung oder mit einer dort festgelegten Zeit. Diese Entscheidungen bleiben beim erneuten Lesen erhalten. Der Lesestand zeigt gelesene Kapitel, was noch zu lesen ist (nie gelesen, veraltet, mit Fehler), verworfene Angaben und die mittlere Dauer je Kapitel. Jeder Modellaufruf steht mit Rohantwort in `llm_call`. API unter `/api/bible`, `/api/figures`, `/api/relations`.
- Story-Bibel, Teil 2 (KH-008): Orte, Ereignisse, Merkmale und Widerspruchswarnungen. „Lesen lassen“ liest jedes Kapitel in zwei Durchgängen: nach den Figuren ein zweiter Aufruf für Orte, Ereignisse und Merkmale von Figuren (Leseanweisung `welt-1`); das Modell bekommt dabei die bekannten Figuren des Kapitels mit. Gelesen wird je Durchgang nur, was veraltet ist; ein einzelnes Kapitel oder „alle“ liest beide neu, der gezielte Durchgang für eine Person nur die Figuren. Jede Angabe braucht ein wörtliches Zitat. Ansicht „Orte“: Orte mit Namen, Belegen und den Ereignissen dort; bestätigen, verwerfen, umbenennen, zusammenführen; Bezeichnungen („der Hafen“) gelten wie bei Figuren nur im eigenen Kapitel. Ansicht „Ereignisse“: die wichtigsten Ereignisse (höchstens 8 je Kapitelteil) in Buchreihenfolge mit Beteiligten, Ort und Zeitangabe aus dem Text, filterbar nach Kapitelbereich, Figur und Status; ein geändertes Ereignis gilt als bestätigt, entschiedene Ereignisse übersteht erneutes Lesen. Merkmale („Augenfarbe: grün“) stehen bei der Figur. Widerspruchswarnungen erkennt der Code, nicht das Modell: Hat ein festes Merkmal einer Figur Werte, von denen keiner im anderen steckt („grau“ und „blau“, nicht „grau“ und „graue Augen“), erscheint unter „Figuren“ und bei der Figur eine Warnung mit beiden Belegen. Der Autor wählt „Das stimmt“ (dieser Wert bestätigt, die anderen verworfen) oder „Kein Widerspruch“ (gilt, bis ein neuer Wert dazukommt). Merkmale, die sich ändern dürfen (Alter, Wohnort, Beruf, Familienstand …), warnen nicht. Bestätigte Merkmale gehen in die Antworten unter „Fragen“ ein (bis Kapitel N, Leseanweisung `antwort-3`). Beim Zusammenführen und Aufteilen von Figuren wandern Merkmale und Ereignisse mit. API unter `/api/places`, `/api/events`, `/api/facts`, `/api/contradictions`.
- Kapitelentwurf aus Vorgaben: Ansicht „Schreiben“. Der Autor beschreibt, was im neuen Kapitel geschehen soll (dazu wahlweise Titel, Stil und Hinweise, Länge kurz/mittel/lang ≈ 1.500/3.000/5.000 Wörter, nach welchem Kapitel es spielt). Den Kontext stellt der Code ohne Modell zusammen, „Kontext ansehen“ zeigt ihn vorab: die Story-Bibel der Figuren und Orte, die die Vorgaben mit Namen nennen (Beschreibung, Merkmale, Beziehungen im Stand des Kapitels davor, ihre letzten Ereignisse; Vorschläge des Modells als „unbestätigt“ gekennzeichnet, Verworfenes nie), die Kapitelübersichten bis zum Kapitel davor (passen nicht alle in 24.000 Zeichen, die jüngsten) und das Ende des vorigen Kapitels im Originaltext (bis 20.000 Zeichen). Das Modell schreibt im Hintergrund (Leseanweisung `entwurf-1`, Temperatur 0,7, eigene Zeitgrenze `DRAFT_TIMEOUT_S`, Standard 15 Minuten) im Format des Papyrus-Exports: Titelzeile, je Absatz eine Zeile, Szenenwechsel `***`. Entwürfe werden gespeichert (Tabelle `draft`), mit Vorgaben und einer Übersicht dessen, was das Modell gelesen hat. Der Autor kann einen Entwurf kopieren, als Textdatei speichern, bearbeiten, löschen, die Vorgaben ins Formular übernehmen oder mit „Noch eine Fassung“ einen weiteren Entwurf zu denselben Vorgaben schreiben lassen. Ein Entwurf ändert weder Manuskript noch Papyrus. Story-Bibel, Zusammenfassungen und Entwürfe laufen nie gleichzeitig. API unter `/api/drafts`.
- Stilvorlagen für Kapitelentwürfe: Katalog in der Ansicht „Schreiben“ („Stilvorlagen verwalten“), je Entwurf bis zu drei wählbar. Eine Vorlage hat Name, Notiz und Text, höchstens 3.000 Zeichen (≈ 1,7 Normseiten, ≈ 750 Tokens): genug, dass Satzlänge, Rhythmus und Dialogführung erkennbar werden. Die gewählten Vorlagen gehen als eigener Abschnitt in den Prompt (Leseanweisung `entwurf-2`: Stil daran ausrichten, für den Stil vor dem vorigen Kapitel, keine Handlung, Namen oder Sätze übernehmen) und nehmen ihren Platz vom Ende des vorigen Kapitels (das auf mindestens 8.000 Zeichen schrumpft), damit der Prompt nicht wächst. Unter „Stellen suchen“ übernimmt „als Stilvorlage“ einen Treffer samt folgenden Absätzen bis zur Höchstgröße ins Formular; der Autor kürzt und speichert. Der Text einer Vorlage ist eine Kopie und bleibt bei neuen Importen gleich. Übernimmt ein Entwurf 8 oder mehr Wörter am Stück wörtlich aus einer Vorlage, zeigt der Entwurf eine Warnung mit den Stellen. API unter `/api/styles`, Vorschlag aus einer Stelle unter `/api/passage`.
- Antworten mit Fundstelle (KH-006): Ansicht „Fragen“. Aus der Frage werden die wichtigen Wörter (ohne Frage- und Füllwörter) in jeder Wortform gesucht; ein Absatz muss nicht alle enthalten, Absätze mit mehr Wörtern der Frage kommen zuerst. Kommt eine Figur der Story-Bibel in der Frage vor, werden auch ihre anderen Eigennamen gesucht, und ihre bestätigten Beziehungen gehen als Zusatzwissen mit. Bis zu 12 Fundstellen mit je einem Absatz davor und danach (höchstens 24.000 Zeichen) liest das lokale Modell, wahlweise nur bis Kapitel N. Es antwortet mit Verweisen [n] auf die Stellen, wörtlichen Zitaten und dem, was es nicht finden konnte (Leseanweisung `antwort-1`). Jedes Zitat wird gegen die Stellen geprüft; was nicht wörtlich darin steht, ist als „nicht im Text gefunden“ markiert. Ohne Fundstelle wird das Modell nicht gefragt. „Nur Stellen zeigen“ zeigt, was das Modell lesen würde. Antworten werden nicht gespeichert, nur der Modellaufruf in `llm_call`. API `POST /api/ask`. Ohne Bedeutungssuche findet die Suche nur Wörter („las“ findet „lesen“ nicht).
- Kapitelzusammenfassungen (KH-007): Ansicht „Kapitel“. Auf Knopfdruck fasst das lokale Modell neue und geänderte Kapitel (oder alle, oder ein einzelnes) im Hintergrund zusammen: Handlung im Präsens (150–300 Wörter), Figuren, Orte, Zeit, Wendepunkte, als schlichter Text (Leseanweisung `zusammenfassung-1`). Lange Kapitel werden in Teilen zusammengefasst und dann zusammengeführt. Der Autor kann jede Zusammenfassung bearbeiten oder selbst schreiben; seine Fassung wird nie still ersetzt: Ändert sich das Kapitel, erscheint sie als „prüfen“ („Passt weiter“ oder „Neu schreiben lassen“). Zusammenfassungen des Modells schreibt der nächste Lauf neu, wenn sich Kapitel oder Leseanweisung geändert haben. Story-Bibel und Zusammenfassungen laufen nicht gleichzeitig (beide fragen dasselbe Modell). Die Antworten unter „Fragen“ bekommen die Kapitelübersicht (bis Kapitel N) als zusätzliche Quelle mit Verweisen [K3]; veraltete sind im Prompt gekennzeichnet; passen nicht alle ins Budget (30.000 Zeichen), gehen zuerst genannte Kapitel und die der Fundstellen mit. Eine Frage, die ein Kapitel nennt („Was passiert in Kapitel 7?“), geht auch ohne Fundstelle an das Modell, wenn es dessen Zusammenfassung gibt (Leseanweisung `antwort-2`). API unter `/api/summaries`.
- Bedeutungssuche (KH-005): Jedes Textstück (story und fact) wird mit bge-m3 (quantisiert, ONNX int8) auf der CPU eingebettet; Vektoren als float16 in `chunk.embedding`, Modell in `chunk.embedding_model` (Migration 0006). Gestartet wird der Lauf in der Ansicht „Fragen“ (Bereich „Bedeutungssuche“); beim ersten Mal lädt er das Modell aus einer festen Revision und prüft die SHA-256. Neu importierte oder geänderte Kapitel brauchen danach einen neuen Lauf, der nur die fehlenden Stücke einbettet. Die Antworten mit Fundstelle verschmelzen Wort- und Bedeutungssuche (Reciprocal Rank Fusion); Absätze unter der Mindestähnlichkeit 0,45 zählen nicht, damit eine Frage ohne passende Stelle weiter nicht ans Modell geht. Bei jeder Fundstelle steht, ob die Wort- oder die Bedeutungssuche sie gefunden hat. Gemessen am Beispielroman: rund 580 Zeichen je Sekunde mit 2 Threads (fürs Manuskript geschätzt eine Stunde, einmalig), Frage einbetten 20–30 ms, App-Prozess mit Modell ≈ 1,2 GB (Speichergrenze im k3s-Manifest auf 3 GiB angehoben). API `GET /api/embeddings`, `POST /api/embeddings/run`, `POST /api/embeddings/stop`.
- Graphansicht der Beziehungen: Ansicht „Beziehungen“. Figuren als Kreise (größer, je mehr Kapitel), je Figurenpaar eine Linie, auch bei mehreren Beziehungen: Pfeilspitzen an den Enden, auf die eine Beziehung zeigt, an der Linie die erste Art und „+N“ für weitere, alle im Tooltip und in der Tabelle. Zwei Regler wählen einen Kapitelbereich („von Kapitel 10 bis 13“): Gezeigt werden die Beziehungen, die in diesen Kapiteln vorkommen (Eintrag im Verlauf), von Hand eingetragene ohne Kapitel immer, im Stand am Ende des Bereichs; die Kreisgröße zählt nur Kapitel im Bereich; „ganzes Buch“ setzt zurück. Was erst später beginnt, fehlt; was bis dahin geendet hat oder als früher gilt, ist gestrichelt, bei einem Paar nur, wenn alle seine Beziehungen vergangen sind (maßgeblich ist der letzte Eintrag im Verlauf bis N, die Zeit vom Autor geht vor). Standardmäßig nur Bestätigtes, Vorschläge (dünn, blass, Figuren mit gestricheltem Kreis) und Figuren ohne Beziehung sind zuschaltbar. Figuren lassen sich ziehen, die Fläche verschieben und zoomen; Klick oder Eingabetaste öffnet die Figur in „Figuren“. „Vollbild“ zeigt Regler, Schalter und Graph bildschirmfüllend, der Graph nutzt dann die ganze Breite; Esc oder ein Klick auf eine Figur beendet es. Darunter dieselben Beziehungen als Tabelle. Eigenes SVG mit kleiner Kräftesimulation, keine Bibliothek. API `/api/graph?start=&until=&proposed=&isolated=`.
- Deployment in k3s mit `deploy/deploy.sh` läuft (vom Autor auf PROD ausgerollt). Adresse und Modell kommen aus der `.env` auf dem Server.
- Import, Suche und Story-Bibel sind automatisch nur mit dem erfundenen Beispielroman getestet, die Story-Bibel mit einem nachgestellten Modell. Die Ansichten „Fragen“, „Kapitel“, „Figuren“, „Beziehungen“, „Orte“, „Ereignisse“ und „Schreiben“ sind per Skript in Edge (headless) durchgespielt, das Hochladen nur über die API. „Kopieren“ in die Zwischenablage ließ sich dort nicht prüfen (headless ohne Zwischenablage). Mit dem echten Modell hat der Autor die Kapitel lesen lassen, rund 1 Minute je Kapitel (docs/bewertung.md, Abschnitt 4).

**Fehlt noch**
- Story-Bibel: Orte, Ereignisse und Merkmale sind nur mit dem nachgestellten Modell geprüft; ob das echte Modell brauchbare Ereignisse und Merkmale liefert, wie viele Widersprüche falsch anschlagen und wie lange der zweite Durchgang je Kapitel dauert, ist offen. Widersprüche erkennt der Code nur bei Merkmalen von Figuren, nicht bei Beziehungen, Orten oder im zeitlichen Ablauf. Die Graphansicht ist mit dem Beispielroman (wenige Figuren) geprüft, noch nicht mit vielen Figuren aus dem echten Manuskript.
- Überarbeiten mit Diff, Blindvergleich von Entwürfen. Kapitelentwürfe sind nur mit dem nachgestellten Modell geprüft; ob das echte Modell die Vorgaben umsetzt, Stil und Perspektive trifft, ob Stilvorlagen den Stil spürbar lenken, wie lange ein Entwurf dauert und ob Länge und Kontext in den Speicher von strata passen, ist offen. Kapitelzusammenfassungen sind nur mit dem nachgestellten Modell geprüft; Länge, Qualität und Dauer mit dem echten Modell sind offen. Antworten mit Fundstelle sind bisher nur mit dem nachgestellten Modell geprüft, noch nicht mit dem echten Modell und dem Manuskript. Die Bedeutungssuche ist nur am Beispielroman gemessen; ob sie am Manuskript Stellen findet, die die Wortsuche verfehlt, und ob die Mindestähnlichkeit 0,45 passt, ist offen. Die Passagensuche („Stellen suchen“) nutzt sie noch nicht. Einen Testfragen-Katalog (KH-002) gibt es vorerst nicht (Entscheidung des Autors, 2026-12-14).
- Die Oberfläche hat keine automatischen Tests im Repo. Die Browserprüfungen in Edge liefen als Skript außerhalb des Repos, nur mit dem Beispielroman.
