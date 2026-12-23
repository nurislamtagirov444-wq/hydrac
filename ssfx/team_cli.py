"""Read-only local SS-FX team planner. Manifest assertions are not authentication.

No network, writes, execution, dispatch, or authority changes. Use a host-verified
snapshot for decisions; a JSON file itself cannot prove a worker is alive.
"""
import argparse
import json
from pathlib import Path
import re

from .task_journal import validate as validate_journal
from .team_policy import plan_assignment, roster_status
from .tool_router import route_tool

MAX_JSON = 1024 * 1024
JOURNAL = Path(__file__).resolve().parent.parent / "coordination" / "task-journal.json"
MANIFEST_FIELDS = set("schema authority active_assignments completed_dependencies expected_base approved_paths candidates trusted_now".split())
ASSIGNMENT_FIELDS = set("owner_task task_id base_sha paths dependencies budget required_capabilities".split())
ROUTE_FIELDS = set("owner_task task_id base_sha worker capability action sensitivity account_alias target_id paths model effort budget_units paid_authorized approved_route_ids prior_outcome require_attestation".split())


def _need(condition):
    if not condition:
        raise ValueError("invalid input")


def _shape(value, fields):
    _need(type(value) is dict and value.keys() == fields)
    return value


def _unique(pairs):
    out = {}
    for key, value in pairs:
        _need(key not in out)
        out[key] = value
    return out


def _load(path):
    with open(path, "rb") as stream:
        raw = stream.read(MAX_JSON + 1)
    _need(len(raw) <= MAX_JSON)
    def reject_constant(_):
        raise ValueError("invalid JSON number")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique,
                      parse_constant=reject_constant)


def _manifest(value):
    m = _shape(value, MANIFEST_FIELDS)
    _need(type(m["schema"]) is int and m["schema"] == 1
          and type(m["authority"]) is dict and len(m["authority"]) <= 17
          and type(m["expected_base"]) is str and re.fullmatch(r"[a-f0-9]{40}", m["expected_base"])
          and type(m["trusted_now"]) is int and m["trusted_now"] >= 0)
    for k in ("active_assignments","completed_dependencies","approved_paths","candidates"):
        _need(type(m[k]) is list and len(m[k]) <= 256)
    return m


def _base(command):
    return {"command":command,"dispatch":False,"authority_granted":False,
            "evidence_basis":"supplied_local_snapshot_not_authenticated"}


def evaluate(command, journal, manifest, request=None):
    """Pure CLI projection; strict schemas, no execution path."""
    out = _base(command)
    m = _manifest(manifest)
    next_number = validate_journal(journal)
    roster = roster_status(m["authority"])
    if command in {"roster","status"}:
        _need(request is None)
        out.update(status="snapshot",planned_slots=[r for r in roster if r["slot"] != "D4"],
                   onboarding=next(r for r in roster if r["slot"] == "D4"))
        if command == "status":
            state = "all_reported" if next_number is None else journal["tasks"][next_number-1]["implementation"]
            out.update(next_unreported=next_number,journal_state=state,
                       reported_tasks=sum(t["reported"] for t in journal["tasks"]),
                       total_tasks=len(journal["tasks"]))
        return out
    _need(command in {"plan","explain"})
    q = _shape(request, {"assignment","route"})
    assignment_request = _shape(q["assignment"], ASSIGNMENT_FIELDS)
    route_request = _shape(q["route"], ROUTE_FIELDS)
    # Reject mismatched intent before invoking either planning stage.
    _need(all(assignment_request[k] == route_request[k] for k in ("owner_task","task_id","base_sha")))
    _need(type(assignment_request["required_capabilities"]) is list
          and route_request["capability"] in assignment_request["required_capabilities"]
          and type(assignment_request["budget"]) is int
          and type(route_request["budget_units"]) is int
          and 0 <= route_request["budget_units"] <= assignment_request["budget"])
    assignment = plan_assignment(assignment_request,journal,authority=m["authority"],
                     active_assignments=m["active_assignments"],completed_dependencies=m["completed_dependencies"],
                     expected_base=m["expected_base"],approved_paths=m["approved_paths"])
    route = None
    if assignment["status"] == "planned":
        _need(route_request["worker"] == assignment["worker"])
        route = route_tool(route_request,m["candidates"],trusted_now=m["trusted_now"],assignment=assignment)
    status = "planned" if route is not None and route["status"] == "planned" else "blocked"
    out.update(status=status,assignment=assignment,route=route)
    if command == "explain":
        out["explanation"] = {
            "assignment":assignment["reason"],
            "route":route["reason"] if route is not None else "assignment_blocked",
            "limits":"Local plan only. Revalidate host authorization, current journal, and route evidence before any external action."}
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command",choices=("roster","status","plan","explain"))
    parser.add_argument("--journal",type=Path,default=JOURNAL,help="Local journal JSON (default: repository journal)")
    parser.add_argument("--manifest",type=Path,required=True,help="Local capability snapshot JSON")
    parser.add_argument("--request",type=Path,help="Local assignment and route request JSON")
    args = parser.parse_args(argv)
    try:
        result = evaluate(args.command,_load(args.journal),_load(args.manifest),
                          _load(args.request) if args.request is not None else None)
        code = 3 if result["status"] == "blocked" else 0
    except (ValueError,TypeError,KeyError,OSError,UnicodeError,RecursionError,StopIteration):
        # No raw file contents, paths or exceptions in output.
        result = {**_base(args.command),"status":"invalid","reason":"invalid_or_unreadable_input"}
        code = 2
    print(json.dumps(result,ensure_ascii=False,allow_nan=False,sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
