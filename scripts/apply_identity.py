#!/usr/bin/env python3
"""A2: apply identity resolution to events -> canonical people + roster.

Combines:
  - auto from_id alias groups (data/identity_resolutions.json -> person_aliases)
  - user-confirmed merges + context rules (data/person_resolution_manual.json)

Adds `people_canon` to each event (does not touch `people`) and writes a people roster.
Context rules let the same name resolve differently by event category (e.g. work-domain
"Юра" -> the boss, otherwise -> Юрец).
"""

import json
import re
import unicodedata
from collections import Counter, defaultdict

EVENTS = "data/events_flat_all.jsonl"
AUTO = "data/identity_resolutions.json"
MANUAL = "data/person_resolution_manual.json"
OUT_EVENTS = "data/events_flat_all.jsonl"     # rewritten in place (adds people_canon)
OUT_ROSTER = "data/people_roster.json"


def norm(s):
    if not s:
        return ""
    s = s.replace("ё", "е").replace("Ё", "Е").lower()
    s = "".join(c for c in s if not unicodedata.category(c).startswith(("S", "P")))
    return re.sub(r"\s+", " ", s).strip()


def build_map():
    """variant(normalized) -> canonical."""
    m = {}
    # auto from_id alias groups
    auto = json.load(open(AUTO, encoding="utf-8")).get("person_aliases", {})
    for canon, variants in auto.items():
        for v in variants:
            m[norm(v)] = canon
    # manual merges override
    manual = json.load(open(MANUAL, encoding="utf-8"))
    for grp in manual.get("merges", []):
        for v in grp["variants"]:
            m[norm(v)] = grp["canonical"]
    rules = manual.get("context_rules", [])
    return m, rules


def canon_for(name, category, m, rules):
    n = norm(name)
    # context rules first (e.g. work-domain Юра -> boss)
    for r in rules:
        if n == norm(r["name"]) and category == r.get("when_category"):
            return r["canonical"]
    return m.get(n, name)  # fall back to the original string if unmapped


def main():
    m, rules = build_map()
    events = [json.loads(l) for l in open(EVENTS, encoding="utf-8")]

    roster = defaultdict(lambda: {"count": 0, "first": "9999", "last": "0000",
                                  "domains": Counter(), "co": Counter()})
    for e in events:
        canon = []
        for p in (e.get("people") or []):
            c = canon_for(p, e.get("category"), m, rules)
            if c and c not in canon:
                canon.append(c)
        e["people_canon"] = canon
        ed = e.get("effective_date", "")
        for c in canon:
            r = roster[c]
            r["count"] += 1
            if ed:
                r["first"] = min(r["first"], ed); r["last"] = max(r["last"], ed)
            r["domains"][e.get("category", "other")] += 1
            for other in canon:
                if other != c:
                    r["co"][other] += 1

    with open(OUT_EVENTS, "w", encoding="utf-8") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")

    out = {name: {"count": r["count"], "first": r["first"][:10], "last": r["last"][:10],
                  "domains": dict(r["domains"].most_common()),
                  "top_co": [p for p, _ in r["co"].most_common(8)]}
           for name, r in roster.items()}
    out = dict(sorted(out.items(), key=lambda kv: -kv[1]["count"]))
    json.dump(out, open(OUT_ROSTER, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    print(f"events: {len(events)} | distinct canonical people: {len(out)}")
    print("\ntop 20 canonical people:")
    for name, r in list(out.items())[:20]:
        print(f'  {r["count"]:5d}  {name:28s} [{r["first"]}..{r["last"]}]  {list(r["domains"])[:3]}')


if __name__ == "__main__":
    main()
