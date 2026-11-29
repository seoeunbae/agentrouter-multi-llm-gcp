#!/usr/bin/env bash
set -euo pipefail

WS="${WORKSTATION_NAME:-vibe-workstation}"
PROJECT="${GCP_PROJECT:-$(gcloud config get-value project 2>/dev/null || true)}"
REGION="${WORKSTATION_REGION:-asia-northeast3}"
CLUSTER="${WORKSTATION_CLUSTER:-workstation-cluster}"
CONFIG="${WORKSTATION_CONFIG:-workstation-config}"

if [ -z "$PROJECT" ]; then
  echo "ERROR: Set GCP_PROJECT or configure gcloud default project." >&2
  exit 1
fi

if [ -z "${GATEWAY_URL:-}" ]; then
  GW_IP=$(kubectl get gateway envoy-ai-gateway -n routing -o jsonpath='{.status.addresses[0].value}' 2>/dev/null || true)
  if [ -z "$GW_IP" ]; then
    echo "ERROR: Could not discover Gateway IP; set GATEWAY_URL (e.g. http://<GATEWAY_IP>:8080)." >&2
    exit 1
  fi
  GATEWAY_URL="http://${GW_IP}:8080"
fi

TMP_DIR=$(mktemp -d)
chmod 700 "$TMP_DIR"
trap 'rm -rf "$TMP_DIR"' EXIT

echo "=== 1. Generating fresh GCIP token for alice (platform) ==="
TOK=$(./scripts/gcip-token.sh alice platform)

echo "=== 2. Fetching current settings.json from workstation ==="
gcloud workstations ssh "$WS" --project="$PROJECT" \
  --region="$REGION" --cluster="$CLUSTER" \
  --config="$CONFIG" --command="cat ~/.claude/settings.json" > "${TMP_DIR}/ws_settings.json"
chmod 600 "${TMP_DIR}/ws_settings.json"

echo "=== 3. Transforming settings.json locally ==="
ANTHROPIC_AUTH_TOKEN="$TOK" GATEWAY_URL="$GATEWAY_URL" \
  python3 scripts/prepare_ws_settings.py \
    "${TMP_DIR}/ws_settings.json" \
    --output "${TMP_DIR}/ws_settings.json.new"

echo "=== 4. Backing up and updating settings.json on workstation ==="
# Portable single-line base64 (works on both GNU coreutils and macOS BSD base64)
B64=$(base64 < "${TMP_DIR}/ws_settings.json.new" | tr -d '\n')

gcloud workstations ssh "$WS" --project="$PROJECT" \
  --region="$REGION" --cluster="$CLUSTER" \
  --config="$CONFIG" --command="bash -s" <<REMOTE_SCRIPT
set -euo pipefail
BACKUP=~/.claude/settings.json.bak.\$(date +%s)
cp ~/.claude/settings.json "\$BACKUP"
chmod 600 "\$BACKUP"
echo "Backup created at \$BACKUP"
echo "$B64" | base64 -d > ~/.claude/settings.json
chmod 600 ~/.claude/settings.json
echo "Updated ~/.claude/settings.json"
REMOTE_SCRIPT

echo "=== 5. Running claude -p 'say OK' on workstation ==="
gcloud workstations ssh "$WS" --project="$PROJECT" \
  --region="$REGION" --cluster="$CLUSTER" \
  --config="$CONFIG" --command="claude -p 'say OK'"

echo "=== 6. Checking Envoy access logs for /anthropic/v1/messages ==="
POD=$(kubectl get pod -n envoy-gateway-system \
  -l gateway.envoyproxy.io/owning-gateway-name=envoy-ai-gateway \
  -o jsonpath='{.items[0].metadata.name}')
kubectl logs -n envoy-gateway-system "$POD" -c envoy --tail=40 | grep -E "messages|anthropic" || true
