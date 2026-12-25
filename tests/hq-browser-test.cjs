'use strict';
const fs=require('node:fs'),path=require('node:path'),cp=require('node:child_process'),assert=require('node:assert/strict');
const {pathToFileURL}=require('node:url');
const root=path.resolve(__dirname,'..'),proof=path.join(root,'proof'),html=path.join(root,'docs','hq.html');
const chrome=[String.raw`C:\Program Files\Google\Chrome\Application\chrome.exe`,String.raw`C:\Program Files (x86)\Google\Chrome\Application\chrome.exe`].find(p=>fs.existsSync(p));
if(!chrome)throw Error('Chrome unavailable');
fs.mkdirSync(proof,{recursive:true});
const profile=fs.mkdtempSync(path.join(proof,'chrome-'));
const proc=cp.spawn(chrome,['--headless=new','--disable-gpu','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--no-default-browser-check','--no-first-run','--remote-debugging-address=127.0.0.1','--remote-debugging-port=0','--user-data-dir='+profile,'about:blank'],{stdio:'ignore',windowsHide:true});
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
let socket,serial=0,pending=new Map(),session;
function send(method,params={},sid){return new Promise((resolve,reject)=>{let id=++serial;pending.set(id,{resolve,reject});socket.send(JSON.stringify({id,method,params,...(sid?{sessionId:sid}:{})}));setTimeout(()=>{if(pending.has(id)){pending.delete(id);reject(Error('CDP timeout '+method));}},6000).unref();});}
async function evaluate(expression){const r=await send('Runtime.evaluate',{expression,returnByValue:true},session);if(r.exceptionDetails)throw Error('browser evaluation failed');return r.result.value;}
(async()=>{
 let portFile=path.join(profile,'DevToolsActivePort');
 for(let i=0;i<60&&!fs.existsSync(portFile);i++)await sleep(250);
 if(!fs.existsSync(portFile))throw Error('Chrome readiness timeout');
 const [port,wsPath]=fs.readFileSync(portFile,'utf8').trim().split(/\r?\n/);
 assert.ok(/^\d+$/.test(port)&&wsPath.startsWith('/devtools/browser/'));
 socket=new WebSocket('ws://127.0.0.1:'+port+wsPath);
 await new Promise((res,rej)=>{socket.addEventListener('open',res,{once:true});socket.addEventListener('error',rej,{once:true});});
 socket.addEventListener('message',e=>{const x=JSON.parse(e.data);if(!pending.has(x.id))return;const p=pending.get(x.id);pending.delete(x.id);if(x.error)p.reject(Error(x.error.message));else p.resolve(x.result);});
 const {targetId}=await send('Target.createTarget',{url:'about:blank'});
 session=(await send('Target.attachToTarget',{targetId,flatten:true})).sessionId;
 await send('Page.enable',{},session);
 for(const [width,height,name] of [[390,844,'mobile'],[1280,900,'desktop']]){
  await send('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:width<500},session);
  await send('Page.navigate',{url:pathToFileURL(html).href},session);
  for(let i=0;i<30;i++){await sleep(100);if(await evaluate("document.readyState==='complete' && !!document.querySelector('#hq')"))break;}
  const layout=await evaluate("({width:innerWidth,scroll:document.documentElement.scrollWidth,cards:document.querySelectorAll('#dot-cards .dot-card').length,header:!!document.querySelector('#working-result'),evidence:!!document.querySelector('#evidence'),owner:!!document.querySelector('#owner-action'),buttons:[...document.querySelectorAll('#filters [data-filter]')].map(x=>x.dataset.filter),links:[...document.querySelectorAll('a[href]')].map(x=>x.href)})");
  assert.equal(layout.width,width);assert.ok(layout.scroll<=width+1);assert.equal(layout.cards,4);assert.ok(layout.header&&layout.evidence&&layout.owner);
  assert.ok(layout.links.every(l=>l.startsWith('https://github.com/nurislamtagirov444-wq/hydrac/')));
  assert.ok(layout.buttons.includes('pending')&&layout.buttons.includes('all'));
  const note=await evaluate("getComputedStyle(document.querySelector('header .note')).color"); const rgb=note.match(/\d+/g).slice(0,3).map(Number); const lum=rgb=>rgb.map(v=>v/255).map(v=>v<=0.04045?v/12.92:((v+0.055)/1.055)**2.4).reduce((a,v,i)=>a+v*[.2126,.7152,.0722][i],0); assert.ok((lum(rgb)+.05)/(lum([35,75,131])+.05)>=4.5,'header snapshot caveat contrast');
  const detail=await evaluate("document.querySelector('#dot-d2 details summary').click();document.querySelector('#dot-d2 details').open");assert.equal(detail,true);
  assert.equal(await evaluate("document.querySelector('#filters [data-filter=pending]').click();[...document.querySelectorAll('#dot-cards .dot-card')].filter(x=>!x.hidden).length"),3);
  assert.equal(await evaluate("document.querySelector('#filters [data-filter=pending]').getAttribute('aria-pressed')"),'true');
  assert.equal(await evaluate("document.querySelector('#filters [data-filter=all]').click();[...document.querySelectorAll('#dot-cards .dot-card')].filter(x=>!x.hidden).length"),4);
  const image=await send('Page.captureScreenshot',{format:'png',captureBeyondViewport:false},session);
  fs.writeFileSync(path.join(proof,'hq-'+name+'.png'),Buffer.from(image.data,'base64'));
  console.log('HQ '+name+' PASS viewport '+width+'x'+height+' no overflow, 4 cards, filters and details; screenshot captured');
 }
 await send('Browser.close').catch(()=>{});
})().catch(err=>{console.error(err.message);process.exitCode=1;}).finally(()=>{if(socket)socket.close();if(proc.exitCode===null)proc.kill()});
