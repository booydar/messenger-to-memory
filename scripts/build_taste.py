#!/usr/bin/env python3
"""Phase C: taste profile + consumption log + wishlist, from Phase B entities/signals.

Normalizes entity names (casefold + small alias map), aggregates per entity with
like/dislike/want tallies and provenance, and renders taste.html:
  - Wishlist (signal=want), Loved (like), Disliked
  - Media / Places / Products / Orgs leaderboards
  - click any entity -> its events with original messages
"""

import json
import os
import re
from collections import defaultdict, Counter

EVENTS = "data/events_flat_all.jsonl"
CONVS = "data/conversations_all.jsonl"
OUT_JSON = "data/taste.json"
OUT_HTML = "taste.html"

ALIAS = {  # cross-script / abbrev merges (normalized-key -> display)
    "аири": "AIRI", "мск": "Москва", "питер": "Санкт-Петербург", "спб": "Санкт-Петербург",
    "чатгпт": "ChatGPT", "chatgpt": "ChatGPT", "ютуб": "YouTube", "youtube": "YouTube",
    "инстаграм": "Instagram", "физтех": "МФТИ", "мфти": "МФТИ",
}
# work/research jargon to exclude from taste (kept in data, hidden from taste view)
JARGON = {"rmt", "armt", "babilong", "rl", "deeppavlov", "mss", "вмк", "zoom", "github", "ai", "llm"}


def key(name):
    return re.sub(r"\s+", " ", name.replace("ё", "е").strip().lower())


def main():
    events = [json.loads(l) for l in open(EVENTS, encoding="utf-8")]
    msg = {}
    for line in open(CONVS, encoding="utf-8"):
        c = json.loads(line)
        for m in c["messages"]:
            msg[f'{c["date"]}|{m["id"]}'] = {"f": m.get("from") or "?", "t": m.get("text") or ""}

    agg = defaultdict(lambda: {"type": Counter(), "count": 0, "like": 0, "dislike": 0,
                               "want": 0, "first": "9999", "last": "0000", "ev": []})
    referenced = set()
    for idx, e in enumerate(events):
        sig = e.get("signal", "none")
        d = e.get("chat_date") or e.get("date")
        for x in (e.get("entities") or []):
            k = key(x["name"])
            disp = ALIAS.get(k, x["name"])
            kk = key(disp)
            a = agg[kk]
            a["type"][x["type"]] += 1
            a["count"] += 1
            a["display"] = disp
            if sig in ("like", "dislike", "want"):
                a[sig] += 1
            ed = e.get("effective_date", "")
            if ed:
                a["first"] = min(a["first"], ed); a["last"] = max(a["last"], ed)
            if len(a["ev"]) < 25:
                a["ev"].append(idx)
            for mid in (e.get("source_msg_ids") or []):
                referenced.add(f'{d}|{mid}')

    entities = []
    for kk, a in agg.items():
        if kk in JARGON:
            continue
        entities.append({"name": a.get("display", kk), "type": a["type"].most_common(1)[0][0],
                         "count": a["count"], "like": a["like"], "dislike": a["dislike"],
                         "want": a["want"], "first": a["first"][:10], "last": a["last"][:10],
                         "ev": a["ev"]})
    entities.sort(key=lambda x: -x["count"])

    # compact events + referenced messages for provenance
    ev_out = [{"d": e.get("effective_date"), "s": e["summary"], "sig": e.get("signal", "none"),
               "mids": e.get("source_msg_ids") or [], "cd": e.get("chat_date") or e.get("date")}
              for e in events]
    msg = {k: v for k, v in msg.items() if k in referenced}

    wishlist = [{"i": i, "d": e["effective_date"], "s": e["summary"],
                 "ents": [x["name"] for x in (e.get("entities") or [])]}
                for i, e in enumerate(events) if e.get("signal") == "want"]
    loved = [{"i": i, "d": e["effective_date"], "s": e["summary"],
              "ents": [x["name"] for x in (e.get("entities") or [])]}
             for i, e in enumerate(events) if e.get("signal") == "like"]
    disliked = [{"i": i, "d": e["effective_date"], "s": e["summary"]}
                for i, e in enumerate(events) if e.get("signal") == "dislike"]

    data = {"entities": entities, "events": ev_out, "msg": msg,
            "wishlist": wishlist, "loved": loved, "disliked": disliked}
    json.dump({"entities": entities, "wishlist": wishlist, "loved": loved, "disliked": disliked},
              open(OUT_JSON, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    open(OUT_HTML, "w", encoding="utf-8").write(TEMPLATE.replace("__DATA__", json.dumps(data, ensure_ascii=False)))
    print(f"wrote {OUT_HTML}: {len(entities)} entities, "
          f"{len(wishlist)} wishlist, {len(loved)} loved, {len(disliked)} disliked")
    for t in ["place", "media", "product", "org"]:
        top = [e["name"] for e in entities if e["type"] == t][:10]
        print(f"  {t}: {top}")


TEMPLATE = r"""<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8"><title>Taste</title><style>
 :root{--bg:#0f1115;--panel:#161922;--line:#2a2f3a;--muted:#9aa0ac;--fg:#e6e6e6}
 *{box-sizing:border-box} body{font-family:-apple-system,Segoe UI,Roboto,sans-serif;margin:0;background:var(--bg);color:var(--fg)}
 header{position:sticky;top:0;background:var(--panel);padding:10px 16px;border-bottom:1px solid var(--line);display:flex;gap:8px;flex-wrap:wrap;align-items:center;z-index:5}
 .tab{padding:6px 12px;border:1px solid var(--line);border-radius:16px;cursor:pointer;font-size:13px;color:var(--muted)}
 .tab.on{background:#23314f;color:#dce8ff;border-color:#34507f}
 input{background:var(--bg);color:var(--fg);border:1px solid var(--line);border-radius:6px;padding:6px 9px;font-size:13px}
 main{max-width:860px;margin:0 auto;padding:16px}
 .row{display:flex;align-items:center;gap:8px;padding:6px 8px;border-bottom:1px solid #1a1e28;cursor:pointer}
 .row:hover{background:var(--panel)} .nm{flex:1;font-size:14px} .ty{font-size:10px;text-transform:uppercase;color:#0f1115;border-radius:4px;padding:1px 6px}
 .place{background:#22d3d3}.media{background:#c8a2ff}.product{background:#4fd08a}.org{background:#8ab4f8}
 .cnt{color:var(--muted);font-size:12px;min-width:36px;text-align:right}
 .b{font-size:11px;border-radius:9px;padding:1px 7px;margin-left:3px} .like{background:#1f6f43;color:#dfffe9}.want{background:#8a6d00;color:#fff3c4}.dislike{background:#7a2230;color:#ffd8df}
 .ev{display:none;background:#10141c;border-left:2px solid var(--line);margin:0 0 4px 12px;padding:5px 9px;font-size:12px}
 .ev.show{display:block} .ev .e{margin:3px 0} .msg{color:var(--muted);margin-left:8px} .msg b{color:#8ab4f8}
 .card{background:var(--panel);border:1px solid #232834;border-radius:7px;padding:8px 11px;margin-bottom:6px;font-size:13px}
 .card .d{color:var(--muted);font-size:11px}
 h3{color:#8ab4f8;font-size:13px;text-transform:uppercase;letter-spacing:.5px}
</style></head><body>
<header>
 <span class="tab on" data-v="place">📍 Places</span><span class="tab" data-v="media">🎬 Media</span>
 <span class="tab" data-v="product">🛒 Products</span><span class="tab" data-v="org">🏢 Orgs</span>
 <span class="tab" data-v="wishlist">⏳ Wishlist</span><span class="tab" data-v="loved">❤ Loved</span><span class="tab" data-v="disliked">👎 Disliked</span>
 <input id="q" placeholder="search..." oninput="R()">
</header>
<main id="m"></main>
<script>
const D=__DATA__; let view="place";
function esc(s){return(s==null?'':String(s)).replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));}
function msgs(ev){return (ev.mids||[]).map(id=>{const m=D.msg[ev.cd+'|'+id];return m?`<div class="msg"><b>${esc(m.f)}:</b> ${esc(m.t)}</div>`:'';}).join('');}
function entEvents(e){return e.ev.map(i=>{const ev=D.events[i];return `<div class="e">${ev.d} — ${esc(ev.s)}${msgs(ev)}</div>`;}).join('');}
function R(){const q=document.getElementById('q').value.toLowerCase();const m=document.getElementById('m');m.innerHTML='';
 if(["place","media","product","org"].includes(view)){
  const list=D.entities.filter(e=>e.type===view&&(!q||e.name.toLowerCase().includes(q)));
  m.innerHTML=`<h3>${view} · ${list.length}</h3>`;
  list.forEach((e,j)=>{const row=document.createElement('div');row.className='row';
   row.innerHTML=`<span class="ty ${e.type}">${e.type[0]}</span><span class="nm">${esc(e.name)}</span>
    ${e.like?`<span class="b like">♥${e.like}</span>`:''}${e.want?`<span class="b want">⏳${e.want}</span>`:''}${e.dislike?`<span class="b dislike">👎${e.dislike}</span>`:''}
    <span class="cnt">${e.count}×</span>`;
   const det=document.createElement('div');det.className='ev';det.innerHTML=entEvents(e);
   row.onclick=()=>det.classList.toggle('show');m.appendChild(row);m.appendChild(det);});
 } else {
  const list=D[view].filter(x=>!q||x.s.toLowerCase().includes(q)||(x.ents||[]).join(' ').toLowerCase().includes(q));
  m.innerHTML=`<h3>${view} · ${list.length}</h3>`;
  list.slice().reverse().forEach(x=>{const c=document.createElement('div');c.className='card';
   c.innerHTML=`<div class="d">${x.d}${x.ents&&x.ents.length?' · '+x.ents.map(esc).join(', '):''}</div>${esc(x.s)}`;m.appendChild(c);});
 }}
document.querySelectorAll('.tab').forEach(t=>t.onclick=()=>{document.querySelectorAll('.tab').forEach(x=>x.classList.remove('on'));t.classList.add('on');view=t.dataset.v;R();});
R();
</script></body></html>"""


if __name__ == "__main__":
    main()
