"""RELAY11 synthetic HQ browser acceptance. Run in the existing loopback CI sandbox:
python tests/hq_worker_status_smoke.py hq SNAPSHOT.json OUT CHROME CHROMEDRIVER
No real worker receipts, provider, dispatch, or live GitHub requests.
"""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

from hq_smoke import browser_session, no_horizontal_overflow, require, visible, wait_until

REPO = "nurislamtagirov444-wq/hydrac"
ROOT = "https://github.com/" + REPO
COMMIT = "https://api.github.com/repos/" + REPO + "/commits/ssfx-current"
RAW = "https://raw.githubusercontent.com/" + REPO + "/"
A, B, LOCAL = "a"*40, "b"*40, "c"*40
OPEN = "#owner-workers"
REFRESH = "#worker-status-refresh"
LIST = "#worker-status-list"


def journal_url(sha):
    return RAW + sha + "/coordination/task-journal.json"


def status_url(sha):
    return RAW + sha + "/coordination/worker-observation.json"


def install(driver, snapshot):
    # Mock even when the CI host has internet. No pass-through to native fetch.
    # Hold a response that deliberately ignores AbortSignal to test source binding.
    js = r"""
    (() => {
      const repo='nurislamtagirov444-wq/hydrac', raw='https://raw.githubusercontent.com/'+repo+'/';
      const root='https://api.github.com/repos/'+repo+'/commits/ssfx-current';
      const s=window.fx={sha:'a'.repeat(40), mode:'ok', tag:1, calls:[], release:null, at:null};
      const stamp=()=>new Date(Math.max(Date.now(), Date.parse(window.HQ_DATA.source.observed_at)))
                            .toISOString().replace(/\.\d{3}Z$/,'Z');
      const pack=()=>{
        const at=s.at, rec=(kind,id)=>({kind,id:String(id),at,source:s.sha});
        return {schema:'ssfx.worker_observation.v1',project:repo,generated_at:at,
          identity_verified:false,live_telemetry:false,active_workers:null,
          rows:[4,3,2,9].map((pr,i)=>({id:'D'+(i+1),inbox_pr:pr,
            last_work:rec(i?'work_result':'ci_run',700000+s.tag*100+i),
            last_status:i?rec('status_receipt',800000+s.tag*100+i):null,
            controller:['local_return_verified','reported_return','unknown','reported_return'][i]}))};
      };
      Object.defineProperty(navigator,'onLine',{configurable:true,get:()=>true});
      window.fetch=(input,opts={})=>{
        const req=new Request(input,opts), u=req.url;
        s.calls.push([u,req.method,req.credentials,req.cache,req.redirect,req.referrerPolicy]);
        const reply=(body,status=200)=>new Response(body,{status,headers:{'Content-Type':'application/json'}});
        if(u===root){s.at=stamp();return Promise.resolve(reply(JSON.stringify({sha:s.sha,commit:{committer:{date:s.at}}})));}
        if(u===raw+s.sha+'/coordination/task-journal.json')
          return Promise.resolve(reply(JSON.stringify(JOURNAL)));
        if(u!==raw+s.sha+'/coordination/worker-observation.json')return Promise.reject(Error('unexpected route'));
        const value=pack();
        if(s.mode==='hold')return new Promise(resolve=>{s.release=()=>{s.release=null;resolve(reply(JSON.stringify(value)));};});
        if(s.mode==='missing')return Promise.resolve(reply('synthetic diagnostic',404));
        if(s.mode==='failure')return Promise.reject(Error('synthetic transport failure'));
        if(s.mode==='invalid')value.identity_verified=true;
        if(s.mode==='oversize')return Promise.resolve(reply(' '.repeat(16384)+JSON.stringify(value)));
        if(s.mode==='duplicate')return Promise.resolve(reply(JSON.stringify(value).replace(
          '"live_telemetry":false','"live_telemetry":false,"live_telemetry":false')));
        if(s.mode==='overflow')return Promise.resolve(reply(JSON.stringify(value).replace(
          '"active_workers":null','"active_workers":1e999')));
        return Promise.resolve(reply(JSON.stringify(value)));
      };
    })();
    """
    driver.cdp("Page.enable", {})
    driver.cdp("Network.enable", {})
    driver.cdp("Network.setBlockedURLs", {"urls": ["https://*", "wss://*"]})
    driver.cdp("Page.addScriptToEvaluateOnNewDocument",
               {"source": js.replace("JOURNAL", json.dumps(snapshot["journal"], ensure_ascii=True))})


def key(driver, value):
    driver.command("/actions", "POST", {"actions": [
        {"type": "key", "id": "kbd", "actions": [
            {"type": "keyDown", "value": value}, {"type": "keyUp", "value": value}]}]})


def requests(driver, urls):
    calls = driver.evaluate("return window.fx.calls")
    expected = [[u, "GET", "omit", "no-store", "error", "no-referrer"] for u in urls]
    require(calls == expected, "wrong routes/method/options/request count: "+repr(calls))


def source(driver):
    return driver.evaluate("return document.getElementById('source-revision').textContent.trim()")


def journal_view(driver):
    return driver.evaluate("""
        return ['source-revision','source-time','owner-current-label','task-list'].map(
            id=>document.getElementById(id).textContent)
    """)


def links(driver):
    return driver.evaluate("""
        return [...document.querySelectorAll('#worker-status-list a[href]')].map(a=>a.href)
    """)


def work_url(tag):
    return ROOT + "/actions/runs/" + str(700000+tag*100)


def rendered(driver, tag):
    expected = {work_url(tag)}
    for i in (1, 2, 3):
        for base in (700000, 800000):
            expected.add(ROOT + "/pull/4#issuecomment-" + str(base+tag*100+i))
    wait_until(lambda: expected.issubset(links(driver)), message="current evidence links missing")
    allowed = expected | {ROOT + "/pull/" + str(pr) for pr in (2, 3, 4, 9)}
    require(set(links(driver)) <= allowed, "unexpected link in worker observation rows")
    body = driver.evaluate("return document.querySelector(arguments[0]).innerText", LIST)
    require(all("D"+str(i) in body for i in (1, 2, 3, 4)), "worker labels missing")
    require(visible(driver, "#worker-status-note"), "as-of/status disclosure missing")


def idle(driver):
    driver.evaluate_async("const done=arguments[arguments.length-1];setTimeout(done,150);")


def geometry(driver, width):
    no_horizontal_overflow(driver, "worker panel "+str(width))
    require(driver.evaluate("""
        const nodes=[document.querySelector('#worker-status-refresh'),
          document.querySelector('#worker-status-list'),document.querySelector('#worker-status-note'),
          ...document.querySelectorAll('#worker-status-list a[href]')];
        return nodes.every(e=>e && [...e.getClientRects()].some(r=>r.width>0&&r.height>0)
          && [...e.getClientRects()].every(r=>r.left>=-1 && r.right<=innerWidth+1));
    """), "missing, clipped, or offscreen worker panel at "+str(width))


def start(driver, url, width, height):
    driver.viewport(width, height, mobile=(width < 600))
    driver.navigate(url)
    wait_until(lambda: source(driver) == A and visible(driver, OPEN),
               message="initial public journal or team control not ready")
    idle(driver)
    expected = [COMMIT, journal_url(A)]
    requests(driver, expected)
    # Verify a physical keyboard user can reach and activate it (not a synthetic click).
    for _ in range(40):
        if driver.evaluate("return document.activeElement===document.querySelector(arguments[0])", OPEN):
            break
        key(driver, "\ue004")  # Tab
    else:
        raise AssertionError("team control unreachable by Tab")
    key(driver, "\ue007")  # Enter
    rendered(driver, 1)
    expected.append(status_url(A))
    requests(driver, expected)
    geometry(driver, width)
    return expected


def scroll_click(driver, selector):
    # The HQ uses smooth scrolling. A user can scroll to a control and
    # then click it; WebDriver must wait until the actual hit target is
    # visible, rather than clicking during an unfinished scroll.
    driver.evaluate("""
      const e=document.querySelector(arguments[0]);
      if(e)e.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});
      return !!e;
    """, selector)
    wait_until(lambda: driver.evaluate("""
      const e=document.querySelector(arguments[0]);if(!e||e.disabled)return false;
      const r=e.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2;
      if(r.width<=0||r.height<=0||x<0||x>=innerWidth||y<0||y>=innerHeight)return false;
      const hit=document.elementFromPoint(x,y);return hit===e||e.contains(hit);
    """, selector), message="worker control not actually clickable: "+selector)
    driver.click(selector)


def failed_request(driver, expected, mode, unchanged):
    driver.evaluate("fx.mode=arguments[0];fx.tag=7", mode)
    scroll_click(driver, REFRESH)
    expected.append(status_url(A))
    wait_until(lambda: driver.evaluate("return fx.calls.length") >= len(expected))
    idle(driver)
    require(journal_view(driver) == unchanged, "failed observation replaced journal: "+mode)
    require(work_url(7) not in links(driver), "invalid observation installed: "+mode)
    wait_until(lambda: driver.evaluate("""
        return ['worker-status-note','owner-notification','worker-status-list'].some(id=>{
          const e=document.getElementById(id);
          return e && e.getClientRects().length &&
            /неизвест|не (удал|получ|загруж|доступ)|нет |ошиб|недоступ|некоррект|отклон|устар|unknown|unavailable|error|invalid/i.test(e.innerText)
        })
    """), message="failed refresh has no visible uncertainty: "+mode)
    wait_until(lambda: driver.evaluate("""
      const e=document.querySelector('#worker-status-refresh');
      return e&&!e.disabled&&e.getAttribute('aria-busy')!=='true';
    """), message="worker refresh did not recover: "+mode)
    driver.evaluate("window.dispatchEvent(new Event('online'))")
    idle(driver)
    requests(driver, expected)  # No retry on settle or online event.


def old_source_guard(driver):
    # Retaining data is allowed only with visible old-source disclosure.
    require(driver.evaluate("""
        const stale=[...document.querySelectorAll('#worker-status-list a[href]')]
          .some(a=>a.href===arguments[0]&&a.getClientRects().length);
        if(!stale)return true;
        const text=['worker-status-note','worker-status-list','owner-content']
          .map(id=>document.getElementById(id)?.innerText||'').join(' ');
        return text.includes(arguments[1])&&/стар|прежн|неактуал|устар|old|stale/i.test(text);
    """, work_url(2), A[:7]), "old evidence still visible without old SHA disclosure")


def race(driver, expected, imported_path, use_import):
    driver.evaluate("fx.mode='hold';fx.tag=9")
    scroll_click(driver, REFRESH)
    wait_until(lambda: driver.evaluate("return typeof fx.release==='function'"))
    expected.append(status_url(A))
    requests(driver, expected)
    if use_import:
        scroll_click(driver, "#owner-technical")
        driver.file("#import-file", imported_path)
        wait_until(lambda: source(driver) == LOCAL, message="local import not installed")
        scroll_click(driver, "#owner-back")
    else:
        driver.evaluate("fx.sha='b'.repeat(40);fx.mode='ok';fx.tag=3")
        scroll_click(driver, "#owner-refresh")
        expected.extend([COMMIT, journal_url(B)])
        wait_until(lambda: source(driver) == B, message="new public journal not installed")
    driver.evaluate("fx.release()")
    idle(driver)
    require(work_url(9) not in links(driver), "late never-before-rendered old response was adopted")
    old_source_guard(driver)
    requests(driver, expected)
    if use_import:
        if driver.evaluate("const e=document.querySelector(arguments[0]);return !!e&&!e.disabled&&e.getClientRects().length>0", OPEN):
            scroll_click(driver, OPEN)
        idle(driver)
        require(source(driver) == LOCAL and work_url(9) not in links(driver),
                "import became a verified public observation")
        old_source_guard(driver)
        requests(driver, expected)
    else:
        # A detached panel may need opening again. If it is still open, refresh it.
        scroll_click(driver, REFRESH if visible(driver, REFRESH) else OPEN)
        rendered(driver, 3)
        expected.append(status_url(B))
        requests(driver, expected)
        require(work_url(9) not in links(driver), "wrong-revision evidence survived fresh load")


def pwa_upgrade_smoke(app, browser, driver_binary):
    old, new = 'live01-hq-refresh-v5', 'relay11-owner-workers-v6'
    prefix = 'ssfx-hq-shell-'
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)/'hq'
        shutil.copytree(app,stage)
        sw, page = stage/'sw.js', stage/'index.html'
        newer, html = sw.read_bytes(), page.read_bytes()
        require(newer.count(new.encode()) == 1, 'release must bump the installed v5 shell key')
        sw.write_bytes(newer.replace(new.encode(),old.encode()))
        page.write_text('<!doctype html><meta charset=utf-8><p id="old-shell">v5</p><script>navigator.serviceWorker.register("./sw.js")</script>',encoding='utf-8')
        for path in (sw,page): os.utime(path,(946684800,946684800))
        with browser_session(stage,browser,driver_binary) as (d,url,_):
            d.cdp('Page.addScriptToEvaluateOnNewDocument',{'source':'''const origFetch=window.fetch; window.fetch=function(input,...args){const u=new URL(input instanceof Request?input.url:input,location.href);if(u.origin!==location.origin){sessionStorage.setItem('egress','attempted');return Promise.reject(new Error('external request'));}return origFetch.call(this,input,...args);};'''})
            d.navigate(url)
            wait_until(lambda:d.evaluate('return !!navigator.serviceWorker.controller'),seconds=20)
            require(d.evaluate('return !!document.querySelector("#old-shell")'), 'old fixture not loaded')
            keys = lambda:d.evaluate_async('const done=arguments[0]; caches.keys().then(done,()=>done([]));')
            require(prefix+old in keys(), 'v5 not cached')
            d.evaluate('window.changed=false;navigator.serviceWorker.addEventListener("controllerchange",()=>{window.changed=true},{once:true});')
            page.write_bytes(html)
            sw.write_bytes(newer)
            require(d.evaluate_async('const done=arguments[0];navigator.serviceWorker.getRegistration().then(r=>r.update()).then(()=>done(true),e=>done(String(e)));') is True, 'worker update failed')
            wait_until(lambda:d.evaluate('return window.changed===true') and set(keys())=={prefix+new},seconds=25,message='controller/cache did not migrate')
            d.cdp('Network.enable',{})
            d.cdp('Network.clearBrowserCache',{})
            d.cdp('Network.emulateNetworkConditions',{'offline':True,'latency':0,'downloadThroughput':0,'uploadThroughput':0})
            d.command('/refresh','POST',{})
            wait_until(lambda:d.evaluate('return !navigator.onLine && !!navigator.serviceWorker.controller && !document.querySelector("#old-shell") && !!document.querySelector("button#owner-workers")'),message='new offline shell unavailable')
            scroll_click(d,OPEN)
            require(d.evaluate('return !document.querySelector("#worker-status-panel").hidden && sessionStorage.getItem("egress")===null'), 'offline team action or zero-fetch invariant failed')


def smoke(app, snapshot_path, output, chrome, chromedriver):
    snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
    output.mkdir(parents=True, exist_ok=True)
    with browser_session(app, chrome, chromedriver) as (driver, url, temp):
        imported = dict(snapshot, source=dict(snapshot["source"], revision=LOCAL, kind="local_import"))
        local_path = temp / "synthetic-import.json"
        local_path.write_text(json.dumps(imported), encoding="utf-8")
        install(driver, snapshot)
        for width, height in ((1440, 900), (390, 844), (320, 740)):
            for iteration in (1, 2):
                expected = start(driver, url, width, height)
                unchanged = journal_view(driver)
                driver.evaluate("fx.tag=2")
                scroll_click(driver, REFRESH)
                rendered(driver, 2)
                expected.append(status_url(A))
                requests(driver, expected)
                require(journal_view(driver) == unchanged, "worker refresh changed journal")
                if iteration == 1:
                    driver.screenshot(output / ("worker-status-%d.png" % width), width, height)
                if width == 1440 and iteration == 1:
                    for mode in ("missing", "failure", "invalid", "oversize", "duplicate", "overflow"):
                        failed_request(driver, expected, mode, unchanged)
                race(driver, expected, local_path, use_import=(iteration == 2))
    pwa_upgrade_smoke(app,chrome,chromedriver)
    print("RELAY11_HQ_WORKER_SMOKE "+json.dumps({
        "synthetic": True, "viewport_widths": [1440, 390, 320],
        "flows_per_width": 2, "pwa_upgrade": True, "live_telemetry": False, "identity_verified": False,
        "dispatch": False,
    }, sort_keys=True))


if __name__ == "__main__":
    require(len(sys.argv) == 6, "usage: hq_worker_status_smoke.py app snapshot output chrome chromedriver")
    smoke(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4], sys.argv[5])
