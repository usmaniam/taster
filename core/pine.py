"""Pinecone via the Sprites Pinecone connector.

Design choice: every sync writes into its OWN namespace ("ing-<id>"). A
checkpoint can't roll back Pinecone (it lives outside the Sprite), so rewinding
means deleting the namespaces created after the checkpoint. Serverless indexes
can't delete by metadata filter, which is why we use namespaces."""
import hashlib
import math
import re

from . import config, gateway

_mode = None  # resolved embed mode: "pinecone" | "local"


def _b():
    return gateway.base("pinecone")


def _hdr():
    return ({"X-Pinecone-Api-Version": config.PINECONE_API_VERSION}
            if config.PINECONE_API_VERSION else {})


# ------------------------------------------------------------ local embedder
def local_embed(text, dim=None):
    """Deterministic hashing bag-of-words. Not as good as llama-text-embed-v2,
    but needs nothing and keeps the demo alive if hosted inference is blocked."""
    dim = dim or config.EMBED_DIM
    v = [0.0] * dim
    words = re.findall(r"[a-z0-9']+", text.lower())
    grams = words + [a + "_" + b for a, b in zip(words, words[1:])]
    for g in grams:
        h = int(hashlib.md5(g.encode()).hexdigest(), 16)
        v[h % dim] += 1.0 if (h >> 64) & 1 else -1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def _hosted_embed(texts, input_type):
    r = gateway.call(
        _b(), "POST", config.PINECONE_EMBED_PATH,
        body={"model": config.PINECONE_EMBED_MODEL,
              "parameters": {"input_type": input_type, "truncate": "END"},
              "inputs": [{"text": t} for t in texts]},
        headers=_hdr())
    vecs = [d["values"] for d in r["data"]]
    if len(vecs) != len(texts):
        raise gateway.GatewayError(0, "embed count mismatch")
    return vecs


def embed_mode():
    global _mode
    if _mode:
        return _mode
    want = config.EMBED_MODE
    if want == "local":
        _mode = "local"
    else:
        try:
            v = _hosted_embed(["probe"], "passage")[0]
            if len(v) != config.EMBED_DIM and want == "auto":
                _mode = "local"  # index dimension would not match
            else:
                _mode = "pinecone"
        except gateway.GatewayError:
            if want == "pinecone":
                raise
            _mode = "local"
    return _mode


def embed(texts, input_type="passage"):
    if embed_mode() == "pinecone":
        out = []
        for i in range(0, len(texts), 32):
            out += _hosted_embed(texts[i:i + 32], input_type)
        return out
    return [local_embed(t) for t in texts]


# ------------------------------------------------------------ index ops
def _ix():
    return f"/indexes/{config.PINECONE_INDEX}"


def upsert(namespace, items):
    """items: [(id, vector, metadata)]"""
    for i in range(0, len(items), 50):
        batch = items[i:i + 50]
        gateway.call(_b(), "POST", f"{_ix()}/vectors/upsert", headers=_hdr(),
                     body={"namespace": namespace,
                           "vectors": [{"id": a, "values": b, "metadata": c}
                                       for a, b, c in batch]})


def query(namespace, vector, top_k=4):
    r = gateway.call(_b(), "POST", f"{_ix()}/query", headers=_hdr(),
                     body={"namespace": namespace, "vector": vector,
                           "topK": top_k, "includeMetadata": True})
    return r.get("matches", [])


def delete_namespace(namespace):
    gateway.call(_b(), "POST", f"{_ix()}/vectors/delete", headers=_hdr(),
                 body={"namespace": namespace, "deleteAll": True})
