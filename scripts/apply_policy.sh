#!/usr/bin/env bash
# Lock the Sprite's OUTBOUND network (DNS allowlist) to the connector gateway only.
# Run from your laptop AFTER deploy + smoke test.
#   ./scripts/apply_policy.sh [name]            # lock down
#   ./scripts/apply_policy.sh [name] open       # undo (allow everything)
set -euo pipefail
NAME="${1:-taster}"
if [ "${2:-}" = "open" ]; then
  RULES='{"rules":[{"action":"allow","domain":"*"}]}'
else
  RULES='{"rules":[{"action":"allow","domain":"api.sprites.dev"},{"action":"deny","domain":"*"}]}'
fi
H='Content-Type: application/json'
sprite api -s "$NAME" /policy/network -- -X POST -H "$H" -d "$RULES" \
  || sprite api -s "$NAME" /policy/network -- -X PUT -H "$H" -d "$RULES"
echo; echo "Current policy:"; sprite api -s "$NAME" /policy/network
