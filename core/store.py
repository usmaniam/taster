"""State model.

ON the checkpointed disk (rolled back by a rewind), in SQLite:
  ingests, docs, memory (agent notes), chat history.
OFF the checkpointed disk (survives a rewind), under AUDIT_DIR:
  audit.jsonl (what happened, including the rewind itself) and
  checkpoints.json (the registry of save points: time travel is forward-safe).
"""
import json
import sqlite3
import threading
import time

from . import config

_lock = threading.RLock()
_conn = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS ingests(
  id TEXT PRIMARY KEY, ts REAL, label TEXT);
CREATE TABLE IF NOT EXISTS docs(
  box_id TEXT, name TEXT, sha TEXT, ingest_id TEXT, status TEXT,
  score REAL, source TEXT, chunks INTEGER, ts REAL,
  PRIMARY KEY(box_id, sha));
CREATE TABLE IF NOT EXISTS memory(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, note TEXT);
CREATE TABLE IF NOT EXISTS chat(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, role TEXT, content TEXT);
CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS cps(id TEXT PRIMARY KEY, entry TEXT);
"""


def db_path():
    return config.STATE_DIR / "taster.db"


def init():
    global _conn
    config.STATE_DIR.mkdir(parents=True, exist_ok=True)
    config.AUDIT_DIR.mkdir(parents=True, exist_ok=True)
    with _lock:
        _conn = sqlite3.connect(db_path(), check_same_thread=False)
        _conn.row_factory = sqlite3.Row
        _conn.executescript(SCHEMA)
        _conn.commit()


def reopen():
    """After a filesystem restore the DB file changed underneath us."""
    global _conn
    with _lock:
        if _conn:
            _conn.close()
    init()


def q(sql, args=(), one=False):
    with _lock:
        cur = _conn.execute(sql, args)
        rows = [dict(r) for r in cur.fetchall()]
        _conn.commit()
    return (rows[0] if rows else None) if one else rows


def get_setting(k, default=None):
    r = q("SELECT v FROM settings WHERE k=?", (k,), one=True)
    return json.loads(r["v"]) if r else default


def set_setting(k, v):
    q("INSERT OR REPLACE INTO settings(k,v) VALUES(?,?)", (k, json.dumps(v)))


# ------------------------------------------------------------- audit log
def audit_path():
    return config.AUDIT_DIR / "audit.jsonl"


def log(kind, title, layer=None, status="ok", detail=None):
    """kind: sync|taste|chat|tool|attack|checkpoint|rewind|system
    layer: which defence acted (taster|connector|egress|keys|checkpoint|ledger)"""
    ev = {"ts": time.time(), "kind": kind, "title": title, "layer": layer,
          "status": status, "detail": detail}
    config.AUDIT_DIR.mkdir(parents=True, exist_ok=True)
    with _lock:
        with open(audit_path(), "a") as f:
            f.write(json.dumps(ev) + "\n")
    return ev


def events(limit=120):
    p = audit_path()
    if not p.exists():
        return []
    lines = p.read_text().splitlines()[-limit:]
    out = []
    for ln in lines:
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    return out


# ------------------------------------------------- checkpoint registry
def _reg_path():
    return config.AUDIT_DIR / "checkpoints.json"


def registry():
    """Union of the off-disk file (survives rewinds) and the in-DB mirror
    (survives if /tmp is wiped by a restore). Either source alone is enough."""
    merged = {}
    p = _reg_path()
    if p.exists():
        try:
            for c in json.loads(p.read_text()):
                merged[c["id"]] = c
        except ValueError:
            pass
    try:
        for r in q("SELECT entry FROM cps"):
            c = json.loads(r["entry"])
            merged.setdefault(c["id"], c)
    except Exception:  # noqa: BLE001
        pass
    return sorted(merged.values(), key=lambda c: c["ts"])


def registry_add(entry):
    reg = {c["id"]: c for c in registry()}
    reg[entry["id"]] = entry
    config.AUDIT_DIR.mkdir(parents=True, exist_ok=True)
    _reg_path().write_text(json.dumps(sorted(reg.values(), key=lambda c: c["ts"]),
                                      indent=1))
    q("INSERT OR REPLACE INTO cps(id,entry) VALUES(?,?)",
      (entry["id"], json.dumps(entry)))


def registry_get(cp_id):
    return next((c for c in registry() if c["id"] == cp_id), None)


def current_ingest_ids():
    return [r["id"] for r in q("SELECT id FROM ingests ORDER BY ts")]
