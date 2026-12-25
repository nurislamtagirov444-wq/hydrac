"""Read-only Codex native app-server metadata, pinned to audited v0.174.0.

Protocol: official rust-v0.174.0 ModelListParams, Model, ReasoningEffortOption
and GetAccountRateLimitsResponse schemas; initialize/initialized/stdin JSON-RPC.
No thread, turn, command, credential or account-switch RPC is available here.
The picker catalog is client metadata (may be cached), NOT access attestation.
"""
from __future__ import annotations
import hashlib
import json
import math
import os
from pathlib import Path
import queue
import re
import subprocess
import threading
import time
import uuid

from agent_cli import _auth_status, _sha, local_path
from runner import safe_env

ROOT=Path(__file__).resolve().parent
VERSION="0.174.0"
PIN="943ad74573ce3d54e8d052600ce1a43e2aeeba8b9622743915ec4505c94409c4"
MAX_LINE=1024*1024
MAX_BYTES=4*1024*1024
TIMEOUT=22
MODEL=re.compile(r"(?:gpt-|codex-|o[134](?:-|$))[a-z0-9._-]{0,112}\Z")
OPAQUE=re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,255}\Z")
ALIAS=re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
EFFORTS={"none","minimal","low","medium","high","xhigh","max","ultra"}
ROUTE_EFFORTS={"low","medium","high","xhigh","max","ultra"}
ALL_ROUTE_EFFORTS={"agy":ROUTE_EFFORTS-{"ultra"},"codex":ROUTE_EFFORTS,"claude":ROUTE_EFFORTS-{"ultra"}}

def _require(condition,reason):
    if not condition: raise ValueError(reason)

def _unique_pairs(pairs):
    out={}
    for k,v in pairs:
        _require(k not in out,"duplicate_json_key")
        out[k]=v
    return out

def _invalid_constant(_):
    raise ValueError("invalid_json_constant")

def _loads(text):
    return json.loads(text,object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)

def parse_models(result:dict)->dict:
    _require(type(result) is dict and type(result.get("data")) is list
             and "nextCursor" in result and result["nextCursor"] is None,"incomplete_model_page")
    rows=result["data"]
    _require(1<=len(rows)<=256,"catalog_size_invalid")
    models={}; seen_ids=set()
    for row in rows:
        _require(type(row) is dict and type(row.get("hidden")) is bool,"invalid_model_row")
        if row["hidden"]: continue
        model=row.get("model"); rid=row.get("id")
        _require(type(model) is str and MODEL.fullmatch(model)
                 and type(rid) is str and MODEL.fullmatch(rid)
                 and model not in models and rid not in seen_ids,"invalid_or_duplicate_model")
        options=row.get("supportedReasoningEfforts")
        _require(type(options) is list and 1<=len(options)<=len(EFFORTS),"invalid_efforts")
        efforts=[]
        for opt in options:
            _require(type(opt) is dict,"invalid_effort_option")
            eff=opt.get("reasoningEffort")
            _require(type(eff) is str and eff in EFFORTS and eff not in efforts,"invalid_effort")
            efforts.append(eff)
        models[model]=efforts;seen_ids.add(rid)
    _require(bool(models),"no_visible_models")
    return models

def _window(obj):
    if obj is None:return None
    _require(type(obj) is dict,"invalid_window")
    p=obj.get("usedPercent"); span=obj.get("windowDurationMins"); reset=obj.get("resetsAt")
    _require(type(p) in (int,float) and math.isfinite(p) and 0<=p<=100,"invalid_percent")
    _require(span is None or type(span) is int and 1<=span<=525960,"invalid_window_minutes")
    _require(reset is None or type(reset) is int and 0<=reset<=4102444800,"invalid_reset")
    return {"used_percent":p,"window_minutes":span,"resets_at":reset}

def parse_rate_limits(result:dict)->dict:
    _require(type(result) is dict and type(result.get("rateLimits")) is dict,"missing_rate_limits")
    bucket=result["rateLimits"]
    by_id=result.get("rateLimitsByLimitId")
    if type(by_id) is dict and "codex" in by_id:
        _require(type(by_id["codex"]) is dict,"invalid_codex_bucket")
        bucket=by_id["codex"]
    _require("primary" in bucket and "secondary" in bucket,"missing_rate_windows")
    a,b=_window(bucket["primary"]),_window(bucket["secondary"])
    auth=result.get("ordinaryUsageAllowed")
    _require(auth is None or type(auth) is bool,"invalid_usage_permission")
    return {"known":a is not None or b is not None,"ordinary_usage_allowed":auth,"primary":a,"secondary":b}


def _account_identity(result):
    _require(type(result) is dict and type(result.get("account")) is dict
             and result["account"].get("type")=="chatgpt","not_chatgpt_account")
    # Read only stable opaque user ID and a volatile workspace label for an
    # in-call switch check. Never inspect or return the email field.
    user=result.get("userId")
    workspace=result["account"].get("workspaceName")
    if type(user) is not str or not OPAQUE.fullmatch(user):user=None
    _require(workspace is None or type(workspace) is str and len(workspace)<=1024,
             "invalid_workspace_label")
    return user,workspace

def account_fingerprint(before,after,rate):
    user1,workspace1=_account_identity(before)
    user2,workspace2=_account_identity(after)
    _require(user1==user2 and workspace1==workspace2,"account_changed")
    workspace_id=rate.get("accountId") if type(rate) is dict else None
    if user1 is None or type(workspace_id) is not str or not OPAQUE.fullmatch(workspace_id):
        return None
    raw=("codex-account-v1\0"+user1+"\0"+workspace_id).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()

class Rpc:
    """One bounded stdio subprocess; the method whitelist cannot issue inference."""
    def __init__(self, executable):
        self.deadline=time.monotonic()+TIMEOUT
        self.q=queue.Queue(maxsize=32);self.stop=threading.Event()
        self.total=0;self.next_id=0;self.proc=None
        env={k:v for k,v in safe_env().items() if not k.upper().startswith(("CODEX_","CHATGPT_","OTEL_")) and k.upper()!="RUST_LOG"}
        # Pin the builtin provider and official native endpoints; the native CLI
        # retains its own account login. These are transient process overrides.
        argv=[str(executable),"app-server","--stdio","-c",'model_provider="openai"',
              "-c",'forced_login_method="chatgpt"',
              "-c",'chatgpt_base_url="https://chatgpt.com/backend-api/"',
              "-c",'openai_base_url="https://api.openai.com/v1"',
              "-c",'analytics.enabled=false']
        self.proc=subprocess.Popen(argv,cwd=str(ROOT),env=env,stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,shell=False,
            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        self.reader=threading.Thread(target=self._read,daemon=True);self.reader.start()

    def _offer(self,value):
        while not self.stop.is_set():
            try:self.q.put(value,timeout=.1);return
            except queue.Full:pass

    def _read(self):
        try:
            while not self.stop.is_set():
                line=self.proc.stdout.readline(MAX_LINE+1)
                if not line:break
                self.total+=len(line)
                if len(line)>MAX_LINE or self.total>MAX_BYTES:
                    self._offer(None);return
                self._offer(line)
        except (OSError,ValueError):pass
        self._offer(None)

    def send(self,method,params=None,notification=False):
        allowed={"initialize","initialized","account/read","model/list","account/rateLimits/read"}
        _require(method in allowed and (method=="initialized")==notification,"forbidden_rpc")
        msg={"method":method}
        if params is not None:msg["params"]=params
        if not notification:
            self.next_id+=1;msg["id"]=self.next_id
        _require(time.monotonic()<self.deadline,"metadata_timeout")
        data=(json.dumps(msg,separators=(",",":"))+"\n").encode("utf-8")
        _require(len(data)<=4096,"request_too_large")
        self.proc.stdin.write(data);self.proc.stdin.flush()
        if notification:return None
        while True:
            remaining=self.deadline-time.monotonic()
            _require(remaining>0,"metadata_timeout")
            try:line=self.q.get(timeout=remaining)
            except queue.Empty:raise ValueError("metadata_timeout") from None
            _require(line is not None,"metadata_stream_closed")
            obj=_loads(line.decode("utf-8",errors="strict"))
            _require(type(obj) is dict,"invalid_rpc_message")
            if "method" in obj:
                # Any server request would require a decision. Refuse, never approve.
                _require("id" not in obj,"unexpected_server_request")
                continue
            _require(type(obj.get("id")) is int and obj["id"]==self.next_id,"rpc_id_mismatch")
            if "error" in obj:
                code=obj["error"].get("code") if type(obj["error"]) is dict else None
                raise ValueError("rpc_unsupported" if code==-32601 else "rpc_refused")
            _require(type(obj.get("result")) is dict,"invalid_rpc_result")
            return obj["result"]

    def close(self):
        self.stop.set()
        if self.proc is None:return
        try:self.proc.stdin.close()
        except OSError:pass
        try:self.proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            try:self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:pass
        try:self.proc.stdout.close()
        except OSError:pass
        self.reader.join(timeout=.5)

def refresh_codex(route:dict)->dict:
    """Read metadata of the current native ChatGPT login; no files written here."""
    failure={"status":"blocked","provider":"codex","catalog":{},"models":{},
             "quota":None,"account_fingerprint":None,"model_access_attested":False,"dispatch":False}
    rpc=None;stage="route"
    try:
        _require(type(route) is dict and route.get("provider")=="codex"
                 and route.get("version")==VERSION and route.get("sha256")==PIN,"unsupported_route")
        path=local_path(route.get("executable", ""))
        _require(path.name.lower()=="codex.exe" and path.is_file() and _sha(str(path))==PIN,"executable_pin_mismatch")
        stage="auth"
        _require(_auth_status("codex",str(path))=="subscription","subscription_unverified")
        stage="initialize"
        rpc=Rpc(path)
        rpc.send("initialize",{"clientInfo":{"name":"multibrain_catalog","title":"Multibrain local metadata",
                                            "version":"0.1.0"},"capabilities":{"experimentalApi":False,"explicitGatewayOauth":True}})
        rpc.send("initialized",notification=True)
        stage="account_read"
        before=rpc.send("account/read",{"refreshToken":False})
        _account_identity(before)
        stage="model_list"
        models=parse_models(rpc.send("model/list",{"modelProvider":"openai","includeHidden":False,"limit":256}))
        catalog={model:[x for x in levels if x in ROUTE_EFFORTS] for model,levels in models.items()}
        catalog={model:levels for model,levels in catalog.items() if levels}
        _require(bool(catalog),"no_compatible_efforts")
        stage="rate_limits"
        rate=rpc.send("account/rateLimits/read")
        quota=parse_rate_limits(rate)
        stage="account_recheck"
        after=rpc.send("account/read",{"refreshToken":False})
        fingerprint=account_fingerprint(before,after,rate)
        return {"status":"ok","provider":"codex","source":"native_app_server_picker_metadata",
                "version":VERSION,"catalog":catalog,"models":models,"quota":quota,"checked_unix":int(time.time()),
                "account_fingerprint":fingerprint,"model_access_attested":False,"dispatch":False}
    except (ValueError,OSError,UnicodeError,TypeError):
        # Never echo provider messages, account IDs, raw URLs, auth data or config.
        return dict(failure,reason=stage+"_unverified")
    finally:
        if rpc is not None:rpc.close()

def _validate_catalog(data):
    _require(type(data) is dict and set(data)==set(ALL_ROUTE_EFFORTS),"invalid_catalog_root")
    for provider,models in data.items():
        _require(type(models) is dict and len(models)<=256,"invalid_catalog_provider")
        for model,levels in models.items():
            _require(type(model) is str and ALIAS.fullmatch(model)
                     and type(levels) is list and len(levels)>0
                     and all(type(e) is str and e in ALL_ROUTE_EFFORTS[provider] for e in levels)
                     and len(set(levels))==len(levels),"invalid_catalog_entry")

def merge_catalog(probe:dict)->bool:
    """Explicit local opt-in. Preserve all other exact provider catalogs.
    Caller must maintain a separate account binding/digest and recheck it before any live run.
    Caller must not interpret picker metadata as successful model entitlement.
    """
    _require(type(probe) is dict and probe.get("status")=="ok" and probe.get("provider")=="codex"
             and probe.get("source")=="native_app_server_picker_metadata" and probe.get("version")==VERSION
             and probe.get("dispatch") is False and probe.get("model_access_attested") is False
             and type(probe.get("catalog")) is dict and bool(probe["catalog"])
             and type(probe.get("account_fingerprint")) is str and re.fullmatch(r"[a-f0-9]{64}",probe["account_fingerprint"]),
             "unverified_probe")
    path=ROOT/"catalog.json"
    _require(path.is_file() and local_path(str(path))==path and path.stat().st_size<=1024*1024,"catalog_unavailable")
    lock=ROOT/"catalog.probe.lock";temp=ROOT/(".catalog.probe."+uuid.uuid4().hex)
    created=False
    try:
        with lock.open("xb"):
            created=True
            before=path.read_bytes()
            _require(len(before)<=1024*1024,"catalog_too_big")
            data=_loads(before.decode("utf-8-sig"))
            _validate_catalog(data)
            data["codex"]=probe["catalog"]
            _validate_catalog(data)
            with temp.open("xb") as f:
                f.write((json.dumps(data,ensure_ascii=False,indent=2)+"\n").encode("utf-8"))
                f.flush();os.fsync(f.fileno())
            _require(path.read_bytes()==before,"catalog_changed")
            os.replace(temp,path)
            return True
    finally:
        if temp.exists():temp.unlink()
        if created:lock.unlink()

if __name__=="__main__":
    try:
        manifest=ROOT/"routes.json"
        if manifest.stat().st_size>1024*1024:raise ValueError()
        route=_loads(manifest.read_text(encoding="utf-8-sig"))["codex"]
        print(json.dumps(refresh_codex(route),ensure_ascii=True,separators=(",",":")))
    except (ValueError,OSError,KeyError,TypeError):
        print('{"status":"blocked","reason":"invalid_route_manifest","dispatch":false}')
