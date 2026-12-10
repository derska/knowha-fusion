# Installation in k3s

Gilt für DEV und PROD gleich, nur das Overlay unterscheidet sich (`deploy/k3s/overlays/dev` bzw. `prod`). Alle Befehle laufen auf dem jeweiligen Server, im ausgecheckten Repo.

| | DEV | PROD |
|---|---|---|
| Registry, Image | `skas_devbox:5000/knowha-fusion:dev` | `home-registry.local:55000/knowha-fusion:prod` |
| Adresse | `http://knowha-fusion-dev.ska/` | `http://knowha-fusion.ska/` |
| Daten auf dem Server | `/opt/apps/k3s/data/knowha-fusion/` | `/opt/apps/k3s/data/knowha-fusion/` |
| Namespace | `knowha-fusion` | `knowha-fusion` |

Registry und Hostnamen stammen aus chroma-knowha. Sie stehen in `deploy/k3s/overlays/*/kustomization.yaml` und lassen sich dort ändern. Namespace und Namen sind bewusst andere als bei chroma-knowha (`knowha`), damit beide nebeneinander laufen können.

## Einmalig

**1. Repo auf den Server holen**

```bash
git clone <repo-url> knowha-fusion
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

## Bei jeder neuen Version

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

Den Textexport in das Datenverzeichnis auf dem Server legen und im Pod importieren. Die Datei bleibt dort und wird nicht ins Image oder ins Repo übernommen:

```bash
sudo cp export.txt /opt/apps/k3s/data/knowha-fusion/export.txt
sudo chown 10001:10001 /opt/apps/k3s/data/knowha-fusion/export.txt
sudo k3s kubectl -n knowha-fusion exec deploy/knowha-fusion -- python -m app.importer /data/export.txt
```

Der Import gibt die erkannten Kapitel aus. Bitte mit Papyrus abgleichen.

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
| Startseite: Sprachmodell „nicht erreichbar“ | Pod erreicht `192.168.1.208:8080` nicht, oder strata läuft nicht |
| Image wird nicht neu gezogen | `rollout restart` aus Schritt 6 vergessen |

## Sicherung

Die gesamte Datenbank ist eine Datei: `/opt/apps/k3s/data/knowha-fusion/knowha.sqlite` (dazu während des Betriebs `-wal` und `-shm`). Konsistent sichern, ohne den Pod anzuhalten:

```bash
sudo sqlite3 /opt/apps/k3s/data/knowha-fusion/knowha.sqlite ".backup '/pfad/zur/sicherung/knowha-$(date +%F).sqlite'"
```

Die Sicherung enthält den Manuskripttext. Sie gehört an einen privaten Ort, nie in ein Repo oder einen Cloud-Dienst.
