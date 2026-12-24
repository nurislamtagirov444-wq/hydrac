'use strict';
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const html=fs.readFileSync('index.html','utf8');
const parts=[...html.matchAll(/<article class="card" data-key="([^"]+)">([\s\S]*?)<\/article>/g)];
assert.equal(parts.length,9);const cards=parts.map(x=>({dataset:{key:x[1]},textContent:x[2].replace(/<[^>]*>/g,' '),hidden:false}));
const handlers={};const search={value:'',addEventListener:(k,f)=>handlers.input=f,focus:()=>{}};
const clear={addEventListener:(k,f)=>handlers.clear=f};const results={textContent:''},empty={hidden:true};
const map={'#search':search,'#results':results,'#empty':empty,'#clear':clear};
const code=html.match(/<script>([\s\S]*?)<\/script>/)[1];
vm.runInNewContext(code,{document:{querySelector:s=>map[s],querySelectorAll:s=>cards}});
assert.equal(results.textContent,'Показано 9 из 9');
for(const q of ['opencode','github','mcp']){search.value=q;handlers.input();assert.ok(cards.some(c=>!c.hidden));assert.ok(cards.some(c=>c.hidden));assert.equal(empty.hidden,true)}
search.value='zz-no-result-123';handlers.input();assert.equal(empty.hidden,false);assert.equal(cards.filter(c=>!c.hidden).length,0);
handlers.clear();assert.equal(cards.filter(c=>!c.hidden).length,9);assert.equal(empty.hidden,true);
const idx=JSON.parse(fs.readFileSync('agent-index.json','utf8'));assert.equal(idx.modules.length,9);assert.equal(idx.verified.provider_calls,0);assert.equal(idx.verified.windows_tests_pass+idx.verified.linux_tests_pass,201);assert.equal(idx.verified.platform_skips,3); assert.ok(/^[0-9a-f]{40}$/.test(idx.source_sha)); assert.ok(idx.source.includes(idx.source_sha)); for(const m of idx.modules){const key=m.id.toLowerCase();const card=parts.find(x=>x[1].startsWith(key+' '));assert.ok(card&&card[2].includes(m.status)&&card[2].includes(m.detail)&&card[2].includes(m.evidence));} assert.ok(html.includes(idx.ci));assert.ok(!html.includes('/tree/architecture-palace-20261225/'));
for(const filename of ['agent-index.json','llms.txt'])assert.ok(fs.existsSync(filename));
console.log('PASS 9 cards, three searches, empty state, clear, machine index and local documents (DOM fixture, not browser).');
