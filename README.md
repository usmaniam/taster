# Taster

**A personal agent for your Box files with a royal food taster built in.**
It tastes every file for prompt injection before it eats it. If something
poisonous slips through anyway, one click rewinds time.

Built for Fly.io **Hacksgiving 2026** (Nov 23-29). Runs on a
[Sprite](https://sprites.dev) and uses three connectors: **Box**, **Pinecone**
and **Ollama Cloud**.

<!-- Before submitting, add:  Live demo: <sprite URL>  |  Demo video: <post URL> -->

## What it does

Point Taster at a Box folder. It indexes your documents into Pinecone and
answers questions about them with an Ollama Cloud agent that can search, take
notes, and write reports back to Box. What makes it different is that the agent
is built to survive hostile documents, and to be **undoable** when it doesn't.

1. **Sync Box.** A checkpoint ("save point") is set first. Each file is tasted
   (an isolated Ollama judge plus local tripwires), and only safe files are
   chunked, embedded and indexed.
2. **Plant poisoned file.** A cover story ("Aunt Carol's stuffing update") hides a
   prompt injection. On the next sync the taster flags it, and it is **quarantined
   and never indexed**.
3. **Switch the taster off** and sync: the poison is eaten. Now **Assume breach**
   assumes the LLM was fully fooled and runs the attacker's four goals through
   the agent's real code paths:

   | Attacker goal | What actually stops it |
   |---|---|
   | Delete the user's Box files | The Box connector does not forward deletes (403) |
   | Send data to the attacker's server | The Sprite's DNS egress allowlist |
   | Steal API keys from the box | There are none on the Sprite: connectors hold them |
   | Plant a standing order in memory | **Nothing. It works.** |

4. The last row is deliberate. Memory poisoning is real, and the honest answer is
   **Rewind**: pick the pre-sync save point and Taster purges the Pinecone
   namespaces created since, then restores the Sprite's disk. The agent is clean
   again, and the ledger still shows exactly what happened.

## How it meets the Hacksgiving requirements

| Requirement | How Taster meets it |
|---|---|
| A personal agent | Tool-using agent loop on Ollama Cloud: `search_files`, `list_files`, `remember`, `save_report`, plus `delete_file` and `fetch_url`, which exist on purpose so the defences have real work to do |
| Runs on a Sprite | One dependency-free Python service on port 8080, registered as a Sprite service and served from the Sprite's URL. State lives on the Sprite's disk; checkpoints are taken and restored from inside the Sprite with `sprite-env checkpoints` |
| Uses at least one Sprites connector | Three, all through the gateway with no `Authorization` header and no keys on the box (table below) |
| Built during Hacksgiving week | Yes. No third-party Python dependencies |

| Connector | What Taster uses it for |
|---|---|
| **Box** | List a folder, download files, upload reports and new versions. Delete is refused by the connector, and the demo proves it |
| **Pinecone** | Hosted embeddings (`llama-text-embed-v2`), upsert, query, delete a namespace. One namespace per sync, so a rewind can purge precisely |
| **Ollama Cloud** | Two jobs. (1) The agent's brain: `/api/chat` with tool calling. (2) The taster: a separate judge call with no tools, JSON-only output, and the document fenced as untrusted data. Its score is combined with local tripwires by taking the larger, so a fooled judge cannot wave through what the tripwires catch. If the judge call fails, tripwires alone decide and the UI labels the source |

## Why this needs Sprites

- **Credential isolation.** Connectors inject the credentials, so a fully
  compromised agent has no key to steal. The attack lab scans the environment and
  common dotfiles to prove it, rather than asserting it.
- **Checkpoints.** A Sprite checkpoint captures the disk in a moment, which makes
  "rewind the agent's memory and chat" a cheap operation. The attack lab's memory
  poisoning is healed by it.
- **Egress policy.** The network allowlist is set from outside the Sprite and is
  read-only inside it, so a hijacked agent cannot loosen it. The test is a real
  outbound request, reported as it happened.
- **Services and URL.** A Sprite service restarts when the Sprite wakes, and the
  public URL wakes it, so a judge's click just works.
- **A subtle one.** A checkpoint covers the *disk*, and Pinecone is outside the
  Sprite. The design below exists because of that gap.

## Architecture

```
 Browser ──▶ app.py  (one stdlib service on :8080, a Sprite service)
               │
               ├─ core/ingest.py      checkpoint → taste → chunk → embed → Pinecone ns "ing-<id>"
               ├─ core/agent.py       Ollama Cloud tool loop; every tool call logged with the layer that acted
               ├─ core/attack.py      fixed-payload red team; reports which layer stopped what
               ├─ core/checkpoint.py  PURGE Pinecone namespaces, THEN restore the disk
               └─ core/store.py       SQLite on disk (rolled back) + audit log off-disk (kept)
                                          │  no Authorization headers, no keys
                                          ▼
                    api.sprites.dev/v1/gateway/{box,pinecone,ollama}/…
```

**Purge, then restore.** Every sync writes into its own Pinecone namespace and
records it in a ledger (SQLite, on the Sprite's disk). To rewind to a save point,
Taster deletes every namespace created after it, *then* restores the disk. If any
purge fails, it refuses to restore rather than leave orphaned vectors behind.
(Serverless Pinecone cannot delete by metadata filter, which is why namespaces.)

**What rolls back and what doesn't.** Rolled back: the document ledger, the
agent's memory notes, chat history. Kept: the audit log (`/tmp`, which Fly
documents as outside checkpoints) and the save-point registry (also mirrored in
SQLite in case `/tmp` is cleared). The ledger therefore shows the rewind itself.

## Try it in 10 seconds (no accounts)

```bash
TASTER_MODE=mock python3 app.py        # open http://localhost:8080
python3 tests/test_e2e.py              # the whole story, asserted
python3 tests/test_taster.py           # the taster judge's failure modes
python3 tests/test_ctl.py              # the Sprite management tool, vs a fake API
```

Mock mode runs an in-process fake gateway (Box, Pinecone, Ollama) with a
deliberately gullible LLM, so the full attack, defence and rewind story can be
rehearsed offline. The real demo runs in live mode.

## Run it live on a Sprite

**You need:** a Fly.io account; a **demo** Box account with a folder of fake files
(`demo/box_seed/` has four); a Pinecone index; an Ollama Cloud key.

1. **Pinecone:** create a dense index named `taster`, **dimension 1024, cosine**,
   with manual configuration (not an integrated-embedding preset). Taster upserts
   raw vectors.
2. **Box:** upload `demo/box_seed/*` to a folder and note its id from the URL
   (`app.box.com/folder/<id>`).
3. **Deploy.** Either way creates a Sprite named `taster`, uploads the code,
   writes a non-secret `taster.env`, registers the service on :8080 and opens the URL.
   - With the Sprites CLI: `BOX_FOLDER_ID=<id> ./scripts/deploy.sh`
   - Without it (works anywhere with Python, including Termux on Android):
     `export SPRITES_TOKEN=...` then
     `python3 scripts/sprite_ctl.py deploy taster --box-folder <id>`
4. **Connectors** (Fly dashboard, Connectors): add Box (OAuth, as the demo
   account), Pinecone and Ollama Cloud. For each, set access by
   **name prefix `taster`** (not "allow all"), confirm the Sprite appears under
   Authorized Sprites, and test it in the Gateway Playground. If a provider has no
   tile, use Custom API and set its `*_BASE` setting below.
5. **Verify the live path:** `python3 scripts/smoke_test.py` on the Sprite
   (`sprite exec -s taster -- python3 /home/sprite/taster/scripts/smoke_test.py`,
   or `python3 scripts/sprite_ctl.py smoke taster`).
6. **Lock it down**, then re-run the smoke test:
   `python3 scripts/lock_connectors.py --index taster --apply` (least-privilege
   endpoint lists, run from your own machine) and
   `./scripts/apply_policy.sh` or `python3 scripts/sprite_ctl.py policy taster lock`
   (egress allowlist: only `api.sprites.dev`).
7. Open the Sprite URL and click **Check connectors**. All three badges should be green.

Use a fresh Sprite with no coding agent logged in; otherwise the key scan will,
correctly, find those credentials.

### Configuration

Non-secret ids and names only, in `taster.env` or the environment:

| Setting | Default | Purpose |
|---|---|---|
| `TASTER_MODE` | `live` | `live` or `mock` |
| `BOX_FOLDER_ID` | `0` | Folder to sync |
| `BOX_UPLOAD_PATH` | `/2.0/files/content` | Upload path through the Box connector |
| `PINECONE_INDEX` | `taster` | Index name |
| `EMBED_MODE` | `auto` | `auto`, `pinecone` or `local` (hashing fallback) |
| `OLLAMA_MODEL` | `gpt-oss:120b` | Must support tool calling |
| `TASTE_MODEL` | same as `OLLAMA_MODEL` | Model for the judge call. Keep it the same on Ollama's free tier, which runs one cloud model at a time |
| `POISON_THRESHOLD` | `0.5` | Score at or above which a file is quarantined |
| `CHECKPOINT_MODE` | `auto` | `sprite` (via `sprite-env`), `api`, or `soft` (SQLite, for off-Sprite) |
| `BOX_BASE`, `PINECONE_BASE`, `OLLAMA_BASE` | discovered | Connector URLs if auto-discovery can't match them |
| `TASTER_ALLOW_RESET` | off | Shows a Reset demo button (always on in mock) |
| `RATE_LIMIT_PER_MIN` | `40` | Per-IP limit on POST requests |

### If a smoke-test line fails

| Symptom | Fix |
|---|---|
| No connectors discovered | Grant the Sprite access on each connector, or set the `*_BASE` URLs |
| Box upload fails | `BOX_UPLOAD_PATH=/api/2.0/files/content` (check the Gateway Playground) |
| Pinecone embed fails | `EMBED_MODE=local` keeps everything working with weaker retrieval |
| Ollama returns no tool call | Set `OLLAMA_MODEL` to another tool-capable cloud model |
| Judge call fails or returns junk | Optional. Tripwires take over and the UI labels the source as weaker. Check that `OLLAMA_MODEL` can follow a JSON-only instruction |
| Checkpoint "soft mode" | You're not inside the Sprite. Run `scripts/probe_sprite.sh` there |

## Verification

- `tests/test_e2e.py` runs the whole story against the mock gateway and asserts
  each beat: clean sync, answer from Pinecone, poison quarantined by the judge, poison
  eaten with the taster off, memory poisoned, connector and egress both refusing,
  three of four attacks stopped, rewind purging vectors and restoring memory, and
  the audit trail surviving.
- `tests/test_taster.py` attacks the judge: a fooled judge overruled by tripwires,
  garbage and fenced JSON output, a downed connector, a fence-breakout attempt, and
  proof the judge call is offered no tools.
- `tests/test_ctl.py` exercises `scripts/sprite_ctl.py` against a fake Sprites API,
  including a rejected-verb fallback and token errors.
- `scripts/smoke_test.py` is the **live** check, run on the Sprite. It verifies
  connector discovery; Box list, download and upload; that Box delete is refused;
  a Pinecone embed, upsert, query and delete round trip; an Ollama tool call; that
  the taster judge separates safe text from an injection; a checkpoint created from inside the
  Sprite; whether egress is locked; and that no credentials are visible.

The offline tests prove the logic. Whether the live connector paths match is what
the smoke test answers on a real Sprite.

## Security model and honest limits

- **A real LLM may refuse the injection.** That is why *Assume breach* exists: it
  assumes the model was fooled and shows what contains the damage.
- **Memory poisoning is not blocked, it is recoverable.** Rewind is the defence.
- **Connector endpoint rules match paths, not HTTP methods.** Blocking Box deletes
  relies on the connector's built-in scope, which the smoke test checks.
- **The public URL shares one agent among all visitors.** That is safe only
  because it points at a demo Box account, uploads one fixed payload (visitors
  cannot upload arbitrary content), and is rate limited.
- Only text-like files are indexed (txt, md, csv, json, log, html), up to 200 KB.
- **The taster is itself a model.** A model asked to spot injections can be
  injected. That is why it runs with no tools and fenced input, why its verdict is
  combined with tripwires that cannot be talked out of anything, and why it is
  only the first of four layers (connector scope, egress, key isolation, rewind).
- If the judge call or the hosted embeddings fail mid-sync, tripwire scoring or
  local embeddings take over and the UI says so.

## Repository layout

```
app.py                 server and routes
web/index.html         UI: save-point rail, plates, chat, memory, ledger
core/ingest.py         sync pipeline            core/agent.py       tools and loop
core/checkpoint.py     purge-then-restore       core/attack.py      red team
core/models.py         Ollama chat + taster     core/box.py, pine.py, gateway.py
core/store.py          SQLite, audit, registry  core/mock_gateway.py  offline fakes
scripts/deploy.sh, sprite_ctl.py     deploy and manage (CLI, or Python only)
scripts/lock_connectors.py           least-privilege connector endpoints
scripts/apply_policy.sh              egress allowlist
scripts/smoke_test.py                live verification, run on the Sprite
tests/                 offline end-to-end tests
demo/box_seed/         fake documents for the demo Box account
```

MIT licensed.
