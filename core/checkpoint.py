"""Save points and rewinding.

A Sprite checkpoint captures the Sprite's DISK. Pinecone is outside the Sprite,
so a rewind is two steps, in this order:
  1. PURGE  every Pinecone namespace created after the target checkpoint
            (we know them from the ledger, which is still intact).
  2. RESTORE the Sprite filesystem to the checkpoint.
If step 2 fails you can simply retry; step 1 is idempotent.

Backends (CHECKPOINT_MODE=auto picks the first that is available):
  sprite : the sprite-env CLI inside the Sprite. No token needed.
  api    : Sprites REST API with SPRITES_API_TOKEN (dev only: puts a key on the box).
  soft   : SQLite snapshot. Lets the app run and be tested off-Sprite."""
import json
import re
import shutil
import sqlite3
import subprocess
import threading
import time
import urllib.request

from . import config, pine, store

# Verified against Fly's docs: inside a Sprite the commands are
# `sprite-env checkpoints create|list|restore`. Singular spellings and a
# no-flag form are kept as fallbacks in case the CLI shifts.
CREATE_CANDIDATES = [
    ["sprite-env", "checkpoints", "create", "--comment", "{label}"],
    ["sprite-env", "checkpoints", "create"],
    ["sprite-env", "checkpoint", "create", "--comment", "{label}"],
]
RESTORE_CANDIDATES = [
    ["sprite-env", "checkpoints", "restore", "{id}"],
    ["sprite-env", "checkpoint", "restore", "{id}"],
    ["sprite-env", "restore", "{id}"],
]
_working = {}


def backend():
    m = config.CHECKPOINT_MODE
    if m != "auto":
        return m
    if shutil.which("sprite-env"):
        return "sprite"
    if config.SPRITE_NAME and config.SPRITES_API_TOKEN:
        return "api"
    return "soft"


def _run_candidates(cands, subst, key):
    last = ""
    ordered = ([cands[_working[key]]] if key in _working else []) + \
        [c for i, c in enumerate(cands) if _working.get(key) != i]
    for cmd in ordered:
        argv = [a.format(**subst) for a in cmd]
        try:
            p = subprocess.run(argv, capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as e:
            last = str(e)
            continue
        if p.returncode == 0:
            _working[key] = cands.index(cmd)
            return p.stdout + p.stderr
        last = (p.stderr or p.stdout)[:200]
    raise RuntimeError(f"no sprite-env command worked: {last}")


def _api(method, path):
    req = urllib.request.Request(
        f"https://api.sprites.dev/v1/sprites/{config.SPRITE_NAME}{path}",
        method=method, data=b"{}" if method == "POST" else None,
        headers={"Authorization": f"Bearer {config.SPRITES_API_TOKEN}",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read().decode()


def create(label):
    b = backend()
    ids = store.current_ingest_ids()
    if b == "sprite":
        out = _run_candidates(CREATE_CANDIDATES, {"label": label}, "create")
        m = re.findall(r"\bv\d+\b", out)
        cp_id = m[-1] if m else f"cp{int(time.time())}"
    elif b == "api":
        out = _api("POST", "/checkpoint")
        m = re.findall(r"\bv\d+\b", out)
        cp_id = m[-1] if m else f"cp{int(time.time())}"
    else:
        cp_id = f"s{len(store.registry()) + 1}"
        snap = config.AUDIT_DIR / "soft"
        snap.mkdir(parents=True, exist_ok=True)
        dest = sqlite3.connect(snap / f"{cp_id}.db")
        with store._lock:
            store._conn.backup(dest)
        dest.close()
    entry = {"id": cp_id, "label": label, "ts": time.time(), "backend": b,
             "ingest_ids": ids}
    store.registry_add(entry)
    store.log("checkpoint", f"Save point {cp_id}: {label}", "checkpoint",
              detail={"backend": b})
    return entry


def _restore_backend(cp):
    b, cp_id = cp["backend"], cp["id"]
    if b == "soft":
        snap = sqlite3.connect(config.AUDIT_DIR / "soft" / f"{cp_id}.db")
        with store._lock:
            snap.backup(store._conn)
        snap.close()
        return "restored"
    # Restoring from inside can stop the service that asked for it, so run
    # it detached and let the page poll until the app is back.
    def go():
        time.sleep(0.5)
        if b == "sprite":
            _run_candidates(RESTORE_CANDIDATES, {"id": cp_id}, "restore")
        else:
            _api("POST", f"/checkpoints/{cp_id}/restore")
    threading.Thread(target=go, daemon=True).start()
    return "restoring"


def rewind(cp_id):
    cp = store.registry_get(cp_id)
    if not cp:
        raise ValueError(f"unknown checkpoint {cp_id}")
    keep = set(cp["ingest_ids"])
    purge = [i for i in store.current_ingest_ids() if i not in keep]
    store.log("rewind", f"Rewinding to {cp_id} ({cp['label']})", "checkpoint",
              "pending", {"purge": purge})
    purged, failed = [], []
    for ing in purge:
        try:
            pine.delete_namespace(f"ing-{ing}")
            purged.append(ing)
            store.log("rewind", f"Purged vectors for sync {ing}", "ledger")
        except Exception as e:  # noqa: BLE001 - report and continue
            failed.append(ing)
            store.log("rewind", f"Could not purge {ing}: {e}", "ledger", "error")
    if failed:
        raise RuntimeError(
            f"Vector purge failed for {failed}; not restoring so nothing is "
            "left orphaned. Fix the Pinecone connector and retry.")
    state = _restore_backend(cp)
    if state == "restored":
        store.reopen()
    store.log("rewind", f"Disk restored to {cp_id}" if state == "restored"
              else f"Restore of {cp_id} started; app will restart",
              "checkpoint", "ok", {"purged": purged, "backend": cp["backend"]})
    return {"checkpoint": cp, "purged": purged, "state": state}
