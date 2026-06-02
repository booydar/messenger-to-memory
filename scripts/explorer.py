#!/usr/bin/env python3
"""Editable memory explorer with provenance.

memory_explorer.html: browse people -> dossier + their event timeline. Every dossier fact
links to the source events (by date) and each event expands to the ORIGINAL messages it was
built from. Edit/delete facts, descriptions, and event summaries; changes autosave to the
browser and Export downloads the corrections (corrected_dossiers.json + event_edits.json).
"""

import json
import os
from collections import defaultdict

EVENTS = "data/events_flat_all.jsonl"
CONVS = "data/conversations_all.jsonl"
DOSS = "data/dossiers.json"
ROSTER = "data/people_roster.json"
OUT = "memory_explorer.html"


def main():
    events = [json.loads(l) for l in open(EVENTS, encoding="utf-8")]
    roster = json.load(open(ROSTER, encoding="utf-8"))
    doss = json.load(open(DOSS, encoding="utf-8")) if os.path.exists(DOSS) else {}

    # message lookup
    msg = {}
    for line in open(CONVS, encoding="utf-8"):
        c = json.loads(line)
        for m in c["messages"]:
            msg[f'{c["date"]}|{m["id"]}'] = {"f": m.get("from") or "?", "t": m.get("text") or ""}

    # compact events + person->event-index map; keep only events tied to a person
    ev_out, by_person = [], defaultdict(list)
    referenced = set()
    for e in events:
        ppl = e.get("people_final", e.get("people_canon", []))
        if not ppl:
            continue
        idx = len(ev_out)
        d = e.get("chat_date") or e.get("date")
        mids = e.get("source_msg_ids") or []
        for mid in mids:
            referenced.add(f'{d}|{mid}')
        ev_out.append({"i": idx, "d": e.get("effective_date"), "cd": d, "ty": e["type"],
                       "cat": e.get("category", "other"), "s": e["summary"],
                       "p": ppl, "m": mids})
        for p in ppl:
            by_person[p].append(idx)

    msg = {k: v for k, v in msg.items() if k in referenced}

    data = {"roster": roster, "doss": doss, "events": ev_out,
            "byPerson": by_person, "msg": msg}
    html = TEMPLATE.replace("__DATA__", json.dumps(data, ensure_ascii=False))
    open(OUT, "w", encoding="utf-8").write(html)
    print(f"wrote {OUT}: {len(roster)} people, {len(doss)} dossiers, {len(ev_out)} events, {len(msg)} messages")


TEMPLATE = r"""<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8"><title>Memory Explorer</title><style>
 :root{--bg:#0f1115;--panel:#161922;--line:#2a2f3a;--muted:#9aa0ac;--fg:#e6e6e6;--accent:#8ab4f8}
 *{box-sizing:border-box} body{font-family:-apple-system,Segoe UI,Roboto,sans-serif;margin:0;background:var(--bg);color:var(--fg);display:flex;height:100vh}
 #list{width:280px;border-right:1px solid var(--line);overflow-y:auto;flex-shrink:0}
 #list .s{position:sticky;top:0;background:var(--panel);padding:9px;display:flex;gap:6px}
 #list input{flex:1;background:var(--bg);color:var(--fg);border:1px solid var(--line);border-radius:6px;padding:6px 8px;font-size:13px}
 .pr{padding:7px 11px;border-bottom:1px solid #1d2230;cursor:pointer;display:flex;justify-content:space-between;gap:6px}
 .pr:hover{background:var(--panel)} .pr.sel{background:#1e2740} .pr .c{color:var(--muted);font-size:11px}
 #d{flex:1;overflow-y:auto;padding:18px 24px}
 h2{margin:0} .sub{color:var(--muted);font-size:12px;margin:2px 0 12px}
 h3{font-size:12px;text-transform:uppercase;letter-spacing:.5px;color:var(--accent);margin:16px 0 5px;border-bottom:1px solid var(--line);padding-bottom:3px}
 textarea,.it input{width:100%;background:var(--bg);color:var(--fg);border:1px solid var(--line);border-radius:6px;padding:6px 8px;font-size:13px;font-family:inherit;resize:vertical}
 .it{display:flex;gap:5px;align-items:flex-start;margin:3px 0}
 .it input{flex:1} .it button{background:#1b1f2a;color:var(--muted);border:1px solid var(--line);border-radius:5px;padding:3px 7px;cursor:pointer;font-size:12px}
 .addb{background:#23314f;color:#dce8ff;border:1px solid #34507f;border-radius:6px;padding:3px 10px;font-size:12px;cursor:pointer;margin-top:3px}
 .src{background:#10141c;border:1px dashed var(--line);border-radius:6px;padding:6px 8px;margin:3px 0 6px;font-size:12px}
 .evrow{padding:5px 0;border-bottom:1px solid #1a1e28}
 .evrow .top{display:flex;gap:7px;align-items:center;font-size:11px;color:var(--muted)}
 .tag{background:#222838;border-radius:4px;padding:0 5px;font-size:10px;text-transform:uppercase}
 .esum{font-size:13px;margin:2px 0}
 .msgs{display:none;margin:4px 0 4px 8px;border-left:2px solid var(--line);padding-left:8px}
 .msgs.show{display:block} .msg{font-size:12px;margin:2px 0} .msg b{color:var(--accent)}
 .lnk{color:#5a8;cursor:pointer;font-size:11px;user-select:none}
 .bar{display:flex;height:6px;border-radius:3px;overflow:hidden;margin:6px 0}
 .bar i{display:block} .x{color:#c66}
 header.t{position:sticky;top:0;background:var(--panel);padding:8px 10px;margin:-18px -24px 12px;border-bottom:1px solid var(--line);display:flex;gap:8px;align-items:center;z-index:2}
 header.t button{background:#23314f;color:#dce8ff;border:1px solid #34507f;border-radius:6px;padding:5px 10px;font-size:12px;cursor:pointer}
</style></head><body>
<div id="list"><div class="s"><input id="q" placeholder="search people..." oninput="L()"></div><div id="rows"></div></div>
<div id="d"><header class="t"><b style="flex:1">Memory Explorer</b>
 <button onclick="exportAll()">⬇ Export edits</button>
 <button onclick="if(confirm('Reset all your edits?')){localStorage.clear();location.reload();}">Reset</button></header>
 <p style="color:#9aa0ac">Select a person on the left.</p></div>
<script>
const D=__DATA__; const CAT={work:"#8ab4f8",ideas:"#c8a2ff",social:"#f6a5c0",lifestyle:"#4fd08a",health:"#ff8a5b",travel:"#22d3d3",finance:"#e0c000",other:"#8a909c"};
const EDk="explorer_edits_v1"; let ED=JSON.parse(localStorage.getItem(EDk)||"{}"); // {doss:{name:{...}}, ev:{i:{s,del}}}
ED.doss=ED.doss||{}; ED.ev=ED.ev||{};
function save(){localStorage.setItem(EDk,JSON.stringify(ED));}
function esc(s){return(s==null?'':String(s)).replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));}
const names=Object.keys(D.roster);
let cur=null;

function L(){const q=document.getElementById('q').value.toLowerCase();const r=document.getElementById('rows');r.innerHTML='';
 names.filter(n=>!q||n.toLowerCase().includes(q)).forEach(n=>{const e=document.createElement('div');e.className='pr'+(n===cur?' sel':'');
  e.innerHTML=`<span>${esc(n)}</span><span class="c">${D.roster[n].count}</span>`;e.onclick=()=>show(n);r.appendChild(e);});}

function dget(n){ // merged dossier with edits
 const base=JSON.parse(JSON.stringify(D.doss[n]||{}));const e=ED.doss[n]||{};return Object.assign(base,e);}
function evget(i){const e=D.events[i];const ed=ED.ev[i]||{};return {...e, s: ed.s!=null?ed.s:e.s, del: !!ed.del};}

function msgsHtml(ev){return ev.m.map(mid=>{const m=D.msg[ev.cd+'|'+mid];return m?`<div class="msg"><b>${esc(m.f)}:</b> ${esc(m.t)}</div>`:'';}).join('')||'<i>—</i>';}
function evRow(i){const ev=evget(i);if(ev.del)return '';
 return `<div class="evrow" data-i="${i}"><div class="top"><span>${ev.d}</span><span class="tag" style="background:${CAT[ev.cat]||'#333'};color:#0f1115">${ev.cat}</span><span>${ev.ty}</span>
  <span class="lnk" onclick="this.closest('.evrow').querySelector('.msgs').classList.toggle('show')">▸ messages</span>
  <span class="x lnk" onclick="if(confirm('Delete this event/fact?')){ED.ev[${i}]={...(ED.ev[${i}]||{}),del:true};save();show(cur);}">✕</span></div>
  <input class="esum" value="${esc(ev.s)}" onchange="ED.ev[${i}]={...(ED.ev[${i}]||{}),s:this.value};save();">
  <div class="msgs">${msgsHtml(ev)}</div></div>`;}

function factList(n,key){const d=dget(n);const arr=(d[key]||[]).map(x=>typeof x==='string'?{text:x,dates:[]}:x);
 let h='';arr.forEach((f,j)=>{h+=`<div class="it"><input value="${esc(f.text)}" onchange="editFact('${esc(n)}','${key}',${j},this.value)">
  ${(f.dates&&f.dates.length)?`<button onclick="this.parentElement.nextElementSibling.classList.toggle('show')">🔗 ${f.dates.length}</button>`:''}
  <button class="x" onclick="delFact('${esc(n)}','${key}',${j})">✕</button></div>
  <div class="src" style="display:none">${srcFor(n,f.dates)}</div>`;});
 h+=`<button class="addb" onclick="addFact('${esc(n)}','${key}')">+ add</button>`;return h;}
function srcFor(n,dates){if(!dates||!dates.length)return '<i>no linked dates</i>';const set=new Set(dates);
 const idxs=(D.byPerson[n]||[]).filter(i=>set.has(D.events[i].d));
 if(!idxs.length)return '<i>no matching events</i>';
 return idxs.map(i=>{const ev=evget(i);return `<div style="margin:3px 0"><b>${ev.d}</b> ${esc(ev.s)}<div class="msgs show" style="margin-top:2px">${msgsHtml(ev)}</div></div>`;}).join('');}

function editFact(n,key,j,v){const d=dget(n);const arr=(d[key]||[]).map(x=>typeof x==='string'?{text:x,dates:[]}:x);arr[j].text=v;ED.doss[n]=ED.doss[n]||{};ED.doss[n][key]=arr;save();}
function delFact(n,key,j){const d=dget(n);const arr=(d[key]||[]).map(x=>typeof x==='string'?{text:x,dates:[]}:x);arr.splice(j,1);ED.doss[n]=ED.doss[n]||{};ED.doss[n][key]=arr;save();show(n);}
function addFact(n,key){const d=dget(n);const arr=(d[key]||[]).map(x=>typeof x==='string'?{text:x,dates:[]}:x);arr.push({text:'',dates:[]});ED.doss[n]=ED.doss[n]||{};ED.doss[n][key]=arr;save();show(n);}
function editStr(n,key,v){ED.doss[n]=ED.doss[n]||{};ED.doss[n][key]=v;save();}

function show(n){cur=n;L();const d=dget(n);const r=D.roster[n];const el=document.getElementById('d');
 const dom=r.domains||{};const tot=Object.values(dom).reduce((a,b)=>a+b,0)||1;
 let h=`<header class="t"><b style="flex:1">Memory Explorer — ${esc(n)}</b><button onclick="exportAll()">⬇ Export edits</button>
   <button onclick="if(confirm('Reset all your edits?')){localStorage.clear();location.reload();}">Reset</button></header>`;
 h+=`<h2>${esc(n)}</h2><div class="sub">${r.count} mentions · ${r.first} → ${r.last}</div>`;
 h+=`<div class="bar">`+Object.entries(dom).map(([k,v])=>`<i style="width:${100*v/tot}%;background:${CAT[k]||'#555'}" title="${k}:${v}"></i>`).join('')+`</div>`;
 h+=`<h3>Описание</h3><textarea rows="2" onchange="editStr('${esc(n)}','summary',this.value)">${esc(d.summary||'')}</textarea>`;
 h+=`<textarea rows="1" placeholder="как знакомы" onchange="editStr('${esc(n)}','how_known',this.value)">${esc(d.how_known||'')}</textarea>`;
 h+=`<textarea rows="2" placeholder="отношения" onchange="editStr('${esc(n)}','relationship',this.value)">${esc(d.relationship||'')}</textarea>`;
 h+=`<h3>Факты</h3><div id="kf">${factList(n,'key_facts')}</div>`;
 h+=`<h3>Интересы</h3><div>${factList(n,'interests')}</div>`;
 h+=`<h3>Заметные моменты</h3><div>${factList(n,'notable_moments')}</div>`;
 const idxs=D.byPerson[n]||[];
 h+=`<h3>Все события (${idxs.length}) — клик «messages» для источника</h3>`;
 h+=`<div>`+idxs.map(i=>evRow(i)).join('')+`</div>`;
 el.innerHTML=h;el.scrollTop=0;}

function exportAll(){
 // corrected dossiers (base merged with edits) + event edits
 const cd={};names.forEach(n=>{if(D.doss[n]||ED.doss[n])cd[n]=dget(n);});
 dl('corrected_dossiers.json',cd); dl('event_edits.json',ED.ev);
}
function dl(name,obj){const b=new Blob([JSON.stringify(obj,null,2)],{type:'application/json'});const a=document.createElement('a');a.href=URL.createObjectURL(b);a.download=name;a.click();}
L();
</script></body></html>"""


if __name__ == "__main__":
    main()
