/* Cache only the versioned public HQ shell, never imported/private data. */
"use strict";
const PREFIX="ssfx-hq-shell-", CACHE=PREFIX+"relay11-owner-workers-v6";
const ASSETS=["./index.html","./styles.css","./app.js","./data.js","./manifest.webmanifest","./icons.svg"];
const URLS=new Set(ASSETS.map(p=>new URL(p,self.registration.scope).href));
self.addEventListener("install",event=>event.waitUntil((async()=>{
  const cache=await caches.open(CACHE);
  await cache.addAll(ASSETS.map(p=>new Request(new URL(p,self.registration.scope),{cache:"reload",credentials:"omit",redirect:"error"})));
  await self.skipWaiting();
})()));
self.addEventListener("activate",event=>event.waitUntil((async()=>{
  for(const name of await caches.keys())if(name.startsWith(PREFIX)&&name!==CACHE)await caches.delete(name);
  await self.clients.claim();
})()));
self.addEventListener("fetch",event=>{
  const request=event.request,u=new URL(request.url);
  if(request.method!=="GET"||u.origin!==self.location.origin||u.search)return;
  // Only exact known static resources; never cache API requests or arbitrary files.
  const key=request.mode==="navigate"&&u.href===self.registration.scope?new URL("./index.html",self.registration.scope).href:u.href;
  if(!URLS.has(key))return;
  event.respondWith((async()=>{
    const cache=await caches.open(CACHE);
    const cached=await cache.match(key);
    if(cached)return cached;
    // Do not write runtime responses to persistent cache.
    return fetch(request);
  })());
});
