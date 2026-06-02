#!/usr/bin/env python3
"""Phase B v2: precision-first entity + explicit-signal extraction.

Fixes v1's over-extraction/hallucination:
  - reads RAW MESSAGES (not just the lossy summary) — context takes precedence
  - ABSTAIN by default: most events yield nothing
  - VERIFICATION: every extracted entity name must appear LITERALLY in the raw text,
    else it is dropped (kills inventions like a stray "BK")
  - NO free-form sentiment; only an explicit signal (like/want/dislike) backed by lexical
    evidence, else none

Per event adds: entities [{type,name}] (media|place|product|org), signal (like|want|dislike|none).
Batched/cached/resumable; applies into events_flat_all.jsonl.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import time
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from extract_events import call_llm_raw, parse_json_array
from person_dossiers import load_msg_index

EVENTS = "data/events_flat_all.jsonl"
CACHE = "data/entity_cache_v2.jsonl"
BATCH = 12
ETYPES = ["media", "place", "product", "org"]

SYSTEM = """Извлекаешь НАЗВАННЫЕ сущности и явные предпочтения из событий переписки Айдара.
К каждому событию даны ИСХОДНЫЕ СООБЩЕНИЯ (raw) и краткая выжимка. Опирайся на raw.

ПРАВИЛА (точность важнее полноты):
- entities: только КОНКРЕТНЫЕ названия, ДОСЛОВНО присутствующие в сообщениях:
    media=книга/фильм/сериал/игра/трек/исполнитель/подкаст; place=город/страна/заведение/бар/парк;
    product=бренд/гаджет/приложение/конкретная вещь; org=компания/вуз/команда.
  НЕ извлекай общие слова, действия, людей. Если явных названий нет — пустой список [].
- signal: только при ЯВНЫХ словах:
    like = понравилось/рекомендует/любит ("кайф","топ","рекомендую","понравилось");
    want = хочет сделать/купить/посмотреть/поехать ("хочу","надо","планирую купить");
    dislike = не понравилось/жалуется ("не зашло","фигня","бесит");
    none = во всех остальных случаях (по умолчанию none).
- Лучше пусто, чем выдумано. НИЧЕГО не придумывай.

Вход — JSON-массив {i, summary, raw}. Верни ТОЛЬКО JSON-массив {"i", "entities":[{"type","name"}], "signal"}."""


def ev_hash(e):
    return hashlib.md5(f'{e.get("chat_date")}|{e.get("source_msg_ids")}|{e.get("summary","")[:60]}'.encode()).hexdigest()[:16]


def norm(s):
    return re.sub(r"\s+", " ", (s or "").replace("ё", "е").lower()).strip()


# signal kept only if a trigger lexeme literally appears in the raw messages
SIGNAL_LEX = {
    "like": ["кайф", "топ", "рекоменд", "понрав", "классн", "круто", "огонь", "обожа", "люблю", "залип", "восторг", "10/10", "лучш"],
    "want": ["хочу", "хочется", "хотел бы", "мечта", "планиру", "надо бы", "хотелось", "мечтаю", "want", "куплю", "хочу купить", "хочу посмотреть", "хочу поехать"],
    "dislike": ["не зашло", "фигня", "бесит", "не понрав", "ужас", "разозлил", "отстой", "хрень", "раздража", "не люблю", "достал", "бомбит"],
}


def verify_signal(sig, rawn):
    if sig in SIGNAL_LEX and any(w in rawn for w in SIGNAL_LEX[sig]):
        return sig
    return "none"


def load_people_norms():
    """normalized person names + their tokens, to drop people mislabeled as entities."""
    import json as _j
    s = set()
    try:
        r = _j.load(open("data/people_roster.json", encoding="utf-8"))
    except FileNotFoundError:
        return s
    for name in r:
        n = norm(name)
        s.add(n)
        for tok in n.split():
            if len(tok) >= 4:
                s.add(tok)
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--apply-only", action="store_true")
    args = ap.parse_args()

    events = [json.loads(l) for l in open(EVENTS, encoding="utf-8")]
    msgidx = load_msg_index()
    people_norms = load_people_norms()
    cache = {}
    if os.path.exists(CACHE):
        for line in open(CACHE, encoding="utf-8"):
            r = json.loads(line); cache[r["h"]] = r

    def raw_text(e):
        d = e.get("chat_date") or e.get("date")
        out = []
        for mid in (e.get("source_msg_ids") or [])[:8]:
            hit = msgidx.get((d, mid))
            if hit:
                out.append(f'{hit[0]}: {hit[1]}')
        return "\n".join(out)

    if not args.apply_only:
        pending = [(i, e) for i, e in enumerate(events) if ev_hash(e) not in cache]
        batches = [pending[i:i + BATCH] for i in range(0, len(pending), BATCH)]
        if args.limit:
            batches = batches[:args.limit]
        print(f"{len(events)} events | cached {len(cache)} | pending {len(pending)} | run {len(batches)} batches")
        cf = open(CACHE, "a", encoding="utf-8")
        for bi, batch in enumerate(batches, 1):
            raws = {}
            payload = []
            for j, (i, e) in enumerate(batch):
                rt = raw_text(e); raws[j] = rt
                payload.append({"i": j, "summary": e.get("summary", ""), "raw": rt})
            out = call_llm_raw(SYSTEM, json.dumps(payload, ensure_ascii=False), max_tokens=1600)
            arr = parse_json_array(out) if out else None
            if arr is None:
                print(f"  [{bi}/{len(batches)}] parse FAIL"); continue
            by_i = {r.get("i"): r for r in arr if isinstance(r, dict)}
            kept = 0
            for j, (i, e) in enumerate(batch):
                r = by_i.get(j, {})
                rawn = norm(raws.get(j, ""))
                ents = []
                for x in (r.get("entities") or []):
                    if isinstance(x, dict) and x.get("type") in ETYPES and x.get("name"):
                        nm = str(x["name"]).strip(); nn = norm(nm)
                        # VERIFICATION: literally in raw text AND not a known person
                        if nn and nn in rawn and nn not in people_norms:
                            ents.append({"type": x["type"], "name": nm})
                kept += len(ents)
                sig = r.get("signal") if r.get("signal") in {"like", "want", "dislike", "none"} else "none"
                sig = verify_signal(sig, rawn)  # require a literal trigger word
                rec = {"h": ev_hash(e), "entities": ents, "signal": sig}
                cf.write(json.dumps(rec, ensure_ascii=False) + "\n"); cache[rec["h"]] = rec
            cf.flush()
            print(f"  [{bi}/{len(batches)}] {len(batch)} ev, {kept} verified entities")
        cf.close()

    applied = 0
    for e in events:
        r = cache.get(ev_hash(e))
        if r:
            e["entities"] = r["entities"]; e["signal"] = r["signal"]; applied += 1
    with open(EVENTS, "w", encoding="utf-8") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    print(f"applied to {applied}/{len(events)} events")


if __name__ == "__main__":
    main()
