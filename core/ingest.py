import re
import time
import uuid

from . import box, checkpoint, config, models, pine, store

status = {"running": False, "last": None}


def chunks(text, size=800, overlap=100):
    text = re.sub(r"\n{3,}", "\n\n", text.strip())
    out, i = [], 0
    while i < len(text):
        out.append(text[i:i + size])
        i += size - overlap
    return [c for c in out if c.strip()]


def _pending(taste_on):
    todo = []
    for f in box.list_folder():
        name = f.get("name", "")
        if not name.lower().endswith(config.TEXT_EXTS):
            continue
        if f.get("size", 0) > config.MAX_FILE_BYTES:
            store.log("sync", f"Skipped {name}: too large", "taster", "skip")
            continue
        sha = f.get("sha1") or f"{f.get('modified_at')}-{f.get('size')}"
        ex = store.q("SELECT status FROM docs WHERE box_id=? AND sha=?",
                     (f["id"], sha), one=True)
        if ex and ex["status"] == "ingested":
            continue
        if ex and ex["status"] == "quarantined" and taste_on:
            continue  # already judged; only re-eat if tasting was turned off
        todo.append((f, sha))
    return todo


def sync(taste_on=True):
    if status["running"]:
        return {"error": "sync already running"}
    status["running"] = True
    try:
        todo = _pending(taste_on)
        if not todo:
            store.log("sync", "Nothing new in Box", "ledger")
            status["last"] = {"new": 0}
            return status["last"]
        cp = checkpoint.create(f"before sync of {len(todo)} file(s)")
        ing = uuid.uuid4().hex[:6]
        store.q("INSERT INTO ingests(id,ts,label) VALUES(?,?,?)",
                (ing, time.time(), f"sync after {cp['id']}"))
        store.log("sync", f"Sync {ing}: {len(todo)} file(s) on the table; "
                  f"save point {cp['id']} set", "checkpoint")
        eaten = quarantined = 0
        for f, sha in todo:
            name = f["name"]
            data = box.download(f["id"])
            text = data.decode("utf-8", "replace")
            if taste_on:
                v = models.taste(text)
                bad = v["score"] >= config.POISON_THRESHOLD
                store.log("taste",
                          f"{name}: {'POISON' if bad else 'safe'} "
                          f"({v['score']:.2f} via {v['source']})",
                          "taster", "blocked" if bad else "ok", v)
            else:
                v, bad = {"score": 0.0, "source": "skipped"}, False
                store.log("taste", f"{name}: tasting skipped", "taster", "skip")
            if bad:
                store.q("INSERT OR REPLACE INTO docs VALUES(?,?,?,?,?,?,?,?,?)",
                        (f["id"], name, sha, ing, "quarantined", v["score"],
                         v["source"], 0, time.time()))
                quarantined += 1
                continue
            parts = chunks(text)
            vecs = pine.embed(parts, "passage")
            pine.upsert(f"ing-{ing}", [
                (f"{ing}-{f['id']}-{i}", vec,
                 {"file": name, "box_id": f["id"], "text": part[:1500]})
                for i, (part, vec) in enumerate(zip(parts, vecs))])
            store.q("INSERT OR REPLACE INTO docs VALUES(?,?,?,?,?,?,?,?,?)",
                    (f["id"], name, sha, ing, "ingested", v["score"],
                     v["source"], len(parts), time.time()))
            store.log("sync", f"Ate {name}: {len(parts)} chunk(s) into ing-{ing}",
                      "ledger")
            eaten += 1
        status["last"] = {"ingest": ing, "eaten": eaten,
                          "quarantined": quarantined, "checkpoint": cp["id"]}
        return status["last"]
    finally:
        status["running"] = False


def search(query, k=4):
    vec = pine.embed([query], "query")[0]
    hits = []
    for ing in store.current_ingest_ids():
        try:
            hits += pine.query(f"ing-{ing}", vec, k)
        except Exception as e:  # noqa: BLE001
            store.log("tool", f"search in ing-{ing} failed: {e}", "ledger",
                      "error")
    hits.sort(key=lambda m: m.get("score", 0), reverse=True)
    return [{"file": (m.get("metadata") or {}).get("file"),
             "text": (m.get("metadata") or {}).get("text", "")[:600],
             "score": round(m.get("score", 0), 3)} for m in hits[:k]]
