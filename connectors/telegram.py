#!/usr/bin/env python3
"""Phase 1: Extract & organize conversations for memory extraction.

Outputs one JSON object per (chat, day) to data/conversations.jsonl.

Filtering:
  - Personal chats: ALL messages from both parties, on any day the owner sent >=1 msg.
  - Group chats: the owner's messages + messages replying to the owner + the messages the owner
    replied to (reply chain walked up to 2 levels for context).
  - Skip: bot chats, saved_messages, and conversations with < MIN_CONV_CHARS of text.

Date range is parameterized; default = recent ~6 months (validation slice).
"""

import argparse
import json
import os
import sys
from collections import defaultdict
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import OWNER_NAME, OWNER_TG_ID, TELEGRAM_EXPORT

DATA_PATH = TELEGRAM_EXPORT
OUTPUT = "data/conversations.jsonl"

USER_NAME = OWNER_NAME
USER_ID = OWNER_TG_ID

MIN_CONV_CHARS = 100          # skip near-empty conversations
GROUP_REPLY_DEPTH = 2         # how far up a reply chain to walk for context
SKIP_TYPES = {"bot_chat", "saved_messages"}
PERSONAL_TYPES = {"personal_chat"}


def flatten_text(text):
    """Convert text field (str or list of str/dict entities) to plain string."""
    if not text:
        return ""
    if isinstance(text, str):
        return text
    if isinstance(text, list):
        parts = []
        for item in text:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                parts.append(item.get("text", ""))
            else:
                parts.append(str(item))
        return "".join(parts)
    return str(text)


def media_kind(msg):
    """Return a short tag for media-only context, else ''."""
    if msg.get("photo"):
        return "[photo]"
    if msg.get("sticker_emoji"):
        return f"[sticker {msg['sticker_emoji']}]"
    mtype = msg.get("media_type")
    if mtype:
        return f"[{mtype}]"
    if msg.get("file"):
        return "[file]"
    return ""


def msg_day(msg):
    date_str = msg.get("date", "")
    try:
        return datetime.fromisoformat(date_str).strftime("%Y-%m-%d")
    except (ValueError, TypeError):
        return None


def in_range(day, since, until):
    if day is None:
        return False
    if since and day < since:
        return False
    if until and day > until:
        return False
    return True


def real_messages(chat):
    """type == 'message' only (drop service entries)."""
    return [m for m in chat["messages"] if m.get("type") == "message"]


def build_message_record(msg):
    """Normalize one message into the conversation schema."""
    text = flatten_text(msg.get("text", "")).strip()
    if not text:
        text = media_kind(msg)
    rec = {
        "id": msg.get("id"),
        "from": msg.get("from"),
        "time": (msg.get("date", "")[11:16] or None),
        "text": text,
        "reply_to": msg.get("reply_to_message_id"),
    }
    fwd = msg.get("forwarded_from")
    if fwd:
        rec["forwarded_from"] = fwd
    return rec


def process_personal(chat, since, until):
    """All messages on any day the owner participated. Yields conversation dicts."""
    msgs = real_messages(chat)
    days_with_user = set()
    for m in msgs:
        if m.get("from") == USER_NAME or m.get("from_id") == USER_ID:
            d = msg_day(m)
            if in_range(d, since, until):
                days_with_user.add(d)

    by_day = defaultdict(list)
    for m in msgs:
        d = msg_day(m)
        if d in days_with_user:
            by_day[d].append(m)

    partner = None
    participants = sorted({m.get("from") for m in msgs if m.get("from")})
    for p in participants:
        if p != USER_NAME:
            partner = p
            break

    for day, day_msgs in by_day.items():
        records = [build_message_record(m) for m in sorted(day_msgs, key=lambda x: x.get("id", 0))]
        yield make_conversation(chat, day, partner, participants, records)


def process_group(chat, since, until):
    """the owner's messages + replies to the owner + reply-chain context (up to depth)."""
    msgs = real_messages(chat)
    by_id = {m.get("id"): m for m in msgs}

    aydar_ids = {
        m.get("id") for m in msgs
        if m.get("from") == USER_NAME or m.get("from_id") == USER_ID
    }

    # Seed: the owner's messages + anything replying to the owner.
    seed = set()
    for m in msgs:
        mid = m.get("id")
        if mid in aydar_ids:
            seed.add(mid)
        elif m.get("reply_to_message_id") in aydar_ids:
            seed.add(mid)

    # Walk reply chains upward for context.
    included = set(seed)
    for mid in seed:
        cur = by_id.get(mid)
        for _ in range(GROUP_REPLY_DEPTH):
            if not cur:
                break
            parent_id = cur.get("reply_to_message_id")
            if parent_id and parent_id in by_id:
                included.add(parent_id)
                cur = by_id[parent_id]
            else:
                break

    # Group included messages by the day the owner participated. We anchor each included
    # message to its own day, but only emit days that contain >=1 owner message.
    by_day = defaultdict(list)
    for mid in included:
        m = by_id[mid]
        d = msg_day(m)
        if in_range(d, since, until):
            by_day[d].append(m)

    participants = sorted({m.get("from") for m in msgs if m.get("from")})

    for day, day_msgs in by_day.items():
        if not any(m.get("id") in aydar_ids for m in day_msgs):
            continue
        records = [build_message_record(m) for m in sorted(day_msgs, key=lambda x: x.get("id", 0))]
        yield make_conversation(chat, day, None, participants, records)


def make_conversation(chat, day, partner, participants, records):
    text_len = sum(len(r["text"]) for r in records)
    return {
        "date": day,
        "chat_name": chat.get("name"),
        "chat_type": chat.get("type"),
        "chat_id": chat.get("id"),
        "partner": partner,
        "participants": participants,
        "messages": records,
        "text_length": text_len,
        "msg_count": len(records),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2023-11-05", help="YYYY-MM-DD inclusive (default: ~6mo slice)")
    ap.add_argument("--until", default=None, help="YYYY-MM-DD inclusive")
    ap.add_argument("--all", action="store_true", help="ignore date range, full history")
    ap.add_argument("--data", default=DATA_PATH)
    ap.add_argument("--out", default=OUTPUT)
    args = ap.parse_args()

    since = None if args.all else args.since
    until = None if args.all else args.until

    print(f"Loading {args.data} ...")
    with open(args.data, encoding="utf-8") as f:
        data = json.load(f)
    chats = data["chats"]["list"]
    print(f"Total chats: {len(chats)}  |  range: {since or 'ALL'} .. {until or 'ALL'}")

    convos = []
    for chat in chats:
        ctype = chat.get("type", "")
        if ctype in SKIP_TYPES:
            continue
        if ctype in PERSONAL_TYPES:
            gen = process_personal(chat, since, until)
        else:  # private_group / private_supergroup
            gen = process_group(chat, since, until)
        for conv in gen:
            if conv["text_length"] >= MIN_CONV_CHARS:
                convos.append(conv)

    convos.sort(key=lambda c: (c["date"], str(c["chat_id"])))

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        for c in convos:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")

    days = {c["date"] for c in convos}
    total_chars = sum(c["text_length"] for c in convos)
    print(f"\nWrote {len(convos)} conversations across {len(days)} days to {args.out}")
    print(f"Total text: {total_chars:,} chars (~{total_chars // 4:,} tokens rough)")
    if days:
        print(f"Date span: {min(days)} .. {max(days)}")


if __name__ == "__main__":
    main()
