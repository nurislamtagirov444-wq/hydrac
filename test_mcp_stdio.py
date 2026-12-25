"""Real local MCP initialize/list/call smoke; no provider dispatch."""
import asyncio, json, os, sys, tempfile, uuid
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
ROOT=Path(__file__).resolve().parent
async def main():
    job="qa-mcp-"+uuid.uuid4().hex[:12]
    draft_path=None
    async with stdio_client(StdioServerParameters(command=sys.executable,args=["-B",str(ROOT/"mcp_server.py")],cwd=str(ROOT))) as (read,write):
        async with ClientSession(read,write) as session:
            await session.initialize()
            tools=(await session.list_tools()).tools
            names={t.name for t in tools}
            assert names=={"capabilities","quota_snapshot","plan_job","draft_job","job_status","queue_snapshot"},names
            print("PASS actual MCP initialize & 6 tool listing")
            async def call(name,args={}):
                r=await session.call_tool(name,args)
                assert not r.isError
                return json.loads(r.content[0].text)
            caps=await call("capabilities")
            assert caps["tools_can_dispatch"] is False and caps["owner_approval_source_verified"] is False
            quota=await call("quota_snapshot")
            assert quota["model_requests"]==0
            deny=await call("draft_job",{"workspace_alias":"no-grant","job_id":job,"prompt":"test"})
            assert deny["state"]=="blocked"
            draft=await call("draft_job",{"workspace_alias":"demo","job_id":job,"prompt":"Test-only plan. No model request."})
            assert draft["state"]=="draft" and draft["dispatch"] is False
            scopes=json.loads((ROOT/"mcp_scopes.json").read_text(encoding="utf-8"))
            draft_path=Path(scopes["workspaces"]["demo"]["path"])/draft["prompt_file"]
            assert draft_path.is_file()
            duplicate=await call("draft_job",{"workspace_alias":"demo","job_id":job,"prompt":"repeat"})
            assert duplicate["state"]=="blocked"
            invalid=await call("plan_job",{"workspace_alias":"demo","prompt_file":"../x","provider":"codex","model":"gpt-6.2-astra","effort":"ultra","mode":"read-only","job_id":job})
            assert invalid["state"]=="blocked"
            unapproved=await call("plan_job",{"workspace_alias":"demo","prompt_file":"prompt.txt","provider":"codex","model":"gpt-6.2-astra","effort":"ultra","mode":"read-only","job_id":job})
            assert unapproved["state"]=="blocked" and "exact approved draft" in unapproved["reason"]
            plan=await call("plan_job",{"workspace_alias":"demo","prompt_file":draft["prompt_file"],"provider":"codex","model":"gpt-6.2-astra","effort":"ultra","mode":"read-only","job_id":job})
            assert plan["dispatch"] is False
            if os.name=="nt":
                assert plan.get("job_id")==job and plan.get("requested_model")=="gpt-6.2-astra" and plan.get("requested_effort")=="ultra" and plan.get("workspace_alias")=="demo", plan
                assert plan.get("state")!="blocked", plan
            else:
                assert plan.get("state")=="blocked" and "Windows executable path" in plan.get("reason",""), plan
            assert "argv" not in plan and "stdin_text" not in plan and "workspace" not in plan, plan
            denied_queue=await call("queue_snapshot",{"workspace_alias":"no-grant"})
            assert denied_queue["state"]=="blocked"
            snap=await call("queue_snapshot",{"workspace_alias":"demo"})
            assert snap["state"] in ("ok","absent") and snap["dispatch"] is False, snap
            assert "workspace" not in snap
            status=await call("job_status",{"job_id":job})
            assert status["state"]=="absent"
            print("PASS tool access scope, draft, duplicate, traversal, dry plan, no job dispatch")
    if draft_path and draft_path.name==job+".txt" and draft_path.is_file():
        draft_path.unlink()
    print("MCP integration exit0; no provider inference")
if __name__=="__main__":asyncio.run(main())
