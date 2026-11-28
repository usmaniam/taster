"""Tiny stdlib HTTP client for the Sprites connector gateway.

A Sprite calls https://api.sprites.dev/v1/gateway/<provider>/<id>/<path> with
NO Authorization header; the gateway identifies the Sprite, checks the access
policy, and attaches the real credential. So nothing here ever sees a key."""
import json
import time
import urllib.error
import urllib.request

from . import config


class GatewayError(Exception):
    def __init__(self, status, body, url=""):
        super().__init__(f"{status} {str(body)[:300]}")
        self.status, self.body, self.url = status, body, url

    @property
    def blocked(self):
        """True when the gateway/connector policy refused the call."""
        return self.status == 403


def call(base, method, path, body=None, headers=None, raw=False, timeout=60,
         data=None):
    url = base.rstrip("/") + path
    hdrs = {"Accept": "application/json", "User-Agent": "taster/1.0"}
    payload = data
    if body is not None:
        payload = json.dumps(body).encode()
        hdrs["Content-Type"] = "application/json"
    hdrs.update(headers or {})
    req = urllib.request.Request(url, data=payload, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            content = r.read()
    except urllib.error.HTTPError as e:
        raise GatewayError(e.code, e.read().decode("utf-8", "replace"), url)
    except urllib.error.URLError as e:
        raise GatewayError(0, f"network: {e.reason}", url)
    if raw:
        return content
    if not content:
        return {}
    try:
        return json.loads(content)
    except ValueError:
        return {"_text": content.decode("utf-8", "replace")}


# ---------------------------------------------------------------- discovery
_cache = {}


def _walk(node, out):
    if isinstance(node, dict):
        if "gateway_base_url" in node:
            out.append(node)
        for v in node.values():
            _walk(v, out)
    elif isinstance(node, list):
        for v in node:
            _walk(v, out)


def discover():
    """Ask the gateway which connectors this Sprite may use."""
    try:
        listing = call(config.GATEWAY_ROOT, "GET", "/list", timeout=15)
    except GatewayError:
        return []
    found = []
    _walk(listing, found)
    return found


def base(service):
    """Resolve the connector base URL for 'box'|'pinecone'|'llm'."""
    if service in _cache:
        return _cache[service]
    url = config.BASE_OVERRIDES.get(service)
    if not url:
        key = config.DISCOVERY_KEYS[service]
        for entry in discover():
            u = str(entry.get("gateway_base_url", ""))
            if f"/{key}" in u.lower():
                url = u
                break
    if not url:
        raise GatewayError(
            0, f"no connector base URL for '{service}'. Set "
               f"{service.upper()}_BASE or grant this Sprite access to the connector.")
    _cache[service] = url
    return url


def set_base(service, url):
    _cache[service] = url


def reset():
    _cache.clear()


def timed(fn, *a, **k):
    t = time.time()
    r = fn(*a, **k)
    return r, int((time.time() - t) * 1000)
