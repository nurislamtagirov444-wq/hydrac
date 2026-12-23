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
