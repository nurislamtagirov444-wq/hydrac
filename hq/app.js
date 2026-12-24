/* HQ: local public snapshots and drafts. No dispatch, account access or telemetry. */
(function(root){
  "use strict";
  const SNAP="ssfx.hq.snapshot.v1", DRAFTS="ssfx.hq.drafts.v1", KEY="ssfx.hq.local-drafts.v1";
  const REV_KEY="ssfx.hq.local-draft-revisions.v1";
  const MAX_IMPORT=131072, MAX_DRAFTS=50, MAX_COMMAND=1800;
  const OWNER="nurislamtagirov444-wq/hydrac", BRANCH="ssfx-current";
  const IMPL=new Set(["delivered","documented","tested","blocked","cancelled","queued","in_progress"]);
  const ACCEPT=new Set(["not_accepted","report_delivered","partial","fixture_only","pending","accepted","not_verified"]);
  const REPORTED=new Set(["delivered","documented","tested","blocked","cancelled"]);
  const RU={delivered:"Доставлено",documented:"Описано",tested:"Проверено",blocked:"Заблокировано",cancelled:"Отменено",queued:"В очереди",in_progress:"В работе",not_accepted:"Не принято",report_delivered:"Отчёт доставлен",partial:"Частично",fixture_only:"Только фикстуры",pending:"Ожидает",accepted:"Принято",not_verified:"Не проверено"};
  const err=(msg)=>{throw new Error(msg);};
  const plain=(x)=>x!==null&&typeof x==="object"&&!Array.isArray(x)&&Object.getPrototypeOf(x)===Object.prototype;
  const exact=(obj,required,optional=[])=>plain(obj)&&required.every(k=>Object.hasOwn(obj,k))&&Object.keys(obj).every(k=>required.includes(k)||optional.includes(k));
  const size=(x)=>new TextEncoder().encode(x).length;
  function text(x,max){if(typeof x!=="string"||!x.trim()||size(x)>max||/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f\u061c\u200b\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]/u.test(x))err("Недопустимый текст");return x;}
  function stamp(x){if(typeof x!=="string"||!/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{3})?Z$/.test(x)||!Number.isFinite(Date.parse(x)))err("Некорректная дата");const normalized=x.includes(".")?x:x.replace("Z",".000Z");if(new Date(x).toISOString()!==normalized)err("Некорректная дата");return x;}
  function evidence(x){if(typeof x!=="string"||x.length>1024||!/^https:\/\/github\.com\/nurislamtagirov444-wq\/hydrac\/(?:actions\/runs\/[1-9][0-9]*(?:\/job\/[1-9][0-9]*)?|(?:issues|pull)\/[1-9][0-9]*(?:#issuecomment-[1-9][0-9]*)?|commit\/[a-f0-9]{40}|(?:tree|blob)\/[A-Za-z0-9_.-]+(?:\/[A-Za-z0-9_.-]+)*)$/.test(x)||x.split("/").includes("..")||x.split("/").includes("."))err("Ссылка вне публичного проекта");return x;}
  function journal(value){
    if(!exact(value,["schema","tasks"],["scope","rule","separate_projects","next_unreported"])||value.schema!==1||!Array.isArray(value.tasks)||value.tasks.length<1||value.tasks.length>128)err("Некорректный журнал");
    let next=null;
    const tasks=value.tasks.map((t,i)=>{
      if(!exact(t,["number","title","reported","implementation","acceptance","evidence","remaining"])||t.number!==i+1||typeof t.reported!=="boolean"||!IMPL.has(t.implementation)||!ACCEPT.has(t.acceptance)||!Array.isArray(t.evidence)||!t.evidence.length||t.evidence.length>64)err("Некорректная задача");
      if(t.reported!==(t.acceptance!=="pending"))err("Несогласована приёмка и отчёт");
      if(t.reported){if(next!==null||!REPORTED.has(t.implementation))err("Нарушена очередь");}
      else {if(!["queued","in_progress"].includes(t.implementation)||next!==null&&t.implementation!=="queued")err("Нарушена очередь");if(next===null)next=t.number;}
      return {number:t.number,title:text(t.title,256),reported:t.reported,implementation:t.implementation,acceptance:t.acceptance,evidence:t.evidence.map(evidence),remaining:text(t.remaining,2048)};
    });
    if(Object.hasOwn(value,"next_unreported")&&value.next_unreported!==next)err("Несогласованная очередь");
    return {schema:1,tasks,next_unreported:next};
  }
  function snapshot(value){
    if(!exact(value,["schema","source","journal"],["roster","capabilities"])||value.schema!==SNAP||!exact(value.source,["revision","observed_at","kind"])||typeof value.source.revision!=="string"||!/^([a-f0-9]{40})$/.test(value.source.revision)||!["public_repository","local_import"].includes(value.source.kind))err("Некорректный снимок");
    return {schema:SNAP,source:{revision:value.source.revision,observed_at:stamp(value.source.observed_at),kind:value.source.kind},journal:journal(value.journal)};
  }
  function structuredCommand(command,task,revision){
    if(!command.trimStart().startsWith("{"))return null;
    const c=strictJSON(command);
    if(!exact(c,["schema","mode","dispatch","recipient","task","repository","base_sha","scope","goal","constraints","acceptance","deliverable","spec_rev"])||c.schema!=="ssfx.hq.command.v1"||c.mode!=="draft"||c.dispatch!==false||c.task!==task||c.repository!==OWNER||typeof c.base_sha!=="string"||!/^[a-f0-9]{40}$/.test(c.base_sha)||typeof c.spec_rev!=="string"||!/^[a-f0-9]{64}$/.test(c.spec_rev)||!["D1","D2","D3",...roster().map(x=>x.id)].includes(c.recipient))err("Некорректная структура черновика CLI");
    if(revision!==undefined&&c.base_sha!==revision)err("Устаревший base_sha; создайте новый черновик для текущей ревизии");
    if(!Array.isArray(c.scope)||c.scope.length<1||c.scope.length>16)err("Некорректная область");
    // CLI hq_cli.clean_path calls coordination.path_ok (ASCII SEG), not the
    // broader portable_repo_path used for immutable task-protocol references.
    // Preserve the actual CLI/relay draft-scope contract, without widening it.
    const paths=c.scope.map(p=>{if(typeof p!=="string"||p.length>240||p.split("/").some(s=>!/[a-zA-Z0-9_.-]/.test(s)||!/^[a-zA-Z0-9_.-]{1,100}$/.test(s)||[".","..",".git"].includes(s.toLowerCase())||/[.]$/.test(s)||/^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)/i.test(s))||/(?:^|\/)(?:\.[^/]*(?:env|ssh)|credentials?|secrets?|tokens?|private[-_]keys?)(?:[/._-]|$)/i.test(p))err("Некорректная область CLI: путь должен соответствовать ASCII-правилам relay");return p.toLowerCase();});
    if(new Set(paths).size!==paths.length||paths.some((p,i)=>paths.slice(i+1).some(q=>p.startsWith(q+"/")||q.startsWith(p+"/"))))err("Пересечение области");
    for(const rows of [c.constraints,c.acceptance]){if(!Array.isArray(rows)||rows.length<1||rows.length>16||new Set(rows).size!==rows.length)err("Некорректные требования");rows.forEach(x=>text(x,512));}
    text(c.goal,4096);text(c.deliverable,1024);return c;
  }
  function draft(x){
    if(!exact(x,["id","task","command","priority","created_at"])||typeof x.id!=="string"||!/^[a-zA-Z0-9-]{8,64}$/.test(x.id)||!Number.isSafeInteger(x.task)||x.task<1||x.task>128||!["low","normal","high"].includes(x.priority))err("Некорректный черновик");
    const command=text(x.command,MAX_COMMAND);
    if(/(?:-----BEGIN [^-]+PRIVATE KEY-----|(?:api[-_ ]?key|password|token|secret|пароль|секрет|токен)\s*[:=]\s*\S+|\b(?:sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{12,}|github_pat_[A-Za-z0-9_]{12,}|Bearer\s+[A-Za-z0-9._-]{12,}))/iu.test(command))err("Не сохраняйте секреты в черновиках");
    structuredCommand(command,x.task);
    return {id:x.id,task:x.task,command,priority:x.priority,created_at:stamp(x.created_at)};
  }
  function activeDraft(value,j,revision){
    const row=draft(value),active=j.tasks.find(t=>t.number===j.next_unreported);
    if(!active||active.implementation!=="in_progress"||row.task!==active.number)err("Черновики команд доступны только для текущей активной задачи");
    structuredCommand(row.command,row.task,revision);return row;
  }
  function draftSet(value){
    if(!exact(value,["schema","drafts"])||value.schema!==DRAFTS||!Array.isArray(value.drafts)||value.drafts.length>MAX_DRAFTS)err("Некорректный файл черновиков");
    const rows=value.drafts.map(draft);if(new Set(rows.map(r=>r.id)).size!==rows.length)err("Повтор ID черновика");return rows;
  }
  function strictJSON(raw,workerMode=false){
    if(typeof raw!=="string"||size(raw)>(workerMode?OBS_LIMIT:MAX_IMPORT))err("Файл слишком большой");
    let i=0, nodes=0;
    const ws=()=>{while(i<raw.length&&/[ \t\r\n]/.test(raw[i]))i++;};
    const fail=()=>err("Некорректный JSON или повтор ключа");
    function str(){if(raw[i++]!=='"')fail();const start=i-1;while(i<raw.length){const c=raw[i++];if(c==="\\"){if(i>=raw.length)fail();i++;}else if(c==='"'){try{return JSON.parse(raw.slice(start,i));}catch{fail();}}}fail();}
    function value(depth){if(depth>32||++nodes>30000)fail();ws();const c=raw[i];
      if(workerMode&&depth>=4&&(c==="{"||c==="["))fail();
      if(c==="{"){i++;ws();const keys=new Set();if(raw[i]==="}"){i++;return;}for(;;){ws();const key=str();if(keys.has(key))fail();keys.add(key);ws();if(raw[i++]!==":")fail();value(depth+1);ws();const x=raw[i++];if(x==="}")return;if(x!==",")fail();}}
      if(c==="["){i++;ws();if(raw[i]==="]"){i++;return;}for(;;){value(depth+1);ws();const x=raw[i++];if(x==="]")return;if(x!==",")fail();}}
      if(c==='"'){str();return;}
      const start=i;while(i<raw.length&&!/[ \t\r\n,\]}]/.test(raw[i]))i++;if(i===start)fail();try{const token=raw.slice(start,i),scalar=JSON.parse(token);if(typeof scalar==="number"&&(!Number.isFinite(scalar)||workerMode&&!/^[2349]$/.test(token)))fail();}catch{fail();}
    }
    value(0);ws();if(i!==raw.length)fail();try{return JSON.parse(raw);}catch{fail();}
  }
  function parseImport(raw){const obj=strictJSON(raw);if(obj?.schema===SNAP)return {kind:"snapshot",value:snapshot(obj)};if(obj?.schema===DRAFTS)return {kind:"drafts",value:draftSet(obj)};err("Неизвестный формат");}
  function filterTasks(tasks,filter,query){const q=String(query||"").trim().toLowerCase();return tasks.filter(t=>(filter==="all"||filter==="active"&&t.implementation==="in_progress"||filter==="queued"&&t.implementation==="queued"||filter==="reported"&&t.reported||filter==="partial"&&t.acceptance==="partial"||filter==="not_accepted"&&t.acceptance==="not_accepted")&&(!q||("#"+t.number+" "+t.title+" "+t.remaining).toLowerCase().includes(q)));}
  function counts(tasks){return {reported:tasks.filter(t=>t.reported).length,active:tasks.filter(t=>t.implementation==="in_progress").length,queued:tasks.filter(t=>t.implementation==="queued").length,total:tasks.length};}
  function roster(){return [7,5,5].flatMap((n,i)=>Array.from({length:n},(_,j)=>({id:"D"+(i+1)+"-"+String(j+1).padStart(2,"0"),state:"Слот по плану; запуск не подтверждён"})));}
  const OBS_LIMIT=16*1024;
  const OBS_KEYS=["schema","project","generated_at","identity_verified","live_telemetry","active_workers","rows"];
  const OBS_PR=[4,3,2,9];
  function obsBad(){err("Некорректный снимок команды");}
  // Accept JSON data fields only; never invoke getters or toJSON on caller input.
  function obsFields(o,keys){
    if(!plain(o)||Reflect.ownKeys(o).length!==keys.length||!keys.every(k=>{
      const d=Object.getOwnPropertyDescriptor(o,k);return d&&d.enumerable&&Object.hasOwn(d,"value");
    }))obsBad();
  }
  function obsUtc(s){
    if(typeof s!=="string"||s.length!==20||s.startsWith("0000")||!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/.test(s))obsBad();
    return stamp(s);
  }
  function obsRecord(r){
    obsFields(r,["kind","id","at","source"]);
    if(!["ci_run","work_result","status_receipt"].includes(r.kind)||typeof r.id!=="string"||!/^[1-9][0-9]{0,17}$/.test(r.id)||/\D/.test(r.id)||typeof r.source!=="string"||r.source.length!==40||!/^[a-f0-9]{40}$/.test(r.source))obsBad();
    return {kind:r.kind,id:r.id,at:obsUtc(r.at),source:r.source};
  }
  function workerObservation(value){
    if(typeof value==="string"){
      if(value.length>OBS_LIMIT||size(value)>OBS_LIMIT)obsBad();
      value=strictJSON(value,true);
    }
    obsFields(value,OBS_KEYS);
    const {schema,project,generated_at,identity_verified,live_telemetry,active_workers,rows}=value;
    if(schema!=="ssfx.worker_observation.v1"||project!==OWNER||identity_verified!==false||live_telemetry!==false||active_workers!==null||!Array.isArray(rows)||rows.length!==4||Reflect.ownKeys(rows).length!==5)obsBad();
    obsUtc(generated_at);
    const seen=new Set(), clean=[];
    function detail(raw,kind){
      if(raw===null)return null;
      const r=obsRecord(raw),key=(r.kind==="ci_run"?"run:":"comment:")+r.id;
      if(r.kind!==kind||r.at>generated_at||seen.has(key))obsBad();
      seen.add(key);return r;
    }
    for(let i=0;i<4;i++){
      const d=Object.getOwnPropertyDescriptor(rows,String(i));if(!d||!d.enumerable||!Object.hasOwn(d,"value"))obsBad();
      const row=d.value;obsFields(row,["id","inbox_pr","last_work","last_status","controller"]);
      const {id,inbox_pr,controller}=row;
      if(id!=="D"+(i+1)||inbox_pr!==OBS_PR[i]||!["local_return_verified","reported_return","unknown"].includes(controller)||i===0&&row.last_status!==null||i!==0&&controller==="local_return_verified")obsBad();
      clean.push({id,inbox_pr,last_work:detail(row.last_work,i===0?"ci_run":"work_result"),last_status:detail(row.last_status,"status_receipt"),controller});
    }
    const result={schema,project,generated_at,identity_verified,live_telemetry,active_workers,rows:clean};
    if(size(JSON.stringify(result))>OBS_LIMIT)obsBad();return result;
  }
  function workerObservationFreshness(snapshot,asOf){
    try{const t=Date.parse(workerObservation(snapshot).generated_at),now=Date.parse(obsUtc(asOf));
      return now<t?"unknown":now-t<=1800000?"fresh":"stale";
    }catch{return "unknown";}
  }
  function workerEvidenceLink(record){
    if(record===null)return null;
    const r=obsRecord(record);
    return "https://github.com/"+OWNER+(r.kind==="ci_run"?"/actions/runs/":"/pull/4#issuecomment-")+r.id;
  }
  const API={workerObservation,workerObservationFreshness,workerEvidenceLink,snapshot,journal,draft,activeDraft,structuredCommand,draftSet,parseImport,strictJSON,filterTasks,counts,roster,evidence,SNAP,DRAFTS};
  if(typeof module==="object"&&module.exports){module.exports=API;return;}
  if(!root.document)return;
  const doc=root.document,$=id=>doc.getElementById(id);
  const el=(tag,txt,cls)=>{const n=doc.createElement(tag);if(txt!==undefined)n.textContent=txt;if(cls)n.className=cls;return n;};
  const clear=n=>{if(n)n.replaceChildren();};
  const add=(parent,...nodes)=>{if(parent)parent.append(...nodes);};
  const txt=(id,value)=>{const n=$(id);if(n)n.textContent=value;};
  const notify=msg=>{txt("notification",msg);txt("owner-notification",msg);};
  let current=snapshot(root.HQ_DATA),sourceLabel="Встроенный публичный снимок (не онлайн)", selected=current.journal.next_unreported||1,drafts=[],draftRevisions=new Map();
  // Public age is independent of local imports. Only a verified public refresh advances it.
  let publicWatermark={revision:current.source.revision,at:Date.parse(current.source.observed_at)},refreshOp=null,importOp=null;
  try{const saved=localStorage.getItem(KEY);if(saved)drafts=parseImport(saved).value;if(!Array.isArray(drafts))drafts=[];}catch{drafts=[];}
  try{const rows=JSON.parse(localStorage.getItem(REV_KEY)||"[]");if(Array.isArray(rows)&&rows.length<=MAX_DRAFTS)for(const row of rows){if(Array.isArray(row)&&row.length===2&&drafts.some(d=>d.id===row[0])&&typeof row[1]==="string"&&/^[a-f0-9]{40}$/.test(row[1]))draftRevisions.set(row[0],row[1]);}}catch{}
  function persist(){try{localStorage.setItem(KEY,JSON.stringify({schema:DRAFTS,drafts}));localStorage.setItem(REV_KEY,JSON.stringify([...draftRevisions].filter(([id])=>drafts.some(d=>d.id===id))));return true;}catch{return false;}}
  function badge(value){return el("span",RU[value]||value,"badge");}
  function renderDetails(){const host=$("task-detail");clear(host);const t=current.journal.tasks.find(x=>x.number===selected);if(!t){add(host,el("p","Выберите задачу","empty"));return;}
    add(host,el("h3","З"+t.number+" · "+t.title),badge(t.implementation),badge(t.acceptance),el("p",t.remaining),el("p",t.reported?"Отчёт отражён в журнале; не равно полной приёмке.":"Отчёт ещё не доставлен."));
    const ul=el("ul",undefined,"evidence-list");for(const ref of t.evidence){const a=el("a",ref);a.href=ref;a.target="_blank";a.rel="noopener noreferrer";const li=el("li");li.append(a);ul.append(li);}add(host,ul);}
  function renderTasks(){const host=$("task-list");clear(host);const rows=filterTasks(current.journal.tasks,$("task-filter")?.value||"all",$("task-search")?.value||"");for(const t of rows){const b=el("button",undefined,"task-row");b.type="button";b.setAttribute("aria-pressed",String(t.number===selected));b.append(el("strong","З"+t.number+" "+t.title),el("span",RU[t.implementation]+" · "+RU[t.acceptance],"task-meta"));b.addEventListener("click",()=>{selected=t.number;renderTasks();renderDetails();});add(host,b);}if(!rows.length)add(host,el("p","Задачи не найдены.","empty"));renderDetails();}
  function isCurrentDraft(d){try{activeDraft(d,current.journal,current.source.revision);return draftRevisions.get(d.id)===current.source.revision;}catch{return false;}}
  function renderDrafts(){const n=$("draft-history");clear(n);if(!drafts.length)add(n,el("p","Нет локальных черновиков.","empty"));for(const d of drafts){const row=el("div",undefined,"row");row.append(el("strong","З"+d.task+" · "+d.priority),el("p",d.command),el("small",d.created_at));if(!isCurrentDraft(d)){row.append(el("span","Устаревший или импортированный черновик · не отправлять","badge"));if(d.task===current.journal.next_unreported&&current.journal.tasks.some(t=>t.number===d.task&&t.implementation==="in_progress")){const review=el("button","Подтвердить локально для текущего снимка");review.type="button";review.addEventListener("click",()=>{try{activeDraft(d,current.journal,current.source.revision);draftRevisions.set(d.id,current.source.revision);const ok=persist();renderDrafts();notify(ok?"Черновик повторно проверен локально. Не отправлен.":"Черновик проверен только в памяти.");}catch(e){notify(e.message);}});row.append(review);}}const del=el("button","Удалить");del.type="button";del.addEventListener("click",()=>{drafts=drafts.filter(x=>x.id!==d.id);draftRevisions.delete(d.id);persist();renderDrafts();});row.append(del);add(n,row);}}
  // Owner mode is a second view of current.journal, never another authority.
  let ownerMode="active",ownerCommand="",ownerBinding=null,technicalBinding=null;
  function ownerStatus(msg){txt("owner-notification",msg);txt("owner-command-status",msg);notify(msg);}
  function ownerActive(){return current.journal.tasks.find(t=>t.number===current.journal.next_unreported&&t.implementation==="in_progress");}
  function composeBinding(){return {revision:current.source.revision,task:ownerActive()?.number??null};}
  function bindingCurrent(binding){const now=composeBinding();return !!binding&&now.task!==null&&binding.task===now.task&&binding.revision===now.revision;}
  function checkComposition(value,binding,priority="normal"){
    if(!bindingCurrent(binding))err("Черновик устарел. Подтвердите его для текущего задания или очистите текст.");
    return activeDraft({id:"compose-preview",task:binding.task,command:value,priority,created_at:new Date().toISOString()},current.journal,binding.revision);
  }
  function captureTechnical(){const value=$("draft-command")?.value||"";if(!value)technicalBinding=null;else if(!technicalBinding)technicalBinding=composeBinding();}
  function updateTechnicalCompose(){
    const form=$("draft-form"),field=$("draft-command");if(!form||!field)return;captureTechnical();
    let controls=$("technical-compose-controls");
    if(!controls){controls=el("div",undefined,"row");controls.id="technical-compose-controls";
      const reconfirm=el("button","Подтвердить текст для текущей задачи");reconfirm.id="technical-compose-reconfirm";reconfirm.type="button";
      const clearButton=el("button","Очистить текст");clearButton.id="technical-compose-clear";clearButton.type="button";
      const status=el("p","");status.id="technical-compose-status";status.setAttribute("role","status");
      reconfirm.addEventListener("click",()=>{try{const next=composeBinding();checkComposition(field.value,next,$("draft-priority")?.value||"normal");technicalBinding=next;updateTechnicalCompose();notify("Текст подтверждён локально для текущей задачи. Не отправлен.");}catch(e){txt("technical-compose-status",e.message);notify(e.message);}});
      clearButton.addEventListener("click",()=>{field.value="";technicalBinding=null;updateTechnicalCompose();});
      controls.append(status,reconfirm,clearButton);form.append(controls);
    }
    const stale=!!field.value&&!bindingCurrent(technicalBinding),active=!!ownerActive();
    const save=$("draft-save");if(save)save.disabled=!active||stale;
    const reconfirm=$("technical-compose-reconfirm");if(reconfirm)reconfirm.disabled=!stale||!active;
    const clearButton=$("technical-compose-clear");if(clearButton)clearButton.disabled=!field.value;
    controls.hidden=!field.value;
    txt("technical-compose-status",stale?"Текст сохранён, но устарел по задаче или ревизии. Подтвердите явно или очистите.":"Текст относится к текущему снимку. Не отправлен.");
  }
  function ownerCard(t,withEvidence=false){
    const card=el("article",undefined,"card owner-task-card");
    card.append(el("h3","З"+t.number+" · "+t.title),badge(t.implementation),badge(t.acceptance),el("p",t.remaining));
    if(withEvidence){const ul=el("ul",undefined,"evidence-list");for(const ref of t.evidence){const a=el("a",ref);a.href=ref;a.target="_blank";a.rel="noopener noreferrer";const li=el("li");li.append(a);ul.append(li);}card.append(ul);}
    return card;
  }
  function showTechnical(show,focus=false){
    const simple=$("owner-view"),tech=$("technical-view");
    if(simple)simple.hidden=show;if(tech)tech.hidden=!show;
    if(focus){const target=show?$("owner-back"):$("owner-active");target?.focus();}
  }
  function renderOwner(){
    const host=$("owner-content");if(!host)return;
    const active=ownerActive(),next=current.journal.tasks.find(t=>t.number===current.journal.next_unreported);
    const c=counts(current.journal.tasks);
    txt("owner-current-label",active?"З"+active.number+" · "+active.title:next?"Следующая: З"+next.number+" · в очереди":"Все отчёты отражены в журнале");
    txt("owner-source-label",sourceLabel+" · отчёты "+c.reported+"/"+c.total+" · "+current.source.observed_at);
    const mappings={"owner-active":"active","owner-give-task":"compose","owner-completed":"completed","owner-problems":"problems","owner-reports":"reports"};
    for(const [id,mode] of Object.entries(mappings))$(id)?.setAttribute("aria-current",String(mode===ownerMode));
    const workersOpen=ownerMode==="workers";
    const panel=$("worker-status-panel");if(panel)panel.hidden=!workersOpen;
    $("owner-workers")?.setAttribute("aria-expanded",String(workersOpen));
    host.hidden=workersOpen;clear(host);
    if(workersOpen){renderWorkers();return;}
    if(ownerMode==="compose"){
      add(host,el("h2","Дать поручение"),el("p","Сайт не запускает агентов. Скопируйте запрос и отправьте его вручную в чат Multibrain. Не вводите пароли, ключи или другие секреты."));
      if(!active){add(host,el("p","Активной задачи по этому снимку нет. Поручение о переходе к следующей задаче отправьте в чат Dot вручную. Очередь на сайте не меняется.","empty"));if(!ownerCommand)return;}
      const label=el("label",active?"Текст поручения для З"+active.number:"Сохранённый текст предыдущей задачи");label.htmlFor="owner-command";
      const field=el("textarea");field.id="owner-command";field.rows=5;field.maxLength=1800;field.value=ownerCommand;field.placeholder="Например: проверь результат, исправь ошибки и пришли отчёт";

      const copy=el("button","Скопировать поручение");copy.type="button";copy.id="owner-copy";
      const status=el("p","Не отправлено.","empty");status.id="owner-command-status";status.setAttribute("role","status");
      const output=el("textarea");output.id="owner-copy-output";output.readOnly=true;output.rows=4;output.hidden=true;output.setAttribute("aria-label","Текст для ручной отправки в чат");
      const reconfirm=el("button","Подтвердить текст для текущей задачи");reconfirm.id="owner-reconfirm";reconfirm.type="button";
      const clearButton=el("button","Очистить текст");clearButton.id="owner-clear";clearButton.type="button";
      function update(){
        const stale=!!field.value&&!bindingCurrent(ownerBinding),activeNow=!!ownerActive();
        copy.disabled=!activeNow||!field.value||stale;reconfirm.disabled=!stale||!activeNow;clearButton.disabled=!field.value;
        status.textContent=stale?"Текст сохранён, но устарел по задаче или ревизии. Подтвердите явно или очистите.":"Не отправлено.";
        output.hidden=true;
      }
      field.addEventListener("input",()=>{ownerCommand=field.value;if(!ownerCommand)ownerBinding=null;else if(!ownerBinding)ownerBinding=composeBinding();update();});
      reconfirm.addEventListener("click",()=>{try{const next=composeBinding();checkComposition(field.value,next);ownerBinding=next;update();ownerStatus("Текст подтверждён локально для текущей задачи. Не отправлен.");}catch(e){ownerStatus(e.message);}});
      clearButton.addEventListener("click",()=>{ownerCommand="";ownerBinding=null;field.value="";update();if(!ownerActive())renderOwner();});
      if(ownerCommand&&!ownerBinding)ownerBinding=composeBinding();update();
      copy.addEventListener("click",async()=>{
        try{
          const checked=checkComposition(field.value,ownerBinding);
          const command="З"+checked.task+"\n"+checked.command;
          output.value=command;output.hidden=false;
          // Clipboard only after explicit button press; fallback exposes text for manual copy.
          if(navigator.clipboard?.writeText){try{await navigator.clipboard.writeText(command);ownerStatus("Скопировано. Вставьте в чат Multibrain. Не отправлено.");return;}catch{}}
          output.focus();output.select();ownerStatus("Текст выделен. Скопируйте вручную и вставьте в чат. Не отправлено.");
        }catch(e){ownerStatus(e.message);}
      });
      add(host,label,field,copy,reconfirm,clearButton,status,output);
      return;
    }
    const headings={active:"Что сейчас делается",completed:"Готовые отчёты",problems:"Проблемы и ограничения",reports:"Отчёты и доказательства"};
    add(host,el("h2",headings[ownerMode]||headings.active));
    if(ownerMode==="active"){
      if(active)add(host,ownerCard(active));else if(next)add(host,ownerCard(next),el("p","Следующая задача в очереди; запуск не подтверждён."));else add(host,el("p","Активных задач по снимку нет."));
      add(host,el("p","Статус по журналу, не проверка живого процесса."));
    }else if(ownerMode==="problems"){
      add(host,el("p","Связь с другими Dot, реальные аккаунты и режимы моделей не подтверждены. Ни одна кнопка не отправляет запрос автоматически."));
      const rows=current.journal.tasks.filter(t=>t.implementation==="blocked"||["not_accepted","partial","fixture_only","not_verified"].includes(t.acceptance));
      for(const row of rows)add(host,ownerCard(row));if(!rows.length)add(host,el("p","В журнале нет отмеченных проблем. Это не гарантия отсутствия ошибок."));
    }else{
      const rows=filterTasks(current.journal.tasks,"reported","").slice().reverse();
      add(host,el("p",String(rows.length)+" отчётов отражено в журнале. Отчёт не означает полную приёмку или живую работу."));
      for(const row of rows)add(host,ownerCard(row,ownerMode==="reports"));
      if(!rows.length)add(host,el("p","Отчётов пока нет."));
    }
  }
  function ownerEvents(){
    const modes={"owner-active":"active","owner-give-task":"compose","owner-completed":"completed","owner-problems":"problems","owner-reports":"reports"};
    for(const [id,mode] of Object.entries(modes))$(id)?.addEventListener("click",e=>{e.preventDefault();ownerMode=mode;renderOwner();});
    $("owner-workers")?.addEventListener("click",()=>{const opening=ownerMode!=="workers";ownerMode=opening?"workers":"active";renderOwner();if(opening){$("worker-status-title")?.focus();void refreshWorkers();}});
    $("worker-status-refresh")?.addEventListener("click",()=>{void refreshWorkers();});
    $("owner-technical")?.addEventListener("click",e=>{e.preventDefault();showTechnical(true,true);});
    $("owner-back")?.addEventListener("click",e=>{e.preventDefault();showTechnical(false,true);renderOwner();});
    $("owner-refresh")?.addEventListener("click",e=>{e.preventDefault();void refreshPublic();});
    if($("owner-view"))showTechnical(false);
  }
  function render(){txt("tasks-title","Задачи З1–З"+current.journal.tasks.length);txt("source-label",sourceLabel);txt("source-revision",current.source.revision);txt("source-time",current.source.observed_at+" · время источника (не heartbeat)");txt("offline-badge",navigator.onLine?"Снимок, не live":"Офлайн · снимок");
    const summary=$("summary-grid");clear(summary);const c=counts(current.journal.tasks);for(const [v,label,note] of [[c.reported+"/"+c.total,"Отчёты","Не равно полной приёмке"],[c.active,"В работе","По журналу"],[c.queued,"В очереди","По журналу"],["17","Слоты по плану","Фактические запуски не подтверждены"]]){const card=el("div",undefined,"card");card.append(el("span",String(v),"metric-value"),el("span",label,"metric-label"),el("small",note,"metric-note"));add(summary,card);}
    const rr=$("roster-list");clear(rr);for(const row of roster())add(rr,el("div",row.id+" · "+row.state,"row"));
    const modules=$("module-list");clear(modules);for(const [name,state] of [["Журнал и протокол","Проверено офлайн"],["Маршрутизация Google","Фикстуры; строгая аттестация отсутствует"],["Watchdog","Локальный; уведомления не доказаны"],["Контекст","Байты, не токены"],["Штаб","Снимок и локальные черновики"]])add(modules,el("div",name+" · "+state,"row"));
    const limits=$("limits-list");clear(limits);for(const v of ["Лимиты аккаунтов: неизвестны","Фактическая телеметрия токенов: неизвестна","Режим модели и доступ: не аттестованы","Платные или массовые отправки: отключены"])add(limits,el("li",v));
    const alerts=$("alert-list");clear(alerts);for(const v of ["D2/D3: независимая связь не подтверждена","Четыре публичных ограничения: реальный доступ, доставка, режим модели, фактические токены не подтверждены","Черновики не запускают задачи"])add(alerts,el("li",v));
    const select=$("draft-task");if(select){clear(select);const active=current.journal.tasks.find(t=>t.number===current.journal.next_unreported&&t.implementation==="in_progress");if(active){const o=el("option","З"+active.number+" "+active.title);o.value=String(active.number);select.append(o);select.value=String(active.number);}else{const o=el("option","Нет активной задачи");o.value="";select.append(o);}select.disabled=!active;const save=$("draft-save");if(save)save.disabled=!active;}
    if(!current.journal.tasks.some(t=>t.number===selected))selected=current.journal.next_unreported||1;renderTasks();renderDrafts();updateTechnicalCompose();renderOwner();}
  $("draft-command")?.addEventListener("input",updateTechnicalCompose);
  $("task-search")?.addEventListener("input",renderTasks);$("task-filter")?.addEventListener("change",renderTasks);
  $("draft-form")?.addEventListener("submit",e=>{e.preventDefault();try{if(drafts.length>=MAX_DRAFTS)err("Лимит 50 черновиков");captureTechnical();const checked=checkComposition($("draft-command").value,technicalBinding,$("draft-priority").value);const task=checked.task;const id=crypto.randomUUID?.()||("draft-"+Date.now()+"-"+Math.random().toString(36).slice(2,10));const d=activeDraft({id,task,command:$("draft-command").value,priority:$("draft-priority").value,created_at:new Date().toISOString()},current.journal,current.source.revision);drafts.unshift(d);draftRevisions.set(d.id,current.source.revision);const saved=persist();$("draft-command").value="";technicalBinding=null;renderDrafts();updateTechnicalCompose();notify(saved?"Локальный черновик сохранён. Не отправлен.":"Черновик только в памяти; хранилище недоступно.");}catch(e){notify(e.message);}});
  $("export-btn")?.addEventListener("click",()=>{const eligible=drafts.filter(isCurrentDraft);if(!eligible.length){notify("Нет актуальных черновиков для экспорта. Проверьте устаревшие локально.");return;}const blob=new Blob([JSON.stringify({schema:DRAFTS,drafts:eligible},null,2)],{type:"application/json"}),u=URL.createObjectURL(blob),a=el("a");a.href=u;a.download="hq-local-drafts.json";a.click();setTimeout(()=>URL.revokeObjectURL(u),1000);notify("Экспортированы только актуальные локальные черновики. Устаревшие исключены.");});
  // Receipt observations are a separate optional read-only view, never journal authority.
  // The bundled/local snapshot does not confer a verified public fetch binding.
  let verifiedPublicRevision=null,workerOp=null,workerData=null,workerClock=null;
  let workerMessage="Сведения ещё не загружены.";
  const workerRoles={D1:"Главный координатор",D2:"Координатор D2",D3:"Координатор D3",D4:"Координатор D4"};
  const controllerLabels={local_return_verified:"Локальный возврат проверен источником",reported_return:"О возврате сообщено",unknown:"Возврат неизвестен"};
  function workerEligible(){
    return !!verifiedPublicRevision&&current.source.kind==="public_repository"&&current.source.revision===verifiedPublicRevision&&refreshOp===null&&importOp===null;
  }
  function workerButton(){
    const b=$("worker-status-refresh");
    if(b){b.disabled=!workerEligible()||workerOp!==null;b.setAttribute("aria-busy",String(workerOp!==null));}
  }
  function detachWorkers(message){
    const op=workerOp;workerOp=null;
    if(op){clearTimeout(op.timer);op.controller.abort();}
    workerData=null;workerMessage=message;
    renderWorkers();
  }
  function workerReceipt(label,record){
    const row=el("p");row.append(el("strong",label+": "));
    if(record===null){row.append(el("span","Нет подтверждённой записи"));return row;}
    const link=el("a",record.at+" · UTC · #"+record.id);link.href=workerEvidenceLink(record);link.target="_blank";link.rel="noopener noreferrer";
    row.append(link,el("small"," · источник "+record.source));return row;
  }
  function renderWorkers(){
    const host=$("worker-status-list");clear(host);workerButton();
    const available=workerData&&workerData.revision===verifiedPublicRevision&&workerData.revision===current.source.revision&&current.source.kind==="public_repository";
    const note=$("worker-status-note");if(!host||!note)return;
    if(!available){
      note.textContent=workerMessage+(workerEligible()||workerOp?"":" Сначала обновите публичный журнал.");
      for(const id of Object.keys(workerRoles)){const row=el("article",undefined,"card");row.append(el("h3",id+" · "+workerRoles[id]),el("p","Последняя работа: неизвестно"),el("p","Последний статус: неизвестно"),el("p","Контролёр: возврат неизвестен"));host.append(row);}
      return;
    }
    const now=Date.now(),clockOk=Number.isFinite(now)&&(workerClock===null||now>=workerClock)&&now>=Date.parse(current.source.observed_at);
    if(Number.isFinite(now))workerClock=workerClock===null?now:Math.max(workerClock,now);
    const asOf=clockOk?new Date(now).toISOString().replace(/\.\d{3}Z$/,"Z"):null;
    const state=workerObservationFreshness(workerData.value,asOf);
    const labels={fresh:"Актуальный снимок (до 30 мин)",stale:"Устаревший снимок",unknown:"Свежесть неизвестна"};
    note.textContent=labels[state]+" · опубликовано "+workerData.value.generated_at+" · ревизия "+workerData.revision+" · оценка "+(asOf||"неизвестна")+" · активность и личность не проверены.";
    for(const item of workerData.value.rows){
      const row=el("article",undefined,"card");
      row.append(el("h3",item.id+" · "+workerRoles[item.id]),workerReceipt(item.id==="D1"?"Последняя работа (время записи CI, не точное завершение)":"Последняя работа",item.last_work),workerReceipt("Последний статус",item.last_status),el("p","Контролёр: "+controllerLabels[item.controller]));
      host.append(row);
    }
  }
  async function refreshWorkers(){
    if(!workerEligible()||workerOp!==null)return;
    const started=Date.now();if(Number.isFinite(started))workerClock=workerClock===null?started:Math.max(workerClock,started);
    const op={revision:verifiedPublicRevision,controller:new AbortController(),timer:null};workerOp=op;workerData=null;workerMessage="Читаются публичные подтверждения по ревизии "+op.revision+".";renderWorkers();
    const finish=()=>{if(workerOp!==op)return false;clearTimeout(op.timer);workerOp=null;return true;};
    op.timer=setTimeout(()=>{
      if(!finish())return;op.controller.abort();workerMessage="Свежесть неизвестна: время ожидания истекло. Журнал не изменён.";renderWorkers();
    },8000);
    try{
      const data=await fetchJson("https://raw.githubusercontent.com/"+OWNER+"/"+op.revision+"/coordination/worker-observation.json",op.controller.signal,OBS_LIMIT);
      if(workerOp!==op||!workerEligible()||op.revision!==verifiedPublicRevision)return;
      const value=workerObservation(data);
      if(Date.parse(value.generated_at)>Date.parse(current.source.observed_at))err("Сведения новее ревизии журнала");
      workerData={revision:op.revision,value};workerMessage="";
    }catch{if(workerOp!==op)return;workerMessage="Свежесть неизвестна: сведения отсутствуют, недоступны или не прошли проверку. Журнал не изменён.";}
    finally{if(finish())renderWorkers();}
  }
  // One shared busy state; import intent supersedes any pending public refresh.
  // Operation identity gates all state assignments, notifications and finalizers.
  function syncSourceBusy(){
    const busy=refreshOp!==null||importOp!==null;
    for(const id of ["refresh-btn","owner-refresh"]){
      const button=$(id);if(button){button.disabled=busy;button.setAttribute("aria-busy",String(busy));}
    }
    workerButton();
  }
  function finishRefresh(op){
    if(refreshOp!==op)return;
    clearTimeout(op.timer);op.timer=null;refreshOp=null;syncSourceBusy();if(ownerMode==="workers")renderWorkers();
  }
  function cancelRefresh(){
    const op=refreshOp;if(!op)return;
    refreshOp=null;clearTimeout(op.timer);op.timer=null;op.controller.abort();
  }
  $("import-file")?.addEventListener("change",async e=>{
    const file=e.target.files?.[0];if(!file)return;
    const op={};importOp=op;cancelRefresh();detachWorkers("Сведения сброшены при импорте.");syncSourceBusy();notify("Читается локальный файл. Не live.");
    try{
      if(file.size>MAX_IMPORT)err("Файл слишком большой");
      const raw=await file.text();
      if(importOp!==op)return;
      const imported=parseImport(raw);
      if(imported.kind==="snapshot"){
        captureTechnical();verifiedPublicRevision=null;current=imported.value;sourceLabel="Локальный импорт · происхождение не проверено";
        selected=current.journal.next_unreported||1;render();notify("Импортирован локальный снимок. Не live.");
      }else{
        for(const d of imported.value)activeDraft(d,current.journal);
        const all=new Map(drafts.map(d=>[d.id,d]));
        for(const d of imported.value){if(all.has(d.id)&&JSON.stringify(all.get(d.id))!==JSON.stringify(d))err("Конфликт ID черновика");all.set(d.id,d);}
        if(all.size>MAX_DRAFTS)err("Лимит 50 черновиков");
        drafts=[...all.values()];const saved=persist();renderDrafts();notify(saved?"Черновики импортированы локально.":"Импорт только в память.");
      }
    }catch(e){if(importOp===op)notify(e.message);}
    finally{if(importOp===op){e.target.value="";importOp=null;syncSourceBusy();if(ownerMode==="workers")renderWorkers();}}
  });
  // Expose only fixed categories (and a bounded numeric HTTP status), never exception text.
  class PublicRefreshError extends Error{
    constructor(category,status){
      super(category);this.category=category;
      this.status=Number.isInteger(status)&&status>=100&&status<=599?status:null;
    }
  }
  function refreshFailure(error){
    const labels={network:"Сетевая ошибка.",timeout:"Время ожидания истекло.",http:"Ошибка HTTP.",stream:"Поток источника недоступен.",size:"Ответ источника слишком большой.",json:"Некорректный JSON или кодировка.",source:"Ревизия или время источника не проверены.",schema:"Некорректный журнал.",stale:"Устаревшая ревизия."};
    let reason="Ошибка проверки публичного снимка.";
    if(error instanceof PublicRefreshError&&Object.hasOwn(labels,error.category)){
      reason=error.category==="http"&&error.status!==null?"Ошибка HTTP "+error.status+".":labels[error.category];
    }
    notify("Обновление не удалось. "+reason+" Сохранён предыдущий снимок (не live).");
  }
  async function fetchJson(url,signal,maxBytes=MAX_IMPORT){
    let r;
    try{r=await fetch(url,{signal,credentials:"omit",cache:"no-store",redirect:"error",referrerPolicy:"no-referrer",headers:{Accept:"application/json"}});}
    catch{throw new PublicRefreshError("network");}
    if(!r.ok)throw new PublicRefreshError("http",r.status);
    const reader=r.body?.getReader();
    if(!reader)throw new PublicRefreshError("stream");
    let bytes=0,parts=[];
    for(;;){
      let chunk;try{chunk=await reader.read();}catch{throw new PublicRefreshError("network");}
      const {value,done}=chunk;if(done)break;
      bytes+=value.length;
      if(bytes>maxBytes){
        // Cancellation is best-effort; do not extend the bounded refresh on it.
        try{Promise.resolve(reader.cancel()).catch(()=>{});}catch{}
        throw new PublicRefreshError("size");
      }
      parts.push(value);
    }
    const all=new Uint8Array(bytes);let pos=0;for(const p of parts){all.set(p,pos);pos+=p.length;}
    try{return strictJSON(new TextDecoder("utf-8",{fatal:true,ignoreBOM:maxBytes===OBS_LIMIT}).decode(all),maxBytes===OBS_LIMIT);}
    catch{throw new PublicRefreshError("json");}
  }
  async function refreshPublic(){
    if(refreshOp!==null||importOp!==null)return;
    const op={controller:new AbortController(),timer:null};refreshOp=op;detachWorkers("Сведения сброшены при обновлении журнала.");syncSourceBusy();
    notify("Обновляется публичный снимок. Не live.");
    op.timer=setTimeout(()=>{
      if(refreshOp!==op)return;
      // The timer owns its failure result even if the underlying transport settles late.
      finishRefresh(op);op.controller.abort();refreshFailure(new PublicRefreshError("timeout"));
    },8000);
    try{
      const commit=await fetchJson("https://api.github.com/repos/"+OWNER+"/commits/"+BRANCH,op.controller.signal);
      if(refreshOp!==op)return;
      if(typeof commit?.sha!=="string"||!/^[a-f0-9]{40}$/.test(commit.sha))throw new PublicRefreshError("source");
      let observed;try{observed=stamp(commit.commit?.committer?.date);}catch{throw new PublicRefreshError("source");}
      const at=Date.parse(observed);
      if(at<publicWatermark.at)throw new PublicRefreshError("stale");
      const raw=await fetchJson("https://raw.githubusercontent.com/"+OWNER+"/"+commit.sha+"/coordination/task-journal.json",op.controller.signal);
      if(refreshOp!==op)return;
      let next;try{next=snapshot({schema:SNAP,source:{revision:commit.sha,observed_at:observed,kind:"public_repository"},journal:raw});}
      catch{throw new PublicRefreshError("schema");}
      captureTechnical();current=next;verifiedPublicRevision=commit.sha;workerMessage="Сведения ещё не загружены для новой ревизии.";sourceLabel="Публичный снимок GitHub · не live";
      publicWatermark={revision:commit.sha,at};selected=current.journal.next_unreported||1;
      render();notify("Получен публичный снимок по точной ревизии.");
    }catch(e){if(refreshOp===op)refreshFailure(e);}
    finally{finishRefresh(op);}
  }
  $("refresh-btn")?.addEventListener("click",e=>{e.preventDefault();void refreshPublic();});
  root.addEventListener("online",()=>txt("offline-badge","Снимок, не live"));root.addEventListener("offline",()=>txt("offline-badge","Офлайн · снимок"));
  ownerEvents();render();syncSourceBusy();
  // One public refresh on normal online load; online events update only labels, never retry.
  if(navigator.onLine)void refreshPublic();
  if("serviceWorker" in navigator&&root.isSecureContext)navigator.serviceWorker.register("./sw.js").catch(()=>notify("Офлайн-установка недоступна; локальный просмотр работает."));
})(typeof globalThis==="object"?globalThis:this);
