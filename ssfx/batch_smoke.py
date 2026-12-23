"""CI-only: actual Linux CLI validation and Chromium screenshots of a real fixture-backed server."""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time
from urllib import error, request
from urllib.parse import urlsplit
from uuid import uuid4

PORT = 8789
ORIGIN = "http://127.0.0.1:" + str(PORT)
SIZE = {"width": 1440, "height": 1000}


def check(ok, why):
    if not ok:
        raise RuntimeError(why)


def check_cli(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    check(type(data) is dict and data.get("mode") == "synthetic", "CLI did not report synthetic mode")
    check(data.get("group") == "fixture-3" and bool(data.get("id")), "CLI group or ID missing")
    check(type(data.get("total")) is int and data["total"] == 300, "CLI did not run 300 jobs")
    counts=data.get("counts", {})
    check(type(counts) is dict and counts.get("completed")==300
          and all(counts.get(k)==0 for k in ("queued","running","failed","cancelled","unknown")), "CLI jobs not fully completed")
    check(type(data.get("provider_calls")) is int and data["provider_calls"] == 0, "CLI provider calls not zero")
    check(data.get("concurrency") == 4 and 0 < data.get("peak_inflight",0) <= 4, "CLI concurrency contract")
    print("Independent CLI: 300 completed fixture jobs; provider calls: 0.")


def capture(page, path):
    raw = page.screenshot(type="png", animations="disabled")
    check(raw.startswith(b"\x89PNG\r\n\x1a\n") and len(raw) > 4000, "not a rendered PNG")
    check(struct.unpack(">II", raw[16:24]) == (1440, 1000), "unexpected viewport resolution")
    path.write_bytes(raw)


def ready(app):
    get = request.build_opener(request.ProxyHandler({})).open
    for _ in range(100):
        check(app.poll() is None, "dashboard server exited")
        try:
            with get(ORIGIN + "/", timeout=1) as resp:
                if resp.status == 200 and "text/html" in resp.headers.get("Content-Type",""):
                    return
        except (OSError, error.URLError):
            pass
        time.sleep(0.10)
    raise RuntimeError("dashboard did not become ready")


def test_browser(out, app_path):
    from playwright.sync_api import expect, sync_playwright
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ssfx-browser-") as raw_dir:
        wd = Path(raw_dir)
        with (wd / "server.log").open("w+", encoding="utf-8") as log:
            app = subprocess.Popen([sys.executable, str(app_path.resolve(strict=True)), "serve", "--db",
                                    str(wd/"ui.sqlite"), "--port", str(PORT)], stdout=log, stderr=log)
            try:
                ready(app)
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(headless=True)
                    print("Chromium:", browser.version)
                    ctx = browser.new_context(viewport=SIZE, device_scale_factor=1,
                                              locale="ru-RU", timezone_id="UTC", service_workers="block")
                    external, errors = [], []
                    def allow_loopback(route):
                        u = urlsplit(route.request.url)
                        if (u.scheme, u.netloc) == ("http", "127.0.0.1:"+str(PORT)):
                            route.continue_()
                        else:
                            external.append(u.hostname or "non-http")
                            route.abort()
                    ctx.route("**/*", allow_loopback)
                    def ws(route):
                        u=urlsplit(route.url)
                        if (u.scheme,u.netloc)==("ws","127.0.0.1:"+str(PORT)):
                            route.connect_to_server()
                        else:
                            external.append(u.hostname or "non-loopback WebSocket")
                            route.close()
                    ctx.route_web_socket("**/*", ws)
                    page = ctx.new_page()
                    page.on("pageerror", lambda exc: errors.append(str(exc)))
                    page.set_default_timeout(12000)
                    response = page.goto(ORIGIN + "/", wait_until="domcontentloaded")
                    check(response is not None and response.ok and page.url == ORIGIN+"/", "dashboard did not load from loopback")
                    group=page.locator("#group")
                    group.select_option("fixture-3")
                    prompt="Offline fixture check " + uuid4().hex[:8]
                    page.locator("#prompt").fill(prompt)
                    page.locator("#jobs").fill("300")
                    page.locator("#concurrency").fill("4")
                    expect(page.locator("#mode-label")).to_be_visible()
                    expect(page.locator("#submit-run")).to_be_enabled()
                    page.evaluate("document.fonts.ready")
                    capture(page, out/"ssfx-batch-dashboard.png")
                    before=page.locator("#run-id").text_content() or ""
                    # No route.fulfill, synthetic response injection or DOM mutation: button must call the actual app.
                    with page.expect_response(lambda r: r.request.method=="POST" and r.url.startswith(ORIGIN+"/"),
                                              timeout=20000) as response_info:
                        page.locator("#submit-run").click()
                    check(response_info.value.ok, "server rejected actual run submission")
                    def counters():
                        expect(page.locator("#total-jobs")).to_have_text("300", timeout=90000)
                        expect(page.locator("#completed-jobs")).to_have_text("300", timeout=90000)
                        expect(page.locator("#provider-calls")).to_have_text("0")
                    counters()
                    run_id=(page.locator("#run-id").text_content() or "").strip()
                    check(run_id and run_id!=before.strip(), "run ID did not change")
                    page.reload(wait_until="domcontentloaded")
                    counters()
                    expect(page.locator("#run-id")).to_have_text(run_id)
                    check(not external and not errors, "unexpected external request or browser JS exception")
                    capture(page, out/"ssfx-batch-300.png")
                    # KR: real POST reaches the local handler, then browser transport loses the response.
                    captured=[]
                    def drop_committed_response(route):
                        payload=route.request.post_data_json
                        actual=route.fetch()
                        check(actual.status==202, "fault-injection POST was not accepted by real server")
                        captured.append(payload["request_id"])
                        route.abort()
                    ctx.route(ORIGIN+"/api/runs", drop_committed_response)
                    page.locator("#prompt").fill("Offline lost-response test")
                    page.locator("#jobs").fill("12")
                    expect(page.locator("#submit-run")).to_be_enabled()
                    page.locator("#submit-run").click()
                    for _ in range(40):
                        if captured: break
                        page.wait_for_timeout(100)
                    check(len(captured)==1,"one real committed request expected")
                    page.reload(wait_until="domcontentloaded")
                    expect(page.locator("#run-id")).to_have_text(captured[0],timeout=30000)
                    expect(page.locator("#total-jobs")).to_have_text("12",timeout=30000)
                    expect(page.locator("#completed-jobs")).to_have_text("12",timeout=30000)
                    snapshot=ctx.request.get(ORIGIN+"/api/snapshot").json()
                    check(len(snapshot["runs"])==2 and sum(x["id"]==captured[0] for x in snapshot["runs"])==1,"lost response produced duplicate run")
                    check(not external and not errors,"unexpected request or JS error during reconnect")
                    print("KR: actual POST accepted, response dropped, reload reconciled same ID without duplicate.")
                    ctx.close()
                    browser.close()
                    print("Actual Chromium UI: submitted, 300/300 completed, 0 provider calls; same run after reload.")
            finally:
                app.terminate()
                try:
                    app.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    app.kill()
                    app.wait(timeout=5)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    args=parser.add_mutually_exclusive_group(required=True)
    args.add_argument("--check-cli", type=Path)
    args.add_argument("--out", type=Path)
    parser.add_argument("--app", type=Path, default=Path("dist/ssfx-batch.pyz"))
    options=parser.parse_args()
    if options.check_cli is not None:
        check_cli(options.check_cli)
    else:
        test_browser(options.out, options.app)


if __name__=="__main__":
    main()
