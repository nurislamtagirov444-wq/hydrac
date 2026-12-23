"use strict";
const test=require("node:test");
const assert=require("node:assert/strict");
const hq=require("../hq/app.js");
const source=require("../hq/data.js");
const clone=x=>JSON.parse(JSON.stringify(x));
const draft=()=>({id:"test-draft-1",task:12,command:"Review <script>literal text</script>",priority:"high",created_at:"2026-12-23T18:25:03Z"});
test("exact public snapshot preserves queue and source",()=>{
  const s=hq.snapshot(source);
  assert.equal(s.source.revision,"ca48e01bde7a85ceb78754b1f2becb12a42721cd");
  assert.equal(s.journal.tasks.length,17);
  assert.equal(s.journal.next_unreported,12);
  assert.deepEqual(hq.counts(s.journal.tasks),{reported:11,active:1,queued:5,total:17});
});
test("reject nonconsecutive queue, false report, later active",()=>{
  for(const mutate of [s=>s.journal.tasks[0].number=2,s=>s.journal.tasks[12].implementation="in_progress",s=>s.journal.tasks[12].reported=true,s=>s.journal.schema=true]){
    const s=clone(source);mutate(s);assert.throws(()=>hq.snapshot(s));
  }
});
test("exact source and allowed evidence, no external or protocol URL",()=>{
  for(const link of ["javascript:alert(1)","https://evil.invalid/x","https://github.com/nurislamtagirov444-wq/hydrac/../private","https://github.com/nurislamtagirov444-wq/hydrac/blob/%2e%2e/x","https://github.com/nurislamtagirov444-wq/hydrac.evil.invalid/x"]){
    const s=clone(source);s.journal.tasks[0].evidence=[link];assert.throws(()=>hq.snapshot(s));
  }
  const s=clone(source);s.source.revision="bad";assert.throws(()=>hq.snapshot(s));
});
test("filter statuses and text search separate reports from acceptance",()=>{
  const t=hq.snapshot(source).journal.tasks;
  assert.equal(hq.filterTasks(t,"active","")[0].number,12);
  assert.equal(hq.filterTasks(t,"queued","inter-dot")[0].number,13);
  assert.equal(hq.filterTasks(t,"not_accepted","")[0].number,1);
  assert.equal(hq.filterTasks(t,"reported","").length,11);
});
test("roster has planned slots only, no runtime claim",()=>{
  const r=hq.roster();assert.equal(r.length,17);assert.equal(new Set(r.map(x=>x.id)).size,17);assert.ok(r.every(x=>x.state.includes("не подтверждён")));
});
test("draft remains literal local command; rejects secrets, size, malformed fields",()=>{
  const d=draft();assert.deepEqual(hq.draft(d),d);
  for(const command of ["token=abc123","Bearer abcdefghijklmnop","x".repeat(1801),"x\u202eabc"]){
    assert.throws(()=>hq.draft({...d,command}));
  }
  assert.throws(()=>hq.draft({...d,task:true}));assert.throws(()=>hq.draft({...d,priority:"urgent"}));
});
test("import dispatches only two strict local data types, no unknown schema",()=>{
  assert.equal(hq.parseImport(JSON.stringify(source)).kind,"snapshot");
  const payload={schema:hq.DRAFTS,drafts:[draft()]};
  assert.deepEqual(hq.parseImport(JSON.stringify(payload)),{kind:"drafts",value:[draft()]});
  assert.throws(()=>hq.parseImport(JSON.stringify({...payload,drafts:[draft(),draft()]})));
  assert.throws(()=>hq.parseImport("x".repeat(262145)));assert.throws(()=>hq.parseImport('{"schema":"execute"}'));
});
test("reject forged source revision array and invalid timestamp",()=>{
  const s=clone(source);s.source.revision=[source.source.revision];assert.throws(()=>hq.snapshot(s));
  const other=clone(source);other.source.observed_at="2026-02-31T12:00:00Z";assert.throws(()=>hq.snapshot(other));
});

test("draft creation and import validation allow only current active task",()=>{
  const j=hq.snapshot(source).journal;
  assert.deepEqual(hq.activeDraft(draft(),j),draft());
  assert.throws(()=>hq.activeDraft({...draft(),task:13},j));
  assert.throws(()=>hq.activeDraft({...draft(),task:11},j));
  const next=clone(source);next.journal.tasks[11].implementation="queued";
  assert.throws(()=>hq.activeDraft(draft(),hq.snapshot(next).journal));
});
test("duplicate keys rejected at every depth, including escape aliases",()=>{
  for(const raw of ['{"schema":"x","schema":"y"}','{"x":{"a":1,"\\u0061":2}}','[{"a":1,"a":2}]']){
    assert.throws(()=>hq.strictJSON(raw));
  }
  assert.deepEqual(hq.strictJSON('{"a":"escaped \\" quote","b":[true,null,-2.5]}'),{a:'escaped " quote',b:[true,null,-2.5]});
  assert.throws(()=>hq.strictJSON("[".repeat(34)+"0"+"]".repeat(34)));
});

test("report acceptance coherence matches canonical CLI journal",()=>{
  for(const [index,acceptance] of [[11,"accepted"],[0,"pending"]]){
    const s=clone(source);s.journal.tasks[index].acceptance=acceptance;
    assert.throws(()=>hq.snapshot(s),/приёмка/);
  }
  const s=clone(source);s.journal.tasks[0].acceptance="not_verified";
  assert.equal(hq.snapshot(s).journal.tasks[0].acceptance,"not_verified");
});
test("structured CLI command cannot be rebound across revision or unsafe scope",()=>{
  const j=hq.snapshot(source).journal,revision=source.source.revision;
  const cli={schema:"ssfx.hq.command.v1",mode:"draft",dispatch:false,recipient:"D1-01",task:12,
    repository:"nurislamtagirov444-wq/hydrac",base_sha:revision,scope:["hq/app.js"],
    goal:"Inspect",constraints:["No send"],acceptance:["Review"],deliverable:"Report",spec_rev:"a".repeat(64)};
  const wrap=c=>({...draft(),command:JSON.stringify(c)});
  assert.equal(hq.activeDraft(wrap(cli),j,revision).task,12);
  const old=wrap({...cli,base_sha:"b".repeat(40)});
  assert.equal(hq.activeDraft(old,j).task,12); // older import can remain visibly inert
  assert.throws(()=>hq.activeDraft(old,j,revision),/base_sha/);
  // Actual HQ CLI draft scope is relay path_ok (ASCII segments).
  // Portable Unicode references in task_protocol are a separate contract.
  assert.throws(()=>hq.activeDraft(wrap({...cli,scope:["Документы/файл 1.md"]}),j,revision),/ASCII/);
  for(const bad of [{dispatch:true},{scope:["../escape"]},{scope:[".env"]},{scope:["hq","hq/app.js"]},{recipient:"D4-01"},{repository:"other/repo"}]){
    assert.throws(()=>hq.activeDraft(wrap({...cli,...bad}),j,revision));
  }
});


// Execute the actual browser entry point in a deterministic minimal DOM with
// controlled public fetch responses and fake timers. No network or credentials.
const vm=require("node:vm");
const fs=require("node:fs");
const appSource=fs.readFileSync(require.resolve("../hq/app.js"),"utf8");
const PROJECT="nurislamtagirov444-wq/hydrac";
const NEW_SHA="b".repeat(40);
const NEW_DATE="2026-12-23T21:08:23Z";
const COMMIT_URL="https://api.github.com/repos/"+PROJECT+"/commits/ssfx-current";
const JOURNAL_URL="https://raw.githubusercontent.com/"+PROJECT+"/"+NEW_SHA+"/coordination/task-journal.json";

class TinyElement {
  constructor(){this.textContent="";this.disabled=false;this.hidden=false;this.value="";this.attrs=new Map();this.children=[];this.handlers=new Map();}
  setAttribute(k,v){this.attrs.set(k,String(v));}
  getAttribute(k){return this.attrs.get(k)??null;}
  removeAttribute(k){this.attrs.delete(k);}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.children=nodes;}
  addEventListener(type,fn){if(!this.handlers.has(type))this.handlers.set(type,[]);this.handlers.get(type).push(fn);}
  // click() mimics a user; fire() allows us to test the handler reentrancy gate.
  click(){if(!this.disabled)this.fire("click");}
  fire(type){for(const fn of this.handlers.get(type)||[])fn({preventDefault(){},target:this});}
  focus(){}
}
const nextTick=()=>new Promise(resolve=>setImmediate(resolve));

function browserHarness({online=true}={}){
  const elements=new Map([
    "refresh-btn","owner-refresh","source-label","source-revision","source-time",
    "offline-badge","notification","owner-notification","summary-grid",
    "owner-view","technical-view","owner-content","owner-source-label","owner-current-label","import-file"
  ].map(id=>[id,new TinyElement()]));
  const calls=[],timers=new Map();
  let tick=0;
  const context=vm.createContext({
    document:{getElementById:id=>elements.get(id)||null,createElement:()=>new TinyElement()},
    navigator:{onLine:online},
    localStorage:{getItem:()=>null,setItem(){}},
    TextEncoder,TextDecoder,AbortController,
    addEventListener(){},
    setTimeout(fn,delay){
      const id=++tick;timers.set(id,{fn,delay});
      if(delay<1000)queueMicrotask(()=>{if(timers.delete(id))fn();});
      return id;
    },
    clearTimeout(id){timers.delete(id);},
    fetch(url,options){
      return new Promise((resolve,reject)=>{
        calls.push({url,options,resolve,reject});
        options.signal?.addEventListener("abort",()=>reject(new Error("synthetic transport abort")),{once:true});
      });
    }
  });
  vm.runInContext("globalThis.HQ_DATA="+JSON.stringify(source)+";\n"+appSource,context,{filename:"hq/app.js"});
  return {
    node:id=>elements.get(id),calls,timers,
    respond(index,object,status=200){
      const bytes=new TextEncoder().encode(JSON.stringify(object));
      let sent=false;
      calls[index].resolve({ok:status>=200&&status<300,status,body:{
        getReader(){return {async read(){if(sent)return {done:true};sent=true;return {done:false,value:bytes};},async cancel(){}};}
      }});
    },
    reject(index,reason){calls[index].reject(new Error(reason));},
    timeout(){
      const entries=[...timers].filter(([,t])=>t.delay>=1000);
      assert.equal(entries.length,1,"refresh should have one bounded timeout");
      const [id,t]=entries[0];
      assert.ok(t.delay<=10000,"refresh cannot remain pending indefinitely");
      timers.delete(id);t.fn();
    }
  };
}
function assertRefreshControls(h,busy){
  for(const id of ["refresh-btn","owner-refresh"]){
    const button=h.node(id);
    assert.equal(button.disabled,busy,id+" disabled state must follow shared refresh operation");
    if(busy)assert.equal(button.getAttribute("aria-busy"),"true",id+" must disclose busy state");
    else assert.notEqual(button.getAttribute("aria-busy"),"true",id+" must stop showing busy");
  }
}
function assertPublicGet(call,url){
  assert.equal(call.url,url);
  assert.equal(call.options.credentials,"omit");
  assert.equal(call.options.cache,"no-store");
  assert.equal(call.options.redirect,"error");
  assert.equal(call.options.referrerPolicy,"no-referrer");
  assert.equal(call.options.method??"GET","GET");
  assert.equal(call.options.body,undefined);
}
function reportingJournal(){
  const journal=clone(source.journal);
  for(const task of journal.tasks.slice(11)){
    task.reported=true;task.implementation="tested";task.acceptance="partial";
  }
  if(Object.hasOwn(journal,"next_unreported"))journal.next_unreported=null;
  return journal;
}
async function completePublicRefresh(h,offset=0){
  h.respond(offset,{sha:NEW_SHA,commit:{committer:{date:NEW_DATE}}});
  await nextTick();
  assert.equal(h.calls.length,offset+2,"exact-revision journal request missing or duplicated");
  assertPublicGet(h.calls[offset+1],JOURNAL_URL);
  h.respond(offset+1,reportingJournal());
  await nextTick();
}

test("online initial load makes one shared exact-revision fetch then shows current snapshot",async()=>{
  const h=browserHarness();
  await nextTick();
  assert.equal(h.calls.length,1,"online reload must start public refresh without a manual click");
  assertPublicGet(h.calls[0],COMMIT_URL);
  assertRefreshControls(h,true);
  // A synthetic dispatch bypasses disabled buttons; the handler must still coalesce.
  h.node("owner-refresh").fire("click");h.node("refresh-btn").fire("click");
  await nextTick();assert.equal(h.calls.length,1,"concurrent clicks started duplicate public refresh");
  await completePublicRefresh(h);
  assert.equal(h.node("source-revision").textContent,NEW_SHA);
  assert.match(h.node("source-label").textContent,/Публичный снимок GitHub/);
  assert.match(h.node("owner-source-label").textContent,/17\/17/);
  assert.match(h.node("owner-notification").textContent,/Получен публичный снимок/);
  assertRefreshControls(h,false);
  assert.equal(h.timers.size,0,"completed refresh left a live timer");
  // A reload starts independently, but does not loop/retry after success.
  const second=browserHarness();await nextTick();
  assert.equal(second.calls.length,1,"normal second page load failed to refresh");
  await completePublicRefresh(second);
  assert.equal(second.node("source-revision").textContent,NEW_SHA);
  await nextTick();assert.equal(second.calls.length,2);
});
test("offline initial render keeps the explicitly labeled bundled snapshot without requests",async()=>{
  const h=browserHarness({online:false});
  await nextTick();
  assert.equal(h.calls.length,0);
  assert.equal(h.node("source-revision").textContent,source.source.revision);
  assert.match(h.node("source-label").textContent,/Встроенный публичный снимок/);
  assert.match(h.node("offline-badge").textContent,/Офлайн/);
});
test("failed refresh keeps last good snapshot, clears shared busy, categorizes safely, never auto-retries",async()=>{
  const h=browserHarness();await nextTick();
  assert.equal(h.calls.length,1,"online startup did not initiate one refresh");
  await completePublicRefresh(h);
  assert.equal(h.node("source-revision").textContent,NEW_SHA);
  h.node("owner-refresh").click();
  assert.equal(h.calls.length,3,"owner manual refresh did not use shared operation");
  assertRefreshControls(h,true);
  h.node("refresh-btn").fire("click");
  assert.equal(h.calls.length,3,"technical handler bypassed shared operation");
  h.reject(2,"synthetic-private-secret-must-not-leak");
  await nextTick();
  assert.equal(h.node("source-revision").textContent,NEW_SHA,"failure discarded the last good revision");
  assert.match(h.node("source-label").textContent,/Публичный снимок GitHub/);
  const message=h.node("owner-notification").textContent;
  assert.match(message,/Обновление не удалось/);
  assert.match(message,/сет|соединен|соединён|network/i,"safe network failure category absent");
  assert.doesNotMatch(message,/synthetic-private-secret/);
  assert.equal(message,h.node("notification").textContent,"owner and technical statuses diverged");
  assertRefreshControls(h,false);
  await nextTick();assert.equal(h.calls.length,3,"refresh failure initiated an automatic retry");
  assert.equal(h.timers.size,0);
});
test("bounded startup timeout releases both refresh controls without replacing fallback",async()=>{
  const h=browserHarness();await nextTick();
  assert.equal(h.calls.length,1,"online startup did not initiate one refresh");
  assertRefreshControls(h,true);
  h.timeout();
  await nextTick();
  assert.equal(h.node("source-revision").textContent,source.source.revision);
  const message=h.node("notification").textContent;
  assert.match(message,/Обновление не удалось/);
  assert.match(message,/тайм|врем|timeout/i,"safe timeout category absent");
  assert.doesNotMatch(message,/synthetic transport abort/);
  assertRefreshControls(h,false);
  assert.equal(h.calls.length,1,"timeout initiated an automatic retry");
  assert.equal(h.timers.size,0);
});

test("strict JSON rejects nonfinite numeric overflow even in ignored metadata",()=>{
  for(const raw of ['{"value":1e999}','[0,-1E999]','{"ignored":{"numbers":[1e309]}}']){
    assert.throws(()=>hq.strictJSON(raw),undefined,"overflow must be rejected at the decoder boundary");
  }
  const ordinary=JSON.stringify(source).replace('"journal":{','"journal":{"scope":{"ignored":1e999},');
  assert.throws(()=>hq.parseImport(ordinary),undefined,"snapshot import must reject even ignored overflow");
  assert.deepEqual(hq.strictJSON('{"finite":1e308,"negative":-1e308,"zero":0}'),{finite:1e308,negative:-1e308,zero:0});
});


test("successful local snapshot import during startup refresh wins until an explicit new refresh",async()=>{
  const h=browserHarness();await nextTick();
  assert.equal(h.calls.length,1,"online startup did not initiate one refresh");
  h.respond(0,{sha:NEW_SHA,commit:{committer:{date:NEW_DATE}}});
  await nextTick();assert.equal(h.calls.length,2,"journal fetch should be pending");
  const imported=clone(source);
  const localSha="c".repeat(40);
  imported.source.revision=localSha;
  imported.source.kind="local_import";
  const input=h.node("import-file");
  const raw=JSON.stringify(imported);
  input.files=[{size:new TextEncoder().encode(raw).length,async text(){return raw;}}];
  input.fire("change");
  await nextTick();
  assert.equal(h.node("source-revision").textContent,localSha);
  assert.match(h.node("source-label").textContent,/Локальный импорт/);
  // A stale successful transport response must not erase the import, whether
  // cancellation rejected the request already or the old promise still resolves.
  h.respond(1,reportingJournal());
  await nextTick();
  assert.equal(h.node("source-revision").textContent,localSha,"pending automatic refresh overwrote explicit local import");
  assert.match(h.node("source-label").textContent,/Локальный импорт/);
  assertRefreshControls(h,false);
  assert.equal(h.calls.length,2,"import triggered unexpected public requests");
  h.node("owner-refresh").click();
  assert.equal(h.calls.length,3,"manual refresh after import did not start explicitly");
  await completePublicRefresh(h,2);
  assert.equal(h.node("source-revision").textContent,NEW_SHA);
  assert.match(h.node("source-label").textContent,/Публичный снимок GitHub/);
  assertRefreshControls(h,false);
});


test("selecting a malformed file supersedes startup refresh before file reading completes",async()=>{
  const h=browserHarness();await nextTick();
  assert.equal(h.calls.length,1,"online startup did not initiate one refresh");
  h.respond(0,{sha:NEW_SHA,commit:{committer:{date:NEW_DATE}}});
  await nextTick();assert.equal(h.calls.length,2,"journal fetch should be pending");
  let finishFile;
  const textPending=new Promise(resolve=>{finishFile=resolve;});
  const input=h.node("import-file");
  input.files=[{size:7,text(){return textPending;}}];
  input.fire("change");
  // The pending public response arrives before the asynchronous local file read.
  h.respond(1,reportingJournal());
  await nextTick();
  assert.equal(h.node("source-revision").textContent,source.source.revision,"refresh committed during local import intent");
  finishFile("invalid");
  await nextTick();
  assert.equal(h.node("source-revision").textContent,source.source.revision,"failed import replaced fallback");
  assert.match(h.node("source-label").textContent,/Встроенный публичный снимок/);
  assert.match(h.node("notification").textContent,/JSON|формат/i);
  assertRefreshControls(h,false);
  assert.equal(h.calls.length,2,"invalid local import initiated unexpected requests");
});


test("public freshness watermark survives local import and rejects an older public revision",async()=>{
  const h=browserHarness();await nextTick();
  assert.equal(h.calls.length,1,"online startup did not initiate one refresh");
  await completePublicRefresh(h);
  const local=clone(source);
  const localSha="c".repeat(40);
  local.source.revision=localSha;local.source.kind="local_import";
  const raw=JSON.stringify(local),input=h.node("import-file");
  input.files=[{size:new TextEncoder().encode(raw).length,async text(){return raw;}}];
  input.fire("change");await nextTick();
  assert.equal(h.node("source-revision").textContent,localSha);
  h.node("owner-refresh").click();
  assert.equal(h.calls.length,3);
  const olderSha="a".repeat(40),olderDate="2026-12-23T18:26:03Z";
  h.respond(2,{sha:olderSha,commit:{committer:{date:olderDate}}});
  await nextTick();
  // Either check age before fetching the journal or reject after validating it.
  if(h.calls.length===4){
    assertPublicGet(h.calls[3],"https://raw.githubusercontent.com/"+PROJECT+"/"+olderSha+"/coordination/task-journal.json");
    h.respond(3,reportingJournal());
    await nextTick();
  }else assert.equal(h.calls.length,3);
  assert.equal(h.node("source-revision").textContent,localSha,"local import reset the public freshness watermark");
  assert.match(h.node("source-label").textContent,/Локальный импорт/);
  assertRefreshControls(h,false);
});
