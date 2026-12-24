"""RELAY11 synthetic HQ browser acceptance. Run in the existing loopback CI sandbox:
python tests/hq_worker_status_smoke.py hq SNAPSHOT.json OUT CHROME CHROMEDRIVER
No real worker receipts, provider, dispatch, or live GitHub requests.
"""
import json
from pathlib import Path
import sys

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


def failed_request(driver, expected, mode, unchanged):
    driver.evaluate("fx.mode=arguments[0];fx.tag=7", mode)
    driver.click(REFRESH)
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
    driver.click(REFRESH)
    wait_until(lambda: driver.evaluate("return typeof fx.release==='function'"))
    expected.append(status_url(A))
    requests(driver, expected)
    if use_import:
        driver.click("#owner-technical")
        driver.file("#import-file", imported_path)
        wait_until(lambda: source(driver) == LOCAL, message="local import not installed")
        driver.click("#owner-back")
    else:
        driver.evaluate("fx.sha='b'.repeat(40);fx.mode='ok';fx.tag=3")
        driver.click("#owner-refresh")
        expected.extend([COMMIT, journal_url(B)])
        wait_until(lambda: source(driver) == B, message="new public journal not installed")
    driver.evaluate("fx.release()")
    idle(driver)
    require(work_url(9) not in links(driver), "late never-before-rendered old response was adopted")
    old_source_guard(driver)
    requests(driver, expected)
    if use_import:
        if driver.evaluate("const e=document.querySelector(arguments[0]);return !!e&&!e.disabled&&e.getClientRects().length>0", OPEN):
            driver.click(OPEN)
        idle(driver)
        require(source(driver) == LOCAL and work_url(9) not in links(driver),
                "import became a verified public observation")
        old_source_guard(driver)
        requests(driver, expected)
    else:
        # A detached panel may need opening again. If it is still open, refresh it.
        driver.click(REFRESH if visible(driver, REFRESH) else OPEN)
        rendered(driver, 3)
        expected.append(status_url(B))
        requests(driver, expected)
        require(work_url(9) not in links(driver), "wrong-revision evidence survived fresh load")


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
                driver.click(REFRESH)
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
    print("RELAY11_HQ_WORKER_SMOKE "+json.dumps({
        "synthetic": True, "viewport_widths": [1440, 390, 320],
        "flows_per_width": 2, "live_telemetry": False, "identity_verified": False,
        "dispatch": False,
    }, sort_keys=True))


if __name__ == "__main__":
    require(len(sys.argv) == 6, "usage: hq_worker_status_smoke.py app snapshot output chrome chromedriver")
    smoke(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4], sys.argv[5])
