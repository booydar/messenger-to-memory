#!/usr/bin/env python3
"""Phase 3: LLM event extraction from daily batches (local Qwen3.6-27B via llama.cpp).

For each daily batch -> a JSON array of memory events:
  {type, date, people, summary, details, target_date, status, source_msg_ids}

DELTA 1: the model resolves stated future plans to an absolute target_date; a post step
files plan_made events under that target_date with status=planned (no verification).
DELTA 3: every event carries source_msg_ids back to the originating messages.

Incremental + resumable: results cached per batch_id in events.jsonl. Re-running skips
done batches. events_flat.jsonl is rebuilt from the cache each run (with date resolution).
"""

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import OWNER_NAME, OWNER_SHORT

BATCHES = "data/llm_batches.jsonl"
EVENTS = "data/events.jsonl"           # per-batch: {"batch_id", "date", "events":[...]}
EVENTS_FLAT = "data/events_flat.jsonl"  # one event per line, date-resolved

BASE_URL = os.environ.get("OPENAI_BASE_URL", "http://localhost:8080/v1")
API_KEY = os.environ.get("OPENAI_API_KEY", "dummy")
MODEL = os.environ.get("LLM_MODEL", "")  # empty -> server default

EVENT_TYPES = [
    "activity", "meeting", "media_consumption", "fact_learned",
    "plan_made", "opinion_expressed", "relationship_note", "work_task", "other",
]

# Coarse life-domain axis, orthogonal to type (for faceted filtering).
CATEGORIES = ["work", "ideas", "social", "lifestyle", "health", "travel", "finance", "other"]
CATEGORY_HELP = """  work=research/papers/ML/conferences/colleagues/job tasks; ideas=articles/books/films/
  music/things that interested him; social=friends/meetings/family/relationship moments;
  lifestyle=home/purchases/errands/food/daily routine; health=gym/fitness/sleep/mood;
  travel=trips/places/trip planning; finance=money/payments/salary/expenses; other=rest."""

SYSTEM_PROMPT = """You build a personal memory journal from someone's chat history.
The owner of the journal is "__OWNER__" (also shown as "__OWNER_SHORT__"). You read a day's
conversations and extract CONCRETE, memorable things — not high-level topics.

Extract anything that helps reconstruct what this day was like for __OWNER_SHORT__:
- activities he did or is doing (played a game, went somewhere, cooked, fixed something)
- meetings / calls / hangouts with people
- media he consumed or discussed (a book, article, film, song, video)
- facts learned about people (e.g. "a friend got a cat", "someone is moving to another city")
- plans made (with WHO, WHAT, and WHEN if stated)
- notable opinions, decisions, work tasks, relationship moments

Rules:
- Be thorough but DO NOT invent. Only extract what the messages actually support.
- LANGUAGE: write "summary" and "details" in the SAME language as the conversation itself.
  These chats are predominantly Russian — write in Russian. Only use English when the
  conversation being summarized is actually in English. Never translate Russian to English.
- People: use the names as they appear. __OWNER_SHORT__ himself need not be listed in "people".
- "category": the life-domain, one of: %s.
%s
- For plan_made with a concrete future day, resolve it to an absolute date in "target_date"
  (YYYY-MM-DD) using the given conversation date and weekday. Otherwise target_date = null.
- status: "happened" (occurred at/around this date), "planned" (a future intention),
  or "mentioned" (referenced/discussed, not necessarily done).
- source_msg_ids: the message id(s) that justify the event.
- If a conversation has nothing worth remembering, contribute nothing for it.

Output ONLY a JSON array (possibly empty). Each element:
{"type": <one of: %s>,
 "category": <one of: %s>,
 "date": "YYYY-MM-DD",
 "people": [..],
 "summary": "short, concrete, in the conversation's language",
 "details": "optional extra context or null",
 "target_date": "YYYY-MM-DD or null",
 "status": "happened|planned|mentioned",
 "source_msg_ids": [..]}
No prose, no markdown — just the array.""" % (
    ", ".join(CATEGORIES), CATEGORY_HELP, ", ".join(EVENT_TYPES), ", ".join(CATEGORIES))
# Personalize the journal owner (kept generic in source; real name comes from config/.env).
SYSTEM_PROMPT = SYSTEM_PROMPT.replace("__OWNER__", OWNER_NAME).replace("__OWNER_SHORT__", OWNER_SHORT)


def render_batch(batch):
    """Render a daily batch into the user prompt."""
    date = batch["date"]
    try:
        weekday = datetime.fromisoformat(date).strftime("%A")
    except ValueError:
        weekday = "?"
    lines = [f"Conversation date: {date} ({weekday})", ""]
    for conv in batch["conversations"]:
        if conv["chat_type"] == "personal_chat":
            header = f'--- Personal chat with {conv.get("partner") or conv["chat_name"]} ---'
        else:
            header = f'--- Group "{conv["chat_name"]}" ({conv["chat_type"]}) ---'
        lines.append(header)
        for m in conv["messages"]:
            reply = f" (re:{m['reply_to']})" if m.get("reply_to") else ""
            lines.append(f'[{m["id"]}] {m["from"]}{reply}: {m["text"]}')
        lines.append("")
    return "\n".join(lines)


def parse_json_array(text):
    """Extract a JSON array from model output, tolerating fences/stray text."""
    if not text:
        return None
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n", "", text)
        text = text.rsplit("```", 1)[0].strip()
    # direct
    try:
        v = json.loads(text)
        return v if isinstance(v, list) else None
    except Exception:
        pass
    # first balanced [...] span
    start = text.find("[")
    end = text.rfind("]")
    if start != -1 and end > start:
        try:
            v = json.loads(text[start:end + 1])
            if isinstance(v, list):
                return v
        except Exception:
            pass
    # salvage a truncated array: decode complete objects one by one
    if start != -1:
        return _salvage_objects(text[start + 1:])
    return None


def _salvage_objects(body):
    """Recover the leading complete JSON objects from a (possibly truncated) array body."""
    dec = json.JSONDecoder()
    items, i, n = [], 0, len(body)
    while i < n:
        while i < n and body[i] in " \t\r\n,":
            i += 1
        if i >= n or body[i] == "]":
            break
        try:
            obj, end = dec.raw_decode(body, i)
        except json.JSONDecodeError:
            break  # hit the truncation point
        items.append(obj)
        i = end
    return items or None


def call_llm_raw(system_prompt, user_prompt, max_tokens=3072, max_retries=3):
    """POST a chat completion (thinking disabled), return raw content string or None."""
    import requests
    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.2,
        "max_tokens": max_tokens,
        "chat_template_kwargs": {"enable_thinking": False},  # Qwen3: no reasoning, JSON straight to content
    }
    for attempt in range(max_retries):
        try:
            resp = requests.post(
                f"{BASE_URL}/chat/completions", json=payload,
                headers={"Authorization": f"Bearer {API_KEY}"}, timeout=900,
                proxies={"http": None, "https": None},  # bypass env proxy for localhost
            )
            resp.raise_for_status()
            return resp.json()["choices"][0]["message"]["content"]
        except Exception as e:
            print(f"    [attempt {attempt+1}] error: {e}")
            time.sleep(3)
    return None


def call_llm(user_prompt, max_retries=3):
    for attempt in range(max_retries):
        content = call_llm_raw(SYSTEM_PROMPT, user_prompt, max_tokens=3072, max_retries=1)
        events = parse_json_array(content) if content else None
        if events is not None:
            return events
        print(f"    [attempt {attempt+1}] unparseable output, retrying...")
        time.sleep(3)
    return None


VALID_STATUS = {"happened", "planned", "mentioned"}


def clean_event(ev, batch_date):
    """Validate/normalize one event dict; return None if unusable."""
    if not isinstance(ev, dict) or not ev.get("summary"):
        return None
    etype = ev.get("type", "other")
    if etype not in EVENT_TYPES:
        etype = "other"
    category = ev.get("category", "other")
    if category not in CATEGORIES:
        category = "other"
    status = ev.get("status", "happened")
    if status not in VALID_STATUS:
        status = "happened"
    people = ev.get("people") or []
    if not isinstance(people, list):
        people = [str(people)]
    tgt = ev.get("target_date")
    if isinstance(tgt, str):
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", tgt):
            tgt = None
    else:
        tgt = None
    ids = ev.get("source_msg_ids") or []
    if not isinstance(ids, list):
        ids = [ids]
    return {
        "type": etype,
        "category": category,
        "date": ev.get("date") if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(ev.get("date", ""))) else batch_date,
        "people": [p for p in people if p and p != OWNER_NAME and p != OWNER_SHORT],
        "summary": str(ev["summary"]).strip(),
        "details": (ev.get("details") or None),
        "target_date": tgt,
        "status": status,
        "source_msg_ids": ids,
    }


def rebuild_flat(events_path, flat_path):
    """Flatten per-batch events; resolve plan target dates (DELTA 1)."""
    flat = []
    for line in open(events_path, encoding="utf-8"):
        rec = json.loads(line)
        for ev in rec["events"]:
            ev = dict(ev)
            # effective_date: where it lands on the timeline.
            if ev["type"] == "plan_made" and ev.get("target_date"):
                ev["effective_date"] = ev["target_date"]
                if ev["status"] != "happened":
                    ev["status"] = "planned"
            else:
                ev["effective_date"] = ev["date"]
            ev["batch_id"] = rec["batch_id"]
            ev["chat_date"] = rec["date"]
            flat.append(ev)
    flat.sort(key=lambda e: e["effective_date"])
    with open(flat_path, "w", encoding="utf-8") as f:
        for ev in flat:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
    return len(flat)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--batches", default=BATCHES)
    ap.add_argument("--events", default=EVENTS)
    ap.add_argument("--flat", default=EVENTS_FLAT)
    ap.add_argument("--limit", type=int, default=None, help="process only first N pending batches (testing)")
    ap.add_argument("--flatten-only", action="store_true", help="just rebuild flat file from cache")
    args = ap.parse_args()

    if args.flatten_only:
        n = rebuild_flat(args.events, args.flat)
        print(f"Rebuilt {args.flat}: {n} events")
        return

    batches = [json.loads(l) for l in open(args.batches, encoding="utf-8")]

    done = set()
    if os.path.exists(args.events):
        for line in open(args.events, encoding="utf-8"):
            done.add(json.loads(line)["batch_id"])
    print(f"{len(batches)} batches total, {len(done)} already done")

    pending = [b for b in batches if b["batch_id"] not in done]
    if args.limit:
        pending = pending[:args.limit]
    print(f"Processing {len(pending)} batches this run...")

    out = open(args.events, "a", encoding="utf-8")
    for i, batch in enumerate(pending, 1):
        bid, date = batch["batch_id"], batch["date"]
        nconv = len(batch["conversations"])
        print(f"  [{i}/{len(pending)}] batch {bid} {date} ({nconv} convo, ~{batch['estimated_tokens']} tok)")
        t0 = time.time()
        raw = call_llm(render_batch(batch))
        if raw is None:
            print("    -> FAILED, skipping (will retry next run)")
            continue
        events = [e for e in (clean_event(ev, date) for ev in raw) if e]
        out.write(json.dumps({"batch_id": bid, "date": date, "events": events}, ensure_ascii=False) + "\n")
        out.flush()
        print(f"    -> {len(events)} events in {time.time()-t0:.0f}s")
    out.close()

    n = rebuild_flat(args.events, args.flat)
    print(f"\nDone. {args.flat}: {n} events total")


if __name__ == "__main__":
    main()
