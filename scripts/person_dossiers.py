#!/usr/bin/env python3
"""A3 (v2): per-person dossiers via local LLM, grounded in RAW MESSAGES.

For each canonical person with >= THRESHOLD mentions, gather their events, and for each
event include the ORIGINAL dialog lines (via source_msg_ids) — the model relies on the raw
wording (summary is only a hint). Also detects when one name covers MULTIPLE distinct people
(`possible_multiple`) instead of blending them. Cached per person, resumable.
"""

import argparse
import json
import re
import sys, os
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from extract_events import call_llm_raw

EVENTS = "data/events_flat_all.jsonl"
CONVS = "data/conversations_all.jsonl"
ROSTER = "data/people_roster.json"
OUT = "data/dossiers.json"
THRESHOLD = 15
CHAR_BUDGET = 26000          # ~6-7k tokens of event blocks (raw msgs included)
PRIO = {"relationship_note": 0, "fact_learned": 1, "opinion_expressed": 2,
        "plan_made": 3, "meeting": 4, "media_consumption": 5, "activity": 6,
        "work_task": 7, "other": 8}

SYSTEM = """Ты составляешь досье на человека из жизни Айдара. На входе — события, где этот
человек упомянут. К каждому событию даны ИСХОДНЫЕ СООБЩЕНИЯ из переписки (raw) и краткая
выжимка (summary). ОПИРАЙСЯ НА ИСХОДНЫЕ СООБЩЕНИЯ — они главные; summary лишь подсказка.
НЕ выдумывай: только то, что прямо следует из сообщений.

ВАЖНО ПРО ВРЕМЯ: события УЖЕ ПРОИЗОШЛИ. Описывай в ПРОШЕДШЕМ времени как факты прошлого,
НЕ как будущие планы (если в сообщениях это не явный нереализованный план).

ПРОВЕНАНС: каждый факт и яркий момент снабжай списком дат событий (из входа), на которых он
основан — поле "dates".

Верни ТОЛЬКО JSON-объект (на русском), без markdown:
{
 "summary": "1-2 предложения: кто это для Айдара",
 "how_known": "как связаны / откуда знакомы",
 "key_facts": [{"text":"устойчивый факт (работа, семья, город, привычки...)","dates":["YYYY-MM-DD"]}],
 "interests": [{"text":"увлечение","dates":["YYYY-MM-DD"]}],
 "relationship": "характер и динамика отношений",
 "notable_moments": [{"text":"яркий эпизод","dates":["YYYY-MM-DD"]}],
 "important_dates": [{"date":"YYYY-MM-DD","what":"что"}]
}
Пустые поля — пустой список/строка. Каждая дата ДОЛЖНА быть из входных событий. Только факты из сообщений."""


def parse_obj(text):
    if not text:
        return None
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n", "", text).rsplit("```", 1)[0].strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    s, e = text.find("{"), text.rfind("}")
    if s != -1 and e > s:
        try:
            return json.loads(text[s:e + 1])
        except Exception:
            return None
    return None


def load_msg_index():
    """(date, msg_id) -> 'From: text'  for raw-context lookup."""
    idx = {}
    for line in open(CONVS, encoding="utf-8"):
        c = json.loads(line)
        for m in c["messages"]:
            idx[(c["date"], m["id"])] = (m.get("from") or "?", m.get("text") or "")
    return idx


def raw_for(e, msgidx, limit=6):
    d = e.get("chat_date") or e.get("date")
    lines = []
    for mid in (e.get("source_msg_ids") or [])[:limit]:
        hit = msgidx.get((d, mid))
        if hit:
            lines.append(f'    {hit[0]}: {hit[1]}'[:200])
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--threshold", type=int, default=THRESHOLD)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--only", nargs="*", help="only these people (for validation)")
    ap.add_argument("--out", default=OUT)
    args = ap.parse_args()

    events = [json.loads(l) for l in open(EVENTS, encoding="utf-8")]
    roster = json.load(open(ROSTER, encoding="utf-8"))
    msgidx = load_msg_index()

    targets = [p for p, r in roster.items() if r["count"] >= args.threshold]
    if args.only:
        targets = [p for p in args.only]

    by_person = defaultdict(list)
    for e in events:
        for p in e.get("people_final", e.get("people_canon", [])):
            by_person[p].append(e)

    cache = {}
    if os.path.exists(args.out):
        cache = json.load(open(args.out, encoding="utf-8"))
    pending = [p for p in targets if p not in cache]
    if args.limit:
        pending = pending[:args.limit]
    print(f"{len(targets)} targets | cached {len(cache)} | doing {len(pending)}")

    for i, person in enumerate(pending, 1):
        evs = sorted(by_person[person], key=lambda e: (PRIO.get(e["type"], 9), e["effective_date"]))
        blocks, used = [], 0
        for e in evs:
            raw = raw_for(e, msgidx)
            blk = f'[{e["effective_date"]}] ({e["type"]}) summary: {e["summary"]}'
            if raw:
                blk += f'\n  raw:\n{raw}'
            if used + len(blk) > CHAR_BUDGET:
                break
            blocks.append((e["effective_date"], blk)); used += len(blk)
        blocks.sort(key=lambda x: x[0])
        prompt = (f'Человек: {person}\nВсего упоминаний: {roster.get(person,{}).get("count","?")}\n\n'
                  + "\n\n".join(b for _, b in blocks))
        out = call_llm_raw(SYSTEM, prompt, max_tokens=2800)
        d = parse_obj(out)
        if not d:
            print(f"  [{i}/{len(pending)}] {person}: parse FAIL, skip")
            continue
        r = roster.get(person, {})
        d["_count"] = r.get("count"); d["_span"] = f'{r.get("first")}..{r.get("last")}'
        d["_domains"] = r.get("domains", {}); d["_top_co"] = r.get("top_co", [])
        cache[person] = d
        json.dump(cache, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        mult = d.get("possible_multiple")
        flag = f' ⚠ multiple({len(mult)})' if mult else ''
        print(f'  [{i}/{len(pending)}] {person}: ok, {len(d.get("key_facts",[]))} facts{flag}')

    print(f"\ndossiers: {len(cache)} -> {args.out}")


if __name__ == "__main__":
    main()
