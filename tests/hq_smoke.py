"""Local deterministic browser and screenshot smoke checks for the Z12 HQ app.
No Selenium/Playwright packages, remote WebDriver, browser profile, or provider calls.
"""
import base64
from contextlib import contextmanager
import functools
import hashlib
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from urllib.request import Request, build_opener, ProxyHandler
from urllib.error import HTTPError


OPENER = build_opener(ProxyHandler({}))


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def request(base, path, method="GET", body=None, timeout=15):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = Request(base + path, data=data, method=method,
                  headers={"Content-Type": "application/json"} if data else {})
    try:
        with OPENER.open(req, timeout=timeout) as response:
            payload = json.loads(response.read())
    except HTTPError as exc:
        try:
            details = json.loads(exc.read(65536)).get("value",{})
            message = str(details.get("message",""))[:500]
        except (ValueError,TypeError,AttributeError):
            message = ""
        raise AssertionError(f"WebDriver {method} {path.rsplit('/',1)[-1]} HTTP {exc.code}: {message}") from exc
    value = payload.get("value")
    require(not (isinstance(value, dict) and value.get("error")),
            "WebDriver returned error")
    return value


def wait_until(fn, *, seconds=10, message="browser condition timed out"):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if result := fn():
            return result
        time.sleep(0.1)
    raise AssertionError(message)


class Driver:
    def __init__(self, base, browser, profile):
        self.base = base
        capabilities = {"browserName": "chrome",
                        "goog:loggingPrefs": {"browser": "ALL"},
                        "goog:chromeOptions": {"binary": browser,
                            "args": ["--headless=new", "--disable-gpu",
                                     "--disable-dev-shm-usage", "--no-first-run",
                                     "--no-default-browser-check",
                                     "--disable-background-networking",
                                     "--disable-sync", "--no-sandbox",
                                     "--user-data-dir="+str(profile)],
                            "prefs": {"download.default_directory": str(profile.parent/"downloads"),
                                      "download.prompt_for_download": False,
                                      "download.directory_upgrade": True}}}
        result = request(base, "/session", "POST",
                         {"capabilities": {"alwaysMatch": capabilities}}, timeout=30)
        self.session = result["sessionId"]

    def command(self, suffix, method="GET", body=None, timeout=15):
        return request(self.base, "/session/"+self.session+suffix, method, body, timeout)

    def evaluate(self, script, *args):
        return self.command("/execute/sync", "POST", {"script": script, "args": args})

    def element(self, selector):
        value = self.command('/element', 'POST', {'using':'css selector','value':selector})
        return value['element-6066-11e4-a52e-4f735466cecf']

    def click(self, selector):
        self.command('/element/'+self.element(selector)+'/click', 'POST', {})

    def file(self, selector, path):
        element = self.element(selector)
        self.command('/element/'+element+'/value', 'POST', {'text':str(path.absolute()),'value':list(str(path.absolute()))})

    def evaluate_async(self, script, *args):
        return self.command("/execute/async", "POST", {"script":script,"args":args})

    def navigate(self, url):
        self.command("/url", "POST", {"url": url})

    def cdp(self, cmd, params):
        return self.command("/goog/cdp/execute", "POST", {"cmd": cmd, "params": params})

    def viewport(self, width, height, mobile=False):
        self.cdp("Emulation.setDeviceMetricsOverride",
                 {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": mobile})
        wait_until(lambda: self.evaluate("return innerWidth===arguments[0] && innerHeight===arguments[1]",
                                         width, height),
                   message="exact browser viewport unavailable")

    def screenshot(self, path, width, height):
        data = base64.b64decode(self.command("/screenshot"), validate=True)
        require(data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR",
                "invalid screenshot PNG")
        require(struct.unpack(">II", data[16:24]) == (width, height),
                "incorrect screenshot dimensions")
        require(len(data) > 1024, "screenshot unexpectedly small")
        path.write_bytes(data)

    def close(self):
        self.command("", "DELETE")


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass


@contextmanager
def browser_session(app, browser, driver_binary):
    with tempfile.TemporaryDirectory(prefix="ssfx-z12-") as tmp:
        path = Path(tmp)
        (path/"downloads").mkdir()
        handler = functools.partial(QuietHandler, directory=str(app))
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            driver_port = sock.getsockname()[1]
        base = f"http://127.0.0.1:{driver_port}"
        log = path/"driver.log"
        with log.open("wb") as stream:
            proc = subprocess.Popen([driver_binary, f"--port={driver_port}",
                                     "--allowed-ips=127.0.0.1"],
                                    stdout=stream, stderr=subprocess.STDOUT)
        def ready():
            try:
                return request(base, "/status", timeout=1).get("ready")
            except OSError:
                return False
        session = None
        try:
            wait_until(ready, message="ChromeDriver not ready")
            session = Driver(base, browser, path/"profile")
            yield session, f"http://127.0.0.1:{server.server_port}/", path/"downloads"
        finally:
            try:
                if session is not None:
                    session.close()
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)


def row_count(driver):
    return driver.evaluate("return document.querySelectorAll('#task-list .task-row').length")


def text(driver, selector):
    return driver.evaluate("return document.querySelector(arguments[0]).innerText", selector)


def set_control(driver, selector, value, event):
    driver.evaluate("const el=document.querySelector(arguments[0]);el.value=arguments[1];"
                    "el.dispatchEvent(new Event(arguments[2], {bubbles:true}));",
                    selector, value, event)


def visible(driver, selector):
    return driver.evaluate("const e=document.querySelector(arguments[0]);return !!e && e.getClientRects().length>0",selector)


def writable_snapshot(snapshot):
    return json.loads(json.dumps(snapshot))


def synthetic_snapshot(canonical, active):
    """Explicit test-only journal; its SHA is a synthetic label, not a Git commit."""
    fixture = writable_snapshot(canonical)
    label = "all-reported" if active is None else f"active-{active}"
    fixture["source"]["revision"] = hashlib.sha1(("hq-smoke-fixture:"+label+":"+canonical["source"]["revision"]).encode("ascii")).hexdigest()
    for task in fixture["journal"]["tasks"]:
        number = task["number"]
        done = active is None or number < active
        task.update(title=f"Synthetic smoke fixture Z{number}", reported=done,
                    implementation="tested" if done else "in_progress" if number == active else "queued",
                    acceptance="partial" if done else "pending",
                    evidence=["https://github.com/nurislamtagirov444-wq/hydrac/commit/"+fixture["source"]["revision"]],
                    remaining="Synthetic local browser fixture; not a report of actual work.")
    return fixture


def expected_public_requests(snapshot):
    return [
        ["https://api.github.com/repos/nurislamtagirov444-wq/hydrac/commits/ssfx-current","omit","no-store","error"],
        ["https://raw.githubusercontent.com/nurislamtagirov444-wq/hydrac/"+snapshot["source"]["revision"]+"/coordination/task-journal.json","omit","no-store","error"]]


def mock_public_snapshot(driver, snapshot):
    driver.evaluate("const snap=arguments[0];window.__hqSmokeFetches=[];window.fetch=(u,o)=>{"
                    "window.__hqSmokeFetches.push([String(u),o.credentials,o.cache,o.redirect]);"
                    "const root='https://api.github.com/repos/nurislamtagirov444-wq/hydrac/commits/ssfx-current';"
                    "const raw='https://raw.githubusercontent.com/nurislamtagirov444-wq/hydrac/'+snap.source.revision+'/coordination/task-journal.json';"
                    "const body=u===root?{sha:snap.source.revision,commit:{committer:{date:snap.source.observed_at}}}:u===raw?snap.journal:null;"
                    "return body?Promise.resolve(new Response(JSON.stringify(body),{status:200})):Promise.reject(new Error('unexpected URL'));};",
                    snapshot)


def check_final_snapshot(driver, snapshot, path, *, label):
    tasks = snapshot["journal"]["tasks"]
    next_task = next((t for t in tasks if not t["reported"]), None)
    active = next_task["number"] if next_task and next_task["implementation"]=="in_progress" else None
    reported = sum(t["reported"] for t in tasks)
    queued = sum(t["implementation"]=="queued" for t in tasks)
    # Both owner refresh and technical import must represent exactly this local/mock state.
    if visible(driver,"#technical-view"):
        driver.click("#owner-back")
    mock_public_snapshot(driver,snapshot)
    driver.click("#owner-refresh")
    wait_until(lambda:driver.evaluate("return window.__hqSmokeFetches.length===2") and
               "Получен публичный снимок" in text(driver,"#owner-notification"),
               message="final-state mock refresh failed: "+label)
    require(driver.evaluate("return window.__hqSmokeFetches")==expected_public_requests(snapshot),
            "final-state refresh called unexpected endpoint")
    require("отчёты %d/17"%reported in text(driver,"#owner-source-label") and
            "Публичный снимок GitHub · не live" in text(driver,"#owner-source-label"),
            "final-state owner source/report count")
    if active is not None:
        require(text(driver,"#owner-current-label").startswith("З%d ·"%active),"incorrect active owner task")
    elif next_task is None:
        require(text(driver,"#owner-current-label")=="Все отчёты отражены в журнале",
                "completed journal fabricated active task")
    else:
        require("Следующая: З%d"%next_task["number"] in text(driver,"#owner-current-label"),
                "queued task was presented as active")
    driver.click("#owner-active")
    cards=driver.evaluate("return document.querySelectorAll('#owner-content .owner-task-card').length")
    if next_task is None:
        require(cards==0 and "Активных задач по снимку нет" in text(driver,"#owner-content"),
                "completed owner list fabricated current work")
    driver.click("#owner-give-task")
    if active is not None:
        require(visible(driver,"#owner-copy"),"active owner copy unavailable")
        set_control(driver,"#owner-command","Synthetic final-state draft","input")
        driver.click("#owner-copy")
        wait_until(lambda:visible(driver,"#owner-copy-output"),message="final-state copy failed")
        require(driver.evaluate("return document.querySelector('#owner-copy-output').value")==
                "З%d\nSynthetic final-state draft"%active,"copy not bound to active final-state task")
        driver.click("#owner-clear")
    else:
        require(not visible(driver,"#owner-copy") and "Активной задачи по этому снимку нет" in text(driver,"#owner-content"),
                "no-active owner composer available")
    require(driver.evaluate("return window.__hqSmokeFetches")==expected_public_requests(snapshot),
            "final-state owner copy/controls triggered external request")
    driver.click("#owner-technical")
    driver.file("#import-file",path)
    wait_until(lambda:"Импортирован локальный снимок" in text(driver,"#notification") and
               text(driver,"#source-revision")==snapshot["source"]["revision"],
               message="final-state local import failed")
    require("Локальный импорт" in text(driver,"#source-label") and row_count(driver)==17,
            "final-state import source or task count")
    require(driver.evaluate("return [...document.querySelectorAll('#summary-grid .metric-value')].map(e=>e.innerText)")
            ==[f"{reported}/17",str(int(active is not None)),str(queued),"17"],"final-state summary mismatch")
    set_control(driver,"#task-filter","active","change")
    require(row_count(driver)==int(active is not None),"final-state active filter mismatch")
    set_control(driver,"#task-filter","all","change")
    options=driver.evaluate("return [...document.querySelectorAll('#draft-task option')].map(e=>e.value)")
    require(options==([str(active)] if active is not None else [""]),"final-state draft task options")
    if active is None:
        require(driver.evaluate("return document.querySelector('#draft-task').disabled && document.querySelector('#draft-save').disabled"),
                "no-active technical composer enabled")
        before=driver.evaluate("return document.querySelectorAll('#draft-history .row').length")
        set_control(driver,"#draft-command","Synthetic blocked final-state draft","input")
        driver.evaluate("document.querySelector('#draft-form').dispatchEvent(new Event('submit',{bubbles:true,cancelable:true}))")
        require(driver.evaluate("return document.querySelectorAll('#draft-history .row').length")==before,
                "no-active technical submit created a draft")
        driver.click("#technical-compose-clear")
    require(driver.evaluate("return window.__hqSmokeFetches")==expected_public_requests(snapshot),
            "final-state import/composer triggered external request")
    return {"scenario":label,"next_unreported":next_task["number"] if next_task else None,
            "active_task":active,"reported":reported,"queued":queued,"mock_refresh":True,"local_import":True}



def wait_refresh_idle(driver):
    wait_until(lambda: driver.evaluate(
        "return document.readyState==='complete' && ['owner-refresh','refresh-btn'].every(id=>"
        "document.getElementById(id) && !document.getElementById(id).disabled)"),
        seconds=12, message="refresh buttons did not recover")


def install_live_fixture(driver, snapshot):
    # Installed before any page script on every normal navigation. All application fetches
    # are captured; only the two exact documented read-only endpoints can return data.
    # Hold the first request until the test has observed the busy state in both views.
    # The disposable runner has only loopback, which Chrome may report as offline even
    # after CDP network emulation. Model online availability only inside this synthetic
    # public-fixture document; never alter navigator.onLine in the legacy offline run.
    driver.cdp("Page.enable", {})
    driver.cdp("Page.addScriptToEvaluateOnNewDocument", {"source": (
        "(() => {const snap="+json.dumps(snapshot, ensure_ascii=True)+";"
        "const s=window.__hqLiveFixture={requests:[],hold:true,release:null,fail:false,"
        "nativeOnlineAtInjection:navigator.onLine,onlineOverride:false};"
        "try{Object.defineProperty(navigator,'onLine',{configurable:true,get:()=>true});"
        "s.onlineOverride=navigator.onLine===true;}catch{}"
        "const root='https://api.github.com/repos/nurislamtagirov444-wq/hydrac/commits/ssfx-current';"
        "const raw='https://raw.githubusercontent.com/nurislamtagirov444-wq/hydrac/'+snap.source.revision+'/coordination/task-journal.json';"
        "window.fetch=(u,o={})=>{"
        "s.requests.push([String(u),o.credentials,o.cache,o.redirect]);"
        "if((o.method||'GET')!=='GET'||o.credentials!=='omit'||o.cache!=='no-store'||o.redirect!=='error'||(u!==root&&u!==raw))"
        "return Promise.reject(new Error('unexpected fixture request'));"
        "const reply=()=>s.fail?new Response('synthetic private diagnostic must not be echoed',{status:503}):"
        "new Response(JSON.stringify(u===root?{sha:snap.source.revision,commit:{committer:{date:snap.source.observed_at}}}:snap.journal),{status:200});"
        "if(s.hold&&u===root){s.hold=false;return new Promise(resolve=>{s.release=()=>{s.release=null;resolve(reply());};});}"
        "return Promise.resolve(reply());};})();")})


def refresh_text_geometry(driver, selector):
    require(driver.evaluate(
        "const e=document.querySelector(arguments[0]);if(!e||!e.getClientRects().length)return false;"
        "const r=e.getBoundingClientRect(),s=getComputedStyle(e),range=document.createRange();"
        "range.selectNodeContents(e);const t=range.getBoundingClientRect();"
        "return e.innerText.trim()==='Обновить снимок' && s.visibility==='visible' && "
        "t.width>0 && t.height>0 && t.left>=r.left-1 && t.right<=r.right+1 && "
        "t.top>=r.top-1 && t.bottom<=r.bottom+1 && r.left>=-1 && r.right<=innerWidth+1;",
        selector), "refresh button label not explicit or visually clipped: "+selector)


def summary_geometry(driver):
    require(driver.evaluate(
        "const cards=[...document.querySelectorAll('#summary-grid .card')];"
        "return cards.length===4 && cards.every(c=>{const l=c.querySelector('.metric-label'),n=c.querySelector('.metric-note');"
        "if(!l||!n||!l.innerText.trim()||!n.innerText.trim())return false;"
        "const a=l.getBoundingClientRect(),b=n.getBoundingClientRect(),p=c.getBoundingClientRect();"
        "return a.height>0&&b.height>0&&b.top-a.bottom>=1&&"
        "a.left>=p.left-1&&a.right<=p.right+1&&b.left>=p.left-1&&b.right<=p.right+1&&b.bottom<=p.bottom+1;});"
    ), "KPI label/subtitle concatenation, missing vertical spacing or clipping")


def no_horizontal_overflow(driver, label):
    require(driver.evaluate("return document.documentElement.scrollWidth<=document.documentElement.clientWidth"),
            label+" horizontal overflow")


def live_refresh_smoke(app, canonical, output, browser, driver_binary):
    reports=sum(t["reported"] for t in canonical["journal"]["tasks"])
    revision=canonical["source"]["revision"]
    expected=expected_public_requests(canonical)
    with browser_session(app, browser, driver_binary) as (driver,url,_downloads):
        install_live_fixture(driver,canonical)
        driver.cdp("Network.enable", {})
        driver.cdp("Network.emulateNetworkConditions",{"offline":False,"latency":0,
                    "downloadThroughput":-1,"uploadThroughput":-1})
        driver.cdp("Emulation.setEmulatedMedia",{"features":[{"name":"prefers-reduced-motion","value":"reduce"}]})
        driver.viewport(1440,900)
        driver.navigate(url)

        def requests():
            return driver.evaluate("return window.__hqLiveFixture.requests")

        def startup_diagnostic():
            # Only fixture harness flags, count, document state, and bounded visible
            # local application notices. No URLs, response body, private data or secrets.
            return json.dumps(driver.evaluate(
                "const s=window.__hqLiveFixture;return {online:navigator.onLine,"
                "fixtureInstalled:!!s,nativeOnlineAtInjection:s?.nativeOnlineAtInjection??null,"
                "onlineOverride:s?.onlineOverride??null,readyState:document.readyState,"
                "requestCount:s?.requests?.length??null,held:typeof s?.release==='function',"
                "ownerStatus:(document.getElementById('owner-notification')?.textContent||'').slice(0,200),"
                "technicalStatus:(document.getElementById('notification')?.textContent||'').slice(0,200)};"
            ),ensure_ascii=True,sort_keys=True)

        def wait_startup():
            try:
                wait_until(lambda:driver.evaluate("return !!window.__hqLiveFixture"),
                           seconds=3,message="startup fixture injection missing")
                require(driver.evaluate("return window.__hqLiveFixture.onlineOverride===true && navigator.onLine===true"),
                        "synthetic online state not installed")
                wait_until(lambda:driver.evaluate("return typeof window.__hqLiveFixture?.release==='function'"),
                           message="startup did not issue one automatic public refresh")
            except AssertionError as exc:
                raise AssertionError(str(exc)+"; synthetic startup diagnostic: "+startup_diagnostic()) from exc
            print("LIVE01_HQ_ONLINE_FIXTURE "+startup_diagnostic(),flush=True)
            require(requests()==expected[:1],"startup sent unexpected or duplicate requests")
            require(driver.evaluate("return ['owner-refresh','refresh-btn'].every(id=>document.getElementById(id).disabled)"),
                    "both owner and technical refresh must be disabled while the startup operation is pending")

        def release_startup():
            driver.evaluate("window.__hqLiveFixture.release()")
            wait_success(expected)

        def wait_success(fetches):
            wait_until(lambda:requests()==fetches and
                       "Получен публичный снимок" in text(driver,"#owner-notification") and
                       text(driver,"#source-revision")==revision,
                       message="public fixture refresh did not show exact current revision")
            wait_refresh_idle(driver)
            require("отчёты %d/17"%reports in text(driver,"#owner-source-label")
                    and "Публичный снимок GitHub · не live" in text(driver,"#owner-source-label"),
                    "current source/count or non-live label missing")
            require("Получен публичный снимок" in text(driver,"#notification"),
                    "refresh success not shared across both views")

        def owner_navigation():
            before=requests()
            for selector,heading in (("#owner-completed","Готовые отчёты"),
                                     ("#owner-problems","Проблемы и ограничения"),
                                     ("#owner-reports","Отчёты и доказательства"),
                                     ("#owner-give-task","Дать поручение"),
                                     ("#owner-active","Что сейчас делается")):
                driver.click(selector)
                require(text(driver,"#owner-content h2")==heading
                        and visible(driver,"#owner-view") and not visible(driver,"#technical-view"),
                        "owner navigation failed: "+selector)
                if selector in ("#owner-completed","#owner-reports"):
                    require(driver.evaluate("return document.querySelectorAll('#owner-content .owner-task-card').length")==reports,
                            "owner report count changed")
                if selector=="#owner-give-task" and reports==17:
                    require(not visible(driver,"#owner-copy"),"all-reported snapshot fabricated command dispatch")
                no_horizontal_overflow(driver,selector)
            require(requests()==before,"owner navigation attempted hidden fetch or dispatch")

        def technical_navigation():
            before=requests()
            require(visible(driver,"#technical-view") and not visible(driver,"#owner-view"),
                    "technical navigation not opened")
            for section in ("tasks","roster","systems","health","commands","overview"):
                driver.click('.sidebar nav a[href="#'+section+'"]')
                wait_until(lambda:driver.evaluate("return location.hash==='#'+arguments[0]",section),
                           message="technical navigation failed: "+section)
                require(visible(driver,"#"+section),"technical section missing: "+section)
                no_horizontal_overflow(driver,section)
            require(requests()==before,"technical navigation attempted hidden fetch or dispatch")

        # Pass 1: actual desktop open; the shared refresh must run once, even if a
        # synthetic UI event is delivered to either disabled button while in flight.
        wait_startup()
        require(visible(driver,"#owner-view"),"owner view not available during refresh")
        driver.click("#owner-technical")
        require(visible(driver,"#technical-view"),"technical panel unavailable during refresh")
        driver.evaluate("for(const id of ['owner-refresh','refresh-btn'])"
                        "document.getElementById(id).dispatchEvent(new MouseEvent('click',{bubbles:true}))")
        require(requests()==expected[:1],"disabled refresh event bypassed shared in-flight guard")
        release_startup()
        refresh_text_geometry(driver,"#refresh-btn")
        summary_geometry(driver)
        no_horizontal_overflow(driver,"current technical desktop")
        driver.evaluate("scrollTo({top:0,left:0,behavior:'instant'})")
        driver.screenshot(output/"hq-live-technical.png",1440,900)
        driver.click("#refresh-btn")
        wait_success(expected*2)
        technical_navigation()
        driver.click("#owner-back")
        owner_navigation()
        refresh_text_geometry(driver,"#owner-refresh")
        no_horizontal_overflow(driver,"current owner desktop")
        driver.evaluate("scrollTo({top:0,left:0,behavior:'instant'})")
        driver.screenshot(output/"hq-live-desktop.png",1440,900)
        require(requests()==expected*2,"desktop performed extra refresh or dispatch")

        # Pass 2: real normal reload at phone viewport. The fixture is installed
        # anew on document creation, so a stale cached bundle cannot fake success.
        driver.viewport(390,844,mobile=True)
        driver.command("/refresh","POST",{})
        wait_startup()
        require(visible(driver,"#owner-view") and not visible(driver,"#technical-view"),
                "owner reload default changed")
        release_startup()
        refresh_text_geometry(driver,"#owner-refresh")
        no_horizontal_overflow(driver,"current owner mobile")
        driver.evaluate("scrollTo({top:0,left:0,behavior:'instant'})")
        driver.screenshot(output/"hq-live-mobile.png",390,844)
        driver.click("#owner-refresh")
        wait_success(expected*2)
        owner_navigation()
        driver.click("#owner-technical")
        refresh_text_geometry(driver,"#refresh-btn")
        summary_geometry(driver)
        technical_navigation()
        driver.click("#owner-back")

        # A controlled 503 must retain the last good revision and both views
        # must tell the user the refresh failed; neither raw error text nor a
        # blind second attempt is allowed.
        driver.evaluate("window.__hqLiveFixture.fail=true")
        driver.click("#owner-refresh")
        wait_until(lambda:"Обновление не удалось" in text(driver,"#owner-notification"),
                   message="public fixture failure not displayed")
        wait_refresh_idle(driver)
        require(requests()==expected*2+expected[:1],
                "failed public refresh made an unexpected request or retry")
        require("отчёты %d/17"%reports in text(driver,"#owner-source-label") and
                text(driver,"#source-revision")==revision,
                "failed refresh replaced last good snapshot")
        driver.click("#owner-technical")
        require("Обновление не удалось" in text(driver,"#notification"),
                "technical failure status missing")
        require("synthetic private diagnostic" not in text(driver,"#notification") and
                "synthetic private diagnostic" not in text(driver,"#owner-notification"),
                "untrusted diagnostic echoed in refresh status")
        no_horizontal_overflow(driver,"retained technical mobile")
    return {"canonical_reports":reports,"startup_refresh_passes":2,"manual_refresh_passes":2,
            "busy_deduplicated":True,"failure_preserved":True,"owner_navigation":True,
            "technical_navigation":True,"visual_geometry":True,"live_provider_calls":False,
            "public_fetch_mocked":True}


def smoke(app, snapshot_path, output, browser, driver_binary):
    require(os.getuid() != 0 and {name for _, name in socket.if_nameindex()} == {"lo"},
            "browser smoke requires non-root loopback only")
    output.mkdir(parents=True, exist_ok=True)
    generated = json.loads(snapshot_path.read_text(encoding="utf-8"))
    require(generated["schema"]=="ssfx.hq.snapshot.v1", "unexpected CLI snapshot schema")
    require([t["number"] for t in generated["journal"]["tasks"]] == list(range(1,18)),
            "journal tasks mismatch")
    canonical, canonical_path = generated, snapshot_path
    live_result=live_refresh_smoke(app,canonical,output,browser,driver_binary)
    canonical_next = next((t["number"] for t in canonical["journal"]["tasks"] if not t["reported"]), None)
    use_fixture = canonical_next is None or canonical_next >= 17 or canonical["journal"]["tasks"][canonical_next-1]["implementation"]!="in_progress"
    with tempfile.TemporaryDirectory(prefix="ssfx-hq-fixtures-") as fixture_dir, browser_session(app, browser, driver_binary) as (driver, url, downloads):
        fixture_dir = Path(fixture_dir)
        if use_fixture:
            generated = synthetic_snapshot(canonical, 16)
            snapshot_path = fixture_dir/"active-queued.json"
            snapshot_path.write_text(json.dumps(generated),encoding="utf-8")
        next_task=next(t["number"] for t in generated["journal"]["tasks"] if not t["reported"])
        require(next_task<17 and generated["journal"]["tasks"][next_task-1]["implementation"]=="in_progress",
                "transition fixture requires active task and later queued row")
        transition_journal=fixture_dir/"transition-journal.json"
        transition_journal.write_text(json.dumps(generated["journal"]),encoding="utf-8")
        # Legacy offline/transition scenarios intentionally keep the historical bundled source.
        # Reject startup fetch deterministically; preserve the real fetch for the actual offline test.
        driver.cdp("Page.addScriptToEvaluateOnNewDocument", {"source":
            "window.__hqStartupNativeFetch=window.fetch.bind(window);"
            "window.fetch=()=>Promise.reject(new Error('synthetic startup unavailable'));"})
        driver.navigate(url)
        wait_refresh_idle(driver)
        driver.cdp("Emulation.setEmulatedMedia", {"features":[{"name":"prefers-reduced-motion","value":"reduce"}]})
        driver.viewport(1440, 900)
        wait_until(lambda: visible(driver,"#owner-view") and
                   "Что сейчас делается" in text(driver,"#owner-content h2"),
                   message="simple owner view not default")
        require(not visible(driver,"#technical-view"), "technical panel shown by default")
        require("З12" in text(driver,"#owner-current-label"), "pinned active task missing from owner view")
        require("Встроенный публичный снимок" in text(driver,"#owner-source-label")
                and "отчёты 11/17" in text(driver,"#owner-source-label")
                and "2026-" in text(driver,"#owner-source-label"), "owner freshness/source label hidden")
        require(driver.evaluate("return document.documentElement.scrollWidth <= innerWidth"),
                "owner desktop horizontal overflow")
        driver.screenshot(output/"hq-desktop.png", 1440, 900)

        # Owner controls may render/copy only; detect any hidden fetch attempts.
        driver.evaluate("window.__hqSmokeFetches=[];window.fetch=(...a)=>{window.__hqSmokeFetches.push(String(a[0]));return Promise.reject(new Error('synthetic blocked fetch'))}")
        for button,heading in (("#owner-completed","Готовые отчёты"),
                               ("#owner-problems","Проблемы и ограничения"),
                               ("#owner-reports","Отчёты и доказательства"),
                               ("#owner-active","Что сейчас делается")):
            driver.click(button)
            require(text(driver,"#owner-content h2")==heading,"owner action routed incorrectly: "+button)
            require(visible(driver,"#owner-view") and not visible(driver,"#technical-view"),
                    "owner summary unexpectedly opened technical view")
            if button in ("#owner-completed","#owner-reports"):
                require(driver.evaluate("return document.querySelectorAll('#owner-content .owner-task-card').length")==11,
                        "owner reported list count")
            if button=="#owner-reports":
                require(driver.evaluate("return document.querySelectorAll('#owner-content .evidence-list a').length>0"),
                        "owner report evidence missing")
            if button=="#owner-problems":
                require("не подтверждены" in text(driver,"#owner-content"), "owner problems disclaimer missing")
        driver.click("#owner-give-task")
        require(text(driver,"#owner-content h2")=="Дать поручение"
                and visible(driver,"#owner-command") and visible(driver,"#owner-copy"),
                "owner draft composer missing")
        require("Сайт не запускает агентов" in text(driver,"#owner-content"),
                "owner local-only copy disclaimer missing")
        owner_sample="Синтетическое поручение для ручного копирования"
        set_control(driver,"#owner-command",owner_sample,"input")
        driver.click("#owner-copy")
        wait_until(lambda: visible(driver,"#owner-copy-output"),message="copy output not created")
        require(driver.evaluate("return document.querySelector('#owner-copy-output').value")=="З12\n"+owner_sample,
                "copy text not bound to active task")
        wait_until(lambda:text(driver,"#owner-command-status").startswith(("Скопировано.","Текст выделен."))
                   and "Не отправлено." in text(driver,"#owner-command-status"),
                   message="manual copy not labeled as unsent")
        require(driver.evaluate("return window.__hqSmokeFetches.length")==0,
                "owner summary/copy triggered a request")
        driver.click("#owner-technical")
        require(visible(driver,"#technical-view") and not visible(driver,"#owner-view"),
                "technical view not opened")
        require(driver.evaluate("return document.querySelectorAll('#draft-history .row').length")==0,
                "owner copy mutated technical draft storage")
        driver.click("#owner-back")
        require(visible(driver,"#owner-view") and not visible(driver,"#technical-view"),
                "back action failed")
        driver.click("#owner-active")
        # Simulate the documented public snapshot endpoints only. No actual external request.
        driver.evaluate("const snap=arguments[0];window.__hqSmokeFetches=[];window.fetch=(u,o)=>{"
                        "window.__hqSmokeFetches.push([String(u),o.credentials,o.cache,o.redirect]);"
                        "const root='https://api.github.com/repos/nurislamtagirov444-wq/hydrac/commits/ssfx-current';"
                        "const raw='https://raw.githubusercontent.com/nurislamtagirov444-wq/hydrac/'+snap.source.revision+'/coordination/task-journal.json';"
                        "const body=u===root?{sha:snap.source.revision,commit:{committer:{date:snap.source.observed_at}}}:u===raw?snap.journal:null;"
                        "return body?Promise.resolve(new Response(JSON.stringify(body),{status:200})):Promise.reject(new Error('unexpected URL'));};",
                        generated)
        driver.click("#owner-refresh")
        wait_until(lambda:"Получен публичный снимок" in text(driver,"#owner-notification"),
                   message="owner snapshot refresh did not accept synthetic public endpoint response")
        require(("З%d" % next_task) in text(driver,"#owner-current-label")
                and "Публичный снимок GitHub · не live" in text(driver,"#owner-source-label")
                and "отчёты %d/17" % sum(t["reported"] for t in generated["journal"]["tasks"]) in text(driver,"#owner-source-label"),
                "owner refresh no current public source or non-live label")
        expected_requests=[
            ["https://api.github.com/repos/nurislamtagirov444-wq/hydrac/commits/ssfx-current","omit","no-store","error"],
            ["https://raw.githubusercontent.com/nurislamtagirov444-wq/hydrac/"+generated["source"]["revision"]+"/coordination/task-journal.json","omit","no-store","error"]]
        require(driver.evaluate("return window.__hqSmokeFetches")==expected_requests,
                "owner refresh did not use two exact public requests")
        driver.click("#owner-give-task")
        require(driver.evaluate("return document.querySelector('#owner-command').value")==owner_sample,
                "changed snapshot erased unsent owner text")
        require(driver.evaluate("return document.querySelector('#owner-copy').disabled") and
                visible(driver,"#owner-reconfirm") and visible(driver,"#owner-clear"),
                "owner stale text can copy without explicit reconfirmation")
        require(not visible(driver,"#owner-copy-output"), "owner stale output remained open")
        driver.evaluate("document.querySelector(\'#owner-copy\').dispatchEvent(new MouseEvent(\'click\', {bubbles:true}))")
        require("Черновик устарел" in text(driver,"#owner-command-status") and
                not visible(driver,"#owner-copy-output"), "owner event handler bypassed stale gate")
        driver.click("#owner-reconfirm")
        wait_until(lambda: not driver.evaluate("return document.querySelector('#owner-copy').disabled"),
                   message="owner explicit reconfirmation did not rebind valid text")
        require(driver.evaluate("return document.querySelector('#owner-command').value")==owner_sample,
                "owner reconfirmation erased text")
        driver.click("#owner-copy")
        wait_until(lambda: visible(driver,"#owner-copy-output"),message="reconfirmed owner copy missing")
        require(driver.evaluate("return document.querySelector('#owner-copy-output').value")==
                ("З%d\n" % next_task)+owner_sample,"owner reconfirmed copy did not use new active task")
        driver.evaluate("window.__hqSmokeFetches=[]")
        driver.click("#owner-refresh")
        wait_until(lambda:driver.evaluate("return window.__hqSmokeFetches.length===2") and
                   "Получен публичный снимок" in text(driver,"#owner-notification"),
                   message="same revision owner refresh failed")
        require(driver.evaluate("return document.querySelector('#owner-command').value")==owner_sample and
                not driver.evaluate("return document.querySelector('#owner-copy').disabled"),
                "same revision owner refresh erased or blocked valid unsent text")
        require(driver.evaluate("return window.__hqSmokeFetches")==expected_requests,
                "same revision refresh changed public endpoint")
        driver.click("#owner-clear")
        require(driver.evaluate("return document.querySelector('#owner-command').value")== "",
                "owner clear did not empty unsent text")
        driver.command("/refresh","POST",{})
        wait_refresh_idle(driver)
        wait_until(lambda:visible(driver,"#owner-view") and "З12" in text(driver,"#owner-current-label"),
                   message="reload did not restore pinned owner view")
        driver.click("#owner-technical")
        require(visible(driver,"#technical-view"), "technical view unavailable after owner reload")
        wait_until(lambda: row_count(driver)==17, message="initial journal rendering failed")
        require(driver.evaluate("return [...document.querySelectorAll('#summary-grid .metric-value')].map(e=>e.innerText)")
                == ["11/17","1","5","17"], "summary count mismatch")
        require(driver.evaluate("return document.querySelectorAll('#roster-list .row').length")==17,
                "roster count mismatch")
        bundled_revision = text(driver, "#source-revision")
        require(len(bundled_revision)==40, "revision not visible")
        require("З12" in text(driver, "#task-detail h3"), "active task not selected")
        require(driver.evaluate("return document.documentElement.scrollWidth <= innerWidth"),
                "desktop horizontal overflow")
        driver.screenshot(output/"hq-technical.png", 1440, 900)

        set_control(driver, "#task-filter", "queued", "change")
        require(row_count(driver)==5, "queued filter count")
        set_control(driver, "#task-search", "#13", "input")
        require(row_count(driver)==1, "search count")
        driver.click("#task-list .task-row")
        require("З13" in text(driver, "#task-detail h3"), "task selection failed")
        set_control(driver, "#task-search", "", "input")
        set_control(driver, "#task-filter", "all", "change")
        require(row_count(driver)==17, "filters did not reset")

        # Local-only composer: execute UI events, not direct storage injection.
        sample = "Синтетический черновик <b id=smoke-inert>текст</b>"
        require(driver.evaluate("return [...document.querySelectorAll(\'#draft-task option\')].map(e=>e.value)")==["12"],
                "queued task selectable for draft")
        set_control(driver, "#draft-task", "12", "change")
        set_control(driver, "#draft-priority", "high", "change")
        set_control(driver, "#draft-command", sample, "input")
        driver.click("#draft-save")
        wait_until(lambda: sample in text(driver, "#draft-history"), message="draft not shown")
        require(driver.evaluate("return document.getElementById('smoke-inert')===null"),
                "draft HTML interpreted")
        require("Не отправлен" in text(driver, "#notification"), "draft send disclaimer missing")
        require(text(driver, "#source-revision")==bundled_revision and row_count(driver)==17,
                "draft changed owner journal")
        driver.click("#export-btn")
        exported = downloads/"hq-local-drafts.json"
        wait_until(exported.is_file, message="browser download missing")
        data = json.loads(exported.read_text(encoding="utf-8"))
        require(set(data)=={"schema","drafts"} and data["schema"]=="ssfx.hq.drafts.v1",
                "export contains unexpected data")
        require(len(data["drafts"])==1 and data["drafts"][0]["command"]==sample
                and data["drafts"][0]["task"]==12 and data["drafts"][0]["priority"]=="high",
                "draft export content mismatch")
        require(set(data["drafts"][0])=={"id","task","command","priority","created_at"},
                "unexpected draft export fields")
        driver.file("#import-file", exported)
        wait_until(lambda: "импортированы" in text(driver, "#notification").lower(),
                   message="draft import failed")
        require(driver.evaluate("return document.querySelectorAll('#draft-history .row').length")==1,
                "duplicate import duplicated a draft")
        technical_unsent="Синтетический неотправленный технический текст"
        set_control(driver,"#draft-command",technical_unsent,"input")
        driver.file("#import-file", snapshot_path)
        wait_until(lambda: text(driver, "#source-revision")==generated["source"]["revision"],
                   message="CLI snapshot import failed")
        require("Локальный импорт" in text(driver, "#source-label"), "unverified source not labeled")
        require(row_count(driver)==17 and ("З%d" % next_task) in text(driver, "#task-detail h3"),
                "imported journal incorrect")
        require("Устаревший" in text(driver, "#draft-history"), "changed source did not mark draft stale")
        require(driver.evaluate("return document.querySelector('#draft-command').value")==technical_unsent,
                "changed snapshot erased technical unsent text")
        require(driver.evaluate("return document.querySelector('#draft-save').disabled") and
                visible(driver,"#technical-compose-reconfirm") and visible(driver,"#technical-compose-clear"),
                "technical stale text can save without explicit reconfirmation")
        require("Текст сохранён, но устарел" in text(driver,"#technical-compose-status"),
                "technical stale warning missing")
        driver.evaluate("document.querySelector(\'#draft-form\').dispatchEvent(new Event(\'submit\', {bubbles:true,cancelable:true}))")
        require("Черновик устарел" in text(driver,"#notification") and
                driver.evaluate("return document.querySelectorAll(\'#draft-history .row\').length")==1,
                "technical submit handler bypassed stale gate")
        driver.click("#technical-compose-reconfirm")
        wait_until(lambda:not driver.evaluate("return document.querySelector('#draft-save').disabled"),
                   message="technical explicit reconfirmation did not rebind valid text")
        require(driver.evaluate("return document.querySelector('#draft-command').value")==technical_unsent,
                "technical reconfirmation erased text")
        driver.file("#import-file", snapshot_path)
        wait_until(lambda:"Импортирован локальный снимок" in text(driver,"#notification"),
                   message="same revision technical import failed")
        require(driver.evaluate("return document.querySelector('#draft-command').value")==technical_unsent and
                not driver.evaluate("return document.querySelector('#draft-save').disabled"),
                "same revision technical import erased or blocked valid unsent text")
        driver.click("#technical-compose-clear")
        require(driver.evaluate("return document.querySelector('#draft-command').value")== "",
                "technical clear did not empty unsent text")
        exported.unlink()
        driver.click("#export-btn")
        wait_until(lambda: "Нет актуальных черновиков" in text(driver, "#notification"),
                   message="stale draft was exportable")
        require(not exported.exists(), "stale draft download unexpectedly created")

        with tempfile.TemporaryDirectory() as tmp:
            invalid = Path(tmp)/"invalid.json"
            stale_request = Path(tmp)/"stale-request.json"
            stale_request.write_text(json.dumps({"task":next_task,"recipient":"D1-01",
                "base_sha":bundled_revision,"scope":["hq/app.js"],"goal":"Synthetic review",
                "constraints":["Offline fixture only"],"acceptance":["Review text"],
                "deliverable":"Synthetic note","priority":"normal"}), encoding="utf-8")
            stale_draft = Path(tmp)/"stale-draft.json"
            with stale_draft.open("w",encoding="utf-8") as file:
                subprocess.run([sys.executable,"-m","ssfx.hq_cli","draft",
                                "--journal",str(transition_journal),
                                "--revision",bundled_revision,
                                "--observed-at","2026-12-23T18:25:03Z",
                                "--request",str(stale_request)],stdout=file,check=True,timeout=10)
            driver.file("#import-file", stale_draft)
            wait_until(lambda: "Synthetic review" in text(driver,"#draft-history"),
                       message="structured CLI draft import failed")
            require(driver.evaluate("return document.querySelectorAll('#draft-history .row').length")==2,
                    "structured CLI draft history count mismatch")
            require(driver.evaluate("const row=[...document.querySelectorAll('#draft-history .row')].find(x=>x.innerText.includes('Synthetic review'));return row.innerText.includes('Устаревший')"),
                    "old structured draft not marked stale")
            require(driver.evaluate("const row=[...document.querySelectorAll('#draft-history .row')].find(x=>x.innerText.includes('Synthetic review'));const b=[...row.querySelectorAll('button')].find(x=>x.innerText.includes('Подтвердить локально'));if(b)b.click();return !!b"),
                    "structured draft local revalidation control missing")
            wait_until(lambda: "Устаревший base_sha" in text(driver, "#notification"),
                       message="old structured CLI draft silently rebound")
            driver.click("#export-btn")
            wait_until(lambda: "Нет актуальных черновиков" in text(driver, "#notification"),
                       message="old structured CLI draft silently exported")
            require(not exported.exists(), "stale structured draft produced download")
            bad = writable_snapshot(generated)
            bad["journal"]["tasks"][0]["acceptance"]="pending"
            invalid.write_text(json.dumps(bad), encoding="utf-8")
            driver.file("#import-file", invalid)
            wait_until(lambda: "Несогласована приёмка и отчёт" in text(driver, "#notification"),
                       message="reported/pending mismatch not rejected")
            require(text(driver,"#source-revision")==generated["source"]["revision"] and row_count(driver)==17,
                    "inconsistent report replaced known snapshot")
            bad = writable_snapshot(generated)
            bad["journal"]["tasks"][next_task]["implementation"]="in_progress"
            invalid.write_text(json.dumps(bad), encoding="utf-8")
            driver.file("#import-file", invalid)
            wait_until(lambda: "Нарушена очередь" in text(driver, "#notification"),
                       message="queue bypass not rejected")
            require(text(driver, "#source-revision")==generated["source"]["revision"] and row_count(driver)==17,
                    "bad import replaced known snapshot")
            bad = writable_snapshot(generated)
            bad["journal"]["tasks"][next_task-1]["evidence"][0]="https://example.invalid/synthetic"
            invalid.write_text(json.dumps(bad), encoding="utf-8")
            driver.file("#import-file", invalid)
            wait_until(lambda: "Ссылка вне" in text(driver, "#notification"),
                       message="foreign evidence URL not rejected")
            require(text(driver, "#source-revision")==generated["source"]["revision"],
                    "foreign evidence replaced known snapshot")
            inert = writable_snapshot(generated)
            inert["journal"]["tasks"][next_task-1]["title"]="<b id=smoke-inert>Синтетика</b>"
            invalid.write_text(json.dumps(inert), encoding="utf-8")
            driver.file("#import-file", invalid)
            wait_until(lambda: "<b id=smoke-inert>" in text(driver,"#task-detail h3"),
                       message="literal markup not preserved")
            require(driver.evaluate("return document.getElementById('smoke-inert')===null"),
                    "snapshot HTML interpreted")
            driver.file("#import-file", snapshot_path)
            wait_until(lambda: "<b id=smoke-inert>" not in text(driver, "#task-detail h3"),
                       message="valid snapshot did not restore")

        # Always exercise real canonical snapshot separately from the transition fixture.
        # Also test both final-state variants using explicit synthetic rows where absent.
        final_matrix=[check_final_snapshot(driver,canonical,canonical_path,label="actual-canonical")]
        final_revision=canonical["source"]["revision"]
        for active,label in ((17,"synthetic-active-17"),(None,"synthetic-all-reported")):
            actual_active=final_matrix[0]["active_task"]
            actual_all=final_matrix[0]["next_unreported"] is None
            if (active==17 and actual_active==17) or (active is None and actual_all):
                continue
            fixture=synthetic_snapshot(canonical,active)
            path=fixture_dir/(label+".json")
            path.write_text(json.dumps(fixture),encoding="utf-8")
            final_matrix.append(check_final_snapshot(driver,fixture,path,label=label))
            final_revision=fixture["source"]["revision"]
        # Actual installed service worker must control page before offline reload.
        wait_until(lambda: driver.evaluate("return !!navigator.serviceWorker.controller"),
                   seconds=20, message="service worker did not control app")
        driver.cdp("Network.enable", {})
        driver.cdp("Network.emulateNetworkConditions", {"offline":True,"latency":0,
                    "downloadThroughput":0,"uploadThroughput":0})
        driver.evaluate("window.fetch=window.__hqStartupNativeFetch")
        driver.click("#refresh-btn")
        wait_until(lambda: "Обновление не удалось" in text(driver, "#notification"),
                   seconds=12, message="offline refresh failed to retain snapshot")
        require(text(driver, "#source-revision")==final_revision,
                "offline refresh replaced known snapshot")
        driver.command("/refresh","POST",{})
        wait_until(lambda:visible(driver,"#owner-view") and "З12" in text(driver,"#owner-current-label"),
                   message="offline owner reload failed")
        require(not visible(driver,"#technical-view"), "offline reload failed to restore owner default")
        driver.viewport(390, 844, mobile=True)
        driver.evaluate("scrollTo({top:0,left:0,behavior:\"instant\"})")
        require(driver.evaluate("return document.documentElement.scrollWidth <= innerWidth"),
                "owner mobile horizontal overflow")
        driver.screenshot(output/"hq-mobile.png", 390, 844)
        driver.click("#owner-technical")
        wait_until(lambda: row_count(driver)==17, message="offline technical reload failed")
        require(text(driver, "#source-revision")==bundled_revision,
                "offline fallback is not bundled pinned snapshot")
        require(sample in text(driver, "#draft-history"), "draft did not persist across reload")
        require("Офлайн" in text(driver, "#offline-badge"), "offline state not disclosed")
        driver.viewport(390, 844, mobile=True)
        driver.evaluate("scrollTo({top:0,left:0,behavior:\"instant\"})")
        require(driver.evaluate("return document.documentElement.scrollWidth <= innerWidth"),
                "mobile horizontal overflow")

    print("LIVE01_HQ_BROWSER " + json.dumps(live_result, sort_keys=True))
    print("Z12_HQ_BROWSER " + json.dumps({"tasks":17,"reports":11,"active_task":12,
          "queued":5,"planned_slots":17,"desktop":[1440,900],"mobile":[390,844],
          "owner_simple_default":True,"owner_summary_routing":True,"owner_manual_copy_only":True,
          "owner_refresh_mocked_public_snapshot":True,"owner_unsent_reconfirm":True,
          "technical_unsent_reconfirm":True,"owner_refresh_task":canonical_next,
          "owner_refresh_reports":sum(t["reported"] for t in canonical["journal"]["tasks"]),
          "transition_fixture_synthetic":use_fixture,"transition_fixture_task":next_task,
          "final_state_matrix":final_matrix,
          "owner_technical_toggle":True,
          "technical_desktop":[1440,900],"search_filter_selection":True,"local_draft_export_import":True,
          "invalid_snapshot_preserved":True,"inert_markup":True,"stale_export_blocked":True,"stale_structured_rebind_blocked":True,
          "report_acceptance_mismatch_blocked":True,"offline_reload":True,
          "live_provider_calls":False}, sort_keys=True))


if __name__=="__main__":
    require(len(sys.argv)==6, "usage: hq_smoke.py app snapshot output chrome chromedriver")
    smoke(Path(sys.argv[1]),Path(sys.argv[2]),Path(sys.argv[3]),sys.argv[4],sys.argv[5])
