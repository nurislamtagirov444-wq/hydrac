"use strict";
const test=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const api=require("../relay_preview/relay_fixture.js");
const preview=()=>api.fixture();
function text(node){return [node.textContent,...node.children.map(text)].join(" ");}
class Node {
  constructor(tag){this.tagName=tag;this.textContent="";this.className="";this.children=[];this.hidden=false;}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.children=nodes;}
  // Negative guard: all dynamic text must use textContent, never HTML parsing.
  set innerHTML(_){throw new Error("unsafe rendering");}
}
function fakeDocument(){
  const nodes=Object.fromEntries(["relay-summary","relay-cards","relay-source","relay-count","relay-error"].map(id=>[id,new Node("div")]));
  return {nodes,createElement:tag=>new Node(tag),getElementById:id=>nodes[id]};
}
test("fixture maps all five states; held and spent are separate counts",()=>{
  const rows=api.validateSnapshot(preview()).rows;
  assert.deepEqual(api.counts(rows),{total:6,held:3,spent:4,byState:{QUEUED:1,CLAIMED:1,UNKNOWN:1,RELEASED:2,CONFLICT:1}});
  assert.equal(rows[3].reason,"completed");assert.equal(rows[4].reason,"not_executed");
  assert.equal(rows[4].result_review,"none");assert.equal(rows[5].reason,"conflict");
});
test("freshness is relative only to synthetic as_of; no current wall clock",()=>{
  const raw=preview();const rows=api.validateSnapshot(raw).rows;
  assert.equal(rows[0].freshness,"fixture_current");assert.equal(rows[2].freshness,"stale");assert.equal(rows[5].freshness,"unknown");
  raw.rows[0].observed_at="2026-01-01T11:55:00.000Z";
  assert.equal(api.validateSnapshot(raw).rows[0].freshness,"fixture_current");
  raw.rows[0].observed_at="2026-01-01T11:54:59.999Z";
  assert.equal(api.validateSnapshot(raw).rows[0].freshness,"stale");
});
test("invalid identity, timestamps, fields, enum and flags fail closed",()=>{
  const mutations=[
    r=>r.mode="live",r=>r.source_revision="0".repeat(40),r=>r.extra=1,r=>r.rows.push(r.rows[0]),
    r=>r.rows[0].task_ref="x",r=>r.rows[0].recipient_alias="user@example.invalid",
    r=>r.rows[0].approval_id="SYNTHETIC_SECRET",r=>r.rows[0].revision=0,
    r=>r.rows[0].revision=Infinity,r=>r.rows[0].state="WORKING",r=>r.rows[0].state=["QUEUED"],
    r=>r.rows[0].held=true,r=>r.rows[1].spent=true,r=>r.rows[2].facts_present=["C","C"],
    r=>r.rows[2].facts_present=["E","C"],r=>r.rows[3].facts_present=["C"],
    r=>r.rows[5].facts_present=["C","E"],r=>r.rows[0].facts_present=["L"],
    r=>r.rows[0].result_review="accepted",r=>r.rows[2].result_review=["reported"],
    r=>r.rows[0].observed_at="2026-01-01T12:00:00.001Z",
    r=>r.rows[0].observed_at="2026-02-31T12:00:00.000Z",
    r=>delete r.rows[0],r=>{r.rows[2].facts_present=new Array(1);}
  ];
  for(const mutation of mutations){const raw=preview();mutation(raw);assert.throws(()=>api.validateSnapshot(raw),/Некорректный учебный снимок/);}
});
test("filtering doesn't change totals, returned rows or source",()=>{
  const raw=preview(),before=JSON.stringify(raw),rows=api.validateSnapshot(raw).rows;
  assert.deepEqual(api.filterRows(rows,"all",true).map(r=>r.task_ref),["F-002","F-003","F-006"]);
  assert.deepEqual(api.filterRows(rows,"RELEASED",true),[]);
  assert.equal(api.filterRows(rows,"RELEASED").length,2);assert.equal(api.counts(rows).total,6);
  assert.throws(()=>api.filterRows(rows,"WORKING"));assert.throws(()=>api.filterRows(rows,["QUEUED"]));
  assert.equal(JSON.stringify(raw),before);
});
test("render shows fixture-only state, separate facts, freshness, and filtered counts",()=>{
  const d=fakeDocument(),raw=preview();assert.equal(api.render(d,raw),true);
  assert.equal(d.nodes["relay-cards"].children.length,6);
  const cards=text(d.nodes["relay-cards"]);
  assert.match(cards,/Исход неизвестен/);assert.match(cards,/Не повторять/);assert.match(cards,/Противоречие/);
  assert.match(cards,/N \+ L/);assert.match(cards,/Устарел учебный срез/);
  assert.match(cards,/Доставка уведомления Не подтверждена/);assert.match(cards,/Живой запуск Не подтверждён/);
  assert.equal(d.nodes["relay-count"].textContent,"Показано 6 из 6");
  assert.equal(text(d.nodes["relay-summary"]).includes("Попыток потрачено"),true);
  assert.equal(api.render(d,raw,"RELEASED",true),true);
  assert.match(text(d.nodes["relay-cards"]),/Нет задач по фильтру/);
  assert.equal(d.nodes["relay-count"].textContent,"Показано 0 из 6");
  assert.equal(d.nodes["relay-summary"].children.length,8);
});
test("invalid projection clears previous DOM and hides raw fields",()=>{
  const d=fakeDocument(),raw=preview();
  assert.ok(api.render(d,raw));raw.rows[0].digest="SYNTHETIC_SENTINEL";
  assert.equal(api.render(d,raw),false);
  assert.equal(d.nodes["relay-cards"].children.length,0);
  assert.equal(d.nodes["relay-summary"].children.length,0);
  assert.equal(d.nodes["relay-error"].hidden,false);
  assert.doesNotMatch(Object.values(d.nodes).map(text).join(" "),/SYNTHETIC_SENTINEL|F-001/);
  assert.ok(api.render(d,preview()));assert.equal(d.nodes["relay-error"].hidden,true);
});
test("static accessibility structure and no external or dispatch controls",()=>{
  const read=name=>fs.readFileSync(path.join(__dirname,"..","relay_preview",name),"utf8");
  const html=read("relay_fixture.html"),css=read("relay_fixture.css"),js=read("relay_fixture.js");
  assert.match(html,/<html lang="ru">/);assert.match(html,/name="viewport"/);
  assert.match(html,/href="#relay-main"/);assert.match(html,/label for="relay-state"/);
  assert.match(html,/label[^>]*for="relay-held"/);assert.match(html,/role="status" aria-live="polite"/);
  assert.match(html,/role="alert"/);assert.match(html,/connect-src 'none'/);
  assert.match(html,/Только вымышленные локальные фикстуры/);
  assert.doesNotMatch(html,/<(?:form|iframe)\b|(?:href|src)="https?:/i);
  assert.equal((html.match(/<button\b/gi)||[]).length,1);
  assert.match(html,/<button\b[^>]*type="button"[^>]*id="relay-reset"[^>]*>/i);
  assert.match(css,/:focus-visible/);assert.match(css,/minmax\(min\(100%/);
  assert.doesNotMatch(js,/\b(?:fetch|XMLHttpRequest|WebSocket|localStorage|sessionStorage|sendBeacon|serviceWorker|clipboard)\b|\.innerHTML\b/);
});
test("review filter combines with state and held; reset clears only local controls",()=>{
  const rows=api.validateSnapshot(preview()).rows;
  assert.deepEqual(api.filterRows(rows,"all",false,"accepted").map(r=>r.task_ref),["F-004"]);
  assert.deepEqual(api.filterRows(rows,"all",true,"reported").map(r=>r.task_ref),["F-003"]);
  assert.deepEqual(api.filterRows(rows,"RELEASED",true,"accepted"),[]);
  assert.throws(()=>api.filterRows(rows,"all",false,"live"));
  assert.throws(()=>api.filterRows(rows,"all",false,["accepted"]));
  const d=fakeDocument();
  assert.equal(api.render(d,preview(),"all",false,"rejected"),true);
  assert.equal(d.nodes["relay-count"].textContent,"Показано 1 из 6");
  assert.match(text(d.nodes["relay-cards"]),/F-006/);
  assert.equal(d.nodes["relay-summary"].children.length,8);
  const state={value:"UNKNOWN"},held={checked:true},review={value:"reported"};
  let refreshes=0;
  api.resetFilters(state,held,review,()=>{refreshes++;assert.equal(state.value,"all");
    assert.equal(held.checked,false);assert.equal(review.value,"all");});
  assert.equal(refreshes,1);
  const html=fs.readFileSync(path.join(__dirname,"..","relay_preview","relay_fixture.html"),"utf8");
  assert.match(html,/label for="relay-review"/);assert.match(html,/select id="relay-review"/);
  assert.match(html,/<option value="accepted">/);assert.match(html,/id="relay-reset"/);
});
test("notification delivery and live execution remain separate unconfirmed facts on every card",()=>{
  const d=fakeDocument();assert.equal(api.render(d,preview()),true);
  assert.equal(d.nodes["relay-cards"].children.length,6);
  for(const card of d.nodes["relay-cards"].children){
    const dl=card.children.find(c=>c.tagName==="dl");
    assert.ok(dl);
    const pairs={};
    for(let i=0;i<dl.children.length;i+=2){
      assert.equal(dl.children[i].tagName,"dt");assert.equal(dl.children[i+1].tagName,"dd");
      pairs[dl.children[i].textContent]=dl.children[i+1].textContent;
    }
    assert.equal(pairs["Доставка уведомления"],"Не подтверждена");
    assert.equal(pairs["Живой запуск"],"Не подтверждён");
    assert.equal(Object.hasOwn(pairs,"Доставка / живой запуск"),false);
  }
  assert.match(text(d.nodes["relay-cards"]),/Проверяющий принял \(фикстура\)/);
});
test("narrow summary has compact two columns and every state badge has distinct color plus text",()=>{
  const read=name=>fs.readFileSync(path.join(__dirname,"..","relay_preview",name),"utf8");
  const css=read("relay_fixture.css");
  assert.match(css,/@media\s*\(max-width:\s*600px\)\s*\{\s*#relay-summary\s*\{[^}]*grid-template-columns:\s*repeat\(2,\s*minmax\(0,\s*1fr\)\)/);
  const colors=[];
  for(const state of ["QUEUED","CLAIMED","UNKNOWN","RELEASED","CONFLICT"]){
    const match=css.match(new RegExp("\\.badge\\."+state+"\\s*\\{[^}]*color:\\s*([^;}]+)"));
    assert.ok(match,"missing badge color for "+state);colors.push(match[1].trim());
  }
  assert.equal(new Set(colors).size,5);
  const d=fakeDocument();assert.ok(api.render(d,preview()));
  for(const card of d.nodes["relay-cards"].children){
    const badge=card.children.find(n=>n.className.startsWith("badge "));
    assert.ok(badge&&badge.textContent.length>0);
  }
});
