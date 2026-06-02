#!/usr/bin/env python3
"""Step 1 of the rebuild: produce a final per-event person assignment `people_final`.

- MERGES/RENAMES applied directly.
- SPLITS (ambiguous names) resolved per-mention by the LLM using your clues + the event's
  RAW messages, so each mention of e.g. one shared first name is routed to the right person.

Writes people_final onto each event in events_flat_all.jsonl and a fresh people_roster.json.

TEMPLATE: copy this to `relink_people.py` and replace SPLITS/RENAMES/MERGES with your own
manual identity corrections. The real file is gitignored (it contains private names).
"""

import json
import sys, os
from collections import defaultdict, Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import OWNER_SHORT
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from extract_events import call_llm_raw, parse_json_array
from person_dossiers import load_msg_index, raw_for

EVENTS = "data/events_flat_all.jsonl"
ROSTER = "data/people_roster.json"

# Names that are actually several different people -> candidates with distinguishing clues.
# Replace the placeholders below with your own. Clues can be in any language.
SPLITS = {
    "FirstName": [
        {"canonical": "Full Name A", "clue": "distinguishing detail (gender, role, how you know them)"},
        {"canonical": "Full Name B", "clue": "another distinguishing detail / typical context"},
    ],
}
RENAMES = {"misspelled name": "Canonical Name"}   # fix spelling/case variants
MERGES = {"Nickname": "Canonical Name"}           # two labels, one person


def disambiguate(source, cands, evs, msgidx):
    """Return {event_id(id of dict) -> canonical} for events mentioning `source`."""
    res = {}
    cand_txt = "\n".join(f'- {c["canonical"]}: {c["clue"]}' for c in cands)
    names = [c["canonical"] for c in cands]
    SYS = (f'The name «{source}» in {OWNER_SHORT}\'s chats refers to DIFFERENT people:\n{cand_txt}\n\n'
           f'For each event (with its source messages) decide WHICH of them it is about. '
           f'If unclear -> "unknown". Return ONLY a JSON array {{"i":<index>,"who":<one of: '
           f'{", ".join(names)}, unknown>}}. No explanations.')
    B = 8
    for s in range(0, len(evs), B):
        chunk = evs[s:s + B]
        lines = []
        for j, e in enumerate(chunk):
            raw = raw_for(e, msgidx)
            lines.append(f'[{j}] {e["effective_date"]} {e["summary"]}' + (f'\n{raw}' if raw else ''))
        out = call_llm_raw(SYS, "\n\n".join(lines), max_tokens=600)
        arr = parse_json_array(out) or []
        pick = {r.get("i"): r.get("who") for r in arr if isinstance(r, dict)}
        for j, e in enumerate(chunk):
            who = pick.get(j)
            res[id(e)] = who if who in names else source  # unknown -> keep generic bucket
    return res


def main():
    events = [json.loads(l) for l in open(EVENTS, encoding="utf-8")]
    msgidx = load_msg_index()

    # precompute disambiguation maps for each split source
    split_maps = {}
    for source, cands in SPLITS.items():
        evs = [e for e in events if source in (e.get("people_canon") or [])]
        print(f"disambiguating «{source}»: {len(evs)} events -> {[c['canonical'] for c in cands]}")
        split_maps[source] = disambiguate(source, cands, evs, msgidx)
        print("   ", dict(Counter(split_maps[source].values())))

    def remap(name, e):
        if name in SPLITS:
            return split_maps[name].get(id(e), name)
        name = RENAMES.get(name, name)
        name = MERGES.get(name, name)
        return name

    roster = defaultdict(lambda: {"count": 0, "first": "9999", "last": "0000",
                                  "domains": Counter(), "co": Counter()})
    for e in events:
        final = []
        for p in (e.get("people_canon") or []):
            c = remap(p, e)
            if c and c not in final:
                final.append(c)
        e["people_final"] = final
        ed = e.get("effective_date", "")
        for c in final:
            r = roster[c]; r["count"] += 1
            if ed:
                r["first"] = min(r["first"], ed); r["last"] = max(r["last"], ed)
            r["domains"][e.get("category", "other")] += 1
            for o in final:
                if o != c:
                    r["co"][o] += 1

    with open(EVENTS, "w", encoding="utf-8") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    out = {n: {"count": r["count"], "first": r["first"][:10], "last": r["last"][:10],
               "domains": dict(r["domains"].most_common()),
               "top_co": [p for p, _ in r["co"].most_common(8)]}
           for n, r in roster.items()}
    out = dict(sorted(out.items(), key=lambda kv: -kv[1]["count"]))
    json.dump(out, open(ROSTER, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    print(f"\ndistinct people now: {len(out)}")


if __name__ == "__main__":
    main()
