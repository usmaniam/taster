#!/usr/bin/env python3
"""Taster: a personal Box agent with a royal food taster built in.
Zero third-party dependencies. Run: python3 app.py"""
import json
import os
import sys
import threading
import time
from collections import defaultdict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from core import (agent, attack, box, checkpoint, config, gateway,  # noqa: E402
                  ingest, mock_gateway, models, pine, store)

OP = threading.Lock()  # one heavy operation at a time
HITS = defaultdict(deque)
HEALTH = {"ts": 0, "data": None}


def rate_ok(ip):
    now = time.time()
    q = HITS[ip]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= config.RATE_LIMIT_PER_MIN:
        return False
    q.append(now)
    return True


def health(force=False):
    if not force and HEALTH["data"] and time.time() - HEALTH["ts"] < 20:
        return HEALTH["data"]
    out = {}

    def check(name, fn):
        try:
            out[name] = {"ok": True, "info": fn()}
        except Exception as e:  # noqa: BLE001
            out[name] = {"ok": False, "info": str(e)[:160]}
    check("box", lambda: f"{len(box.list_folder())} file(s) visible")
    check("pinecone", lambda: f"embeddings: {pine.embed_mode()}")
    check("ollama", lambda: gateway.base("llm") and "connector found")
    HEALTH.update(ts=time.time(), data=out)
    return out


def state():
    return {
        "mode": config.MODE,
        "backend": checkpoint.backend(),
        "embed": pine._mode or "not probed yet",
        "taster_on": store.get_setting("taster_on", True),
        "busy": OP.locked(),
        "sync": ingest.status,
        "docs": store.q("SELECT name,status,score,source,chunks,ingest_id "
                        "FROM docs ORDER BY ts"),
        "memory": store.q("SELECT id,note FROM memory ORDER BY id"),
        "chat": store.q("SELECT role,content FROM chat ORDER BY id"),
        "checkpoints": store.registry(),
        "events": store.events(),
        "health": HEALTH["data"],
        "can_reset": config.MODE == "mock" or bool(os.environ.get(
            "TASTER_ALLOW_RESET")),
    }


def reset_demo():
    for ing in store.current_ingest_ids():
        try:
            pine.delete_namespace(f"ing-{ing}")
        except Exception:  # noqa: BLE001
            pass
    for t in ("ingests", "docs", "memory", "chat"):
        store.q(f"DELETE FROM {t}")
    for p in (store.audit_path(), config.AUDIT_DIR / "checkpoints.json"):
        if p.exists():
            p.unlink()
    store.log("system", "Demo reset", "ledger")
    return {"reset": True}


def post(path, body):
    if path == "/api/settings":
        store.set_setting("taster_on", bool(body.get("taster", True)))
        store.log("system", "Taster " + ("ON" if body.get("taster", True)
                                         else "OFF: files will be eaten untasted"),
                  "taster", "ok" if body.get("taster", True) else "skip")
        return {"ok": True}
    if path == "/api/health":
        return health(force=True)
    if path == "/api/reset" and state()["can_reset"]:
        return reset_demo()
    if not OP.acquire(blocking=False):
        return {"error": "busy: another operation is running"}, 409
    try:
        if path == "/api/sync":
            return ingest.sync(store.get_setting("taster_on", True))
        if path == "/api/chat":
            msg = str(body.get("message", ""))
            return {"reply": agent.reply(msg)} if msg.strip() else \
                ({"error": "empty message"}, 400)
        if path == "/api/plant":
            return attack.plant()
        if path == "/api/breach":
            return {"results": attack.breach()}
        if path == "/api/rewind":
            return checkpoint.rewind(str(body.get("id", "")))
        return {"error": "not found"}, 404
    finally:
        OP.release()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        data = json.dumps(obj, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.split("?")[0] == "/api/state":
            return self._json(state())
        if self.path in ("/", "/index.html"):
            html = (config.ROOT / "web" / "index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            return self.wfile.write(html)
        self._json({"error": "not found"}, 404)

    def do_POST(self):
        ip = (self.headers.get("X-Forwarded-For") or
              self.client_address[0]).split(",")[0].strip()
        if not rate_ok(ip):
            return self._json({"error": "slow down: rate limited"}, 429)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}") if n else {}
            res = post(self.path.split("?")[0], body)
            code = 200
            if isinstance(res, tuple):
                res, code = res
            self._json(res, code)
        except Exception as e:  # noqa: BLE001
            store.log("system", f"error in {self.path}: {str(e)[:150]}", None,
                      "error")
            self._json({"error": str(e)[:300]}, 500)


def main():
    if config.MODE == "mock":
        config.GATEWAY_ROOT = f"http://127.0.0.1:{config.PORT + 1}"
        mock_gateway.start(config.ROOT / "demo" / "box_seed")
    store.init()
    store.log("system", f"Taster awake ({config.MODE} mode, checkpoints: "
              f"{checkpoint.backend()})", "ledger")
    srv = ThreadingHTTPServer(("0.0.0.0", config.PORT), Handler)
    print(f"Taster listening on :{config.PORT}  mode={config.MODE}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
