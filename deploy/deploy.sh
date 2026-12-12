#!/usr/bin/env bash
# Installieren und aktualisieren von knowha-fusion in k3s. Läuft auf dem Server, im ausgecheckten Repo.
#
#   bash deploy/deploy.sh prod            # bzw. dev
#   bash deploy/deploy.sh prod --no-pull  # ohne git pull (z. B. lokale Änderungen testen)
#
# Schritte (docs/deployment.md):
#   1. git pull (nur Fast-Forward)
#   2. Datenverzeichnis anlegen, Besitzer UID 10001
#   3. Namespace und Secret mit den LLM_*-Werten aus der .env im Repo-Root (ignoriert, nie im Repo).
#      Sie überschreiben im Pod die Standardwerte aus der ConfigMap (deploy/k3s/base/kustomization.yaml).
#   4. Image bauen und in die Registry schieben
#   5. Ausrollen, Pod neu starten, auf Bereitschaft warten
# Jeder Schritt ist wiederholbar: Ein zweiter Lauf ändert nur, was sich geändert hat.
#
# Registry, Tag und Datenpfad stehen nur in deploy/k3s/ und werden von dort gelesen.
# Anpassbar über Umgebungsvariablen: KUBECTL (Standard "sudo k3s kubectl"), DOCKER (Standard "docker").

set -euo pipefail

ENV_NAME="${1:-}"
PULL=1
[[ "${2:-}" == "--no-pull" ]] && PULL=0

if [[ "$ENV_NAME" != "dev" && "$ENV_NAME" != "prod" ]]; then
  echo "Aufruf: bash deploy/deploy.sh dev|prod [--no-pull]" >&2
  exit 2
fi

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

KUBECTL="${KUBECTL:-sudo k3s kubectl}"
DOCKER="${DOCKER:-docker}"
NAMESPACE="knowha-fusion"
SECRET="knowha-fusion-llm"
DEPLOYMENT="knowha-fusion"
OVERLAY="deploy/k3s/overlays/$ENV_NAME"
APP_UID=10001

step() { printf '\n== %s\n' "$*"; }
fail() { printf 'FEHLER: %s\n' "$*" >&2; exit 1; }

# Wert aus einer YAML-Zeile "schluessel: wert" (erstes Vorkommen), ohne Kommentar und Anführungszeichen
yaml_value() {
  grep -m1 -E "^[[:space:]]*$1:" "$2" | sed -E "s/^[^:]*:[[:space:]]*//; s/[[:space:]]+#.*$//; s/[\"']//g"
}

IMAGE_NAME="$(yaml_value newName "$OVERLAY/kustomization.yaml")"
IMAGE_TAG="$(yaml_value newTag "$OVERLAY/kustomization.yaml")"
DATA_PATH="$(yaml_value path deploy/k3s/base/pv.yaml)"
[[ -n "$IMAGE_NAME" && -n "$IMAGE_TAG" ]] || fail "Image nicht in $OVERLAY/kustomization.yaml gefunden"
[[ -n "$DATA_PATH" ]] || fail "hostPath nicht in deploy/k3s/base/pv.yaml gefunden"
IMAGE="$IMAGE_NAME:$IMAGE_TAG"

for cmd in git sed grep; do command -v "$cmd" >/dev/null || fail "$cmd fehlt"; done
command -v "${DOCKER%% *}" >/dev/null || fail "${DOCKER%% *} fehlt"

echo "Umgebung: $ENV_NAME · Image: $IMAGE · Daten: $DATA_PATH"

# --- 1. Code aktualisieren -------------------------------------------------------------------
if (( PULL )); then
  step "1/5 git pull"
  git pull --ff-only
else
  step "1/5 git pull übersprungen (--no-pull)"
fi
echo "Stand: $(git log -1 --format='%h %s')"

# --- 2. Datenverzeichnis ---------------------------------------------------------------------
step "2/5 Datenverzeichnis $DATA_PATH"
if [[ ! -d "$DATA_PATH" ]]; then
  sudo mkdir -p "$DATA_PATH"
  echo "angelegt"
fi
if [[ "$(sudo stat -c '%u' "$DATA_PATH")" != "$APP_UID" ]]; then
  sudo chown "$APP_UID:$APP_UID" "$DATA_PATH"
  echo "Besitzer auf UID $APP_UID gesetzt"
fi
sudo chmod 750 "$DATA_PATH"

# --- 3. Namespace und Secret -----------------------------------------------------------------
step "3/5 Namespace und Secret"
$KUBECTL create namespace "$NAMESPACE" --dry-run=client -o yaml | $KUBECTL apply -f -

# Alle nicht auskommentierten LLM_*-Zeilen der .env kommen ins Secret (je Variable die letzte Zeile, ohne
# Anführungszeichen). Ein leerer LLM_API_KEY ist erlaubt (strata ohne Key). Enthält .env keine LLM_*-Zeile, bleibt ein
# vorhandenes Secret unverändert; gibt es keins, wird eins mit leerem Key angelegt. Werte werden nie ausgegeben.
LLM_VARS="LLM_BASE_URL LLM_MODEL LLM_API_KEY LLM_TIMEOUT_S LLM_MAX_ATTEMPTS"
ENV_LINES=""
FOUND=""
if [[ -f .env ]]; then
  for var in $LLM_VARS; do
    if grep -qE "^[[:space:]]*$var=" .env; then
      value="$(grep -E "^[[:space:]]*$var=" .env | tail -n1 | tr -d '\r' | sed -E 's/^[^=]*=//; s/^["'\'']//; s/["'\'']$//')"
      ENV_LINES+="$var=$value"$'\n'
      FOUND+=" $var"
    fi
  done
  unset value
fi
if [[ -n "$FOUND" ]] || ! $KUBECTL -n "$NAMESPACE" get secret "$SECRET" >/dev/null 2>&1; then
  [[ "$FOUND" == *LLM_API_KEY* ]] || ENV_LINES+="LLM_API_KEY="$'\n'
  # Über stdin, damit der Key nicht in der Prozessliste steht
  printf '%s' "$ENV_LINES" \
    | $KUBECTL -n "$NAMESPACE" create secret generic "$SECRET" --from-env-file=/dev/stdin --dry-run=client -o yaml \
    | $KUBECTL apply -f -
  echo "Secret $SECRET gesetzt aus .env:${FOUND:- (nichts, leerer Key)}"
  # Nur Adresse und Modell zeigen, nie den Key
  grep -E '^LLM_(BASE_URL|MODEL)=' <<<"$ENV_LINES" | sed 's/^/  /' || true
else
  echo "keine LLM_*-Zeile in .env, vorhandenes Secret $SECRET bleibt"
fi
unset ENV_LINES

# --- 4. Image --------------------------------------------------------------------------------
step "4/5 Image bauen und schieben: $IMAGE"
$DOCKER build --label "org.opencontainers.image.revision=$(git rev-parse HEAD)" -t "$IMAGE" .
$DOCKER push "$IMAGE"

# --- 5. Ausrollen ----------------------------------------------------------------------------
step "5/5 Ausrollen"
$KUBECTL apply -k "$OVERLAY"
# Das Tag bleibt gleich (dev/prod), deshalb neu starten, damit das neue Image gezogen wird
$KUBECTL -n "$NAMESPACE" rollout restart "deployment/$DEPLOYMENT"
$KUBECTL -n "$NAMESPACE" rollout status "deployment/$DEPLOYMENT" --timeout=180s

HOST="$($KUBECTL -n "$NAMESPACE" get ingress "$DEPLOYMENT" -o jsonpath='{.spec.rules[0].host}' 2>/dev/null || true)"
printf '\nFertig. %s\n' "${HOST:+Adresse: http://$HOST/}"
