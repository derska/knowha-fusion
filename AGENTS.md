# Regeln für Coding-Agenten

Diese Datei ist die einzige Regelquelle für Coding-Agenten in diesem Repo. `CLAUDE.md` verweist nur hierher.

## Kontext

- Ziel, Ausgangslage, Infrastruktur und aktueller Auftrag: [docs/intro.md](docs/intro.md). Lies das zuerst.
- `chroma-knowha/` und `duke-knowha/` sind die beiden Vorprojekte. Jedes ist ein eigenes Git-Repo.
- Der neue Code entsteht auf der obersten Ebene dieses Verzeichnisses (Ordner werden nach der Bewertung festgelegt). Dokumente stehen unter `docs/`.
- Sprache von Doku, Tickets und Oberfläche: Deutsch.

## Regeln

1. **Vorprojekte nur lesen.** In `chroma-knowha/` und `duke-knowha/` wird nichts geändert, gebaut, committet oder ausgerollt, und es werden keine Abhängigkeiten installiert. Übernommener Code wird in das neue Projekt kopiert und dort angepasst. Woher er stammt, steht in der Commit-Message oder in der Doku.
2. **Commit-Messages schreibt ein Mensch.** Der Agent zeigt die geänderten Dateien und fragt nach der Message, er erfindet keine. Nie `--force` auf `main`, nie die History von `main` umschreiben.
3. **Das Manuskript ist privat.** Echte Manuskripttexte, Papyrus-Dateien und Exporte kommen nie ins Repo, nie in Tickets oder Doku und nie in Tests. Im Repo stehen nur erfundene Beispieltexte. Der Agent öffnet keine echten Manuskriptdateien, solange der Autor das nicht ausdrücklich verlangt.
4. **Papyrus-Originale nie verändern.** Gelesen wird nur aus Exporten oder Kopien.
5. **Sprachmodelle:** Die Anwendung spricht das lokale Modell über strata an (Endpunkt und Modell aus `.env`). Ein Coding-Agent ruft es nur nach Rückfrage auf, für einzelne Prüfaufrufe, nie in unbeaufsichtigten Schleifen. Der Modellzugang aus `duke-knowha` (T Cloud, `OPENAI_API_KEY`) wird hier nicht verwendet.
6. **Secrets:** Keine Zugangsdaten im Repo, nur in `.env` (ignoriert, Vorlage `.env.example`).
7. **Tests gezielt und ehrlich:** Der Agent testet die Teile, die er ändert, und berichtet, was lief, was nicht lief und was er nicht prüfen konnte. Änderungen an Suche oder Antworten werden mit dem Testfragen-Katalog gemessen (vorher/nachher), sobald es ihn gibt.
8. **Schlank bleiben:** Neue Komponenten (Datenbanken, Dienste, Frameworks) nur mit Begründung in `docs/`. Es ist ein Werkzeug für einen Autor, kein Mehrbenutzersystem.
9. **Stand aktuell halten:** Ändert sich, was funktioniert oder fehlt, wird der Abschnitt „Stand“ der README (sobald es sie gibt) mitgepflegt.
