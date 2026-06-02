#!/usr/bin/env python3
"""A1 (evidence-based, deterministic — no LLM): ground person identity in the raw
export's stable `from_id`, NOT in name-string reasoning.

Produces:
  data/identity_resolutions.json  — editable map; pre-filled with CONFIDENT links only
  printed report                  — CONFLICTS (one name -> several real people) and
                                     UNLINKED names (references/pet names) for you to resolve

Identity spine = from_id (stable per person). An event person-name is linked to a from_id
only through the *actual participants of the chat the event came from* (constrained match),
so the same name in two unrelated chats resolves to two different people instead of merging.
"""

import json
import os
import re
import sys
import unicodedata
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import OWNER_NAME, OWNER_TG_ID, TELEGRAM_EXPORTS

RAW_EXPORTS = TELEGRAM_EXPORTS
CONVS = "data/conversations_all.jsonl"
EVENTS = "data/events_flat_all.jsonl"
OUT = "data/identity_resolutions.json"

USER_ID = OWNER_TG_ID
USER_NAME = OWNER_NAME


def norm(s):
    """Lowercase, strip emoji/punct, ё->е, collapse spaces — for matching only."""
    if not s:
        return ""
    s = s.replace("ё", "е").replace("Ё", "Е").lower()
    s = "".join(c for c in s if not unicodedata.category(c).startswith(("S", "P")))
    s = re.sub(r"\s+", " ", s).strip()
    return s


# kinship / relation markers — "X" and "мама X" are DIFFERENT people, never merge
RELATION = {"мама", "папа", "мать", "отец", "тётя", "тетя", "дядя", "брат", "сестра",
            "друг", "подруга", "жена", "муж", "бабушка", "дедушка", "сын", "дочь",
            "mom", "dad", "mother", "father", "aunt", "uncle", "brother", "sister",
            "friend", "wife", "husband"}


def names_match(name, pname):
    """Token-based match between an event-name and a chat participant's display name.

    Match only if their token sets are equal or one is a subset of the other, AND the
    extra tokens are not kinship markers. Avoids substring false-merges (ян⊂колян) and
    relation false-merges (детк vs 'мама детк')."""
    a, b = set(norm(name).split()), set(norm(pname).split())
    if not a or not b:
        return False
    if a == b:
        return True
    small, big = (a, b) if len(a) <= len(b) else (b, a)
    if small < big and (big - small).isdisjoint(RELATION) and small.isdisjoint(RELATION):
        return True
    return False


def load_raw_identities():
    """from_id -> {names:Counter, chats:set, msgs, first, last}; chat_id -> {from_id:Counter(names)}."""
    by_id = defaultdict(lambda: {"names": Counter(), "chats": set(), "msgs": 0, "first": "9999", "last": "0000"})
    chat_parts = defaultdict(lambda: defaultdict(Counter))  # chat_id -> from_id -> name counts
    for path in RAW_EXPORTS:
        try:
            data = json.load(open(path, encoding="utf-8"))
        except FileNotFoundError:
            continue
        for chat in data["chats"]["list"]:
            cid = chat.get("id")
            for m in chat["messages"]:
                if m.get("type") != "message":
                    continue
                fid, name, d = m.get("from_id"), m.get("from"), m.get("date", "")
                if not fid or not name:
                    continue
                rec = by_id[fid]
                rec["names"][name] += 1
                rec["chats"].add(cid)
                rec["msgs"] += 1
                if d:
                    rec["first"] = min(rec["first"], d); rec["last"] = max(rec["last"], d)
                chat_parts[cid][fid][name] += 1
    return by_id, chat_parts


def load_msg_chat_index():
    """(date, msg_id) -> chat_id, to tie each event to its originating chat."""
    idx = {}
    for line in open(CONVS, encoding="utf-8"):
        c = json.loads(line)
        cid, date = c["chat_id"], c["date"]
        for m in c["messages"]:
            idx[(date, m["id"])] = cid
    return idx


def main():
    print("loading raw identities (from_id ground truth)...")
    by_id, chat_parts = load_raw_identities()
    print(f"  {len(by_id)} distinct from_ids across {len(chat_parts)} chats")

    print("indexing messages -> chat...")
    msg_chat = load_msg_chat_index()

    print("gathering per-name evidence from events...")
    events = [json.loads(l) for l in open(EVENTS, encoding="utf-8")]
    # name -> evidence
    ev = defaultdict(lambda: {"count": 0, "chats": Counter(), "co": Counter(),
                              "first": "9999", "last": "0000", "samples": []})
    for e in events:
        d = e.get("chat_date") or e.get("date")
        # resolve this event's chat by majority vote over its source msg ids
        cids = [msg_chat.get((d, mid)) for mid in (e.get("source_msg_ids") or [])]
        cids = [c for c in cids if c is not None]
        chat_id = Counter(cids).most_common(1)[0][0] if cids else None
        ppl = e.get("people") or []
        for name in ppl:
            r = ev[name]
            r["count"] += 1
            if chat_id is not None:
                r["chats"][chat_id] += 1
            for other in ppl:
                if other != name:
                    r["co"][other] += 1
            ed = e.get("effective_date", "")
            if ed:
                r["first"] = min(r["first"], ed); r["last"] = max(r["last"], ed)
            if len(r["samples"]) < 3:
                r["samples"].append(e["summary"][:80])

    print("linking names -> from_id via chat participants (constrained)...")
    confident, conflicts, unlinked = {}, {}, {}
    for name, r in ev.items():
        nn = norm(name)
        if not nn or nn == norm(USER_NAME):
            continue
        matched = Counter()  # from_id -> weight (by how often name seen in that chat)
        for cid, cnt in r["chats"].items():
            for fid, namecnts in chat_parts.get(cid, {}).items():
                if fid == USER_ID:
                    continue
                if any(names_match(name, pn) for pn in namecnts):
                    matched[fid] += cnt
        fids = list(matched)
        entry = {"event_name": name, "count": r["count"],
                 "span": f'{r["first"][:10]}..{r["last"][:10]}',
                 "n_chats": len(r["chats"]),
                 "top_co": [p for p, _ in r["co"].most_common(4)],
                 "samples": r["samples"]}
        if len(fids) == 1:
            fid = fids[0]
            entry["from_id"] = fid
            entry["canonical"] = by_id[fid]["names"].most_common(1)[0][0]
            confident[name] = entry
        elif len(fids) > 1:
            entry["candidates"] = [
                {"from_id": f, "name": by_id[f]["names"].most_common(1)[0][0],
                 "weight": matched[f], "chats": len(by_id[f]["chats"])}
                for f in sorted(fids, key=lambda x: -matched[x])
            ]
            conflicts[name] = entry
        else:
            unlinked[name] = entry

    # from_id -> which event-names confidently mapped to it (reveals aliases of one person)
    fid_aliases = defaultdict(list)
    for name, e in confident.items():
        fid_aliases[e["from_id"]].append((name, e["count"]))

    out = {
        "confident": confident,        # name -> {from_id, canonical, ...}
        "conflicts": conflicts,        # name -> {candidates:[...]}  (RESOLVE: pick from_id or "different-people")
        "unlinked": unlinked,          # name -> evidence            (RESOLVE: set "from_id" or "label")
        "person_aliases": {by_id[f]["names"].most_common(1)[0][0]:
                           sorted([n for n, _ in v], key=str)
                           for f, v in fid_aliases.items() if len(v) > 1},
    }
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    # ---- report ----
    print(f"\n=== RESULT ===")
    print(f"confident links : {len(confident)} names")
    print(f"conflicts       : {len(conflicts)} names (same name -> multiple real people)")
    print(f"unlinked        : {len(unlinked)} names (references / pet names)")

    print(f"\n--- TOP CONFLICTS (need your call) ---")
    for name, e in sorted(conflicts.items(), key=lambda x: -x[1]["count"])[:12]:
        cands = ", ".join(f'{c["name"]}(w{c["weight"]})' for c in e["candidates"])
        print(f'  "{name}" ×{e["count"]} [{e["span"]}] -> {cands}')

    print(f"\n--- TOP UNLINKED (need your call) ---")
    for name, e in sorted(unlinked.items(), key=lambda x: -x[1]["count"])[:15]:
        print(f'  "{name}" ×{e["count"]} [{e["span"]}] co:{e["top_co"]}  e.g. {e["samples"][0] if e["samples"] else ""}')

    print(f"\n--- multi-alias people (one person, several event-names) ---")
    for canon, al in sorted(out["person_aliases"].items(), key=lambda x: -len(x[1]))[:12]:
        print(f'  {canon}: {al}')
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
