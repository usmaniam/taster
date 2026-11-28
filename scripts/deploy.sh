#!/usr/bin/env bash
# Run from your laptop (needs the `sprite` CLI, logged in via `sprite login`).
#   BOX_FOLDER_ID=123456789 ./scripts/deploy.sh [sprite-name]
# Uploads this folder straight to the Sprite (no GitHub needed to deploy).
set -euo pipefail
NAME="${1:-taster}"
: "${BOX_FOLDER_ID:?set BOX_FOLDER_ID to the demo Box folder id}"
INDEX="${PINECONE_INDEX:-taster}"
MODEL="${OLLAMA_MODEL:-gpt-oss:120b}"
HERE="$(cd "$(dirname "$0")/.." && pwd)"

echo "1/6 create sprite (label 'taster' = what the connectors can grant access to)"
sprite create --skip-console --label taster "$NAME" || echo "(exists, reusing)"

echo "2/6 upload code"
TMP="$(mktemp -d)"; tar czf "$TMP/taster.tgz" -C "$HERE/.." --exclude='taster/state' --exclude='__pycache__' --exclude='.git' "$(basename "$HERE")"
sprite exec -s "$NAME" --file "$TMP/taster.tgz:/home/sprite/taster.tgz" -- \
  bash -c 'rm -rf ~/taster && cd ~ && tar xzf taster.tgz && ls ~/taster | head'
# tar root dir is named after the local folder; normalise to ~/taster
LOCALDIR="$(basename "$HERE")"
[ "$LOCALDIR" = "taster" ] || sprite exec -s "$NAME" -- bash -c "mv ~/$LOCALDIR ~/taster"

echo "3/6 write NON-SECRET config (ids and names only; credentials live in connectors)"
sprite exec -s "$NAME" -- bash -c "cat > ~/taster/taster.env <<CFG
TASTER_MODE=live
BOX_FOLDER_ID=$BOX_FOLDER_ID
PINECONE_INDEX=$INDEX
OLLAMA_MODEL=$MODEL
CFG"

echo "4/6 (re)create the service on port 8080"
sprite exec -s "$NAME" -- sprite-env services delete taster 2>/dev/null || true
sprite exec -s "$NAME" -- sprite-env services create taster \
  --cmd python3 --args /home/sprite/taster/app.py --http-port 8080

echo "5/6 make the URL public (demo only; points at the DEMO Box account)"
sprite url update --auth public -s "$NAME" \
  || sprite config update --url-auth public -s "$NAME"

echo "6/6 done"
sprite url -s "$NAME"
echo "Logs:  sprite exec -s $NAME -- tail -n 50 /.sprite/logs/services/taster.log"
echo "Next:  sprite exec -s $NAME -- python3 /home/sprite/taster/scripts/smoke_test.py"
