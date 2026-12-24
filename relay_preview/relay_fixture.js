/* Read-only synthetic preview. No transport, persistence, real identity or dispatch. */
(function(root){
  "use strict";
  const SCHEMA="relay.hq.fixture.v1";
  const SOURCE="9bb82ff81c1bebc21517e7d1330a1424ee5c90f7";
  const STATES=Object.freeze({
    QUEUED:"В очереди",CLAIMED:"Аренда выдана",UNKNOWN:"Исход неизвестен",
    RELEASED:"Удержание снято",CONFLICT:"Противоречие"
  });
  const REVIEWS=Object.freeze({none:"Нет заявления о результате",reported:"Результат заявлен (фикстура)",
    accepted:"Проверяющий принял (фикстура)",rejected:"Проверяющий отклонил (фикстура)"});
  const REASONS=Object.freeze({queued:"Локальная запись; доставка неизвестна.",claimed:"Локальная аренда; запуск не доказан.",
    unknown:"Попытка потрачена, исход неизвестен. Не повторять.",conflict:"Противоречивые факты; удержание сохранено.",
    completed:"C + E: заявлено завершение и прекращение всей группы.",not_executed:"N + L: заявлено отсутствие исполнения и позднего старта."});
  const FACTS=["C","E","N","L","X"];
  const MAX_ROWS=64, STALE_MS=300000;
  function fail(){throw new Error("Некорректный учебный снимок");}
  function exact(o,keys){
    return o!==null&&typeof o==="object"&&!Array.isArray(o)&&Object.getPrototypeOf(o)===Object.prototype&&
      Object.keys(o).length===keys.length&&keys.every(k=>Object.hasOwn(o,k));
  }
  function time(s){
    if(typeof s!=="string"||!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/.test(s))fail();
    const t=Date.parse(s);if(!Number.isFinite(t)||new Date(t).toISOString()!==s)fail();return t;
  }
  function derived(state,facts){
    const s=new Set(facts),spent=["UNKNOWN","RELEASED","CONFLICT"].includes(state),
      held=["CLAIMED","UNKNOWN","CONFLICT"].includes(state);
    if(!spent){if(facts.length)fail();return {spent,held,reason:state==="QUEUED"?"queued":"claimed"};}
    const clash=s.has("X")||s.has("C")&&s.has("N"),completed=s.has("C")&&s.has("E"),notRun=s.has("N")&&s.has("L");
    const expected=clash?"CONFLICT":completed||notRun?"RELEASED":"UNKNOWN";
    if(expected!==state)fail();
    return {spent,held,reason:clash?"conflict":completed?"completed":notRun?"not_executed":"unknown"};
  }
  function validateSnapshot(input){
    if(!exact(input,["schema","mode","source_revision","as_of","rows"])||
      input.schema!==SCHEMA||input.mode!=="fixture"||input.source_revision!==SOURCE||
      !Array.isArray(input.rows)||input.rows.length>MAX_ROWS||Object.keys(input.rows).length!==input.rows.length)fail();
    const asOf=time(input.as_of),seen=new Set();
    const rows=input.rows.map(r=>{
      if(!exact(r,["task_ref","recipient_alias","revision","state","held","spent","facts_present","result_review","observed_at"])||
        typeof r.task_ref!=="string"||!/^F-[0-9]{3}$/.test(r.task_ref)||seen.has(r.task_ref)||
        typeof r.recipient_alias!=="string"||!/^Demo-[0-9]{2}$/.test(r.recipient_alias)||
        !Number.isSafeInteger(r.revision)||r.revision<1||typeof r.state!=="string"||!Object.hasOwn(STATES,r.state)||
        typeof r.held!=="boolean"||typeof r.spent!=="boolean"||
        !Array.isArray(r.facts_present)||r.facts_present.length>FACTS.length||Object.keys(r.facts_present).length!==r.facts_present.length||
        r.facts_present.some(f=>!FACTS.includes(f))||new Set(r.facts_present).size!==r.facts_present.length||
        typeof r.result_review!=="string"||!Object.hasOwn(REVIEWS,r.result_review))fail();
      const d=derived(r.state,r.facts_present);
      if(d.held!==r.held||d.spent!==r.spent||!d.spent&&r.result_review!=="none")fail();
      const observed=r.observed_at===null?null:time(r.observed_at);
      if(observed!==null&&observed>asOf)fail();
      const freshness=observed===null?"unknown":asOf-observed>STALE_MS?"stale":"fixture_current";
      seen.add(r.task_ref);
      return {...r,facts_present:[...r.facts_present].sort(),freshness,reason:d.reason};
    });
    return {schema:SCHEMA,mode:"fixture",source_revision:SOURCE,as_of:input.as_of,rows};
  }
  function fixture(){
    const t="2026-01-01T12:00:00.000Z",old="2026-01-01T11:50:00.000Z";
    const row=(n,state,revision,held,spent,facts,result_review,observed_at)=>({
      task_ref:"F-"+String(n).padStart(3,"0"),recipient_alias:"Demo-"+String(n).padStart(2,"0"),
      revision,state,held,spent,facts_present:facts,result_review,observed_at
    });
    return {schema:SCHEMA,mode:"fixture",source_revision:SOURCE,as_of:t,rows:[
      row(1,"QUEUED",1,false,false,[],"none",t),
      row(2,"CLAIMED",2,true,false,[],"none",t),
      row(3,"UNKNOWN",4,true,true,["C"],"reported",old),
      row(4,"RELEASED",5,false,true,["C","E"],"accepted",t),
      row(5,"RELEASED",5,false,true,["N","L"],"none",t),
      row(6,"CONFLICT",6,true,true,["C","N"],"rejected",null)
    ]};
  }
  function counts(rows){
    const byState=Object.fromEntries(Object.keys(STATES).map(s=>[s,0]));
    let held=0,spent=0;
    for(const r of rows){byState[r.state]++;held+=Number(r.held);spent+=Number(r.spent);}
    return {total:rows.length,held,spent,byState};
  }
  function filterRows(rows,state="all",heldOnly=false,review="all"){
    if(typeof state!=="string"||(state!=="all"&&!Object.hasOwn(STATES,state))||typeof heldOnly!=="boolean"||
      typeof review!=="string"||(review!=="all"&&!Object.hasOwn(REVIEWS,review)))fail();
    return rows.filter(r=>(state==="all"||r.state===state)&&(!heldOnly||r.held)&&
      (review==="all"||r.result_review===review));
  }
  function resetFilters(state,held,review,refresh){
    state.value="all";held.checked=false;review.value="all";refresh();
  }
  function element(doc,tag,value,cls){
    const n=doc.createElement(tag);if(value!==undefined)n.textContent=String(value);if(cls)n.className=cls;return n;
  }
  function render(doc,raw,state="all",heldOnly=false,review="all"){
    const summary=doc.getElementById("relay-summary"),cards=doc.getElementById("relay-cards"),
      source=doc.getElementById("relay-source"),count=doc.getElementById("relay-count"),
      error=doc.getElementById("relay-error");
    // All projection/filters must validate before any visible row or count is retained.
    try{
      const data=validateSnapshot(raw),selected=filterRows(data.rows,state,heldOnly,review),c=counts(data.rows);
      const metrics=[["Всего",c.total],["Удержано",c.held],["Попыток потрачено",c.spent],
        ...Object.keys(STATES).map(s=>[STATES[s],c.byState[s]])].map(([label,n])=>{
        const item=element(doc,"div",undefined,"metric");item.append(element(doc,"strong",n),element(doc,"span",label));return item;
      });
      const displayRows=selected.map(r=>{
        const card=element(doc,"article",undefined,"card");
        const freshness=r.freshness==="unknown"?"Неизвестна":r.freshness==="stale"?"Устарел учебный срез":"Актуален только в учебном сценарии";
        card.append(element(doc,"h3",r.task_ref),element(doc,"span",STATES[r.state],"badge "+r.state),element(doc,"p",REASONS[r.reason]));
        const dl=element(doc,"dl");
        for(const [label,value] of [
          ["Вымышленный получатель",r.recipient_alias],["Ревизия",r.revision],
          ["Удержание",r.held?"Да":"Нет"],["Попытка потрачена",r.spent?"Да":"Нет"],
          ["Учебные факты",r.facts_present.join(", ")||"Нет"],["Отдельная оценка результата",REVIEWS[r.result_review]],
          ["Свежесть",freshness],["Учебное время наблюдения",r.observed_at??"Не указано"],
          ["Доставка уведомления","Не подтверждена"],["Живой запуск","Не подтверждён"]]){
          dl.append(element(doc,"dt",label),element(doc,"dd",value));
        }
        card.append(dl);return card;
      });
      summary.replaceChildren(...metrics);
      cards.replaceChildren(...(displayRows.length?displayRows:[element(doc,"p","Нет задач по фильтру.")]));
      source.textContent="Ревизия исходника: "+data.source_revision+" · Учебное время среза: "+data.as_of;
      count.textContent="Показано "+selected.length+" из "+data.rows.length;
      error.hidden=true;error.textContent="";return true;
    }catch{
      summary.replaceChildren();cards.replaceChildren();source.textContent="Учебный снимок недоступен.";
      count.textContent="Данные скрыты.";error.textContent="Не удалось проверить учебный снимок.";error.hidden=false;
      return false;
    }
  }
  const api=Object.freeze({fixture,validateSnapshot,counts,filterRows,render,resetFilters});
  if(typeof module==="object"&&module.exports){module.exports=api;return;}
  if(!root.document)return;
  const doc=root.document,raw=fixture(),state=doc.getElementById("relay-state"),held=doc.getElementById("relay-held"),
    review=doc.getElementById("relay-review"),reset=doc.getElementById("relay-reset");
  const refresh=()=>render(doc,raw,state.value,held.checked,review.value);
  state.addEventListener("change",refresh);held.addEventListener("change",refresh);
  review.addEventListener("change",refresh);reset.addEventListener("click",()=>resetFilters(state,held,review,refresh));refresh();
})(typeof globalThis==="object"?globalThis:this);
