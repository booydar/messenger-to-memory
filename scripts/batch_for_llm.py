#!/usr/bin/env python3
"""Phase 2: Group conversations into LLM-ready batches.

DELTA 2: one batch = one day (never merge across days -> clean date attribution on a
weak local model). Heavy days are split by conversation so no batch exceeds the token
target. A single oversized conversation is kept whole (we don't split mid-dialog).
"""

import argparse
import json
import os

INPUT = "data/conversations.jsonl"
OUTPUT = "data/llm_batches.jsonl"
TARGET_TOKENS = 7000          # ~6-8K target; tune on validation slice
CHARS_PER_TOKEN = 4           # rough heuristic for mixed RU/EN


def est_tokens(conv):
    return conv["text_length"] // CHARS_PER_TOKEN


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default=INPUT)
    ap.add_argument("--out", default=OUTPUT)
    ap.add_argument("--target", type=int, default=TARGET_TOKENS)
    args = ap.parse_args()

    convs = [json.loads(l) for l in open(args.input, encoding="utf-8")]

    # Group by day (preserve sorted order).
    by_day = {}
    for c in convs:
        by_day.setdefault(c["date"], []).append(c)

    batches = []
    for day in sorted(by_day):
        day_convs = by_day[day]
        # Greedily pack conversations into sub-batches under the token target.
        current, current_tok = [], 0
        for conv in day_convs:
            t = est_tokens(conv)
            if current and current_tok + t > args.target:
                batches.append((day, current))
                current, current_tok = [], 0
            current.append(conv)
            current_tok += t
        if current:
            batches.append((day, current))

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        for i, (day, convs_in) in enumerate(batches):
            rec = {
                "batch_id": i,
                "date": day,
                "conversations": convs_in,
                "estimated_tokens": sum(est_tokens(c) for c in convs_in),
            }
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    toks = [sum(est_tokens(c) for c in cs) for _, cs in batches]
    over = sum(1 for t in toks if t > args.target)
    print(f"Wrote {len(batches)} batches over {len(by_day)} days to {args.out}")
    print(f"Tokens/batch: min={min(toks)} max={max(toks)} mean={sum(toks)//len(toks)}")
    print(f"Batches over target ({args.target}, single oversized convo): {over}")


if __name__ == "__main__":
    main()
