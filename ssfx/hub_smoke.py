"""Z5: render the real standalone artifact, offline; never dispatch external jobs."""
import argparse
import json
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import struct
from pathlib import Path
from threading import Thread
from urllib.parse import quote, urlsplit

from playwright.sync_api import expect, sync_playwright


class QuietStatic(SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass


def check(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def render(html, png):
    html=html.resolve(strict=True)
    check(html.is_file() and html.stat().st_size>0, "missing compiled hub artifact")
    server=ThreadingHTTPServer(("127.0.0.1",0),partial(QuietStatic,directory=str(html.parent)))
    thread=Thread(target=server.serve_forever,daemon=True)
    thread.start()
    netloc="127.0.0.1:"+str(server.server_port)
    origin="http://"+netloc
    path="/"+quote(html.name)
    forbidden=[]
    errors=[]
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True)
            ctx=browser.new_context(viewport={"width":1440,"height":1000}, device_scale_factor=1,
                                    locale="ru-RU",timezone_id="UTC",service_workers="block")
            def local(route):
                u=urlsplit(route.request.url)
                if (u.scheme,u.netloc)==("http",netloc) and u.path in (path,"/favicon.ico") and route.request.method in ("GET","HEAD"):
                    route.continue_()
                else:
                    forbidden.append((route.request.method,u.hostname,u.path[:90]))
                    route.abort()
            def deny_ws(route):
                forbidden.append(("WS",urlsplit(route.url).hostname,None))
                route.close()
            ctx.route("**/*",local)
            ctx.route_web_socket("**/*",deny_ws)
            ctx.grant_permissions(["clipboard-read","clipboard-write"],origin=origin)
            page=ctx.new_page()
            page.on("pageerror",lambda e: errors.append(str(e)))
            page.set_default_timeout(12000)
            response=page.goto(origin+path,wait_until="load")
            check(response is not None and response.ok and page.url==origin+path,"local site failed to load")
            for key in ("team-a","team-b","team-c","mission","task-count","protocol-copy","snapshot-date"):
                expect(page.locator("#"+key)).to_be_visible()
            snapshot=json.loads(page.locator("#ssfx-data").text_content())
            rows={str(t["id"]).lower():t for t in snapshot["teams"]}
            for letter in ("a","b","c"):
                expected=rows[letter].get("subscription")
                check(expected in ("verified","not_confirmed"),"invalid source subscription status")
                tile=page.locator("#team-"+letter)
                check(rows[letter].get("subscription")==expected,"unexpected source subscription status")
                fact=tile.locator(".fact").filter(has_text="Уведомления GitHub").locator("b")
                expect(fact).to_have_text("подтверждена" if expected=="verified" else "нет подтверждения")
            check(page.locator("#mission").inner_text().strip(),"mission was not rendered")
            expect(page.locator("#task-count")).to_have_text(str(len(snapshot["tasks"])))
            expect(page.locator("#snapshot-date")).to_have_text(snapshot["as_of"])
            expect(page.locator("#tasks .task")).to_have_count(len(snapshot["tasks"]))
            page.locator('#filters button[data-team="b"]').click()
            expect(page.locator("#tasks .task")).to_have_count(sum(str(t.get("team","")).lower()=="b" for t in snapshot["tasks"]))
            page.locator('#filters button[data-team=""]').click()
            copy=page.locator("#protocol-copy")
            expect(copy).to_be_enabled()
            envelope=page.locator("#envelope").inner_text()
            check(bool(envelope.strip()),"empty protocol clipboard text")
            copy.click()
            expect(page.locator("#copy-status")).to_contain_text("Ничего не отправлено")
            check(page.evaluate("navigator.clipboard.readText()")==envelope,"clipboard did not match displayed content")
            page.evaluate("window.scrollTo(0,0)")
            page.evaluate("document.fonts.ready")
            data=page.screenshot(type="png",animations="disabled")
            check(data.startswith(b"\x89PNG\r\n\x1a\n") and len(data)>4000
                  and struct.unpack(">II",data[16:24])==(1440,1000),"unexpected screenshot")
            check(not forbidden,"standalone site attempted forbidden network access")
            check(not errors,"standalone site raised a JavaScript exception")
            png.parent.mkdir(parents=True,exist_ok=True)
            png.write_bytes(data)
            print("Actual Chromium",browser.version,": displayed subscription statuses match snapshot; no external access.")
            ctx.close()
            browser.close()
    finally:
        server.shutdown()
        thread.join(timeout=3)
        server.server_close()


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--html",type=Path,required=True)
    p.add_argument("--png",type=Path,required=True)
    args=p.parse_args()
    render(args.html,args.png)
