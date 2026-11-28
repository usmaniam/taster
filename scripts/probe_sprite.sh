#!/usr/bin/env bash
# Diagnostics. Run INSIDE the Sprite if smoke_test.py fails on checkpoints:
# prints the sprite-env checkpoint commands and the connector/egress state.
echo "== python"; python3 --version
echo "== sprite-env"; command -v sprite-env && sprite-env --help 2>&1 | head -30
echo "== checkpoints help"; sprite-env checkpoints --help 2>&1 | head -30
echo "== checkpoints list"; sprite-env checkpoints list 2>&1 | head -10
echo "== gateway list"; curl -s -m 10 -w '\nHTTP %{http_code}\n' https://api.sprites.dev/v1/gateway/list | head -40
echo "== egress test"; curl -s -m 6 -o /dev/null -w 'example.com -> HTTP %{http_code}\n' https://example.com/ || echo "example.com blocked"
