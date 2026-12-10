# knowha-fusion: Ausgangslage und Auftrag

Stand: 2026-12-10

## Ziel

Ein lokales Werkzeug, das einen Autor bei der Arbeit an seinem Roman unterstützt. Es soll:

1. **Auskunft über Inhalte geben:** Fragen zum Manuskript beantworten, mit Fundstelle (Kapitel, Szene). Beispiele: „Welche Augenfarbe hat Mara?“, „Was weiß Anna bis Kapitel 9 über den Brief?“
2. **Kapitel überarbeiten:** Stil glätten, kürzen, erweitern, Dialoge verbessern, Lektoratshinweise geben, ohne gleich umzuschreiben. Änderungen sind als Gegenüberstellung (Diff) sichtbar.
3. **Kapitel selbst schreiben:** Aus Vorgaben des Autors (Stichpunkte, Figuren, Perspektive, Stimmung, Länge) einen Entwurf erstellen, der zu Handlung, Figuren und Stil des bisherigen Manuskripts passt.
4. **Den Autor unterstützen, nicht ersetzen:** Alles, was das Modell liefert, ist ein Vorschlag. Der Autor entscheidet, was übernommen wird.

## Ausgangslage: zwei Vorprojekte

Beide liegen als Unterordner in diesem Verzeichnis. Für knowha-fusion sind sie **Quellmaterial**, keine Arbeitsbereiche.

### `chroma-knowha/`: Dual-RAG für Romantext

- Zweck: Fragen zum Inhalt des Manuskripts beantworten.
- Technik: ChromaDB mit zwei Collections (große Story-Chunks für Szenen und Orte, kleine Fakten-Chunks für Einzelangaben wie Augenfarbe). Embeddings mit `bge-m3`, optionaler Reranker `bge-reranker-base`. Flask-App, Importer als Python-Skript. Deployment in k3s mit Kustomize (DEV- und PROD-Overlay).
- Stand: Prototyp. Unter `Tickets/` liegt ein ausgearbeiteter Backlog (KH-001 bis KH-011, Konzepte KH-101 bis KH-103). Er deckt sich weitgehend mit dem Ziel oben: Papyrus-Export, kapitelbasierte Indizierung, hybride Suche, Antworten mit Fundstellen, Kapitelzusammenfassungen, Story-Bibel mit Widersprüchen, Schreiben und Überarbeiten, Papyrus-Anbindung. Die Tickets sind fast alle noch offen.

### `duke-knowha/`: A.R.G.U.S.

- Zweck ursprünglich: Lagefeststellung für ein Land im militärischen Stab. Ein Sprachmodell wertet Dokumente aus und schlägt Systemelemente, Relationen, Zustände und Faktoren vor. Jeder Vorschlag hat einen Beleg bis zur Textstelle, ein Mensch bestätigt oder verwirft ihn, und jeder Eingriff steht im Prüfprotokoll.
- Technik: FastAPI, PostgreSQL 17 mit pgvector, Alembic, Frontend aus HTML, CSS und JS ohne Build, Graphansicht (force-graph 2D/3D), k3s und Ansible. Modellzugang bisher über einen externen Anbieter (T Cloud).
- Stand: durchgehender Prototyp aus einem Hackathon. Vieles ist fachgebunden (PMESII-Domänen, Länder, Prognose, Ground Truth). Übertragbar sind vor allem das Muster „Vorschlag → Beleg → Bestätigung durch den Menschen“, das tolerante Laden von Modellantworten mit Zitatprüfung, das Datenmodell mit Belegkette und die Graphansicht.

Das Ziel ist ausdrücklich keine Verschmelzung um jeden Preis. Gesucht ist die beste Grundlage für das Ziel oben.

## KI-Infrastruktur

- **Server:** Ubuntu, NVIDIA RTX 5090 mit 32 GB GPU-Speicher, 64 GB RAM. Dort läuft auch k3s (PROD). Zur Entwicklung gibt es eine Ubuntu-VM ohne nutzbare GPU (DEV), siehe `chroma-knowha/Tickets/KH-011`.
- **Modellserver:** [strata](https://github.com/niko1221/strata), eine lokale KI-Anwendung (MIT-Lizenz) mit Modellen im GGUF-Format in verschiedenen Quantisierungen. Laut README bietet sie OpenAI- und Anthropic-kompatible Schnittstellen.
- **Modell:** zum Beispiel `Qwen3.8-Flash-Next`, das in strata in mehreren Quantisierungen angeboten wird. Die Wahl ist noch offen und soll mit einem Testkatalog belegt werden.
- **Noch zu klären** (das README nennt es nicht):
  - welche Endpunkte genau bereitstehen (`/v1/chat/completions`, `/v1/embeddings`?)
  - ob strata Embeddings und Reranking liefert oder ob `bge-m3` und der Reranker weiter eigenständig laufen
  - die nutzbare Kontextlänge auf der 5090
  - ob strata strukturierte Ausgabe (JSON-Schema) und Tool-Aufrufe unterstützt
  - ob neben dem Sprachmodell auch Embedding-Modell und Reranker gleichzeitig in den GPU-Speicher passen

## Rahmenbedingungen

- **Das Manuskript bleibt privat und lokal.** Der Text geht nur an das lokale Modell, nie an einen externen Dienst. Das Manuskript liegt nicht im Repo.
- **Das Manuskript entsteht in Papyrus Autor.** Die Originaldatei wird nie verändert. Gelesen wird aus einem Export oder einer Kopie (siehe KH-003, KH-102).
- **Gleicher Code, verschiedene Konfiguration** für DEV und PROD. Modellname und URL kommen aus Umgebungsvariablen.
- **Messbar statt gefühlt:** Ein Testfragen-Katalog (KH-002) misst jede Änderung an Suche und Antworten. Für Schreiben und Überarbeiten bewertet der Autor Entwürfe blind.
- **Betrieb so schlank wie möglich:** Es ist ein Werkzeug für einen Autor, kein Mehrbenutzersystem. Jede Komponente muss ihren Betriebsaufwand rechtfertigen.

## Erster Auftrag: Bewertung (Phase 0)

Ergebnis ist ein Dokument `docs/bewertung.md`, kein Code. Es beantwortet:

1. **Bestandsaufnahme:** Was kann jedes Vorprojekt tatsächlich, also im Code geprüft und nicht nur laut README? Wie ist die Codequalität? Welche Tests gibt es?
2. **Abgleich mit dem Ziel:** Was trägt jedes Projekt zu den Zielen 1 bis 3 bei (Auskunft, Überarbeiten, Schreiben)?
3. **Speicher und Suche:** Soll es ChromaDB sein, PostgreSQL mit pgvector oder etwas Leichteres (z. B. SQLite mit Vektor- und Volltextsuche)? Bewertet wird nach hybrider Suche, Story-Bibel mit Beziehungen, Betriebsaufwand, Kapitel-Updates und Fundstellen.
4. **Was passt in den GPU-Speicher?** Sprachmodell, Embeddings und Reranker zusammen in 32 GB, dazu der Kontext, der für das Schreiben eines Kapitels nötig ist (Story-Bibel, Zusammenfassungen, vorheriges Kapitel im Volltext, Vorgaben).
5. **Empfehlung:** verschmelzen, eines verwerfen oder einen neuen Kern bauen und Bausteine übernehmen. Dazu eine Liste der Bausteine, jeweils mit Herkunft und nötigem Umbau.
6. **Vorschlag für Aufbau und Datenmodell** des neuen Projekts, und welche Tickets aus dem KH-Backlog übernommen, geändert oder gestrichen werden.

## Antworten des Autors (2026-12-10)

| Frage | Antwort | Folge für das Projekt |
|---|---|---|
| Form des Manuskripts, Markierung von Kapiteln und Szenen | Der Autor stellt einen **Textexport aus Papyrus** bereit. | Eingang ist eine Textdatei. Wie Kapitel und Szenen darin markiert sind, prüft der Importer am Export (Format klären, sobald ein Export vorliegt; Tests nur mit erfundenem Beispieltext im gleichen Format). |
| Figurendatenbank, Notizen, Zeitstrahl in Papyrus | Alles vorhanden. Kann eventuell vom lokalen Modell erkannt werden. | Die Story-Bibel (Figuren, Orte, Zeitstrahl) wird zuerst vom lokalen Modell aus dem Text vorgeschlagen und vom Autor bestätigt. Ein Import der Papyrus-Daten ist eine spätere Option, falls sie sich exportieren lassen. |
| Länge | Textexport ca. **830 KB**. | Grob 120.000–130.000 Wörter, rund 550 Normseiten, geschätzt 200.000–250.000 Tokens. Das ganze Manuskript passt **nicht** in den Kontext. Suche, Kapitelzusammenfassungen und Story-Bibel sind Pflicht, nicht Kür. |
| Zukunft der Vorprojekte | Was zu viel ist, wird weggeworfen. Die Vorprojekte bleiben bestehen, werden eventuell umbenannt. | knowha-fusion übernimmt nur, was das Ziel braucht. Die Vorprojekte werden nicht archiviert oder gelöscht, aber auch nicht weitergepflegt. |
| Arbeitsweise | Zunächst im Browser. Falls eine Schnittstelle zu Papyrus möglich ist, soll sie genutzt werden. | Oberfläche im Browser. Papyrus-Anbindung (KH-103) bleibt als spätere Ausbaustufe im Backlog. |
