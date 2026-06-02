#!/usr/bin/env python3
"""Phase 4: Build a self-contained, faceted HTML memory journal from events_flat.jsonl.

Day-by-day timeline grouped by effective_date. Filters (all combinable, with live counts):
  - category chips (life-domain: work/ideas/social/lifestyle/health/travel/finance/other)
  - type chips (activity/meeting/fact_learned/...)
  - person picker
  - status toggle (happened/planned/mentioned)
  - month range (from / to)
  - free-text search
Click any event to reveal its source messages (loaded from conversations.jsonl).
"""

import argparse
import json
import os

EVENTS_FLAT = "data/events_flat.jsonl"
CONVERSATIONS = "data/conversations.jsonl"
OUTPUT = "memory.html"


def load_jsonl(path):
    if not os.path.exists(path):
        return []
    return [json.loads(l) for l in open(path, encoding="utf-8")]


def build_msg_lookup(conversations):
    lut = {}
    for c in conversations:
        for m in c["messages"]:
            lut[m["id"]] = {"from": m["from"], "text": m["text"], "date": c["date"]}
    return lut


HTML = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Memory Journal</title>
<style>
 :root{--bg:#0f1115;--panel:#161922;--line:#2a2f3a;--muted:#9aa0ac;--fg:#e6e6e6}
 *{box-sizing:border-box}
 body{font-family:-apple-system,Segoe UI,Roboto,sans-serif;margin:0;background:var(--bg);color:var(--fg)}
 header{position:sticky;top:0;background:var(--panel);padding:10px 16px;border-bottom:1px solid var(--line);z-index:10}
 h1{margin:0 0 8px;font-size:16px}
 .row{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:6px}
 .lbl{font-size:11px;color:var(--muted);min-width:62px;text-transform:uppercase;letter-spacing:.4px}
 input,select{background:var(--bg);color:var(--fg);border:1px solid var(--line);border-radius:6px;padding:5px 8px;font-size:13px}
 .chip{font-size:11px;padding:3px 9px;border-radius:12px;border:1px solid var(--line);background:var(--bg);color:var(--muted);cursor:pointer;user-select:none}
 .chip.on{color:#0f1115;font-weight:600}
 .chip .n{opacity:.7;font-size:10px;margin-left:3px}
 .reset{font-size:11px;color:#8ab4f8;cursor:pointer;text-decoration:underline}
 main{max-width:880px;margin:0 auto;padding:18px}
 .day{margin-bottom:20px}
 .day-h{font-size:13px;font-weight:600;color:#8ab4f8;border-bottom:1px solid var(--line);padding-bottom:4px;margin-bottom:8px;position:sticky;top:0}
 .ev{background:var(--panel);border:1px solid #232834;border-left:3px solid #444;border-radius:6px;padding:8px 10px;margin-bottom:6px}
 .ev .top{display:flex;gap:6px;align-items:center;font-size:11px;color:var(--muted);margin-bottom:3px;flex-wrap:wrap}
 .cat{padding:1px 7px;border-radius:10px;font-size:10px;font-weight:600;color:#0f1115;text-transform:uppercase;letter-spacing:.3px}
 .ty{padding:1px 6px;border-radius:4px;background:#222838;font-size:10px;text-transform:uppercase;letter-spacing:.3px}
 .ppl{color:#c8a2ff}
 .summary{font-size:14px}
 .details{font-size:12px;color:var(--muted);margin-top:3px}
 .planned{border-left-color:#e0a000}
 .badge-planned{color:#e0a000;margin-left:auto}
 .src{font-size:11px;color:#5a8;cursor:pointer;margin-top:4px;user-select:none}
 .msgs{display:none;margin-top:6px;border-top:1px dashed var(--line);padding-top:6px;font-size:12px}
 .msgs.show{display:block}.msg{margin:2px 0}.msg b{color:#8ab4f8}
 .count{font-size:12px;color:var(--muted);font-weight:400}
</style></head><body>
<header>
 <h1>Memory Journal <span class="count" id="count"></span></h1>
 <div class="row"><span class="lbl">Domain</span><span id="cats"></span></div>
 <div class="row"><span class="lbl">Type</span><span id="types"></span></div>
 <div class="row">
   <span class="lbl">Filter</span>
   <input id="search" placeholder="search text / people..." size="22">
   <select id="person"><option value="">all people</option></select>
   <select id="status"><option value="">any status</option><option>happened</option><option>planned</option><option>mentioned</option></select>
   <select id="from"></select><span style="color:var(--muted)">→</span><select id="to"></select>
   <span class="reset" id="reset">reset</span>
 </div>
</header>
<main id="main"></main>
<script>
const EVENTS = __EVENTS__;
const MSGS = __MSGS__;
const CAT_COLOR = {work:"#8ab4f8",ideas:"#c8a2ff",social:"#f6a5c0",lifestyle:"#4fd08a",
                   health:"#ff8a5b",travel:"#22d3d3",finance:"#e0c000",other:"#8a909c"};
const CATS = ["work","ideas","social","lifestyle","health","travel","finance","other"];
const TYPES = [...new Set(EVENTS.map(e=>e.type))].sort();
const PEOPLE = [...new Set(EVENTS.flatMap(e=>e.people||[]))].sort((a,b)=>a.localeCompare(b));
const MONTHS = [...new Set(EVENTS.map(e=>e.effective_date.slice(0,7)))].sort();

const sel = {cats:new Set(), types:new Set()};  // empty set = show all

function chip(text, val, on, onclick, color){
  const s=document.createElement('span');
  s.className='chip'+(on?' on':''); s.textContent=text;
  if(on && color){s.style.background=color;s.style.borderColor=color;}
  s.onclick=onclick; return s;
}
function counts(key){
  const c={}; for(const e of EVENTS){const v=e[key]||'other'; c[v]=(c[v]||0)+1;} return c;
}
function buildChips(){
  const catC=counts('category'), tyC=counts('type');
  const catsEl=document.getElementById('cats'); catsEl.innerHTML='';
  CATS.forEach(c=>{
    if(!catC[c]) return;
    const on=sel.cats.has(c);
    const el=chip(`${c}`,c,on,()=>{toggle(sel.cats,c);render();},CAT_COLOR[c]);
    const n=document.createElement('span');n.className='n';n.textContent=catC[c];el.appendChild(n);
    catsEl.appendChild(el);
  });
  const tyEl=document.getElementById('types'); tyEl.innerHTML='';
  TYPES.forEach(t=>{
    const on=sel.types.has(t);
    const el=chip(t,t,on,()=>{toggle(sel.types,t);render();},'#3a4252');
    const n=document.createElement('span');n.className='n';n.textContent=tyC[t]||0;el.appendChild(n);
    tyEl.appendChild(el);
  });
}
function toggle(set,v){set.has(v)?set.delete(v):set.add(v);}

const personEl=document.getElementById('person');
PEOPLE.forEach(p=>{const o=document.createElement('option');o.value=p;o.textContent=p;personEl.appendChild(o);});
const fromEl=document.getElementById('from'), toEl=document.getElementById('to');
MONTHS.forEach(m=>{fromEl.add(new Option(m,m));toEl.add(new Option(m,m));});
fromEl.value=MONTHS[0]; toEl.value=MONTHS[MONTHS.length-1];

function render(){
  buildChips();
  const q=document.getElementById('search').value.toLowerCase();
  const person=personEl.value, status=document.getElementById('status').value;
  const f=fromEl.value, t=toEl.value;
  const byDay={}; let n=0;
  for(const e of EVENTS){
    const cat=e.category||'other';
    if(sel.cats.size && !sel.cats.has(cat)) continue;
    if(sel.types.size && !sel.types.has(e.type)) continue;
    if(person && !(e.people||[]).includes(person)) continue;
    if(status && e.status!==status) continue;
    const mo=e.effective_date.slice(0,7);
    if(mo<f || mo>t) continue;
    if(q){const hay=((e.summary||'')+' '+(e.details||'')+' '+(e.people||[]).join(' ')).toLowerCase();
          if(!hay.includes(q)) continue;}
    (byDay[e.effective_date]=byDay[e.effective_date]||[]).push(e); n++;
  }
  document.getElementById('count').textContent=`— ${n} events`;
  const main=document.getElementById('main'); main.innerHTML='';
  for(const day of Object.keys(byDay).sort()){
    const d=document.createElement('div'); d.className='day';
    d.innerHTML=`<div class="day-h">${day}</div>`;
    for(const e of byDay[day]){
      const cat=e.category||'other';
      const div=document.createElement('div');
      div.className='ev '+(e.status==='planned'?'planned':'');
      div.style.borderLeftColor=CAT_COLOR[cat]||'#444';
      const ppl=(e.people||[]).length?`<span class="ppl">${esc(e.people.join(', '))}</span>`:'';
      const planNote=(e.type==='plan_made'&&e.chat_date!==e.effective_date)?` <span style="color:var(--muted)">(planned ${e.chat_date})</span>`:'';
      const planBadge=e.status==='planned'?`<span class="badge-planned">⏳ planned</span>`:'';
      let html=`<div class="top"><span class="cat" style="background:${CAT_COLOR[cat]}">${cat}</span>`+
               `<span class="ty">${e.type}</span>${ppl}${planNote}${planBadge}</div>`+
               `<div class="summary">${esc(e.summary)}</div>`;
      if(e.details) html+=`<div class="details">${esc(e.details)}</div>`;
      const ids=(e.source_msg_ids||[]).filter(i=>MSGS[i]);
      if(ids.length){
        html+=`<div class="src" onclick="this.nextElementSibling.classList.toggle('show')">▸ ${ids.length} source msg(s)</div>`;
        html+=`<div class="msgs">`+ids.map(i=>`<div class="msg"><b>${esc(MSGS[i].from)}:</b> ${esc(MSGS[i].text)}</div>`).join('')+`</div>`;
      }
      div.innerHTML=html; d.appendChild(div);
    }
    main.appendChild(d);
  }
}
function esc(s){return (s==null?'':String(s)).replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));}
document.getElementById('search').addEventListener('input',render);
['person','status','from','to'].forEach(id=>document.getElementById(id).addEventListener('change',render));
document.getElementById('reset').onclick=()=>{sel.cats.clear();sel.types.clear();
  document.getElementById('search').value='';personEl.value='';document.getElementById('status').value='';
  fromEl.value=MONTHS[0];toEl.value=MONTHS[MONTHS.length-1];render();};
render();
</script></body></html>"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--flat", default=EVENTS_FLAT)
    ap.add_argument("--conversations", default=CONVERSATIONS)
    ap.add_argument("--out", default=OUTPUT)
    args = ap.parse_args()

    events = load_jsonl(args.flat)
    convs = load_jsonl(args.conversations)
    lut = build_msg_lookup(convs)

    referenced = {i for e in events for i in (e.get("source_msg_ids") or [])}
    msgs = {str(i): lut[i] for i in referenced if i in lut}

    html = (HTML
            .replace("__EVENTS__", json.dumps(events, ensure_ascii=False))
            .replace("__MSGS__", json.dumps(msgs, ensure_ascii=False)))
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(html)

    from collections import Counter
    cats = Counter(e.get("category", "other") for e in events)
    print(f"Wrote {args.out}: {len(events)} events, {len(msgs)} linked messages")
    print("categories:", dict(cats))


if __name__ == "__main__":
    main()
