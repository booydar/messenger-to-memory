# Chat Memory Pipeline

Turn personal chat exports (Telegram, VK) into a structured, day-granular **digital
memory** — concrete events, people, and tastes — using a local LLM. The pipeline extracts
things like *"played Dota 2 with a friend"* or *"learned X has a cat"*, grounds people by
stable account id, and renders browsable HTML views (timeline, per-person dossiers, taste
leaderboards).

All private data stays local. The code is generic; your identity and export paths come from
a gitignored `.env`.

## Layout

```
config.py            Owner identity + export paths, read from .env (generic defaults)
connectors/          Source adapters -> a common conversations.jsonl schema
  telegram.py          Telegram result.json  -> conversations
  vk.py                VK HTML export         -> conversations
scripts/             The platform-agnostic pipeline (everything after the connectors)
data/                Local-only: raw exports, intermediates, results, caches (gitignored)
```

The connectors are the only platform-specific code. Everything downstream operates on one
schema (one JSON object per chat-day), so adding a new source = adding one connector.

## Setup

```bash
pip install -r requirements.txt
cp .env.example .env      # then fill in your name, ids, and export paths
```

You also need an OpenAI-compatible LLM endpoint (e.g. a local `llama.cpp` server). Configure
via `OPENAI_BASE_URL` (default `http://localhost:8080/v1`), `OPENAI_API_KEY`, `LLM_MODEL`.

## Pipeline

```bash
# 1. Connector: export -> data/conversations*.jsonl
python3 connectors/telegram.py --all --out data/conversations.jsonl
python3 connectors/vk.py        --out data/conversations_vk.jsonl

# 2. Batch by day, then LLM-extract events (resumable, cached per batch)
python3 scripts/batch_for_llm.py  --input data/conversations.jsonl --out data/llm_batches.jsonl
python3 scripts/extract_events.py --batches data/llm_batches.jsonl \
        --events data/events.jsonl --flat data/events_flat.jsonl

# 3. People grounding + enrichment (see each script's docstring)
#    build_identity_evidence -> apply_identity -> relink_people -> apply_merges
#    -> person_dossiers -> enrich_entities -> build_taste

# 4. Render views
python3 scripts/memory_view.py      # day-by-day faceted timeline
python3 scripts/explorer.py         # people -> dossiers -> source events/messages
```

## Privacy model

- **Raw exports** live outside the repo (your own machine); point `.env` at them.
- **`data/`** (intermediates, results, caches) and **`results/`** (rendered `*.html`,
  notes, snapshots) are gitignored — they embed real messages and names and are never
  published.
- The **manual identity-resolution script** (`relink_people.py`) contains real names, so
  the real version is gitignored. A public **`relink_people.example.py`** template is
  provided — copy it, drop in your own splits/merges, and it's picked up.
