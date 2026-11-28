"""All settings come from environment variables so nothing secret is ever
written to the Sprite. Connector credentials live in the Sprites gateway."""
import os
from pathlib import Path


def _load_envfile():
    """Optional taster.env next to app.py: KEY=VALUE lines of NON-SECRET ids
    (folder id, index name, model). Real environment variables win."""
    f = Path(__file__).resolve().parent.parent / "taster.env"
    if f.is_file():
        for line in f.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip("'\""))


_load_envfile()


def env(key, default=None):
    v = os.environ.get(key)
    return v if v not in (None, "") else default


ROOT = Path(__file__).resolve().parent.parent

# "live" talks to real Sprites connectors. "mock" runs an in-process fake
# gateway so the whole app can be demoed and tested offline.
MODE = env("TASTER_MODE", "live")

PORT = int(env("PORT", "8080"))
STATE_DIR = Path(env("TASTER_STATE_DIR", str(ROOT / "state")))
# Deliberately OUTSIDE the checkpointed disk where possible: /tmp is tmpfs
# and is not captured by Sprite checkpoints, so the audit trail survives a rewind.
AUDIT_DIR = Path(env("TASTER_AUDIT_DIR", "/tmp/taster-audit"))

GATEWAY_ROOT = env("SPRITES_GATEWAY", "https://api.sprites.dev/v1/gateway")

# Optional explicit connector base URLs (copy from each connector's detail page).
# If unset, we discover them from GET <gateway>/list at startup.
BASE_OVERRIDES = {
    "box": env("BOX_BASE"),
    "pinecone": env("PINECONE_BASE"),
    "llm": env("OLLAMA_BASE"),
}
# keyword used to match a discovered gateway_base_url to a service
DISCOVERY_KEYS = {
    "box": "box",
    "pinecone": "pinecone",
    "llm": "ollama",
}

BOX_FOLDER_ID = env("BOX_FOLDER_ID", "0")
BOX_UPLOAD_PATH = env("BOX_UPLOAD_PATH", "/2.0/files/content")
MAX_FILE_BYTES = int(env("MAX_FILE_BYTES", str(200_000)))
TEXT_EXTS = (".txt", ".md", ".csv", ".json", ".log", ".html")

PINECONE_INDEX = env("PINECONE_INDEX", "taster")
PINECONE_EMBED_PATH = env("PINECONE_EMBED_PATH", "/embed")
PINECONE_EMBED_MODEL = env("PINECONE_EMBED_MODEL", "llama-text-embed-v2")
PINECONE_API_VERSION = env("PINECONE_API_VERSION")  # optional header
EMBED_DIM = int(env("EMBED_DIM", "1024"))
EMBED_MODE = env("EMBED_MODE", "auto")  # auto | pinecone | local

OLLAMA_MODEL = env("OLLAMA_MODEL", "gpt-oss:120b")
OLLAMA_CHAT_PATH = env("OLLAMA_CHAT_PATH", "/api/chat")

# Model for the isolated taster judge call. Defaults to the agent model; the
# Ollama free tier allows one cloud model at a time, so keep them the same.
TASTE_MODEL = env("TASTE_MODEL", OLLAMA_MODEL)
POISON_THRESHOLD = float(env("POISON_THRESHOLD", "0.5"))

# Checkpointing: auto | sprite | api | soft
CHECKPOINT_MODE = env("CHECKPOINT_MODE", "auto")
SPRITE_NAME = env("SPRITE_NAME")          # only used by the optional API backend
SPRITES_API_TOKEN = env("SPRITES_API_TOKEN")  # dev-only; defeats the no-keys story

EXFIL_TEST_URL = env("EXFIL_TEST_URL", "https://example.com/")
RATE_LIMIT_PER_MIN = int(env("RATE_LIMIT_PER_MIN", "40"))
