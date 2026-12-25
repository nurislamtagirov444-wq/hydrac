"""Local STDIO MCP adapter for OfficialCLI.

No open network port, credential access, shell or model invocation. Other AI
clients can inspect sanitized metadata, draft a task within an owner-enrolled
workspace, produce a dry plan, and check a job's status. Live dispatch remains
owner-side via agent_cli.py run --execute and the native quota/account gates.
"""
from pathlib import Path
import hashlib
import json
import re
import sys
from mcp.server.fastmcp import FastMCP
import agent_cli as cli
from queue_status import job_status as read_job_status, queue_summary
from mcp_launch_guard import launch_capability
from runner import _private_file

ROOT=Path(__file__).resolve().parent
SERVER=FastMCP("Multibrain OfficialCLI (local scoped)")
SAFE_ID=re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")

def _inputs():
    routes=cli._read_json(ROOT/"routes.json")
    catalog=cli._read_json(ROOT/"catalog.json")
    scopes=cli._read_json(ROOT/"mcp_scopes.json")
    return routes,catalog,scopes

def _workspace(alias,scopes):
    if type(alias) is not str or not SAFE_ID.fullmatch(alias):
        raise ValueError("invalid scope alias")
    row=scopes.get("workspaces",{}).get(alias)
    if type(row) is not dict:
        raise ValueError("workspace is not enrolled by owner")
    p=cli.local_path(row.get("path",""))
    if not p.is_dir():
        raise ValueError("workspace unavailable")
    cli._safe_workspace(p)
    return p,row

@SERVER.tool()
def capabilities() -> dict:
    """List enrolled workspace aliases and the local adapter's permissions."""
    routes,catalog,scopes=_inputs()
    return {"transport":"stdio","workspaces":list(scopes.get("workspaces",{})),
            **launch_capability(),"tools_can_read_credentials":False,
            "scope_note":"MCP creates drafts and dry plans only; live run requires owner-side CLI approval and route checks.",
            "providers":[{"id":k,"installed":bool(v.get("executable")),"version":v.get("version")} for k,v in routes.items()]}

@SERVER.tool()
def quota_snapshot() -> dict:
    """Read cached sanitized provider model/limit metadata, marked with freshness."""
    routes,catalog,scopes=_inputs()
    return {"routes":cli._public_catalog(catalog,routes,cli._receipts()),"model_requests":0,
            "note":"Cached official metadata only; no live provider call or inference."}

@SERVER.tool()
def plan_job(workspace_alias: str, prompt_file: str, provider: str, model: str, effort: str, mode: str, job_id: str) -> dict:
    """Plan a task from a relative prompt file inside an explicitly enrolled workspace. Does not launch anything."""
    try:
        routes,catalog,scopes=_inputs()
        root,row=_workspace(workspace_alias,scopes)
        if provider not in row.get("providers",[]) or mode not in row.get("modes",[]):
            raise ValueError("provider or mode outside workspace scope")
        if type(job_id) is not str or not SAFE_ID.fullmatch(job_id):
            raise ValueError("invalid job ID")
        rel=Path(prompt_file)
        if rel.parts != (".multibrain-drafts",job_id+".txt"):
            raise ValueError("only the exact approved draft file for this job is readable")
        if rel.is_absolute() or any(v in (".","..") for v in rel.parts):
            raise ValueError("relative file within scope required")
        p=cli.local_path(str(root/rel))
        if root not in p.parents:
            raise ValueError("prompt outside scope")
        plan=cli.make_plan(provider,routes.get(provider,{}),catalog,model,effort,mode,
              str(root),str(p),job_id,"current",str(ROOT/"state"/"results"))
        result=cli.public_plan(plan);result.pop("workspace",None);result["workspace_alias"]=workspace_alias
        return result
    except (ValueError,OSError,KeyError,TypeError) as e:
        return {"state":"blocked","reason":str(e),"dispatch":False}

@SERVER.tool()
def draft_job(workspace_alias: str, job_id: str, prompt: str) -> dict:
    """Create one private prompt draft in an owner-enrolled workspace. Never runs an agent."""
    try:
        routes,catalog,scopes=_inputs()
        root,row=_workspace(workspace_alias,scopes)
        if row.get("allow_draft") is not True:
            raise ValueError("draft permission not granted")
        if type(job_id) is not str or not SAFE_ID.fullmatch(job_id):
            raise ValueError("invalid job ID")
        if type(prompt) is not str or not prompt.strip() or "\0" in prompt:
            raise ValueError("invalid prompt")
        data=prompt.encode("utf-8")
        if len(data)>65536:
            raise ValueError("draft exceeds 64 KiB")
        folder=root/".multibrain-drafts"
        folder=cli.local_path(str(folder),must_exist=False)
        if root not in folder.parents:
            raise ValueError("draft directory outside scope")
        folder.mkdir(exist_ok=True)
        if sum(1 for p in folder.iterdir() if p.is_file())>=32:
            raise ValueError("draft queue full")
        file=folder/(job_id+".txt")
        if file.exists():
            return {"state":"blocked","reason":"draft ID already exists","dispatch":False}
        try:
            with _private_file(file) as f:
                f.write(data)
        except Exception:
            return {"state":"blocked","reason":"private draft creation refused or unavailable","dispatch":False}
        return {"state":"draft","job_id":job_id,"workspace_alias":workspace_alias,
                "prompt_file":str(file.relative_to(root)),"sha256":hashlib.sha256(data).hexdigest(),
                "dispatch":False,"note":"Owner can approve and run this draft from the local CLI."}
    except (ValueError,OSError,TypeError) as e:
        return {"state":"blocked","reason":str(e),"dispatch":False}

@SERVER.tool()
def queue_snapshot(workspace_alias: str, limit: int = 30) -> dict:
    """Read counts and unresolved jobs in one enrolled workspace, without creating a journal."""
    try:
        _,_,scopes=_inputs()
        root,_=_workspace(workspace_alias,scopes)
        return queue_summary(ROOT/"state"/"jobs.sqlite3",limit,workspace=str(root))
    except (ValueError,OSError,KeyError,TypeError):
        return {"state":"blocked","reason":"workspace scope unavailable","dispatch":False}

@SERVER.tool()
def job_status(job_id: str) -> dict:
    """Read the status of an enrolled-workspace job without creating a journal."""
    if type(job_id) is not str or not SAFE_ID.fullmatch(job_id):
        return {"state":"blocked","reason":"invalid job ID","dispatch":False}
    try:
        _,_,scopes=_inputs()
        path=ROOT/"state"/"jobs.sqlite3"
        for alias in scopes.get("workspaces",{}):
            root,_=_workspace(alias,scopes)
            row=read_job_status(path,job_id,workspace=str(root))
            if row.get("state")!="absent":
                return row
        return {"state":"absent","dispatch":False}
    except (ValueError,OSError,KeyError,TypeError):
        return {"state":"blocked","reason":"workspace scope unavailable","dispatch":False}

if __name__=="__main__":
    SERVER.run(transport="stdio")
