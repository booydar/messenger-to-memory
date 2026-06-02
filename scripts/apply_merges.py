#!/usr/bin/env python3
"""Apply post-hoc person merges to people_final (cheap, deterministic, preserves the
disambiguation work). Reads data/post_merges.json = {variant: canonical}; remaps every
event's people_final and rebuilds people_roster.json. Extend the JSON for future merges.
"""
import json
from collections import defaultdict, Counter

EVENTS = "data/events_flat_all.jsonl"
ROSTER = "data/people_roster.json"
MERGES = "data/post_merges.json"


def main():
    merge = json.load(open(MERGES, encoding="utf-8"))
    events = [json.loads(l) for l in open(EVENTS, encoding="utf-8")]
    roster = defaultdict(lambda: {"count": 0, "first": "9999", "last": "0000",
                                  "domains": Counter(), "co": Counter()})
    changed = 0
    for e in events:
        final = []
        for p in e.get("people_final", []):
            c = merge.get(p, p)
            if c != p:
                changed += 1
            if c not in final:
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
    print(f"remapped {changed} mentions | people now: {len(out)}")
    for tgt in set(merge.values()):
        if tgt in out:
            print(f'  {out[tgt]["count"]:4d}  {tgt}')


if __name__ == "__main__":
    main()
