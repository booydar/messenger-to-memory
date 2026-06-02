"""Central configuration for the memory-extraction pipeline.

All private values (the journal owner's name/id and the paths to the raw chat
exports) are read from the environment so the code itself stays generic and
publishable. A local, gitignored `.env` file supplies the real values; see
`.env.example` for the format.
"""

import os
from pathlib import Path

_ROOT = Path(__file__).resolve().parent


def _load_dotenv():
    """Minimal .env loader (no dependency). Does not override real env vars."""
    env = _ROOT / ".env"
    if not env.exists():
        return
    for raw in env.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        os.environ.setdefault(key.strip(), val.strip())


_load_dotenv()

# --- Journal owner identity (matches the "from"/"from_id" of your own messages) ---
OWNER_NAME = os.environ.get("OWNER_NAME", "Me")
OWNER_SHORT = os.environ.get("OWNER_SHORT", OWNER_NAME.split()[0] if OWNER_NAME else "Me")
OWNER_TG_ID = os.environ.get("OWNER_TG_ID", "")

# --- Raw export locations ---
# Single Telegram export (used by the Telegram connector).
TELEGRAM_EXPORT = os.environ.get("TELEGRAM_EXPORT", "data/telegram-export/result.json")
# One or more Telegram exports, ':'-separated (used where several exports are merged).
TELEGRAM_EXPORTS = [p for p in os.environ.get("TELEGRAM_EXPORTS", "").split(":") if p] or [TELEGRAM_EXPORT]
# VK HTML export: the .../Archive/messages directory.
VK_EXPORT = os.environ.get("VK_EXPORT", "data/vk-export/Archive/messages")
