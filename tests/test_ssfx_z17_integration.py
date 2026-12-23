"""Z17 cross-component report acceptance, using public checked-in evidence only.

No network, provider calls, private data, or claims that linked media were fetched.
"""
from collections import Counter
import copy
from html.parser import HTMLParser
import json
from pathlib import Path
import unittest

from ssfx.final_audit import AuditError, validate_final_audit
from ssfx.final_report import FULL, SHORT, render_reports

BASE = "03a6d5e8c9530a5e195d9613b083ddb64f082721"
FIXTURE_REV = "1" * 40
FIXTURE_STAMP = "2026-12-23T12:00:00Z"
REPO = "https://github.com/nurislamtagirov444-wq/hydrac/"
JOURNAL = Path("coordination/task-journal.json")
EVIDENCE = Path("research/Z17_EVIDENCE.json")
TECHNICAL = Path("research/Z17_TECHNICAL_AUDIT.md")
SUMMARY = Path("research/Z17_SHORT_SUMMARY.md")
FAMILIES = ("source_binding","journal_truth","link_parity","visual_truth",
            "unsafe_input","acceptance","determinism","publication")
COUNTS = dict.fromkeys(FAMILIES,0)
FAILURES = 0
ACCEPTANCE = {
    "accepted":"Полностью принято", "partial":"Частично",
    "not_accepted":"Не принято", "fixture_only":"Только тестовая среда",
    "pending":"Ожидает проверки", "report_delivered":"Передан отчёт",
    "not_verified":"Не подтверждено",
}


def unique_json(path):
    def pairs(items):
        result={}
        for key,val in items:
            if key in result: raise ValueError("duplicate key")
            result[key]=val
        return result
    def nonfinite(_): raise ValueError("nonfinite")
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=pairs,parse_constant=nonfinite)


def inputs():
    return unique_json(JOURNAL),unique_json(EVIDENCE),TECHNICAL.read_text(encoding="utf-8")


class PublicReport(HTMLParser):
    def __init__(self,body):
        super().__init__(convert_charrefs=True)
        self.cards={}
        self.links=[]
        self.active=None
        self.text=[]
        self.viewport=False
        self.csp=False
        self.tags=[]
        self.feed(body)
        self.close()

    def handle_starttag(self,tag,attrs):
        values=dict(attrs)
        self.tags.append(tag)
        if any(k.lower().startswith("on") for k in values):
            raise AssertionError("event-handler attribute")
        if tag in {"script","iframe","embed","object","form","base","img","link","video","audio"}:
            raise AssertionError("active or external asset in report")
        if tag=="meta":
            self.viewport |= values.get("name")=="viewport" and "width=device-width" in values.get("content","")
            self.csp |= values.get("http-equiv")=="Content-Security-Policy" and "default-src 'none'" in values.get("content","")
        if tag=="article":
            task=int(values["data-task"])
            if self.active is not None or task in self.cards or values.get("id")!="z%d"%task:
                raise AssertionError("invalid task card")
            self.active=task
            self.cards[task]={"text":[],"links":[]}
        if "href" in values:
            href=values["href"]
            if tag!="a" or not (href.startswith("#") or href.startswith(REPO)):
                raise AssertionError("unexpected link target")
            self.links.append(href)
            if self.active is not None:
                self.cards[self.active]["links"].append(href)
        if "src" in values:
            raise AssertionError("unexpected asset source")

    def handle_endtag(self,tag):
        if tag=="article": self.active=None

    def handle_data(self,data):
        self.text.append(data)
        if self.active is not None: self.cards[self.active]["text"].append(data)


def render(journal,index,audit,*,journal_revision=FIXTURE_REV,observed_at=FIXTURE_STAMP):
    return render_reports(journal,index,audit,expected_base=BASE,journal_revision=journal_revision,observed_at=observed_at)


def pages(journal,index,audit,*,journal_revision=FIXTURE_REV,observed_at=FIXTURE_STAMP):
    rendered=render(journal,index,audit,journal_revision=journal_revision,observed_at=observed_at)
    if set(rendered)!={FULL,SHORT}: raise AssertionError("report filename set")
    return rendered,{k:PublicReport(v) for k,v in rendered.items()}


def validate_publication(journal,index,audit,*,journal_revision=FIXTURE_REV,observed_at=FIXTURE_STAMP):
    assessment=validate_final_audit(index,journal,expected_base=BASE)
    rendered,parsed=pages(journal,index,audit,journal_revision=journal_revision,observed_at=observed_at)
    expected_reported=sum(t["reported"] for t in journal["tasks"])
    if assessment["reported_count"]!=expected_reported: raise AssertionError("reported mismatch")
    for name,p in parsed.items():
        if not p.viewport or not p.csp or list(p.cards)!=list(range(1,18)):
            raise AssertionError("missing mobile/read-only report or task cards")
        if not all(value in "".join(p.text) for value in (BASE,journal_revision,observed_at)):
            raise AssertionError("report provenance missing")
        if "%d из 17"%expected_reported not in "".join(p.text):
            raise AssertionError("incorrect report count")
        for t,row in zip(journal["tasks"],index["tasks"]):
            card=p.cards[t["number"]]
            wanted={x["url"] for x in row["evidence"]+row["visual"]}|set(t["evidence"])
            if set(card["links"])!=wanted:
                raise AssertionError("card evidence links differ from public inputs")
            card_text="".join(card["text"])
            if "Приёмка: "+ACCEPTANCE[t["acceptance"]] not in card_text:
                raise AssertionError("card acceptance mismatch")
            if ("Отчёт передан" if t["reported"] else "Отчёт не передан") not in card_text:
                raise AssertionError("card report status mismatch")
            if (not row["visual"]) != ("Визуального подтверждения нет" in card_text):
                raise AssertionError("false visual claim")
    if len(rendered[FULL])<=len(rendered[SHORT]) or '<aside class="audit">' not in rendered[FULL]:
        raise AssertionError("report variants are not distinct")
    if '<aside class="audit">' in rendered[SHORT]:
        raise AssertionError("technical audit included in short summary")
    for flag in ("dispatch","latest_verified","product_acceptance_verified","evidence_verified_here"):
        if assessment[flag] is not False: raise AssertionError("false audit authority")
    return assessment,rendered


class Z17Integration(unittest.TestCase):
    def cases(self,family,items,run):
        global FAILURES
        self.assertEqual(len(items),8)
        for i,item in enumerate(items):
            with self.subTest(family=family,case=i):
                try:
                    run(item)
                except BaseException:
                    FAILURES+=1
                    raise
                finally: COUNTS[family]+=1

    def test_exact_input_binding_not_inferred_from_index(self):
        def run(i):
            j,x,a=inputs()
            wrong="%040x"%(i+1)
            self.assertNotEqual(wrong,BASE)
            with self.assertRaises(AuditError):
                validate_final_audit(x,j,expected_base=wrong)
            invalid=copy.deepcopy(x);invalid["base_sha"]=wrong
            with self.assertRaises(AuditError):
                validate_final_audit(invalid,j,expected_base=BASE)
            result=validate_final_audit(x,j,expected_base=BASE)
            self.assertEqual(result["source_base"],BASE)
            self.assertFalse(result["latest_verified"])
        self.cases("source_binding",list(range(8)),run)

    def test_journal_status_controls_both_report_variants(self):
        # Keep valid canonical state; mutate only a completed row's acceptance.
        variants=["accepted","partial","fixture_only","report_delivered","not_accepted","not_verified",
                  "pending-is-invalid","actual"]
        def run(state):
            j,x,a=inputs()
            if state=="pending-is-invalid":
                j["tasks"][0]["acceptance"]="pending"
                with self.assertRaises(AuditError):
                    validate_final_audit(x,j,expected_base=BASE)
                return
            if state!="actual": j["tasks"][0]["acceptance"]=state
            assessment,rendered=validate_publication(j,x,a)
            self.assertEqual(assessment["acceptance_counts"],dict(Counter(t["acceptance"] for t in j["tasks"])))
            self.assertIn("Отчёты переданы",rendered[FULL])
        self.cases("journal_truth",variants,run)

    def test_artifact_links_remain_exact_and_are_not_media_downloads(self):
        def run(i):
            j,x,a=inputs()
            row=x["tasks"][i]
            ref=REPO+"actions/runs/987654321/artifacts/%d"%(i+1)
            row["visual_status"]="artifact_link"
            row["visual"]=[{"label":"Синтетический артефакт","url":ref,"kind":"artifact","availability":"verified_metadata"}]
            assessment,rendered=validate_publication(j,x,a)
            for name in (FULL,SHORT):
                p=PublicReport(rendered[name])
                self.assertIn(ref,p.cards[i+1]["links"])
                self.assertNotIn("img",p.tags)
                self.assertIn("не означает", "".join(p.cards[i+1]["text"]))
            self.assertFalse(assessment["evidence_verified_here"])
        self.cases("link_parity",list(range(8)),run)

    def test_missing_visual_disclosed_per_task_not_fabricated(self):
        def run(i):
            j,x,a=inputs();row=x["tasks"][i+8]
            row["visual_status"]="no_visual";row["visual"]=[]
            assessment,rendered=validate_publication(j,x,a)
            self.assertEqual(assessment["no_visual_count"],sum(not t["visual"] for t in x["tasks"]))
            for name in (FULL,SHORT):
                self.assertIn("Визуального подтверждения нет","".join(PublicReport(rendered[name]).cards[i+9]["text"]))
        self.cases("visual_truth",list(range(8)),run)

    def test_bad_evidence_cannot_be_published(self):
        variants=[
            "https://example.invalid/fixture", "javascript:alert(1)",
            REPO+"blob/"+BASE+"/.env", REPO+"blob/"+BASE+"/../fixture",
            REPO+"blob/"+BASE+"/.git/config", REPO+"actions/runs/1?fixture=1",
            REPO+"blob/"+BASE+"/docs/%2e%2e/fixture", "file:///tmp/fixture"]
        def run(url):
            j,x,a=inputs();x["tasks"][0]["evidence"][0]["url"]=url
            with self.assertRaises(AuditError): validate_final_audit(x,j,expected_base=BASE)
            with self.assertRaises(ValueError): render(j,x,a)
        self.cases("unsafe_input",variants,run)

    def test_final_journal_state_matrix_is_not_hardcoded(self):
        states=[
            (False,"in_progress","pending"),(True,"tested","partial"),
            (True,"documented","report_delivered"),(True,"tested","accepted"),
            (True,"tested","fixture_only"),(True,"blocked","not_accepted"),
            (True,"cancelled","not_verified"),(True,"delivered","partial")]
        def run(item):
            j,x,a=inputs();reported,impl,accept=item
            task=j["tasks"][-1]
            task.update(reported=reported,implementation=impl,acceptance=accept)
            if not reported and not x["tasks"][-1]["limitations"]:
                x["tasks"][-1]["limitations"]=["Синтетическая незавершённая проверка"]
            result,_=validate_publication(j,x,a)
            self.assertEqual(result["next_unreported"],None if reported else 17)
            self.assertEqual(result["reported_count"],17 if reported else 16)
        self.cases("acceptance",states,run)

    def test_deterministic_inputs_and_escaped_text(self):
        snippets=["<script>fixture</script>","<img src=x onerror=fixture>",
                  "<a href=javascript:fixture>link</a>","<iframe src=fixture>",
                  "<svg onload=fixture>","<form action=fixture>","<b>fixture</b>","&<>"]
        def run(snippet):
            j,x,a=inputs()
            x["tasks"][0]["summary"]=snippet
            original=copy.deepcopy((j,x,a))
            first=render(j,x,a)
            second=render(j,x,a)
            self.assertEqual(first,second)
            self.assertEqual((j,x,a),original)
            for body in first.values():
                page=PublicReport(body)
                self.assertIn(snippet,"".join(page.cards[1]["text"]))
            self.assertEqual(validate_final_audit(x,j,expected_base=BASE)["task_count"],17)
        self.cases("determinism",snippets,run)

    def test_actual_publication_cards_and_counts(self):
        def run(i):
            j,x,a=inputs()
            result,rendered=validate_publication(j,x,a)
            self.assertEqual(result["task_count"],17)
            self.assertGreater(len(rendered[FULL]),1000)
            self.assertTrue(SUMMARY.is_file())
            self.assertGreater(SUMMARY.stat().st_size,0)
            # Verify distinct task pairs across the real full and short reports.
            for name in (FULL,SHORT):
                parsed=PublicReport(rendered[name])
                for n in (i+1,17-i):
                    card=parsed.cards[n]
                    self.assertTrue(card["links"])
                    self.assertIn("Приёмка","".join(card["text"]))
        self.cases("publication",list(range(8)),run)


def verify_browser_publication(output,browser,driver_binary,journal_revision,observed_at):
    """Render actual local public HTML in Chromium; never navigate evidence links."""
    import base64
    import os
    import shutil
    import socket
    import subprocess
    from hq_smoke import browser_session

    if os.getuid()==0 or {n for _,n in socket.if_nameindex()}!={"lo"}:
        raise AssertionError("report render requires nonroot loopback-only namespace")
    output=Path(output).resolve()
    j,x,a=inputs()
    assessment,expected=validate_publication(j,x,a,journal_revision=journal_revision,observed_at=observed_at)
    for name,value in expected.items():
        if (output/name).read_text(encoding="utf-8")!=value:
            raise AssertionError("CLI HTML differs from independently validated render")
    pages_result=[]
    extractor=shutil.which("pdftotext")
    with browser_session(output,browser,driver_binary) as (driver,url,_):
        for name,label in ((FULL,"Полный отчёт"),(SHORT,"Краткая сводка")):
            driver.navigate(url+name)
            driver.viewport(390,844,mobile=True)
            assert driver.evaluate("return document.documentElement.scrollWidth <= innerWidth"), "report mobile horizontal overflow"
            assert driver.evaluate("return document.querySelectorAll('article[data-task]').length")==17
            assert driver.evaluate("return document.querySelector('h1').innerText")==label
            count=assessment["reported_count"]
            assert "%d из 17"%count in driver.evaluate("return document.body.innerText")
            png=name.replace(".html","-mobile.png")
            driver.screenshot(output/png,390,844)
            driver.viewport(1280,900,mobile=False)
            result=driver.cdp("Page.printToPDF",{"printBackground":True,"preferCSSPageSize":False,
                        "paperWidth":8.27,"paperHeight":11.69,"marginTop":0.45,
                        "marginBottom":0.45,"marginLeft":0.45,"marginRight":0.45,
                        "displayHeaderFooter":False,"transferMode":"ReturnAsBase64"})
            data=base64.b64decode(result["data"],validate=True)
            assert 4096<len(data)<=16*1024*1024 and data.startswith(b"%PDF-") and data.rstrip().endswith(b"%%EOF"), "invalid actual Chrome PDF"
            pdf=output/name.replace(".html",".pdf")
            pdf.write_bytes(data)
            text_checked=False
            if extractor:
                text=subprocess.check_output([extractor,"-layout",str(pdf),"-"],timeout=15).decode("utf-8")
                normalized=" ".join(text.split())
                assert label in normalized and "Итог по журналу" in normalized, "actual PDF missing headings"
                assert "ЗАДАЧА 17" in normalized, "actual PDF missing final task"
                assert "%d из 17"%count in normalized, "actual PDF wrong journal count"
                text_checked=True
            pages_result.append(dict(html=name,pdf=pdf.name,pdf_bytes=len(data),mobile_png=png,
                                     mobile_viewport=[390,844],pdf_text_verified=text_checked))
    result=dict(files=pages_result,actual_chromium=True,actual_public_inputs=True,
                link_targets_checked=True,links_fetched=False,provider_calls=0,
                reported_count=assessment["reported_count"],next_unreported=assessment["next_unreported"],
                source_base=BASE,journal_revision=journal_revision,observed_at=observed_at)
    (output/"report-render-status.json").write_text(json.dumps(result,sort_keys=True,ensure_ascii=False)+"\n",encoding="utf-8")
    print("Z17_REPORT_RENDER "+json.dumps(result,sort_keys=True,ensure_ascii=False),flush=True)


def tearDownModule():
    print("Z17_INTEGRATION "+json.dumps(dict(cases_per_family=COUNTS,total=sum(COUNTS.values()),
        failures=FAILURES,provider_calls=0,synthetic_only=False,actual_public_inputs=True,
        links_fetched=False,dispatch_authorized=False,identity_attested=False),sort_keys=True),flush=True)


if __name__=="__main__":
    unittest.main()
