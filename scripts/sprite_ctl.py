#!/usr/bin/env python3
"""Manage your Sprite with ONLY Python + a token. No `sprite` CLI needed,
so it works in Termux on Android.

    export SPRITES_TOKEN=...        # dashboard > Sprites > Tokens (keep it off the Sprite)
    python3 scripts/sprite_ctl.py deploy  taster --box-folder 123456789
    python3 scripts/sprite_ctl.py smoke   taster
    python3 scripts/sprite_ctl.py policy  taster lock
    python3 scripts/sprite_ctl.py --help

Endpoints are from Fly's Sprites API docs. Where the docs hide the HTTP verb
for a call, we try the likely verbs in order and say which one worked."""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = os.environ.get("SPRITES_API", "https://api.sprites.dev").rstrip("/")
ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {"state", "__pycache__", ".git", "node_modules"}
SKIP_FILES = {"taster.env"}
SKIP_SUFFIX = (".zip", ".pyc")
HOME = "/home/sprite"


class ApiError(Exception):
    def __init__(self, status, body):
        super().__init__(f"HTTP {status}: {body[:300]}")
        self.status, self.body = status, body


def req(method, path, body=None, raw=None, query=None, timeout=120, ctype=None,
        raw_response=False):
    token = os.environ.get("SPRITES_TOKEN")
    if not token:
        sys.exit("Set SPRITES_TOKEN first: create a token in the Fly dashboard (Sprites > Tokens) and export it. Keep it off the Sprite.")
    url = f"{API}{path}"
    if query:
        url += "?" + urllib.parse.urlencode(query, doseq=True)
    data, headers = None, {"Authorization": f"Bearer {token}"}
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    elif raw is not None:
        data = raw
        headers["Content-Type"] = ctype or "application/octet-stream"
    r = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            blob = resp.read()
            return blob if raw_response else blob.decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raise ApiError(e.code, e.read().decode("utf-8", "replace"))
    except urllib.error.URLError as e:
        sys.exit(f"network error: {e.reason}")


def try_verbs(verbs, path, **kw):
    """For endpoints whose verb the docs omit: try each, return (verb, text)."""
    last = None
    for v in verbs:
        try:
            return v, req(v, path, **kw)
        except ApiError as e:
            last = e
            if e.status not in (404, 405):
                raise
    raise last


def j(text):
    try:
        return json.loads(text)
    except ValueError:
        return None


def ndjson(text):
    out = []
    for ln in text.splitlines():
        v = j(ln)
        if isinstance(v, dict):
            out.append(v)
    return out


# ------------------------------------------------------------------ actions
def get_sprite(name):
    try:
        return j(req("GET", f"/v1/sprites/{name}"))
    except ApiError as e:
        if e.status == 404:
            return None
        raise


def ensure_sprite(name, public):
    s = get_sprite(name)
    if s:
        print(f"= sprite '{name}' exists ({s.get('status')})")
        return s
    body = {"name": name, "labels": ["taster"]}
    if public:
        body["url_settings"] = {"auth": "public"}
    try:
        s = j(req("POST", "/v1/sprites", body=body))
    except ApiError as e:  # labels may not be accepted on create
        if e.status != 400:
            raise
        body.pop("labels")
        s = j(req("POST", "/v1/sprites", body=body))
    print(f"+ created sprite '{name}'")
    return s


def sprite_url(name):
    s = get_sprite(name) or {}
    return s.get("url"), (s.get("url_settings") or {}).get("auth")


def set_public(name, on=True):
    body = {"url_settings": {"auth": "public" if on else "sprite"}}
    v, _ = try_verbs(["PUT", "PATCH", "POST"], f"/v1/sprites/{name}", body=body)
    print(f"+ URL access set to {'public' if on else 'private'} (via {v})")


def decode_exec(data):
    """Fly's exec endpoint returns application/octet-stream frames: 0x01 marks
    stdout, 0x02 stderr, and a final 0x03 <code> carries the exit code
    (documented: `01 68 65 6c 6c 6f 0a 03 00` is "hello\\n", exit 0).
    HTTP 200 alone does not mean the command succeeded. Returns (text, code)."""
    code = 0
    if len(data) >= 2 and data[-2] == 3:
        code, data = data[-1], data[:-2]
    # frame type bytes are control characters that do not occur in text
    text = bytes(b for b in data if b not in (1, 2)).decode("utf-8", "replace")
    return text, code


def run(name, script, timeout=120):
    """Run a bash script in the Sprite via the simple HTTP exec endpoint."""
    data = req("POST", f"/v1/sprites/{name}/exec", raw_response=True,
               query={"cmd": ["bash", "-lc", script]}, timeout=timeout)
    if data[:1] in (b"{", b"["):  # tolerate a JSON-wrapped response
        parsed = j(data.decode("utf-8", "replace"))
        if isinstance(parsed, dict) and ("stdout" in parsed or "exit_code" in parsed):
            return ((parsed.get("stdout") or "") + (parsed.get("stderr") or ""),
                    parsed.get("exit_code", 0))
    return decode_exec(data)


def upload(name, remote, content):
    req("PUT", f"/v1/sprites/{name}/fs/write", raw=content,
        query={"path": remote, "mkdir": "true"})


def project_files():
    for p in sorted(ROOT.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(ROOT)
        if set(rel.parts) & SKIP_DIRS or p.name in SKIP_FILES \
                or p.suffix in SKIP_SUFFIX:
            continue
        yield rel, p


def cmd_deploy(a):
    s = ensure_sprite(a.name, a.public)
    n = 0
    for rel, p in project_files():
        upload(a.name, f"{HOME}/taster/{rel.as_posix()}", p.read_bytes())
        n += 1
    print(f"+ uploaded {n} files to {HOME}/taster")
    cfg = [f"TASTER_MODE=live", f"BOX_FOLDER_ID={a.box_folder}",
           f"PINECONE_INDEX={a.index}", f"OLLAMA_MODEL={a.model}"]
    if a.allow_reset:
        cfg.append("TASTER_ALLOW_RESET=1")
    for kv in a.set or []:
        if "=" not in kv:
            sys.exit(f"--set needs KEY=VALUE, got {kv!r}")
        cfg.append(kv)
    upload(a.name, f"{HOME}/taster/taster.env", ("\n".join(cfg) + "\n").encode())
    print("+ wrote taster.env (ids and names only, no secrets)")
    svc = {"cmd": "python3", "args": [f"{HOME}/taster/app.py"], "http_port": 8080}
    v, out = try_verbs(["PUT", "POST"], f"/v1/sprites/{a.name}/services/taster",
                       body=svc, query={"duration": "8s"})
    print(f"+ service 'taster' created on :8080 (via {v})")
    if a.public:
        set_public(a.name, True)
    url, auth = sprite_url(a.name)
    print(f"\nURL: {url}   (access: {auth})")
    wait_up(url)


def wait_up(url, tries=12):
    if not url:
        return
    last = "no response"
    for i in range(tries):
        try:
            with urllib.request.urlopen(url.rstrip("/") + "/api/state",
                                        timeout=20) as r:
                if r.status == 200:
                    print("OK: Taster is answering. Open the URL in your browser.")
                    return
        except Exception as e:  # noqa: BLE001
            last = str(e)[:80]
        time.sleep(4)
    print(f"Not answering yet ({last}). If access is private, the browser will "
          "need you logged in. Check logs:  sprite_ctl.py logs <name>")


def cmd_exec(a):
    out, code = run(a.name, " ".join(a.command), timeout=300)
    print(out, end="")
    sys.exit(code or 0)


def cmd_logs(a):
    text = req("GET", f"/v1/sprites/{a.name}/services/taster/logs",
               query={"lines": a.lines})
    evs = ndjson(text)
    if evs:
        for e in evs:
            if e.get("data"):
                print(e["data"], end="")
    else:
        print(text)


def cmd_restart(a):
    print(req("POST", f"/v1/sprites/{a.name}/services/taster/restart")[-600:])


def cmd_smoke(a):
    """Run the smoke test in the background and poll its log, so a slow
    request or a locked phone screen can't cut it off."""
    script = (f"cd {HOME}/taster && : > /tmp/smoke.log && "
              f"(nohup python3 scripts/smoke_test.py > /tmp/smoke.log 2>&1 &) ; sleep 1")
    run(a.name, script)
    seen, deadline = 0, time.time() + 420
    while time.time() < deadline:
        time.sleep(4)
        out, _ = run(a.name, "cat /tmp/smoke.log")
        if len(out) > seen:
            print(out[seen:], end="", flush=True)
            seen = len(out)
        if "ALL CHECKS PASSED" in out or "check(s) failed" in out:
            return
    print("\n(timed out waiting; run again or: sprite_ctl.py exec <name> cat /tmp/smoke.log)")


def cmd_list(a):
    d = j(req("GET", "/v1/sprites")) or {}
    items = d.get("sprites", d if isinstance(d, list) else [])
    print(f"token OK. {len(items)} sprite(s):")
    for it in items:
        print(" -", it.get("name"), it.get("status", ""))


def cmd_url(a):
    url, auth = sprite_url(a.name)
    print(url, f"(access: {auth})")


def cmd_public(a):
    set_public(a.name, a.mode == "on")


POLICY_LOCK = {"rules": [{"action": "allow", "domain": "api.sprites.dev"},
                         {"action": "deny", "domain": "*"}]}
POLICY_OPEN = {"rules": [{"action": "allow", "domain": "*"}]}


def cmd_policy(a):
    path = f"/v1/sprites/{a.name}/policy/network"
    if a.mode == "show":
        print(req("GET", path))
        return
    body = POLICY_LOCK if a.mode == "lock" else POLICY_OPEN
    v, out = try_verbs(["POST", "PUT"], path, body=body)
    print(f"+ egress policy '{a.mode}' applied (via {v})")
    print(req("GET", path))


def cmd_checkpoint(a):
    text = req("POST", f"/v1/sprites/{a.name}/checkpoint",
               body={"comment": a.comment})
    for e in ndjson(text)[-3:]:
        print(e.get("type"), e.get("data", ""))


def cmd_checkpoints(a):
    print(req("GET", f"/v1/sprites/{a.name}/checkpoints"))


def cmd_restore(a):
    text = req("POST", f"/v1/sprites/{a.name}/checkpoints/{a.id}/restore")
    for e in ndjson(text)[-3:]:
        print(e.get("type"), e.get("data", ""))


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, fn, *args, **kw):
        sp = sub.add_parser(name, help=kw.get("help"))
        sp.add_argument("name", help="sprite name")
        for a_, k_ in args:
            sp.add_argument(*a_, **k_)
        sp.set_defaults(fn=fn)
        return sp

    add("deploy", cmd_deploy,
        (["--box-folder"], {"required": True}),
        (["--index"], {"default": "taster"}),
        (["--model"], {"default": "gpt-oss:120b"}),
        (["--public"], {"action": "store_true", "default": True}),
        (["--private"], {"dest": "public", "action": "store_false"}),
        (["--allow-reset"], {"action": "store_true"}),
        (["--set"], {"action": "append", "metavar": "KEY=VALUE",
                     "help": "extra non-secret setting, repeatable, e.g. --set EMBED_MODE=local"}),
        help="create sprite, upload code, create service, open URL")
    add("exec", cmd_exec, (["command"], {"nargs": argparse.REMAINDER}),
        help="run a shell command in the sprite")
    add("logs", cmd_logs, (["--lines"], {"default": "60"}), help="service logs")
    add("restart", cmd_restart, help="restart the taster service")
    add("smoke", cmd_smoke, help="run the live smoke test")
    add("url", cmd_url, help="print the sprite URL")
    add("public", cmd_public, (["mode"], {"choices": ["on", "off"]}),
        help="make the URL public/private")
    add("policy", cmd_policy, (["mode"], {"choices": ["lock", "open", "show"]}),
        help="egress allowlist")
    add("checkpoint", cmd_checkpoint,
        (["comment"], {"nargs": "?", "default": "manual"}), help="create checkpoint")
    add("checkpoints", cmd_checkpoints, help="list checkpoints")
    add("restore", cmd_restore, (["id"], {}), help="restore a checkpoint, e.g. v3")
    lp = sub.add_parser("list", help="list sprites (also checks your token)")
    lp.set_defaults(fn=cmd_list)
    a = ap.parse_args()
    try:
        a.fn(a)
    except ApiError as e:
        sys.exit(f"API error: {e}")


if __name__ == "__main__":
    main()
