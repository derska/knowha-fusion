# Installation in k3s

Gilt für DEV und PROD gleich, nur das Overlay unterscheidet sich (`deploy/k3s/overlays/dev` bzw. `prod`). Alle Befehle laufen auf dem jeweiligen Server, im ausgecheckten Repo.

| | DEV | PROD |
|---|---|---|
| Registry, Image | `skas_devbox:5000/knowha-fusion:dev` | `home-registry.local:55000/knowha-fusion:prod` |
| Adresse | `http://knowha-fusion-dev.ska/` | `http://knowha-fusion.ska/` |
| Daten auf dem Server | `/opt/apps/k3s/data/knowha-fusion/` | `/opt/apps/k3s/data/knowha-fusion/` |
| Namespace | `knowha-fusion` | `knowha-fusion` |

Registry und Hostnamen stammen aus chroma-knowha. Sie stehen in `deploy/k3s/overlays/*/kustomization.yaml` und lassen sich dort ändern. Namespace und Namen sind bewusst andere als bei chroma-knowha (`knowha`), damit beide nebeneinander laufen können.

## Kurzfassung: mit Skript

Einmalig auf dem Server:

```bash
git clone https://github.com/derska/knowha-fusion.git
cd knowha-fusion
cp .env.example .env      # LLM_API_KEY eintragen; .env ist ignoriert und bleibt auf dem Server
```

Dazu den Hostnamen auflösbar machen (Schritt 4 unten). Danach, zur Installation und bei jedem Update:

```bash
bash deploy/deploy.sh prod      # bzw. dev
```

Das Skript [deploy/deploy.sh](../deploy/deploy.sh) erledigt die Schritte 2, 3, 5 und 6 und vorher `git pull`. Jeder Schritt ist wiederholbar, ein zweiter Lauf ändert nur, was sich geändert hat:

1. `git pull --ff-only` (mit `--no-pull` überspringen)
2. Datenverzeichnis anlegen und UID 10001 zuweisen, falls nötig
3. Namespace anlegen. Die `LLM_*`-Zeilen der `.env` (`LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY`, `LLM_TIMEOUT_S`, `LLM_MAX_ATTEMPTS`) kommen in das Secret `knowha-fusion-llm` und haben im Pod Vorrang vor den Standardwerten der ConfigMap. **Die `.env` auf dem Server bestimmt also Adresse und Modell.** Auskommentierte Zeilen zählen nicht. Ein leerer `LLM_API_KEY=` ist erlaubt, wenn strata ohne Key läuft. Der Key wird nie ausgegeben und nicht als Argument übergeben. Enthält die `.env` keine `LLM_*`-Zeile, bleibt ein vorhandenes Secret unverändert.
4. Image bauen (mit Commit als Label) und in die Registry schieben
5. `kubectl apply -k`, Pod neu starten, bis zu 3 Minuten auf Bereitschaft warten

Registry, Tag und Datenpfad liest das Skript aus `deploy/k3s/`. Sie stehen also nur dort. Es benutzt `sudo` für das Datenverzeichnis und `sudo k3s kubectl`. Andere Aufrufe lassen sich setzen, z. B. `DOCKER="sudo docker" bash deploy/deploy.sh prod`. Bricht ein Schritt ab, stoppt das Skript mit der Fehlermeldung. Die Tabelle „Fehlersuche“ unten hilft weiter.

## Von Hand (zum Nachschlagen)

**1. Repo auf den Server holen**

```bash
git clone https://github.com/derska/knowha-fusion.git
cd knowha-fusion
```

**2. Datenverzeichnis anlegen.** Der Container läuft als UID 10001 und muss dort schreiben können:

```bash
sudo mkdir -p /opt/apps/k3s/data/knowha-fusion
sudo chown 10001:10001 /opt/apps/k3s/data/knowha-fusion
sudo chmod 750 /opt/apps/k3s/data/knowha-fusion
```

**3. Namespace und API-Key als Secret anlegen.** Der Key steht nie im Repo. Mit führendem Leerzeichen eingeben, damit er nicht in der Shell-History landet:

```bash
sudo k3s kubectl create namespace knowha-fusion
 sudo k3s kubectl -n knowha-fusion create secret generic knowha-fusion-llm --from-literal=LLM_API_KEY='<key>'
```

**4. Hostnamen auflösbar machen.** `knowha-fusion.ska` bzw. `knowha-fusion-dev.ska` müssen auf den Server zeigen: im lokalen DNS oder in der `hosts`-Datei des Rechners, von dem aus der Browser zugreift (wie bei `knowha.ska`).

### Bei jeder neuen Version (von Hand)

**5. Image bauen und in die Registry schieben** (Beispiel PROD; für DEV `skas_devbox:5000/knowha-fusion:dev`):

```bash
git pull
docker build -t home-registry.local:55000/knowha-fusion:prod .
docker push home-registry.local:55000/knowha-fusion:prod
```

**6. Ausrollen**

```bash
sudo k3s kubectl kustomize deploy/k3s/overlays/prod     # Vorschau, optional
sudo k3s kubectl apply -k deploy/k3s/overlays/prod
sudo k3s kubectl -n knowha-fusion rollout restart deployment/knowha-fusion   # nötig, wenn nur das Image neu ist
sudo k3s kubectl -n knowha-fusion rollout status deployment/knowha-fusion
```

Danach `http://knowha-fusion.ska/` öffnen. Die Startseite zeigt Datenbank und Sprachmodell.

## Manuskript importieren

Am einfachsten im Browser: auf der Startseite „Manuskript einlesen“ öffnen, den Textexport wählen, die Vorschau prüfen und „Übernehmen“ klicken. Die Datei selbst wird nicht gespeichert, nur ihr Inhalt in der Datenbank.

Alternativ per Befehl: den Export in das Datenverzeichnis auf dem Server legen und im Pod importieren. Die Datei bleibt dort und wird nicht ins Image oder ins Repo übernommen:

```bash
sudo cp export.txt /opt/apps/k3s/data/knowha-fusion/export.txt
sudo chown 10001:10001 /opt/apps/k3s/data/knowha-fusion/export.txt
sudo k3s kubectl -n knowha-fusion exec deploy/knowha-fusion -- python -m app.importer /data/export.txt --probe
sudo k3s kubectl -n knowha-fusion exec deploy/knowha-fusion -- python -m app.importer /data/export.txt
```

Der Import gibt die erkannten Kapitel aus. Bitte mit Papyrus abgleichen.

Hinweis: Traefik, der Standard-Ingress von k3s, begrenzt die Größe einer Anfrage nicht. Sitzt ein anderer Proxy davor (z. B. nginx), muss er Uploads bis 20 MB erlauben, sonst meldet der Browser einen Fehler 413.

## Prüfen und Fehlersuche

```bash
sudo k3s kubectl -n knowha-fusion get pods
sudo k3s kubectl -n knowha-fusion logs deploy/knowha-fusion
sudo k3s kubectl -n knowha-fusion exec deploy/knowha-fusion -- python -c "import urllib.request; print(urllib.request.urlopen('http://localhost:8000/api/health').read().decode())"
```

| Fehlerbild | Ursache, Abhilfe |
|---|---|
| Pod startet nicht, `CreateContainerConfigError` | Secret `knowha-fusion-llm` fehlt (Schritt 3) |
| `unable to open database file` im Log | Datenverzeichnis gehört nicht UID 10001 (Schritt 2) |
| `invalid reference format` beim Bauen oder Ziehen (DEV) | Unterstrich im Registry-Namen `skas_devbox`, siehe chroma-knowha KH-011: Alias mit Bindestrich in `/etc/hosts` und `registries.yaml` oder die IP verwenden |
| Startseite: Sprachmodell „nicht erreichbar“ | Adresse oder Port in `LLM_BASE_URL` falsch (strata-Port prüfen: `curl http://<host>:<port>/health`), `.env` geändert, aber `deploy.sh` nicht erneut ausgeführt, oder strata läuft nicht |
| Image wird nicht neu gezogen | `rollout restart` aus Schritt 6 vergessen |

## Sicherung

Die gesamte Datenbank ist eine Datei: `/opt/apps/k3s/data/knowha-fusion/knowha.sqlite` (dazu während des Betriebs `-wal` und `-shm`). Konsistent sichern, ohne den Pod anzuhalten:

```bash
sudo sqlite3 /opt/apps/k3s/data/knowha-fusion/knowha.sqlite ".backup '/pfad/zur/sicherung/knowha-$(date +%F).sqlite'"
```

Die Sicherung enthält den Manuskripttext. Sie gehört an einen privaten Ort, nie in ein Repo oder einen Cloud-Dienst.
