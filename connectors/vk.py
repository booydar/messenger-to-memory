#!/usr/bin/env python3
"""Phase 1 (VK variant): turn a VK HTML export into the SAME conversations.jsonl schema
used by the Telegram pipeline, so every downstream stage (batch_for_llm -> extract_events
-> enrich_* -> identity/people -> dossiers/taste/explorer) runs unchanged.

VK export layout:
  Archive/messages/<peer_id>/messages{0,50,100,...}.html   (windows-1251)
  Archive/messages/index-messages.html                     (peer_id -> display name)

Per-message HTML:
  <div class="message" data-id="NNN">
    <div class="message__header">Вы|<a ...>Name</a>, 13 сен 2019 в 0:32:34</div>
    <div>TEXT<div class="kludges"> ...attachments... </div></div>
  </div>

Notes / differences from Telegram:
  - "Вы" == the export owner -> from = OWNER_NAME (so downstream identity logic matches).
  - No reply metadata and no message "type" field. Service messages ("X создал чат")
    live inside <div class="kludges"> as `im_srv_lnk` spans -> dropped.
  - peer_id >= 2_000_000_000 -> group chat; else personal.
  - Group chats have no reply chains, so we approximate the Telegram "my msgs + replies +
    context" rule with a +/-CONTEXT_WINDOW neighbourhood (by id order) around each owner msg.
  - VK message ids are offset by VK_ID_OFFSET so source_msg_ids never collide with Telegram
    ids in the merged v2 explorer.
"""

import argparse
import glob
import html
import os
import re
import sys
from collections import defaultdict
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import OWNER_NAME, VK_EXPORT

VK_ROOT = VK_EXPORT
OUTPUT = "data/conversations_vk.jsonl"

USER_NAME = OWNER_NAME
VK_ID_OFFSET = 10_000_000_000   # keep VK msg ids disjoint from Telegram ids in merged v2

MIN_CONV_CHARS = 100
CONTEXT_WINDOW = 3              # group chats: msgs of context kept around each owner msg
GROUP_PEER_THRESHOLD = 2_000_000_000

RU_MONTHS = {
    "янв": 1, "фев": 2, "мар": 3, "апр": 4, "мая": 5, "май": 5, "июн": 6,
    "июл": 7, "авг": 8, "сен": 9, "окт": 10, "ноя": 11, "дек": 12,
}

# One <div class="message" ...> ... </div> block (header + body), non-greedy.
MSG_RE = re.compile(
    r'<div class="message" data-id="(\d+)">\s*'
    r'<div class="message__header">(.*?)</div>\s*'
    r'(.*?)\s*</div></div>',
    re.S,
)
HEADER_NAME_RE = re.compile(r'<a [^>]*>(.*?)</a>')
# header date: "13 сен 2019 в 0:32:34"  (also "13 мая 2015 в 22:48:28")
HEADER_DATE_RE = re.compile(r'(\d{1,2})\s+([А-Яа-я]+)\s+(\d{4})\s+в\s+(\d{1,2}):(\d{2})')
ATTACH_RE = re.compile(r'attachment__description">([^<]+)<')
TAG_RE = re.compile(r'<[^>]+>')


def load_peer_names():
    """peer_id (str) -> display name, from index-messages.html."""
    idx = os.path.join(VK_ROOT, "index-messages.html")
    names = {}
    if os.path.exists(idx):
        h = open(idx, encoding="cp1251", errors="ignore").read()
        for pid, name in re.findall(r'href="(\d+)/messages0\.html"[^>]*>([^<]+)<', h):
            names[pid] = html.unescape(name).strip()
    return names


def parse_header(header_html):
    """Return (sender_name, 'YYYY-MM-DD', 'HH:MM') or (None, None, None)."""
    a = HEADER_NAME_RE.search(header_html)
    if a:
        sender = html.unescape(a.group(1)).strip()
    else:
        # No link -> it's "Вы" (the owner). Strip any tags just in case.
        sender = USER_NAME if "Вы" in header_html else TAG_RE.sub("", header_html).split(",")[0].strip()
    if "Вы" in header_html and not a:
        sender = USER_NAME

    m = HEADER_DATE_RE.search(header_html)
    if not m:
        return sender, None, None
    day, mon_word, year, hh, mm = m.groups()
    mon = RU_MONTHS.get(mon_word[:3].lower())
    if not mon:
        return sender, None, None
    date = f"{int(year):04d}-{mon:02d}-{int(day):02d}"
    return sender, date, f"{int(hh):02d}:{mm}"


def body_to_text(body_html):
    """Plain text + a media tag if the message is media/attachment only.

    Returns (text, is_service). Service messages (chat created, member added) -> is_service.
    """
    # Service messages are rendered as im_srv_lnk spans inside the kludges block.
    if "im_srv_lnk" in body_html:
        return "", True

    # Split off the attachments container (kludges) from the spoken text.
    kludges = ""
    ki = body_html.find('<div class="kludges">')
    if ki != -1:
        text_part = body_html[:ki]
        kludges = body_html[ki:]
    else:
        text_part = body_html

    text = html.unescape(TAG_RE.sub("", text_part)).strip()

    if not text:
        attaches = [html.unescape(a).strip() for a in ATTACH_RE.findall(kludges)]
        if attaches:
            text = " ".join(f"[{a}]" for a in attaches)
    return text, False


def parse_peer(peer_dir):
    """Parse every messages*.html in a peer dir -> list of msg dicts, sorted by id asc."""
    msgs = {}
    for fp in glob.glob(os.path.join(peer_dir, "messages*.html")):
        content = open(fp, encoding="cp1251", errors="ignore").read()
        for mid, header, body in MSG_RE.findall(content):
            sender, date, time = parse_header(header)
            if date is None:
                continue
            text, is_service = body_to_text(body)
            if is_service:
                continue
            mid_int = int(mid)
            msgs[mid_int] = {
                "id": mid_int + VK_ID_OFFSET,
                "from": sender,
                "date": date,
                "time": time,
                "text": text,
                "reply_to": None,
            }
    return [msgs[k] for k in sorted(msgs)]


def make_conversation(chat_name, chat_id, chat_type, partner, participants, day, records):
    text_len = sum(len(r["text"]) for r in records)
    return {
        "date": day,
        "chat_name": chat_name,
        "chat_type": chat_type,
        "chat_id": chat_id,
        "partner": partner,
        "participants": participants,
        "messages": records,
        "text_length": text_len,
        "msg_count": len(records),
        "source": "vk",
    }


def to_record(m):
    return {"id": m["id"], "from": m["from"], "time": m["time"],
            "text": m["text"], "reply_to": None}


def process_personal(chat_name, chat_id, msgs, since, until):
    days_with_user = {m["date"] for m in msgs if m["from"] == USER_NAME}
    by_day = defaultdict(list)
    for m in msgs:
        if m["date"] in days_with_user and in_range(m["date"], since, until):
            by_day[m["date"]].append(m)
    participants = sorted({m["from"] for m in msgs})
    partner = next((p for p in participants if p != USER_NAME), chat_name)
    for day, dmsgs in by_day.items():
        recs = [to_record(m) for m in sorted(dmsgs, key=lambda x: x["id"])]
        yield make_conversation(chat_name, chat_id, "personal_chat", partner, participants, day, recs)


def process_group(chat_name, chat_id, msgs, since, until):
    """No reply data in VK -> keep each owner msg plus +/-CONTEXT_WINDOW neighbours that day."""
    by_day = defaultdict(list)
    for m in msgs:
        by_day[m["date"]].append(m)
    participants = sorted({m["from"] for m in msgs})
    for day, dmsgs in by_day.items():
        if not in_range(day, since, until):
            continue
        dmsgs = sorted(dmsgs, key=lambda x: x["id"])
        aydar_idx = [i for i, m in enumerate(dmsgs) if m["from"] == USER_NAME]
        if not aydar_idx:
            continue
        keep = set()
        for i in aydar_idx:
            for j in range(max(0, i - CONTEXT_WINDOW), min(len(dmsgs), i + CONTEXT_WINDOW + 1)):
                keep.add(j)
        recs = [to_record(dmsgs[i]) for i in sorted(keep)]
        yield make_conversation(chat_name, chat_id, "private_group", None, participants, day, recs)


def in_range(day, since, until):
    if since and day < since:
        return False
    if until and day > until:
        return False
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=VK_ROOT)
    ap.add_argument("--out", default=OUTPUT)
    ap.add_argument("--since", default=None, help="YYYY-MM-DD inclusive")
    ap.add_argument("--until", default=None, help="YYYY-MM-DD inclusive")
    ap.add_argument("--limit", type=int, default=None, help="debug: only first N peers")
    args = ap.parse_args()

    names = load_peer_names()
    peer_dirs = sorted(
        d for d in glob.glob(os.path.join(args.root, "*")) if os.path.isdir(d)
    )
    if args.limit:
        peer_dirs = peer_dirs[: args.limit]
    print(f"Peers: {len(peer_dirs)}  |  range: {args.since or 'ALL'} .. {args.until or 'ALL'}")

    convos = []
    for pd in peer_dirs:
        pid = os.path.basename(pd)
        chat_name = names.get(pid, pid)
        msgs = parse_peer(pd)
        if not msgs:
            continue
        is_group = pid.isdigit() and int(pid) >= GROUP_PEER_THRESHOLD
        gen = (process_group if is_group else process_personal)(
            chat_name, pid, msgs, args.since, args.until
        )
        for conv in gen:
            if conv["text_length"] >= MIN_CONV_CHARS:
                convos.append(conv)

    convos.sort(key=lambda c: (c["date"], str(c["chat_id"])))
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        for c in convos:
            f.write(__import__("json").dumps(c, ensure_ascii=False) + "\n")

    days = {c["date"] for c in convos}
    total = sum(c["text_length"] for c in convos)
    print(f"\nWrote {len(convos)} conversations across {len(days)} days to {args.out}")
    print(f"Total text: {total:,} chars (~{total // 4:,} tokens rough)")
    if days:
        print(f"Date span: {min(days)} .. {max(days)}")


if __name__ == "__main__":
    main()
