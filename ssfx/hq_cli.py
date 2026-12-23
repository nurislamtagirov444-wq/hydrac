"""Read-only local HQ snapshot and command draft exporter. No dispatch or identity attestation.
Run python -m ssfx.hq_cli --help. Input files are owner-selected local JSON.
A revision is supplied by the owner; this CLI does NOT resolve Git refs or verify it.
"""
import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import stat
import sys

from .coordination import path_ok, text_is_safe
from .task_journal import validate
from .task_protocol import REPO, compile_task

MAX_INPUT=131072
JOURNAL_FIELDS={"schema","tasks","scope","rule","separate_projects"}
TASK_FIELDS={"number","title","reported","implementation","acceptance","evidence","remaining"}
ACCEPTANCE={"not_accepted","report_delivered","partial","fixture_only","pending","accepted","not_verified"}
RECIPIENTS={f"D{team}-{i:02}" for team,count in [(1,7),(2,5),(3,5)] for i in range(1,count+1)}|{"D1","D2","D3"}
PRIV=re.compile(r"(?i)(?:api[_ -]?key|password|access[_ -]?token|refresh[_ -]?token|client[_ -]?secret|cookie|authorization)\s*[:=]\s*\S|(?:bearer\s+[A-Za-z0-9._~+/-]+)|-----BEGIN [A-Z ]*PRIVATE KEY-----")
PRIVATE_PATH=re.compile(r"(?i)(?:^|/)(?:\.[^/]*(?:env|ssh)|credentials?|secrets?|tokens?|private[-_]keys?)(?:[/._-]|$)")
EVIDENCE=re.compile(r"https://github\.com/"+re.escape(REPO)+r"/(?:actions/runs/[1-9][0-9]*(?:/job/[1-9][0-9]*)?|(?:issues|pull)/[1-9][0-9]*(?:#issuecomment-[1-9][0-9]*)?|commit/[a-f0-9]{40}|(?:tree|blob)/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*)\Z")

def need(condition,message):
    if not condition:raise ValueError(message)

def canonical(value):
    return json.dumps(value,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(",",":"))

def decode(raw):
    need(type(raw) is bytes and 0<len(raw)<=MAX_INPUT,"invalid JSON byte size")
    def unique(pairs):
        result={}
        for k,v in pairs:
            need(k not in result,"duplicate JSON key")
            result[k]=v
        return result
    def bad(_):raise ValueError("invalid JSON constant")
    try:return json.loads(raw.decode("utf-8"),object_pairs_hook=unique,parse_constant=bad)
    except (UnicodeError, RecursionError, ValueError) as err:raise ValueError("invalid or oversized JSON") from err

def read_json(path):
    p=Path(path)
    st=p.lstat()
    need(stat.S_ISREG(st.st_mode) and st.st_size<=MAX_INPUT,"expected bounded regular JSON file")
    with p.open("rb") as f:return decode(f.read(MAX_INPUT+1))

def clean(value,limit,multiline=False):
    need(type(value) is str and value.strip() and text_is_safe(value,"\n" if multiline else ""),"invalid text")
    try:size=len(value.encode("utf-8"))
    except UnicodeError:raise ValueError("invalid text encoding") from None
    need(size<=limit and not PRIV.search(value),"oversized or private credential-like text")
    return value

def clean_path(value):
    need(path_ok(value) and not PRIVATE_PATH.search(value) and not PRIV.search(value),"unsafe or private repository scope")
    return value

def source(revision,when):
    need(type(revision) is str and re.fullmatch(r"[a-f0-9]{40}",revision),"full commit SHA required")
    need(type(when) is str and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ",when),"UTC observation time required")
    dt.datetime.strptime(when,"%Y-%m-%dT%H:%M:%SZ")
    return {"revision":revision,"observed_at":when,"kind":"local_import"}

def journal_rows(journal):
    need(type(journal) is dict and {"schema","tasks"}<=journal.keys()<=JOURNAL_FIELDS,"unknown journal fields")
    need(type(journal["tasks"]) is list and 1<=len(journal["tasks"])<=128,"invalid task count")
    for key in ("scope","rule"):
        if key in journal:clean(journal[key],1024)
    if "separate_projects" in journal:
        projects=journal["separate_projects"]
        need(type(projects) is list and len(projects)<=16,"invalid separate projects")
        for p in projects:
            need(type(p) is dict and set(p)=={"id","status","note"},"invalid separate project fields")
            for key,limit in (("id",64),("status",64),("note",1024)):clean(p[key],limit)
    next_unreported=validate(journal)
    result=[]
    for t in journal["tasks"]:
        need(set(t)==TASK_FIELDS,"unknown task fields")
        clean(t["title"],256);clean(t["remaining"],2048,True)
        need(type(t["acceptance"]) is str and t["acceptance"] in ACCEPTANCE,"unknown acceptance")
        need(t["reported"]==(t["acceptance"]!="pending"),"report/acceptance mismatch")
        for ref in t["evidence"]:
            need(len(ref)<=1024 and EVIDENCE.fullmatch(ref),"unsupported evidence reference")
            segments=ref.split("/")[5:]
            need(all(v not in (".","..") for v in segments),"invalid evidence path")
        result.append(dict(t,evidence=list(t["evidence"])))
    return result,next_unreported

def snapshot(journal,revision,when):
    rows,_=journal_rows(journal)
    return {"schema":"ssfx.hq.snapshot.v1","source":source(revision,when),
            "journal":{"schema":1,"tasks":rows}}

def status(journal,revision,when):
    rows,next_unreported=journal_rows(journal)
    return {"schema":"ssfx.hq.status.v1","source":source(revision,when),
            "next_unreported":next_unreported,"reported_count":sum(t["reported"] for t in rows),
            "task_count":len(rows),"planned_workers":17,"verified_live_workers":None,
            "launches_agents":False,"evidence_verified_here":False,
            "capabilities":{"provider_access":"unconfirmed","dispatch":"unsupported"},
            "journal":{"schema":1,"tasks":rows}}

def draft(journal,revision,when,request):
    rows,current=journal_rows(journal)
    source(revision,when)
    fields={"task","recipient","base_sha","scope","goal","constraints","acceptance","deliverable","priority"}
    need(type(request) is dict and set(request)==fields,"unknown draft fields")
    num=request["task"];recipient=request["recipient"]
    need(type(num) is int and current==num and rows[num-1]["implementation"]=="in_progress","only current in-progress task may be drafted")
    need(type(recipient) is str and recipient in RECIPIENTS,"unknown intended recipient")
    need(type(request["base_sha"]) is str and request["base_sha"]==revision,"stale or different base")
    need(type(request["priority"]) is str and request["priority"] in ("normal","high","critical"),"invalid draft priority")
    paths=request["scope"];constraints=request["constraints"];accept=request["acceptance"]
    need(type(paths) is list and 1<=len(paths)<=16,"invalid scope")
    paths=[clean_path(p) for p in paths]
    folded=[p.casefold() for p in paths]
    need(len(set(folded))==len(folded),"duplicate scope")
    need(not any(p.startswith(q+"/") or q.startswith(p+"/") for i,p in enumerate(folded) for q in folded[i+1:]),"overlapping scope")
    need(type(constraints) is list and 1<=len(constraints)<=16 and type(accept) is list and 1<=len(accept)<=16,"invalid constraints/acceptance")
    constraints=[clean(v,512,True) for v in constraints]
    accept=[clean(v,512,True) for v in accept]
    need(len(set(accept))==len(accept),"duplicate acceptance")
    goal=clean(request["goal"],4096,True);deliverable=clean(request["deliverable"],1024,True)
    # Validate with current task protocol using a literal manual draft route, NOT a provider.
    compiled=compile_task({"v":1,"id":f"Z{num}","role":"manual review draft","goal":goal,
        "input_refs":[{"id":f"path-{i}","repo":REPO,"commit":revision,"path":p} for i,p in enumerate(paths,1)],
        "constraints":constraints,"accept":[{"id":f"check-{i}","criterion":v} for i,v in enumerate(accept,1)],
        "deliverable":deliverable},
        {"provider":"manual-draft","account_alias":recipient,"model":"not-selected","effort":"not-selected",
         "catalog_rev":"offline","current_catalog_rev":"offline","tool_grants":[]})
    command=canonical({"schema":"ssfx.hq.command.v1","mode":"draft","dispatch":False,"recipient":recipient,
        "task":num,"repository":REPO,"base_sha":revision,"scope":paths,"goal":goal,"constraints":constraints,
        "acceptance":accept,"deliverable":deliverable,"spec_rev":compiled["spec_rev"]})
    need(len(command.encode("utf-8"))<=4000,"draft exceeds application import budget")
    identifier=hashlib.sha256((command+"\n"+request["priority"]+"\n"+when).encode("utf-8")).hexdigest()[:32]
    return {"schema":"ssfx.hq.drafts.v1","drafts":[{"id":identifier,"task":num,
        "command":command,"priority":request["priority"],"created_at":when}]}

def main(argv=None):
    parser=argparse.ArgumentParser(description="Offline HQ snapshot and draft; never dispatch.")
    sub=parser.add_subparsers(dest="action",required=True)
    for name in ("snapshot","status","draft"):
        p=sub.add_parser(name);p.add_argument("--journal",type=Path,required=True)
        p.add_argument("--revision",required=True,help="Owner-supplied full commit of journal; not verified locally.")
        p.add_argument("--observed-at",help="UTC observation timestamp (default: current local read time).")
        if name=="draft":p.add_argument("--request",type=Path,required=True,help="Local JSON draft request")
    a=parser.parse_args(argv)
    when=a.observed_at or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        journal=read_json(a.journal)
        result=draft(journal,a.revision,when,read_json(a.request)) if a.action=="draft" else (
            snapshot(journal,a.revision,when) if a.action=="snapshot" else status(journal,a.revision,when))
        print(canonical(result))
    except (ValueError,OSError,UnicodeError,RecursionError): 
        print("HQ input rejected; no draft sent.",file=sys.stderr);return 2
    return 0
if __name__=="__main__":raise SystemExit(main())
