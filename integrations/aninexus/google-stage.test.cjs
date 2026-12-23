"use strict";
const {test}=require("node:test");
const assert=require("node:assert/strict");
const {discoverGoogleTabs,prepareGoogleStage,stageGoogleBatch}=require("./google-stage.cjs");
const state={tabs:[{id:"g1",providerId:"gemini",label:"private",partition:"secret-local"},{id:"s1",providerId:"aistudio"},{id:"c1",providerId:"chatgpt"}]};
const job=(id,tab,provider,prompt="fixture")=>({requestId:id,tabId:tab,provider,model:"gemini-4-neon",effort:"high",prompt});
const reserveAll=async()=>true; // in-memory fixture only; real host uses durable queue
const goodApi=(calls)=>({getState:async()=>state,broadcastPrompt:async(...a)=>{calls.push(a);return a[2].map(tabId=>({tabId,ok:true,submitted:false}));}});
test("discovery reveals no account labels or partition",{timeout:2000},()=>{
  const tabs=discoverGoogleTabs(state);assert.equal(tabs.length,2);
  assert(!JSON.stringify(tabs).includes("private")); assert(!JSON.stringify(tabs).includes("secret-local"));
  assert(tabs.every(t=>!t.model_verified&&!t.effort_verified));
});
test("explicit identical prompt group is one insert-only call",async()=>{
  const calls=[];const r=await stageGoogleBatch(goodApi(calls),[job("r1","g1","gemini"),job("r2","s1","aistudio")],{stageOnlyAuthorized:true,reserveGroup:reserveAll});
  assert.deepEqual(calls,[["fixture",false,["g1","s1"],true]]);
  assert(r.results.every(x=>x.state==="inserted_review_required"&&!x.runtime_model_verified&&!x.applied_effort_verified));
  assert.equal(r.provider_calls_verified,0);
});
test("different prompts stay independent",async()=>{
  const calls=[];const r=await stageGoogleBatch(goodApi(calls),[job("r1","g1","gemini","one"),job("r2","s1","aistudio","two")],{stageOnlyAuthorized:true,reserveGroup:reserveAll});
  assert.deepEqual(calls.map(x=>x[2]),[["g1"],["s1"]]); assert.equal(r.results.length,2);
});
test("foreign tab and duplicate target rejected before insertion",async()=>{
  for(const tasks of [[job("r1","c1","gemini")],[job("r1","g1","gemini"),job("r2","g1","gemini")],[{...job("r1","g1","gemini"),effort:"ultra"}]]){
    const calls=[];await assert.rejects(stageGoogleBatch(goodApi(calls),tasks,{stageOnlyAuthorized:true,reserveGroup:reserveAll}));assert.equal(calls.length,0);
  }
});
test("explicit authorization needed",async()=>{
  const calls=[];await assert.rejects(stageGoogleBatch(goodApi(calls),[job("r1","g1","gemini")]));assert.equal(calls.length,0);
});
test("timeout not resent or reassigned; next group remains untouched",async()=>{
  let calls=0; const api={getState:async()=>state,broadcastPrompt:async()=>{calls++;throw Error("timeout");}};
  const r=await stageGoogleBatch(api,[job("r1","g1","gemini","one"),job("r2","s1","aistudio","two")],{stageOnlyAuthorized:true,reserveGroup:reserveAll});
  assert.equal(calls,1);assert.deepEqual(r.results.map(x=>x.state),["staging_unknown","not_attempted"]);
});
test("changed tab prevents insertion, no fallback",async()=>{
  const calls=[];let n=0;const api=goodApi(calls);api.getState=async()=>++n===1?state:{tabs:[{id:"g1",providerId:"chatgpt"}]};
  const r=await stageGoogleBatch(api,[job("r1","g1","gemini")],{stageOnlyAuthorized:true,reserveGroup:reserveAll});
  assert.equal(calls.length,0);assert.equal(r.results[0].state,"route_changed");
});
test("unexpected submitted result prevents additional groups",async()=>{
  let calls=0;const api={getState:async()=>state,broadcastPrompt:async(...a)=>{calls++;return [{tabId:a[2][0],ok:true,submitted:true}]}};
  const r=await stageGoogleBatch(api,[job("r1","g1","gemini","one"),job("r2","s1","aistudio","two")],{stageOnlyAuthorized:true,reserveGroup:reserveAll});
  assert.equal(calls,1);assert.deepEqual(r.results.map(x=>x.state),["unexpected_submission","not_attempted"]);
});
test("unknown result ids fail closed",async()=>{
  const api={getState:async()=>state,broadcastPrompt:async()=>[{tabId:"wrong",ok:true}]};
  const r=await stageGoogleBatch(api,[job("r1","g1","gemini")],{stageOnlyAuthorized:true,reserveGroup:reserveAll});
  assert.equal(r.results[0].state,"staging_unknown");
});
test("request reservation prevents duplicate staging even after unknown outcome",async()=>{
  const seen=new Set();let calls=0;
  const reserveGroup=async(tasks)=>{if(tasks.some(t=>seen.has(t.requestId)))return false;for(const t of tasks)seen.add(t.requestId);return true;};
  const api={getState:async()=>state,broadcastPrompt:async()=>{calls++;throw Error("uncertain");}};
  const tasks=[job("r1","g1","gemini")];
  const a=await stageGoogleBatch(api,tasks,{stageOnlyAuthorized:true,reserveGroup});
  const b=await stageGoogleBatch(api,tasks,{stageOnlyAuthorized:true,reserveGroup});
  assert.equal(a.results[0].state,"staging_unknown");assert.equal(b.results[0].state,"reservation_refused");assert.equal(calls,1);
});
