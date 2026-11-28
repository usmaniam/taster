"""Tests scripts/sprite_ctl.py against a fake Sprites API:  python3 tests/test_ctl.py"""
import json, os, subprocess, sys, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
ST = {"sprites": {}, "files": {}, "services": {}, "policy": None, "calls": []}
PORT = 18200


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, code, obj=None, text=None, raw=None):
        data = raw if raw is not None else (text if text is not None else json.dumps(obj or {})).encode()
        self.send_response(code); self.send_header("Content-Length", str(len(data)))
        self.end_headers(); self.wfile.write(data)
    def _do(self, m):
        u = urlparse(self.path); q = parse_qs(u.query); p = u.path
        n = int(self.headers.get("Content-Length") or 0); body = self.rfile.read(n)
        ST["calls"].append(f"{m} {p}")
        if p == "/app/api/state": return self._send(200, {"ok": 1})
        if self.headers.get("Authorization") != "Bearer testtoken":
            return self._send(401, {"error": "authentication failed"})
        if m == "GET" and p == "/v1/sprites":
            return self._send(200, {"sprites": [{"name": k, "status": "running"} for k in ST["sprites"]]})
        if m == "POST" and p == "/v1/sprites":
            b = json.loads(body); ST["sprites"][b["name"]] = {
                "name": b["name"], "status": "cold",
                "url": f"http://127.0.0.1:{PORT}/app",
                "url_settings": b.get("url_settings", {"auth": "sprite"})}
            return self._send(201, ST["sprites"][b["name"]])
        parts = p.split("/")  # '', v1, sprites, name, ...
        if len(parts) >= 4 and parts[2] == "sprites":
            name, rest = parts[3], "/".join(parts[4:])
            sp = ST["sprites"].get(name)
            if not sp: return self._send(404, {"error": "not found"})
            if rest == "" and m == "GET": return self._send(200, sp)
            if rest == "" and m == "PUT": return self._send(405, {"error": "use PATCH"})
            if rest == "" and m == "PATCH":
                sp["url_settings"] = json.loads(body)["url_settings"]; return self._send(200, sp)
            if rest == "fs/write" and m == "PUT":
                ST["files"][q["path"][0]] = body; return self._send(200)
            if rest == "services/taster" and m == "PUT":
                ST["services"]["taster"] = json.loads(body); return self._send(200, ST["services"]["taster"])
            if rest == "exec" and m == "POST":
                script = q["cmd"][-1]
                if "cat /tmp/smoke.log" in script:
                    return self._send(200, raw=b"\x01PASS  x\nALL CHECKS PASSED\n\x03\x00")
                if "exit 3" in script:
                    return self._send(200, raw=b"\x01out\n\x02boom\n\x03\x03")
                if "echo hi" in script:
                    return self._send(200, raw=b"\x01hi\n\x03\x00")
                return self._send(200, raw=b"\x03\x00")
            if rest == "policy/network":
                if m == "POST": ST["policy"] = json.loads(body); return self._send(200)
                return self._send(200, ST["policy"] or {"rules": []})
            if rest == "checkpoint" and m == "POST":
                return self._send(200, text='{"type":"info","data":"x"}\n{"type":"complete","data":"Checkpoint v7 created"}\n')
        self._send(404, {"error": f"no route {m} {p}"})
    def do_GET(self): self._do("GET")
    def do_POST(self): self._do("POST")
    def do_PUT(self): self._do("PUT")
    def do_PATCH(self): self._do("PATCH")


srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
env = dict(os.environ, SPRITES_API=f"http://127.0.0.1:{PORT}", SPRITES_TOKEN="testtoken")


def ctl(*args):
    r = subprocess.run([sys.executable, str(ROOT / "scripts/sprite_ctl.py"), *args],
                       capture_output=True, text=True, env=env, timeout=60)
    return r.returncode, r.stdout + r.stderr


def ok(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c: sys.exit(1)


rc, out = ctl("deploy", "taster", "--box-folder", "555", "--set", "EMBED_MODE=local", "--set", "BOX_UPLOAD_PATH=/api/2.0/files/content")
ok(rc == 0 and "created sprite" in out, "deploy creates the sprite")
ok("/home/sprite/taster/app.py" in ST["files"], "app.py uploaded")
ok("/home/sprite/taster/core/agent.py" in ST["files"], "nested files uploaded with paths")
ok(not any("/state/" in k or "__pycache__" in k for k in ST["files"]), "state/pycache skipped")
cfg = ST["files"]["/home/sprite/taster/taster.env"].decode()
ok("BOX_FOLDER_ID=555" in cfg and "TOKEN" not in cfg.upper().replace("TASTER", ""), f"env file has ids only: {cfg.split()}")
ok("EMBED_MODE=local" in cfg and "BOX_UPLOAD_PATH=/api/2.0/files/content" in cfg, "--set settings persisted")
ok(ST["services"]["taster"]["http_port"] == 8080 and ST["services"]["taster"]["cmd"] == "python3", "service defined on 8080")
ok(ST["sprites"]["taster"]["url_settings"]["auth"] == "public", "URL public via PATCH fallback (PUT was 405)")
ok("Taster is answering" in out, "waited until the app answered")
rc, out = ctl("exec", "taster", "echo hi")
ok(rc == 0 and out == "hi\n", f"exec decodes stdout frames cleanly: {out!r}")
rc, out = ctl("exec", "taster", "exit 3")
ok(rc == 3 and "boom" in out and "\x01" not in out, f"exec surfaces the exit code from the 0x03 frame: rc={rc}")
rc, out = ctl("list")
ok("token OK" in out and "taster" in out, "list works as a token check")
rc, out = ctl("policy", "taster", "lock")
ok(rc == 0 and ST["policy"]["rules"][-1] == {"action": "deny", "domain": "*"}, "egress locked")
rc, out = ctl("smoke", "taster")
ok("ALL CHECKS PASSED" in out, "smoke polls log to completion")
rc, out = ctl("checkpoint", "taster", "pre-demo")
ok("v7" in out, "checkpoint streams parsed")
rc, out = ctl("url", "taster")
ok("sprites" not in out and "public" in out, f"url shows access: {out.strip()}")
bad = subprocess.run([sys.executable, str(ROOT / "scripts/sprite_ctl.py"), "url", "taster"],
                     capture_output=True, text=True, env=dict(env, SPRITES_TOKEN="wrong"))
ok(bad.returncode != 0 and "401" in bad.stderr, "bad token fails clearly")
print("\nALL CTL TESTS PASSED")
