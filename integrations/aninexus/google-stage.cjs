"use strict";

/**
 * Z7: staging bridge for the user's existing ALLAI-CHAT / AniNexus app.
 * Uses ONLY the app's exposed getState and broadcastPrompt functions.
 * No token, DOM scraping, provider API, auto-login, account rotation, or submit.
 * Call from the trusted app renderer with window.allai. Tests inject fake API.
 */
const MODEL = "gemini-4-neon";
const LEVELS = new Set(["high", "xhigh"]);
const PROVIDERS = new Set(["gemini", "aistudio"]);
const MAX_TASKS = 32;
const MAX_PROMPT_BYTES = 16384;
function assert(ok, message) { if (!ok) throw new Error(message); }
function id(v) { return typeof v === "string" && /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$/.test(v); }
function bytes(v) { return new TextEncoder().encode(v).length; }
function own(obj, key) { return Object.prototype.hasOwnProperty.call(obj, key); }

function discoverGoogleTabs(state) {
  assert(state && Array.isArray(state.tabs), "invalid app state");
  const seen = new Set();
  const out = [];
  for (const t of state.tabs) {
    assert(t && id(t.id) && !seen.has(t.id), "invalid or duplicate tab");
    seen.add(t.id);
    if (PROVIDERS.has(t.providerId)) {
      // Deliberately omit labels, partitions, URLs and account information.
      out.push({tabId: t.id, provider: t.providerId,
                account_entitlement_verified: false, model_verified: false, effort_verified: false});
    }
  }
  return out;
}

function prepareGoogleStage(state, assignments) {
  assert(Array.isArray(assignments) && assignments.length > 0 && assignments.length <= MAX_TASKS,
    "explicit bounded assignment list required");
  const tabs = new Map(discoverGoogleTabs(state).map(t => [t.tabId, t.provider]));
  const tabIds = new Set(), requestIds = new Set();
  const groups = new Map();
  for (const a of assignments) {
    assert(a && typeof a === "object" && ["requestId","tabId","provider","model","effort","prompt"].every(k => own(a,k)),
      "missing assignment fields");
    assert(Object.keys(a).length === 6 && Object.keys(a).every(k => ["requestId","tabId","provider","model","effort","prompt"].includes(k)),
      "unknown assignment fields");
    assert(id(a.requestId) && id(a.tabId), "invalid request or tab identifier");
    assert(!requestIds.has(a.requestId) && !tabIds.has(a.tabId), "duplicate request or target");
    requestIds.add(a.requestId); tabIds.add(a.tabId);
    assert(PROVIDERS.has(a.provider) && tabs.get(a.tabId) === a.provider, "explicit Google tab missing or changed");
    assert(a.model === MODEL && LEVELS.has(a.effort), "unsupported exact requested Neon model/effort");
    assert(typeof a.prompt === "string" && a.prompt.trim() && bytes(a.prompt) <= MAX_PROMPT_BYTES, "invalid prompt");
    // All tasks are explicitly assigned. Group identical text only to save UI
    // calls, never infer target from a display label or pick another account.
    let g = groups.get(a.prompt);
    if (!g) { g = {prompt:a.prompt, tasks:[]}; groups.set(a.prompt,g); }
    g.tasks.push({requestId:a.requestId,tabId:a.tabId,provider:a.provider,
                  requested_model:a.model,requested_effort:a.effort});
  }
  return Array.from(groups.values());
}

function summary(t, state, submitted = null) {
  return {...t, state, submission_requested:false, submitted_observed:submitted,
    account_entitlement_verified:false, runtime_model_verified:false, applied_effort_verified:false};
}

async function stageGoogleBatch(api, assignments, {stageOnlyAuthorized = false, reserveGroup} = {}) {
  assert(stageOnlyAuthorized === true, "explicit staging authorization required");
  assert(typeof reserveGroup === "function", "durable coordinator reservation required");
  assert(api && typeof api.getState === "function" && typeof api.broadcastPrompt === "function",
    "documented app bridge unavailable");
  const plan = prepareGoogleStage(await api.getState(), assignments); // all-or-nothing validation before calls
  const results = [];
  let stopped = false;
  for (const group of plan) {
    if (stopped) { results.push(...group.tasks.map(t => summary(t,"not_attempted"))); continue; }
    // Read back current app routes before each group; changed tab means stop,
    // not replacement. This does not claim the account or provider model.
    let current;
    try { current = new Map(discoverGoogleTabs(await api.getState()).map(t => [t.tabId,t.provider])); }
    catch (_) { stopped=true; results.push(...group.tasks.map(t=>summary(t,"state_unavailable"))); continue; }
    if (group.tasks.some(t => current.get(t.tabId)!==t.provider)) {
      stopped=true; results.push(...group.tasks.map(t=>summary(t,"route_changed"))); continue;
    }
    const ids = group.tasks.map(t => t.tabId);
    // Host must persistently reserve every request ID before returning true.
    // A duplicate, failed or unknown reservation must never trigger stage.
    let reserved=false;
    try { reserved=await reserveGroup(group.tasks.map(t=>({...t}))) === true; } catch (_) { reserved=false; }
    if (!reserved) { stopped=true; results.push(...group.tasks.map(t=>summary(t,"reservation_refused"))); continue; }
    let response;
    try {
      // ALLAI-CHAT explicitly documents submit=false as insert-only.
      // newChat=true uses fresh conversations, preserving old chat history.
      response = await api.broadcastPrompt(group.prompt, false, ids, true);
    } catch (_) {
      stopped=true; results.push(...group.tasks.map(t=>summary(t,"staging_unknown"))); continue;
    }
    if (!Array.isArray(response) || response.length!==ids.length ||
        response.some(x => !x || !ids.includes(x.tabId)) ||
        new Set(response.map(x=>x.tabId)).size!==ids.length) {
      stopped=true; results.push(...group.tasks.map(t=>summary(t,"staging_unknown"))); continue;
    }
    const byId = new Map(response.map(x=>[x.tabId,x]));
    for (const t of group.tasks) {
      const row = byId.get(t.tabId);
      if (row.submitted === true) { stopped=true; results.push(summary(t,"unexpected_submission",true)); }
      else if (row.ok === true) { results.push(summary(t,"inserted_review_required",row.submitted===false?false:null)); }
      else { stopped=true; results.push(summary(t,"staging_failed_no_retry",row.submitted===false?false:null)); }
    }
  }
  return {mode:"insert_only", results, stopped, provider_calls_verified:0,
          note:"Insertion is not provider execution. Check signed-in entitlement and visible High/XHigh before submitting."};
}

module.exports={discoverGoogleTabs,prepareGoogleStage,stageGoogleBatch};
