"""Actual local ChromeDriver preview smoke; fictional data, no provider calls.

Reuse the historical stdlib W3C WebDriver helper. This is separate from the
exact historical HQ source archive. The CI caller must isolate networking.
"""
import json
import os
from pathlib import Path
import socket
import sys

from hq_smoke import browser_session, require, text, wait_until


def current_ids(driver):
    return driver.evaluate("return [...document.querySelectorAll('#relay-cards .card h3')].map(e=>e.textContent)")


def expect(driver, ids):
    wait_until(lambda: current_ids(driver) == ids,
               message="fixture filter did not show expected task IDs")
    require(text(driver,"#relay-count") == f"Показано {len(ids)} из 6","wrong visible count")
    require(driver.evaluate("return document.querySelectorAll('#relay-summary .metric').length") == 8,
            "filter altered summary")
    require(driver.evaluate("return document.querySelector('#relay-error').hidden") is True,
            "fixture unexpectedly failed validation")


def viewport_ok(driver, width, height):
    require(driver.evaluate("return innerWidth===arguments[0]&&innerHeight===arguments[1]",width,height),
            "incorrect viewport")
    require(driver.evaluate("""return document.documentElement.scrollWidth <= innerWidth &&
        document.body.scrollWidth <= innerWidth &&
        [...document.querySelectorAll('main,.filters,.filters label,select,input,button,.metric,.card')].every(e=>{
          const r=e.getBoundingClientRect();
          return r.width>0 && r.left>=-1 && r.right<=innerWidth+1;
        })"""),"horizontal overflow or inaccessible controls")
    require(driver.evaluate("""return performance.getEntriesByType('resource').every(
          r=>new URL(r.name,location.href).origin===location.origin) &&
          [...document.querySelectorAll('a[href],link[href],script[src]')].every(e=>
          new URL(e.src||e.href,location.href).origin===location.origin)"""),
            "page referenced an external resource")


def tab(driver):
    # W3C WebDriver keyboard action, not a synthetic DOM focus event.
    driver.command("/actions","POST",{"actions":[{"type":"key","id":"keyboard",
        "actions":[{"type":"keyDown","value":"\ue004"},{"type":"keyUp","value":"\ue004"}]}]})
    driver.command("/actions","DELETE")


def focus(driver, selector):
    wait_until(lambda: driver.evaluate("return document.activeElement===document.querySelector(arguments[0])",
                                       selector),message="unexpected keyboard tab order")
    require(driver.evaluate("""const s=getComputedStyle(document.activeElement);
                             return s.outlineStyle!=='none'&&parseFloat(s.outlineWidth)>=2"""),
            "keyboard focus outline absent")


def select(driver, value, selector="#relay-state"):
    # Actual WebDriver interaction with the HTML option (the same operation
    # used by Selenium's select-by-value wrapper).
    driver.click(selector+" option[value='"+value+"']")
    wait_until(lambda: driver.evaluate("return document.querySelector(arguments[0]).value",selector) == value,
               message="state filter not selected")


def reset(driver):
    driver.click("#relay-reset")
    require(driver.evaluate("""return document.querySelector('#relay-state').value==='all' &&
        document.querySelector('#relay-review').value==='all' &&
        !document.querySelector('#relay-held').checked"""), "local reset did not clear all controls")
    expect(driver,[f"F-{n:03}" for n in range(1,7)])


def compact_summary(driver):
    require(driver.evaluate("""const root=document.querySelector('#relay-summary');
        const metrics=[...root.querySelectorAll('.metric')];
        const a=metrics[0].getBoundingClientRect(),b=metrics[1].getBoundingClientRect();
        return metrics.length===8 && getComputedStyle(root).gridTemplateColumns.split(/ +/).length===2 &&
          Math.abs(a.top-b.top)<=1 && b.left>a.left && b.right<=innerWidth+1;"""),
            "summary not compact two-column layout")


def status_disclosure(driver):
    require(driver.evaluate("""return [...document.querySelectorAll('#relay-cards .card')].every(card=>{
        const labels=[...card.querySelectorAll('dt')];
        const value=k=>labels.find(d=>d.textContent===k)?.nextElementSibling?.textContent;
        return value('Доставка уведомления')==='Не подтверждена' &&
          value('Живой запуск')==='Не подтверждён' && value('Доставка / живой запуск')===undefined;
        }) && document.querySelectorAll('#relay-cards .card').length===6;"""),
            "delivery and execution not independently disclosed")
    require(driver.evaluate("""const badges=[...document.querySelectorAll('#relay-cards .badge')];
        const colors=new Map();
        for(const e of badges){
          if(!e.textContent.trim())return false;
          const state=e.classList[1],color=getComputedStyle(e).color;
          if(colors.has(state)&&colors.get(state)!==color)return false;
          colors.set(state,color);
        }
        return badges.length===6 && colors.size===5 && new Set(colors.values()).size===5;"""),
            "five status badges must use distinct colors and text")


def go(driver,url):
    driver.navigate(url)
    expect(driver,[f"F-{n:03}" for n in range(1,7)])
    require("Только вымышленные локальные фикстуры" in text(driver,".notice"),
            "fixture-only disclosure absent")


def smoke(app, output, browser, chromedriver):
    require(os.getuid()!=0 and {name for _,name in socket.if_nameindex()}=={"lo"},
            "refusing to test outside non-root loopback-only context")
    app=Path(app).resolve()
    output=Path(output)
    require({p.name for p in app.iterdir()}=={"relay_fixture.html","relay_fixture.css","relay_fixture.js"}
            and all(p.is_file() and not p.is_symlink() for p in app.iterdir()),
            "unexpected preview source set")
    output.mkdir(parents=True,exist_ok=True)
    with browser_session(app,browser,chromedriver) as (driver,base,_):
        url=base+"relay_fixture.html"

        # Desktop: overview, real keyboard navigation, state filter, reset.
        go(driver,url)
        driver.viewport(1440,900,mobile=False)
        viewport_ok(driver,1440,900)
        all_text=text(driver,"#relay-cards")
        for marker in ("Исход неизвестен","Не повторять","Противоречие","Устарел учебный срез",
                       "Доставка уведомления","Не подтверждена","Живой запуск","Не подтверждён"):
            require(marker in all_text,"fixture status disclosure absent")
        status_disclosure(driver)
        tab(driver);focus(driver,".skip")
        tab(driver);focus(driver,"#relay-state")
        tab(driver);focus(driver,"#relay-review")
        tab(driver);focus(driver,"#relay-held")
        tab(driver);focus(driver,"#relay-reset")
        select(driver,"UNKNOWN")
        expect(driver,["F-003"])
        select(driver,"accepted","#relay-review")
        expect(driver,[])
        reset(driver)
        select(driver,"accepted","#relay-review")
        expect(driver,["F-004"])
        driver.click("#relay-held")
        expect(driver,[])
        reset(driver)
        driver.evaluate("document.activeElement.blur();window.scrollTo(0,0)")
        driver.screenshot(output/"relay-preview-desktop.png",1440,900)

        # Mobile: toggle held-only and check all three appropriate task rows.
        driver.viewport(390,844,mobile=True)
        go(driver,url)
        driver.click("#relay-held")
        expect(driver,["F-002","F-003","F-006"])
        viewport_ok(driver,390,844)
        compact_summary(driver)
        driver.evaluate("document.querySelector('#relay-tasks-title').scrollIntoView()")
        driver.screenshot(output/"relay-preview-mobile.png",390,844)

        # Narrow viewport: combine filters to an empty intersection, then
        # reset held-only to show both released statements.
        driver.viewport(320,720,mobile=True)
        go(driver,url)
        driver.click("#relay-held")
        select(driver,"RELEASED")
        expect(driver,[])
        require("Нет задач по фильтру." in text(driver,"#relay-cards"),"empty state absent")
        viewport_ok(driver,320,720)
        compact_summary(driver)
        reset(driver)
        select(driver,"RELEASED")
        expect(driver,["F-004","F-005"])
        viewport_ok(driver,320,720)
        driver.evaluate("document.querySelector('#relay-tasks-title').scrollIntoView()")
        driver.screenshot(output/"relay-preview-narrow.png",320,720)
    print("RELAY_PREVIEW_BROWSER "+json.dumps({
        "passed":True,"fixture_only":True,"real_browser":"chromium",
        "viewport_pixels":[[1440,900],[390,844],[320,720]],
        "screenshots":3,"overview_filter_reset":True,"held_filter":True,
        "empty_intersection_reset":True,"keyboard_tab_focus":True,
        "review_filter_reset":True,"separate_delivery_execution":True,
        "compact_mobile_metrics":True,"distinct_badge_colors":True,
        "horizontal_overflow":False,"external_resource_references":False,
        "loopback_only":True,"live_provider_calls":False},sort_keys=True),flush=True)


if __name__=="__main__":
    if len(sys.argv)!=5:
        raise SystemExit("usage: relay_preview_smoke.py app output browser chromedriver")
    smoke(*sys.argv[1:])
