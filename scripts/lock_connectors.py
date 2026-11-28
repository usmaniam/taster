#!/usr/bin/env python3
"""Least-privilege endpoint lists for Taster's connectors.

Run from your LAPTOP (management API; gateway calls only work from a Sprite):
    export SPRITES_TOKEN=...            # org token, never put this on the Sprite
    python3 scripts/lock_connectors.py --index taster            # dry run
    python3 scripts/lock_connectors.py --index taster --apply    # write

It MERGES into each connector's existing access_policy, so the Sprite access
rules you set in the dashboard are preserved. Endpoint patterns are exact paths
or trailing-wildcard prefixes (Fly docs). Method can't be restricted, which is
why Box relies on Fly's built-in rule that deletes are not forwarded; smoke_test.py
proves that on a real Sprite."""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request

API = "https://api.sprites.dev/v1/oauth/connections"


def req(method, url, body=None):
    token = os.environ.get("SPRITES_TOKEN")
    if not token:
        sys.exit("set SPRITES_TOKEN")
    r = urllib.request.Request(
        url, method=method, data=json.dumps(body).encode() if body else None,
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        sys.exit(f"{method} {url} -> {e.code} {e.read().decode()[:300]}")


def wanted(index):
    return {
        # hijacked agent may only touch ITS index, and can't delete the index
        # itself (DELETE /indexes/<name> is not under /indexes/<name>/*)
        "pinecone": {"allowed_endpoints": ["/embed", f"/indexes/{index}/*"]},
        # the agent and the taster judge only ever need chat
        "ollama": {"allowed_endpoints": ["/api/chat"]},
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--index", default="taster")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()

    listing = req("GET", API)
    conns = listing if isinstance(listing, list) else \
        listing.get("connections") or listing.get("data") or []
    plan = wanted(a.index)
    touched = 0
    for c in conns:
        prov = str(c.get("provider", "")).lower()
        key = next((k for k in plan if k in prov), None)
        if not key:
            print(f"skip   {c.get('id')} ({prov})")
            continue
        policy = dict(c.get("access_policy") or {})
        policy.update(plan[key])
        print(f"{'APPLY' if a.apply else 'would'} {c.get('id')} ({prov}): "
              f"{json.dumps(policy)}")
        if a.apply:
            req("PUT", f"{API}/{c['id']}", {"access_policy": policy})
        touched += 1
    if not touched:
        print("No matching connectors found. Create them in the dashboard first.")
    elif not a.apply:
        print("\nDry run. Re-run with --apply to write.")


if __name__ == "__main__":
    main()
