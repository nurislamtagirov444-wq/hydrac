"""Pure structural quality gates; records are assertions, not external attestation."""
import hashlib
import json
import re
import unicodedata
from datetime import datetime

_MAX_LIST = 256
_MAX_TEXT = 4096
_EXTRA = {"game": {"install", "visual", "performance"}, "app": {"install", "visual"},
          "site": {"visual", "performance"}, "cli": set(), "orchestration": {"protocol"}}
_CORE = {"build", "functional", "recovery", "security"}
_KINDS = _CORE.union(*_EXTRA.values())
_SEVERITIES = {"P0", "P1", "P2", "P3"}
_PLAN = "schema id revision baseline kind target goal non_goals constraints assumptions alternatives decision coordinator reviewer budget criteria tasks"
_TASK = "id owner depends_on paths criteria budget"
_REVIEW = "plan_digest reviewer result ref findings"
_RELEASE = "plan_digest source_sha artifact_sha256 target artifact_name artifact_bytes build_id toolchain producer verifier review_ref critical_change prototype_ref defects evidence flows"
_COMMON = "source_sha artifact_sha256 target mode status observer at_utc run_id ref"


def _record(value, fields):
    return type(value) is dict and all(type(k) is str for k in value) and value.keys() == set(fields.split())


def _text(value):
    return (type(value) is str and 0 < len(value) <= _MAX_TEXT
            and bool(value.strip()) and not any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in value))


def _int(value):
    return type(value) is int and 0 < value <= 2**53 - 1


def _list(value):
    return type(value) is list and len(value) <= _MAX_LIST


def _texts(value, minimum=0):
    return _list(value) and len(value) >= minimum and all(_text(v) for v in value)


def _hash(value, length):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{%d}" % length, value) is not None


def _key(value):
    return unicodedata.normalize("NFKC", value).strip().casefold()


def _unique(values):
    return len({_key(v) for v in values}) == len(values)


def _path(value):
    if not _text(value):
        return None
    parts = unicodedata.normalize("NFKC", value).replace("\\", "/").split("/")
    if any(not p or p in {".", ".."} or p != p.strip() or p.endswith(".")
           or re.search(r'[<>:"|?*]', p)
           or p.split(".")[0].casefold() in {"con", "prn", "aux", "nul", *("com%d" % i for i in range(1, 10)), *("lpt%d" % i for i in range(1, 10))}
           for p in parts):
        return None
    return tuple(p.casefold() for p in parts)


def _json_safe(value):
    """Bound canonical inputs before traversal; reject subclasses, cycles and floats."""
    todo = [(value, 0)]
    count = 0
    while todo:
        node, depth = todo.pop()
        count += 1
        if count > 32768 or depth > 16:
            return False
        t = type(node)
        if t is dict:
            if len(node) > _MAX_LIST or not all(_text(k) for k in node):
                return False
            todo.extend((v, depth + 1) for v in node.values())
        elif t is list:
            if not _list(node):
                return False
            todo.extend((v, depth + 1) for v in node)
        elif t is str:
            if len(node) > _MAX_TEXT or any(0xD800 <= ord(c) <= 0xDFFF for c in node):
                return False
        elif t is int:
            if abs(node) > 2**53 - 1:
                return False
        elif t is not bool and node is not None:
            return False
    return True


def plan_digest(plan):
    """Hash a bounded JSON value in canonical key order; invalid input returns None."""
    if not _json_safe(plan):
        return None
    return hashlib.sha256(json.dumps(plan, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def _result(verdict, issues):
    return {"verdict": verdict, "issues": issues}


def _findings(values, defect=False):
    fields = "severity text open" if defect else "severity text"
    return _list(values) and all(_record(v, fields) and _text(v["severity"])
        and v["severity"] in _SEVERITIES and _text(v["text"])
        and (not defect or type(v["open"]) is bool) for v in values)


def _check_plan(plan, review):
    issues = []
    if not _json_safe(plan) or not _record(plan, _PLAN):
        return ["Invalid plan schema"]
    p = plan
    if not all(_text(p[k]) for k in "id kind target goal decision coordinator reviewer".split()):
        return ["Invalid plan text"]
    if (type(p["schema"]) is not int or p["schema"] != 1 or not _int(p["revision"])
            or not _int(p["budget"]) or not _hash(p["baseline"], 40) or p["kind"] not in _EXTRA):
        issues.append("Invalid plan header")
    if not (_texts(p["non_goals"], 1) and _texts(p["constraints"], 1)
            and _texts(p["alternatives"], 2) and _unique(p["alternatives"])
            and p["decision"] in p["alternatives"]):
        issues.append("Invalid alternatives or plan constraints")
    if not _list(p["assumptions"]) or not all(_record(a, "text blocking") and _text(a["text"])
                                     and type(a["blocking"]) is bool for a in p["assumptions"]):
        issues.append("Invalid assumptions")
    elif any(a["blocking"] for a in p["assumptions"]):
        issues.append("Unresolved blocking assumption")

    if (not _list(p["criteria"]) or not p["criteria"] or not all(
        _record(c, "id kind expected") and all(_text(c[k]) for k in ("id", "kind", "expected"))
        and c["kind"] in _KINDS for c in p["criteria"])):
        return issues + ["Invalid criteria"]
    ids = [c["id"] for c in p["criteria"]]
    if not _unique(ids) or not (_CORE | _EXTRA.get(p["kind"], set())) <= {c["kind"] for c in p["criteria"]}:
        issues.append("Duplicate or missing required criteria")
    if (not _list(p["tasks"]) or not p["tasks"] or not all(
            _record(t, _TASK) and _text(t["id"]) and _text(t["owner"]) and _int(t["budget"])
            and _texts(t["depends_on"]) and _unique(t["depends_on"])
            and _texts(t["paths"], 1) and _unique(t["paths"])
            and _texts(t["criteria"], 1) and _unique(t["criteria"]) for t in p["tasks"])):
        return issues + ["Invalid tasks"]
    tasks = p["tasks"]
    owners = {_key(t["owner"]) for t in tasks}
    if not _unique([t["id"] for t in tasks]):
        issues.append("Duplicate task ID")
    if _int(p["budget"]) and sum(t["budget"] for t in tasks) > p["budget"]:
        issues.append("Task budgets exceed plan budget")
    if _key(p["reviewer"]) in owners | {_key(p["coordinator"])}:
        issues.append("Reviewer is not independent")
    covered = {c for t in tasks for c in t["criteria"]}
    if covered != set(ids):
        issues.append("Unknown or uncovered criterion")
    graph = {t["id"]: set(t["depends_on"]) for t in tasks}
    if any(not deps <= graph.keys() for deps in graph.values()):
        issues.append("Unknown task dependency")
    else:
        remaining = set(graph)
        while remaining:
            ready = {t for t in remaining if not graph[t] & remaining}
            if not ready:
                issues.append("Dependency cycle")
                break
            remaining -= ready
    paths = []
    for task in tasks:
        for value in task["paths"]:
            path = _path(value)
            if path is None:
                issues.append("Invalid relative task path")
                continue
            owner = _key(task["owner"])
            if any(owner != other and (path[:len(prior)] == prior or prior[:len(path)] == path)
                   for other, prior in paths):
                issues.append("Overlapping cross-owner task paths")
            paths.append((owner, path))
    if (not _json_safe(review) or not _record(review, _REVIEW)
            or not _hash(review["plan_digest"], 64) or review["plan_digest"] != plan_digest(p)
            or not _text(review["reviewer"]) or review["reviewer"] != p["reviewer"]
            or review["result"] != "PASS" or not _text(review["ref"])
            or not _findings(review["findings"])):
        issues.append("Missing, stale or invalid plan review")
    elif any(f["severity"] in {"P0", "P1"} for f in review["findings"]):
        issues.append("Blocking plan review finding")
    return issues


def assess_plan(plan, review):
    """READY means the submitted plan structure and review meet the contract."""
    try:
        issues = _check_plan(plan, review)
        return _result("BLOCKED" if issues else "READY", issues)
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return _result("BLOCKED", ["Malformed plan or review"])


def _timestamp(value):
    if not _text(value) or re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z", value) is None:
        return False
    try:
        datetime.fromisoformat(value[:-1] + "+00:00")
        return True
    except ValueError:
        return False


def _current_proof(record, release, forbidden, fields):
    return (_record(record, _COMMON + " " + fields)
            and all(_text(record[k]) for k in ("run_id", "ref", "observer"))
            and _key(record["observer"]) not in forbidden
            and _hash(record["source_sha"], 40) and _hash(record["artifact_sha256"], 64)
            and _text(record["target"]) and _timestamp(record["at_utc"])
            and all(record[k] == release[k] for k in ("source_sha", "artifact_sha256", "target"))
            and record["mode"] == "REAL" and record["status"] in ("PASS", "FAIL"))


def _release(plan, review, release):
    gate = assess_plan(plan, review)
    issues = list(gate["issues"])
    if not _json_safe(release) or not _record(release, _RELEASE):
        return _result("PARTIAL", issues + ["Invalid release schema"])
    r = release
    failed = []
    if not _findings(r["defects"], defect=True):
        issues.append("Invalid defects")
    elif any(d["open"] and d["severity"] in {"P0", "P1"} for d in r["defects"]):
        failed.append("Open P0/P1 defect")
    if gate["verdict"] != "READY":
        return _result("FAIL" if failed else "PARTIAL", failed + issues)
    owners = {_key(t["owner"]) for t in plan["tasks"]}
    if not (_hash(r["plan_digest"], 64) and r["plan_digest"] == plan_digest(plan)
            and _hash(r["source_sha"], 40) and _hash(r["artifact_sha256"], 64)
            and r["target"] == plan["target"] and r["review_ref"] == review["ref"]):
        issues.append("Release binding mismatch")
    if not (all(_text(r[k]) for k in ("artifact_name", "build_id", "toolchain", "producer", "verifier"))
            and _int(r["artifact_bytes"]) and type(r["critical_change"]) is bool):
        issues.append("Invalid release metadata")
    if (_text(r["producer"]) and _text(r["verifier"])
            and _key(r["verifier"]) not in owners | {_key(r["producer"]), _key(plan["coordinator"])}):
        forbidden = owners | {_key(r["producer"]), _key(plan["coordinator"])}
    else:
        issues.append("Verifier is not independent")
        forbidden = owners | {_key(plan["coordinator"])}
    criteria = {c["id"]: c for c in plan["criteria"]}
    if any(c["kind"] == "visual" for c in criteria.values()) and not _text(r["prototype_ref"]):
        issues.append("Visual prototype reference missing")
    passed = set()
    proof_runs, proof_refs = set(), set()
    if not _list(r["evidence"]):
        issues.append("Invalid criterion evidence")
    else:
        for record in r["evidence"]:
            if (not _current_proof(record, r, forbidden, "criterion_id expected actual")
                    or not _text(record["criterion_id"]) or record["criterion_id"] not in criteria
                    or not _text(record["expected"]) or not _text(record["actual"])):
                issues.append("Incomplete or non-current criterion evidence")
                continue
            cid = record["criterion_id"]
            if record["expected"] != criteria[cid]["expected"]:
                issues.append("Evidence expectation mismatch")
                continue
            if record["status"] == "FAIL":
                failed.append("Failed real criterion: " + cid)
                continue
            run, ref = _key(record["run_id"]), _key(record["ref"])
            if run in proof_runs or ref in proof_refs:
                issues.append("Duplicate criterion proof")
                continue
            proof_runs.add(run)
            proof_refs.add(ref)
            passed.add(cid)
    if passed != criteria.keys():
        issues.append("Missing real criterion evidence")
    scenarios, runs, refs = set(), set(), set()
    if not _list(r["flows"]):
        issues.append("Invalid real-use flows")
    else:
        for flow in r["flows"]:
            if not _current_proof(flow, r, forbidden, "scenario") or not _text(flow["scenario"]):
                issues.append("Incomplete or non-current flow")
                continue
            if flow["status"] == "FAIL":
                failed.append("Failed real-use flow")
                continue
            scenario, run, ref = map(_key, (flow["scenario"], flow["run_id"], flow["ref"]))
            if scenario in scenarios or run in runs or ref in refs or run in proof_runs or ref in proof_refs:
                issues.append("Duplicate real-use flow")
                continue
            scenarios.add(scenario)
            runs.add(run)
            refs.add(ref)
    if len(scenarios) < (3 if r["critical_change"] is True else 2):
        issues.append("Insufficient independent real-use flows")
    return _result("FAIL" if failed else "PARTIAL" if issues else "PASS", failed + issues)


def assess_release(plan, review, release):
    """PASS is a structural verdict, not a verification of external proof contents."""
    try:
        return _release(plan, review, release)
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return _result("PARTIAL", ["Malformed release record"])
