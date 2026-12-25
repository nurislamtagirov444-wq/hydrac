"""Multibrain OfficialCLI: explicit-account, fail-closed native CLI orchestration.

This is not an API proxy, account switcher, subscription merger or token manager.
A dry plan never starts a provider. A live run requires an explicit --execute,
the current native account login, the pinned executable and exact catalog.
"""
from __future__ import annotations
import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Callable

from providers import build
from jobs import JobStore, _workspace_key
from runner import run_once, safe_env
from provider_readiness import classify_agy_auth, classify_claude_auth
from queue_status import job_status as read_job_status, queue_summary

ROOT = Path(__file__).resolve().parent
PROVIDERS = ("agy", "codex", "claude")
HEX = re.compile(r"[0-9a-f]{64}")
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")

@dataclass(frozen=True)
class Plan:
    job_id: str
    provider: str
    profile_label: str
    workspace: str
    prompt_sha256: str
    model: str
    effort: str
    mode: str
    argv: tuple
    stdin_text: str | None
    result_dir: str
    timeout_s: int
    executable: str
    sha256: str
    version: str
    legacy_prompt_sha256: str | None = None

def local_path(value: str, *, must_exist: bool = True) -> Path:
    if type(value) is not str or not value or len(value) > 1024:
        raise ValueError("invalid local path")
    path = Path(value)
    if not path.is_absolute() or value.startswith(("\\\\", "//", "\\\\?\\", "\\\\.\\")):
        raise ValueError("absolute local path required")
    # Reject redirection even if the target resolves back into the workspace.
    for part in (path, *path.parents):
        if part.exists() and (part.is_symlink() or getattr(part, "is_junction", lambda:False)()):
            raise ValueError("links and junctions are not allowed")
    return path.resolve(strict=must_exist)

def _version_tuple(s):
    m = re.search(r"(?<!\d)(\d+)\.(\d+)\.(\d+)", str(s))
    return tuple(map(int,m.groups())) if m else ()

def make_plan(provider, route:dict, catalog:dict, model, effort, mode, workspace, prompt_file,
              job_id, profile_label="current", result_dir=None, timeout_s=1800) -> Plan:
    if provider not in PROVIDERS or type(route) is not dict:
        raise ValueError("unknown provider")
    if route.get("provider",provider) != provider:
        raise ValueError("wrong route provider")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", job_id or "") or not TOKEN.fullmatch(profile_label or ""):
        raise ValueError("job ID and profile label must be safe aliases")
    if type(timeout_s) is not int or not 1 <= timeout_s <= 3600:
        raise ValueError("timeout must be 1..3600 seconds")
    exe = local_path(route.get("executable", ""))
    if not exe.is_file():
        raise ValueError("official executable unavailable")
    sha = route.get("sha256","")
    version = route.get("version","")
    if type(sha) is not str or not HEX.fullmatch(sha) or not _version_tuple(version):
        raise ValueError("route is not pinned")
    if provider == "codex" and str(model).startswith("gpt-6.3-astra") and _version_tuple(version) < (0,177,1):
        raise ValueError("GPT-6.3 Astra requires Codex 0.177.1 or later")
    work = local_path(workspace)
    if not work.is_dir() or work == Path(work.anchor) or work == Path.home().resolve():
        raise ValueError("choose a specific existing project directory")
    _safe_workspace(work,exe)
    pf = local_path(prompt_file)
    if not pf.is_file() or work not in pf.parents:
        raise ValueError("prompt file must be inside chosen project")
    if pf.stat().st_size > 256*1024:
        raise ValueError("prompt file exceeds 256 KiB")
    with pf.open("rb") as f:
        raw = f.read(256*1024+1)
    if len(raw) > 256*1024:
        raise ValueError("prompt changed")
    try:
        prompt = raw.decode("utf-8-sig")
    except UnicodeError as err:
        raise ValueError("prompt must be UTF-8") from err
    if not prompt.strip():
        raise ValueError("empty prompt")
    command, stdin = build(provider,str(exe),model,effort,mode,prompt,catalog)
    out = local_path(str(result_dir or (ROOT/"state"/"results")),must_exist=False)
    if out == Path(out.anchor) or out == Path.home().resolve():
        raise ValueError("specific result folder is required")
    # UTF-8 BOM is removed by decoding; the digest must bind the sent text,
    # not file bytes. Derive the exact old v0.1 BOM-prefixed digest too so an
    # unresolved legacy job cannot be relabelled by this upgrade.
    canonical=prompt.encode("utf-8")
    legacy=hashlib.sha256(b"\xef\xbb\xbf"+canonical).hexdigest()
    return Plan(job_id,provider,profile_label,str(work),hashlib.sha256(canonical).hexdigest(),
                model,effort,mode,tuple(command),stdin,str(out),timeout_s,str(exe),sha,version,legacy)

def public_plan(plan: Plan) -> dict:
    return {"job_id":plan.job_id,"provider":plan.provider,"profile_label":plan.profile_label,
            "workspace":plan.workspace,"prompt_sha256":plan.prompt_sha256,"requested_model":plan.model,
            "requested_effort":plan.effort,"mode":plan.mode,"version":plan.version,
            "dispatch":False,"note":"План. Запрос не отправлен; модель и лимит не подтверждены вызовом."}

def _sha(path: str) -> str:
    with open(path,"rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()

def _probe(argv: list[str], cwd: str | None = None) -> tuple[int | None,str]:
    try:
        r = subprocess.run(argv,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                           shell=False,cwd=cwd,env=safe_env(),timeout=20,check=False,
                           creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        if len(r.stdout)+len(r.stderr)>512*1024:
            return None,""
        return r.returncode,(r.stdout+b"\n"+r.stderr).decode("utf-8","replace")
    except (OSError,subprocess.TimeoutExpired):
        return None,""

def _auth_status(provider: str, exe: str) -> str:
    args = {"agy":["login","--status"],"codex":["login","status"],"claude":["auth","status"]}[provider]
    status, data = _probe([exe]+args)
    if provider=="agy":
        return classify_agy_auth(status,data)
    if provider=="claude":
        return classify_claude_auth(status,data)
    low=data.casefold()
    if status is None:
        return "unknown"
    if any(v in low for v in ("not logged in","not authenticated","not signed in","no active account","login required")):
        return "no"
    if status!=0:
        return "no_or_unavailable"
    return "subscription" if "logged in using chatgpt" in low and "api key" not in low else "unknown"


def _verified_auth(plan: Plan) -> bool:
    try:
        if _sha(plan.executable) != plan.sha256:
            return False
    except OSError:
        return False
    return _auth_status(plan.provider,plan.executable) == "subscription"

def _receipt_pairs(pairs):
    out={}
    for key,value in pairs:
        if key in out:
            raise ValueError("duplicate receipt key")
        out[key]=value
    return out


def _receipt_constant(_):
    raise ValueError("nonfinite receipt value")


def _receipt_loads(line):
    return json.loads(line,object_pairs_hook=_receipt_pairs,parse_constant=_receipt_constant)


def _codex_receipt(events):
    # Audited native Codex rust-v0.174.0 exec JSONL schema:
    # https://github.com/openai/codex/blob/rust-v0.174.0/codex-rs/exec/src/exec_events.rs
    # A provider completion is not acceptance of the project or model identity.
    if len(events)<4:
        return False
    first,start,end=events[0],events[1],events[-1]
    thread_id=first.get("thread_id")
    if (set(first)!={"type","thread_id"} or first["type"]!="thread.started"
            or type(thread_id) is not str or not thread_id.strip()
            or start!={"type":"turn.started"}
            or set(end)!={"type","usage"} or end["type"]!="turn.completed"):
        return False
    usage=end["usage"]
    required={"input_tokens","cached_input_tokens","output_tokens","reasoning_output_tokens"}
    if (type(usage) is not dict or not required<=usage.keys()
            or not usage.keys()<=required|{"cache_write_input_tokens"}
            or any(type(v) is not int or not 0<=v<2**63 for v in usage.values())
            or usage["input_tokens"]==0 or usage["output_tokens"]==0
            or usage["cached_input_tokens"]>usage["input_tokens"]
            or usage["reasoning_output_tokens"]>usage["output_tokens"]):
        return False
    item_types={"agent_message","reasoning","command_execution","file_change",
                "mcp_tool_call","collab_tool_call","web_search","todo_list","error"}
    seen={}; completed=set(); answer=False
    for event in events[2:-1]:
        event_type=event.get("type")
        item=event.get("item")
        if (set(event)!={"type","item"} or event_type not in ("item.started","item.updated","item.completed")
                or type(item) is not dict):
            return False
        key,kind=item.get("id"),item.get("type")
        if (type(key) is not str or not key or type(kind) is not str or kind not in item_types
                or key in completed or (key in seen and (seen[key]!=kind or event_type=="item.started"))):
            return False
        seen[key]=kind
        if event_type=="item.completed":
            completed.add(key)
            if kind=="agent_message":
                if type(item.get("text")) is not str:
                    return False
                answer=answer or bool(item["text"].strip())
    return answer


def _complete_receipt(provider: str, path: str | None, result_dir: str) -> bool:
    if not path:
        return False
    try:
        root=local_path(result_dir)
        p=local_path(path)
        if root not in p.parents or not p.is_file() or p.stat().st_size>8*1024*1024:
            return False
        with p.open("rb") as f:
            raw=f.read(8*1024*1024+1)
        if len(raw)>8*1024*1024:
            return False
        data=raw.decode("utf-8",errors="strict")
        if provider=="claude":
            obj=_receipt_loads(data)
            return type(obj) is dict and obj.get("type")=="result" and obj.get("subtype")=="success" and obj.get("is_error") is False
        events=[_receipt_loads(line) for line in data.split("\n") if line.strip()]
        if not events or any(type(e) is not dict for e in events):
            return False
        if provider=="codex":
            return _codex_receipt(events)
        if provider=="agy":
            terminal=[e.get("result") for e in events if e.get("event")=="result"]
            return len(terminal)==1 and type(terminal[0]) is dict and terminal[0].get("status")=="SUCCESS" and not any(e.get("event")=="error" for e in events)
    except (OSError,UnicodeError,ValueError,TypeError,RecursionError):
        return False
    return False


def _reject_legacy_hold(plan,store):
    # Fast read-only refusal before metadata probes; authoritative atomic
    # duplicate guard (including the alias) is repeated by JobStore.claim.
    digest=plan.legacy_prompt_sha256
    if digest is None:
        return
    scope=_workspace_key(plan.workspace)
    with store._transaction(write=False) as conn:
        for previous in conn.execute(
                "SELECT workspace FROM jobs WHERE prompt_sha256=? AND state IN ('running','unknown')",
                (digest,)):
            if _workspace_key(previous["workspace"])==scope:
                raise ValueError("unresolved legacy job for workspace and prompt")


def execute(plan: Plan, store: JobStore, runner_fn=run_once, auth_checker=None) -> dict:
    if store.get(plan.job_id) is not None:
        raise ValueError("job ID already used; no repeat")
    _reject_legacy_hold(plan,store)
    if auth_checker is None:
        return {"state":"blocked","reason":"fresh account-and-quota bound checker required"}
    checker = auth_checker
    try:
        authorized = checker(plan) is True
    except Exception:
        authorized = False
    if not authorized:
        return {"state":"blocked","reason":"native_subscription_login_unverified"}
    # Stop on used ID before external invocation; claim is durable and conflict-safe.
    store.claim(plan.job_id,plan.provider,plan.profile_label,plan.workspace,plan.prompt_sha256,
                plan.model,plan.effort,plan.mode,legacy_prompt_sha256=plan.legacy_prompt_sha256)
    try:
        result=runner_fn(list(plan.argv),plan.stdin_text,plan.workspace,plan.result_dir,plan.job_id,plan.timeout_s)
        if type(result) is not dict:
            raise ValueError("invalid internal runner receipt")
        state=result.get("state")
        path=result.get("result_path")
        code=result.get("exit_code")
        if state=="completed" and (code!=0 or not _complete_receipt(plan.provider,path,plan.result_dir)):
            state="unknown";code=None;result["reason"]="terminal_receipt_missing"
        elif state=="known_failure":
            if type(code) is not int or code==0:
                code=-1
        elif state!="completed":
            state="unknown";code=None
        if state=="unknown":
            code=None
        # The runner never supplies a public URL. Only private local paths are persisted.
        store.finish(plan.job_id,state,code,path)
        return {"job_id":plan.job_id,"state":state,"exit_code":code,"result_path":path,
                "reason":result.get("reason","provider_receipt"),"requested_model":plan.model,
                "requested_effort":plan.effort,"runtime_model_attested":False,
                "quota_consumption":"unknown"}
    except Exception:
        # A local interruption after claim cannot establish that the provider did not run.
        try:
            store.finish(plan.job_id,"unknown",None,None)
        except Exception:
            pass
        return {"job_id":plan.job_id,"state":"unknown","reason":"interrupted_no_retry"}

def _read_json(path: Path) -> dict:
    if path.stat().st_size>1024*1024:
        raise ValueError("configuration too large")
    obj=json.loads(path.read_text(encoding="utf-8-sig"))
    if type(obj) is not dict:
        raise ValueError("invalid configuration")
    return obj

def _doctor(routes:dict) -> list:
    rows=[]
    for provider in PROVIDERS:
        route=routes.get(provider,{})
        exe=route.get("executable")
        row={"provider":provider,"version":route.get("version"),"installed":False,
             "auth":"unknown","account_catalog":"unverified","quota":"unknown"}
        if exe:
            try:
                p=local_path(exe)
                if p.is_file():
                    row["installed"]=True
                    stat=p.stat()
                    if stat.st_size!=route.get("size") or stat.st_mtime_ns!=route.get("mtime_ns") or _sha(str(p))!=route.get("sha256"):
                        row["auth"]="binary_changed"
                    else:
                        row["auth"]=_auth_status(provider,str(p))
            except (OSError,ValueError):
                pass
        if provider=="codex" and _version_tuple(route.get("version"))<(0,177,1):
            row["note"]="6.3 Astra requires Codex >=0.177.1"
        if provider=="agy":
            row["note"]="Official plan mode only; not Windows OS containment; AI credits disabled"
        rows.append(row)
    return rows

def _atomic_json(target: Path, data: dict) -> None:
    temp=target.with_name(target.name+"."+os.urandom(8).hex()+".tmp")
    try:
        with temp.open("x",encoding="utf-8",newline="\n") as f:
            json.dump(data,f,ensure_ascii=False,indent=2,sort_keys=True)
            f.write("\n");f.flush();os.fsync(f.fileno())
        os.replace(temp,target)
    finally:
        if temp.exists():
            temp.unlink()

def _catalog_digest(models: dict) -> str:
    return hashlib.sha256(json.dumps(models,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode("utf-8")).hexdigest()

def _receipts() -> dict:
    file=ROOT/"catalog_receipts.json"
    return _read_json(file) if file.exists() else {}

def _catalog_valid(provider: str, route: dict, catalog: dict, receipts: dict) -> bool:
    row=receipts.get(provider,{})
    models=catalog.get(provider,{})
    if type(row) is not dict or type(models) is not dict or not models:
        return False
    checked=row.get("checked_unix")
    return (row.get("route_sha256")==route.get("sha256") and row.get("route_version")==route.get("version")
            and row.get("catalog_sha256")==_catalog_digest(models) and type(checked) is int
            and 0 <= time.time()-checked <= 86400)

def refresh_catalog(provider: str, route: dict, catalog: dict) -> dict:
    # Each module is read-only against the provider account. Only this wrapper
    # stores the sanitized confirmed model catalog in its private project.
    if provider=="codex":
        from catalog_probe import refresh_codex
        answer=refresh_codex(route)
    elif provider=="agy":
        from agy_catalog import refresh_agy
        answer=refresh_agy(route)
    else:
        return {"state":"blocked","reason":"Claude: official account-specific machine-readable model list not verified; no guess."}
    if type(answer) is not dict or answer.get("status",answer.get("state"))!="ok":
        return {"state":"blocked","reason":answer.get("reason","official catalog unavailable") if type(answer) is dict else "invalid reader result"}
    models=answer.get("catalog",answer.get("models"))
    if type(models) is not dict or not 1<=len(models)<=256:
        return {"state":"blocked","reason":"no confirmed model+effort rows"}
    # Only route-supported exact IDs and effort values are retained.
    from providers import _check_catalog
    verified={}
    for model,efforts in models.items():
        try:
            if not isinstance(efforts,list) or not efforts:continue
            for effort in efforts:
                _check_catalog(provider,model,effort,{provider:{model:efforts}})
            verified[model]=efforts
        except ValueError:
            continue
    if not verified:
        return {"state":"blocked","reason":"official catalog contained no supported exact rows"}
    new=dict(catalog)
    new[provider]=verified
    receipts=_receipts()
    receipts[provider]={"route_sha256":route["sha256"],"route_version":route["version"],
        "catalog_sha256":_catalog_digest(verified),"checked_unix":int(time.time()),
        "quota":answer.get("quota","unknown"),"source":answer.get("source","official native metadata"),
        "account_fingerprint":answer.get("account_fingerprint") if type(answer.get("account_fingerprint")) is str and HEX.fullmatch(answer["account_fingerprint"]) else None}
    # A crash between saves leaves a hash mismatch, so live run remains blocked.
    _atomic_json(ROOT/"catalog.json",new)
    _atomic_json(ROOT/"catalog_receipts.json",receipts)
    return {"state":"ok","provider":provider,"models":verified,"quota":receipts[provider]["quota"],
            "note":"Officially listed models; this is metadata, not actual runtime or entitlement proof."}

def _interactive_login(provider: str, route: dict) -> int:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ValueError("interactive terminal required; use official login in a visible terminal")
    exe=local_path(route.get("executable",""))
    if not exe.is_file() or _sha(str(exe))!=route.get("sha256"):
        raise ValueError("official executable missing or changed")
    args={"agy":["login"],"codex":["login"],"claude":["auth","login"]}[provider]
    return subprocess.call([str(exe)]+args,shell=False,env=safe_env())

def _quota_exhausted(value) -> bool:
    if isinstance(value,dict):
        if value.get("ordinary_usage_allowed") is False:
            return True
        for k,v in value.items():
            if type(v) in (int,float) and not isinstance(v,bool):
                if k in ("remaining_percent","remainingPercent") and v==0:return True
                if k in ("used_percent","usedPercent") and v>=100:return True
            if isinstance(v,(dict,list)) and _quota_exhausted(v):return True
    if isinstance(value,list):return any(_quota_exhausted(v) for v in value)
    return False

def _safe_workspace(work: Path, executable: Path | None = None) -> None:
    root=ROOT.resolve()
    if work==root or root in work.parents or work in root.parents:
        raise ValueError("workspace must not overlap the CLI or its state")
    if executable is not None and (work==executable or work in executable.parents):
        raise ValueError("workspace must not contain a trusted provider executable")

def _ordinary_quota_ready(quota):
    # Exact sanitized catalog_probe v0.174.0 shape. Permission alone does not
    # evidence a positive remaining limit if every rate window is unknown.
    if (type(quota) is not dict or set(quota)!={"known","ordinary_usage_allowed","primary","secondary"}
            or quota["known"] is not True or quota["ordinary_usage_allowed"] is not True):
        return False
    windows=(quota["primary"],quota["secondary"])
    if all(window is None for window in windows):
        return False
    for window in windows:
        if window is None:
            continue
        if type(window) is not dict or set(window)!={"used_percent","window_minutes","resets_at"}:
            return False
        percent,minutes,reset=window["used_percent"],window["window_minutes"],window["resets_at"]
        if (type(percent) not in (int,float) or not 0<=percent<100
                or (minutes is not None and (type(minutes) is not int or not 1<=minutes<=525960))
                or (reset is not None and (type(reset) is not int or not 0<=reset<=4102444800))):
            return False
    return True


def _bound_live_gate(provider: str, row: dict) -> bool:
    # Only Codex has a verified stable account binding on this installed revision.
    # AGY and Claude stay plan/catalog-only until native entitlement and isolation
    # are proven; not equivalent to a missing executable or extra credit.
    return (provider=="codex" and type(row) is dict and type(row.get("account_fingerprint")) is str
            and HEX.fullmatch(row["account_fingerprint"]) is not None
            and _ordinary_quota_ready(row.get("quota")))

def _fresh_bound_codex(plan: Plan, route: dict, row: dict) -> bool:
    if not _bound_live_gate(plan.provider,row):
        return False
    from catalog_probe import refresh_codex
    result=refresh_codex(route)
    if type(result) is not dict:return False
    quota=result.get("quota")
    catalog=result.get("catalog")
    offers=catalog.get(plan.model) if type(catalog) is dict else None
    if type(offers) is not list or any(type(v) is not str for v in offers):return False
    return (result.get("status",result.get("state"))=="ok" and
            result.get("account_fingerprint")==row["account_fingerprint"] and
            _ordinary_quota_ready(quota) and plan.effort in offers)

def _public_catalog(catalog:dict,routes:dict,receipts:dict)->dict:
    result={}
    for provider in PROVIDERS:
        row=receipts.get(provider,{})
        result[provider]={"listed_models":catalog.get(provider,{}),"fresh":_catalog_valid(provider,routes.get(provider,{}),catalog,receipts),
          "account_bound":bool(row.get("account_fingerprint")),"quota":row.get("quota","unknown"),
          "checked_unix":row.get("checked_unix"),"source":row.get("source","unknown")}
    return result

def main(argv=None) -> int:
    ap=argparse.ArgumentParser(description="Multibrain OfficialCLI — официальные CLI, раздельные аккаунты")
    sub=ap.add_subparsers(dest="command",required=True)
    sub.add_parser("doctor",help="Проверить наличие инструментов и официальный вход, без запроса к модели")
    sub.add_parser("catalog",help="Показать локальный подтверждённый каталог; пустой = неизвестно")
    p=sub.add_parser("refresh-catalog",help="Обновить каталог и лимиты через официальные метаданные, без запроса к модели")
    p.add_argument("--provider",required=True,choices=PROVIDERS)
    sub.add_parser("login-help",help="Показать официальный способ входа, не выполнять его")
    p=sub.add_parser("login",help="Штатная авторизация только в интерактивном терминале")
    p.add_argument("--provider",required=True,choices=PROVIDERS)
    p.add_argument("--interactive",action="store_true",help="Явно разрешить официальному CLI открыть вход")
    for cmd in ("plan","run"):
        p=sub.add_parser(cmd)
        p.add_argument("--provider",required=True,choices=PROVIDERS)
        p.add_argument("--model",required=True)
        p.add_argument("--effort",required=True)
        p.add_argument("--mode",required=True,choices=("plan","read-only","workspace-write"))
        p.add_argument("--workspace",required=True)
        p.add_argument("--prompt-file",required=True)
        p.add_argument("--job-id",required=True)
        p.add_argument("--profile",default="current")
        p.add_argument("--timeout",type=int,default=1800)
        if cmd=="run":p.add_argument("--execute",action="store_true",help="Явно разрешить один запрос выбранному официальному исполнителю")
    p=sub.add_parser("status");p.add_argument("job_id")
    p=sub.add_parser("list");p.add_argument("--limit",type=int,default=30)
    p=sub.add_parser("queue",help="Read-only journal summary and unresolved holds");p.add_argument("--limit",type=int,default=30)
    a=ap.parse_args(argv)
    try:
        routes=_read_json(ROOT/"routes.json")
        catalog=_read_json(ROOT/"catalog.json")
        if a.command=="doctor":
            output=_doctor(routes)
        elif a.command=="refresh-catalog":
            output=refresh_catalog(a.provider,routes.get(a.provider,{}),catalog)
        elif a.command=="catalog":
            output={"routes":_public_catalog(catalog,routes,_receipts()),"note":"Каталог метаданных не является доказательством реального применения модели."}
        elif a.command=="login":
            if not a.interactive:
                raise ValueError("login requires --interactive and user action")
            return _interactive_login(a.provider,routes.get(a.provider,{}))
        elif a.command=="login-help":
            output={provider:{"command":"python agent_cli.py login --provider "+provider+" --interactive","installed":bool(routes.get(provider,{}).get("executable")),"note":"Только официальный вход, без сохранения токена оболочкой."} for provider in PROVIDERS}
        elif a.command in ("status","list","queue"):
            path=ROOT/"state"/"jobs.sqlite3"
            if a.command=="status":
                output=read_job_status(path,a.job_id)
            else:
                output=queue_summary(path,a.limit)
        else:
            if a.profile!="current":
                raise ValueError("this version uses the current official native account, no alias-based account switching")
            result_dir=ROOT/"state"/"results"
            plan=make_plan(a.provider,routes.get(a.provider,{}),catalog,a.model,a.effort,a.mode,a.workspace,a.prompt_file,a.job_id,a.profile,str(result_dir),a.timeout)
            if a.command=="plan":
                output=public_plan(plan)
            else:
                if not a.execute:
                    raise ValueError("live run requires --execute; use plan first")
                if not _catalog_valid(a.provider,routes.get(a.provider,{}),catalog,_receipts()):
                    raise ValueError("confirmed catalog is missing, stale or changed; refresh-catalog first")
                row=_receipts().get(a.provider,{})
                if not _bound_live_gate(a.provider,row):
                    raise ValueError("account binding or ordinary subscription usage is unavailable; no paid or alternate-account fallback")
                for route in routes.values():
                    if route.get("executable"):
                        _safe_workspace(Path(plan.workspace),Path(route["executable"]).resolve())
                result_dir.mkdir(parents=True,exist_ok=True)
                output=execute(plan,JobStore(ROOT/"state"/"jobs.sqlite3"),auth_checker=lambda p:_fresh_bound_codex(p,routes[a.provider],row))
        print(json.dumps(output,ensure_ascii=False,indent=2,default=str))
        if isinstance(output,dict) and output.get("state") in ("blocked","unknown","known_failure"):
            return 2
        return 0
    except (OSError,ValueError,TypeError,KeyError) as err:
        print(json.dumps({"state":"blocked","reason":str(err),"dispatch":False},ensure_ascii=False),file=sys.stderr)
        return 2

if __name__=="__main__":
    if hasattr(sys.stdout,"reconfigure"):sys.stdout.reconfigure(encoding="utf-8");sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
