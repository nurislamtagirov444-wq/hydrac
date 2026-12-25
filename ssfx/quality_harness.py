"""Pure structural quality gates; records are assertions, not external attestation."""
import hashlib
import json
import re
import unicodedata
from datetime import datetime
from .coordination import portable_repo_path, text_is_safe, within

_MAX_LIST = 256
_MAX_TEXT = 4096
_EXTRA = {"game": {"install", "visual", "performance"}, "app": {"install", "visual"},
          "site": {"visual", "performance"}, "cli": set(), "orchestration": {"protocol"}}
_CORE = {"build", "functional", "recovery", "security"}
_KINDS = _CORE.union(*_EXTRA.values())
_SEVERITIES = {"P0", "P1", "P2", "P3"}
_PLAN = "schema id revision baseline kind target goal non_goals constraints assumptions alternatives decision coordinator reviewer budget minimum_real_flows artifact_min_bytes criteria tasks"
_TASK = "id owner depends_on paths criteria budget"
_REVIEW = "plan_digest reviewer result ref findings at_utc"
_RELEASE = "plan_digest source_sha artifact_sha256 target artifact_name artifact_bytes build_id toolchain producer verifier release_review critical_change prototype defects evidence flows"
_COMMON = "plan_digest source_sha artifact_sha256 target mode status observer at_utc execution_id ref"
_PROOF = {"build":"build_log", "install":"installation_log", "visual":"render", "performance":"metric", "functional":"execution_log", "recovery":"execution_log", "security":"security_report", "protocol":"protocol_trace"}


def _record(value, fields):
    return type(value) is dict and all(type(k) is str for k in value) and value.keys() == set(fields.split())


def _text(value):
    return (type(value) is str and 0 < len(value) <= _MAX_TEXT
            and bool(value.strip()) and text_is_safe(value) and not any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in value))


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
    path = unicodedata.normalize("NFKC", value).casefold()
    if not portable_repo_path(value) or not portable_repo_path(path):
        return None
    return path


def _scalar(value):
    return _text(value) or type(value) is bool or (type(value) is int and abs(value) <= 2**53 - 1)


def _predicate(value):
    if not _record(value, "op value") or not _text(value["op"]):
        return False
    op, target = value["op"], value["value"]
    return (op == "eq" and _scalar(target)
            or op in ("gte", "lte") and type(target) is int and _scalar(target)
            or op == "reviewed" and target is True)


def _matches(predicate, observed):
    target, op = predicate["value"], predicate["op"]
    if type(observed) is not type(target):
        return False
    if op in ("eq", "reviewed"):
        return observed == target
    return observed >= target if op == "gte" else observed <= target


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
            or not _int(p["budget"]) or not _int(p["artifact_min_bytes"])
            or not _int(p["minimum_real_flows"]) or not 2 <= p["minimum_real_flows"] <= _MAX_LIST or not _hash(p["baseline"], 40) or p["kind"] not in _EXTRA):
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
        _record(c, "id kind expected predicate") and all(_text(c[k]) for k in ("id", "kind", "expected"))
        and c["kind"] in _KINDS and _predicate(c["predicate"]) for c in p["criteria"])):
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
    if sum(len(t["paths"]) for t in tasks) > 512:
        return issues + ["Too many task paths"]
    paths = []
    for task in tasks:
        for value in task["paths"]:
            path = _path(value)
            if path is None:
                issues.append("Invalid relative task path")
                continue
            owner = _key(task["owner"])
            if any(owner != other and (within(path, prior) or within(prior, path))
                   for other, prior in paths):
                issues.append("Overlapping cross-owner task paths")
            paths.append((owner, path))
    if (not _json_safe(review) or not _record(review, _REVIEW)
            or not _hash(review["plan_digest"], 64) or review["plan_digest"] != plan_digest(p)
            or not _text(review["reviewer"]) or review["reviewer"] != p["reviewer"]
            or review["result"] != "PASS" or not _text(review["ref"]) or not _timestamp(review["at_utc"])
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


def _moment(value):
    return datetime.fromisoformat(value[:-1] + "+00:00") if _timestamp(value) else None


def _current_proof(record, release, fields, prototype=False):
    return (_record(record, _COMMON + " " + fields)
            and _json_safe(record)
            and all(_text(record[k]) for k in ("execution_id", "ref", "observer"))
            and _hash(record["plan_digest"], 64)
            and _hash(record["source_sha"], 40) and _hash(record["artifact_sha256"], 64)
            and _text(record["target"]) and _timestamp(record["at_utc"])
            and all(record[k] == release[k] for k in (("plan_digest", "target") if prototype else ("plan_digest", "source_sha", "artifact_sha256", "target")))
            and record["mode"] == "REAL" and record["status"] in ("PASS", "FAIL"))


def _release(plan, review, release):
    gate = assess_plan(plan, review)
    issues = list(gate["issues"])
    if (type(release) is not dict or len(release) > _MAX_LIST
            or not all(type(k) is str for k in release)):
        return _result("PARTIAL", issues + ["Invalid release schema"])
    r = release
    if not _record(r, _RELEASE):
        # An invalid envelope cannot pass, but exact binding may still establish a failure.
        issues.append("Invalid release schema")
        r = {k: release.get(k) for k in _RELEASE.split()}
    failed = []
    # Establish exact current binding separately from review readiness.
    if (not _json_safe(plan) or not _record(plan, _PLAN) or not _text(plan["target"])
            or not _hash(r["plan_digest"], 64) or r["plan_digest"] != plan_digest(plan)
            or not _hash(r["source_sha"], 40) or not _hash(r["artifact_sha256"], 64)
            or not _text(r["target"]) or r["target"] != plan["target"]):
        return _result("PARTIAL", issues + ["Release binding mismatch"])
    if not _list(r["defects"]):
        issues.append("Invalid defects")
    else:
        for defect in r["defects"]:
            if not _findings([defect], defect=True):
                issues.append("Invalid defect")
            elif defect["open"] and defect["severity"] in {"P0", "P1"}:
                failed.append("Open P0/P1 defect")
    if _int(r["artifact_bytes"]) and _int(plan["artifact_min_bytes"]) and r["artifact_bytes"] < plan["artifact_min_bytes"]:
        failed.append("Artifact below frozen minimum")
    if not (all(_text(r[k]) for k in ("artifact_name", "build_id", "toolchain", "producer", "verifier"))
            and _int(r["artifact_bytes"]) and type(r["critical_change"]) is bool):
        issues.append("Invalid release metadata")
    owners = {_key(t["owner"]) for t in plan["tasks"] if _record(t, _TASK) and _text(t["owner"])} if _list(plan["tasks"]) else set()
    forbidden = owners | {_key(plan["coordinator"])} if _text(plan["coordinator"]) else owners
    if _text(r["producer"]):
        forbidden.add(_key(r["producer"]))
    if not _text(r["verifier"]) or _key(r["verifier"]) in forbidden:
        issues.append("Verifier is not independent")

    review_time = _moment(review["at_utc"]) if _record(review, _REVIEW) else None
    reserved_refs = {_key(review["ref"])} if _record(review, _REVIEW) and _text(review["ref"]) else set()
    reserved_exec = set()
    proof_times = []
    final_time = None
    prototype_time = None
    rr = r["release_review"]
    if (not _record(rr, "plan_digest source_sha artifact_sha256 verifier status ref at_utc execution_id")
            or not _json_safe(rr) or not _text(rr["verifier"]) or rr["verifier"] != r["verifier"]
            or _key(rr["verifier"]) in forbidden or not _text(rr["ref"]) or not _text(rr["execution_id"]) or not _timestamp(rr["at_utc"])
            or not all(rr[k] == r[k] for k in ("plan_digest", "source_sha", "artifact_sha256"))
            or not _record(review, _REVIEW) or not _text(review["ref"]) or _key(rr["ref"]) == _key(review["ref"])
            or rr["status"] not in ("PASS", "FAIL")):
        issues.append("Missing or invalid final release review")
    else:
        final_time = _moment(rr["at_utc"])
        reserved_refs.add(_key(rr["ref"]))
        reserved_exec.add(_key(rr["execution_id"]))
        if rr["status"] == "FAIL":
            failed.append("Final release review failed")
    criteria = {c["id"]: c for c in plan["criteria"] if _record(c, "id kind expected predicate")
                and _text(c["id"]) and _text(c["kind"]) and c["kind"] in _PROOF
                and _text(c["expected"]) and _predicate(c["predicate"])} if _list(plan["criteria"]) else {}
    proto = r["prototype"]
    if any(c["kind"] == "visual" for c in criteria.values()):
        if not _current_proof(proto, r, "proof_kind", prototype=True) or proto["proof_kind"] != "render":
            issues.append("Actual visual prototype missing")
        elif proto["status"] == "FAIL":
            failed.append("Real visual prototype failed")
        elif _key(proto["observer"]) in forbidden:
            issues.append("Prototype proof is not independent")
        else:
            prototype_time = _moment(proto["at_utc"])
            ref, execution = _key(proto["ref"]), _key(proto["execution_id"])
            if ref in reserved_refs or execution in reserved_exec:
                issues.append("Prototype reuses reserved proof")
            if review_time is None or prototype_time < review_time:
                issues.append("Prototype predates plan review")
            reserved_refs.add(ref)
            reserved_exec.add(execution)
            proof_times.append(prototype_time)
    elif proto is not None:
        issues.append("Nonvisual release prototype must be null")

    passed = set()
    proof_refs = set()
    if not _list(r["evidence"]):
        issues.append("Invalid criterion evidence")
    else:
        for record in r["evidence"]:
            if (not _current_proof(record, r, "run_id criterion_id expected actual observed proof_kind")
                    or not _text(record["run_id"]) or not _text(record["criterion_id"])
                    or record["criterion_id"] not in criteria or not _text(record["expected"])
                    or not _text(record["actual"]) or not _scalar(record["observed"])):
                issues.append("Incomplete or non-current criterion evidence")
                continue
            cid = record["criterion_id"]
            criterion = criteria[cid]
            if record["expected"] != criterion["expected"] or record["proof_kind"] != _PROOF[criterion["kind"]]:
                issues.append("Evidence expectation or kind mismatch")
                continue
            if record["status"] == "FAIL" or not _matches(criterion["predicate"], record["observed"]):
                failed.append("Failed real criterion: " + cid)
                continue
            if _key(record["observer"]) in forbidden:
                issues.append("Criterion proof is not independent")
                continue
            stamp = _moment(record["at_utc"])
            if review_time is None or stamp < review_time or (prototype_time is not None and stamp <= prototype_time):
                issues.append("Criterion proof has invalid chronology")
                continue
            ref = _key(record["ref"])
            if ref in proof_refs or ref in reserved_refs or _key(record["execution_id"]) in reserved_exec:
                issues.append("Duplicate criterion proof")
                continue
            proof_refs.add(ref)
            proof_times.append(stamp)
            passed.add(cid)
    if passed != criteria.keys():
        issues.append("Missing real criterion evidence")
    scenarios, runs, refs, executions = set(), set(), set(), set()
    if not _list(r["flows"]):
        issues.append("Invalid real-use flows")
    else:
        for flow in r["flows"]:
            if not _current_proof(flow, r, "run_id scenario") or not _text(flow["scenario"]) or not _text(flow["run_id"]):
                issues.append("Incomplete or non-current flow")
                continue
            if flow["status"] == "FAIL":
                failed.append("Failed real-use flow")
                continue
            if _key(flow["observer"]) in forbidden:
                issues.append("Flow proof is not independent")
                continue
            scenario, run, ref, execution = map(_key, (flow["scenario"], flow["run_id"], flow["ref"], flow["execution_id"]))
            stamp = _moment(flow["at_utc"])
            if review_time is None or stamp < review_time or (prototype_time is not None and stamp <= prototype_time):
                issues.append("Flow proof has invalid chronology")
                continue
            if scenario in scenarios or run in runs or ref in refs or execution in executions or ref in proof_refs or ref in reserved_refs or execution in reserved_exec:
                issues.append("Duplicate real-use flow")
                continue
            scenarios.add(scenario)
            runs.add(run)
            refs.add(ref)
            executions.add(execution)
            proof_times.append(stamp)
    if final_time is not None and (review_time is None or final_time < review_time or any(final_time < stamp for stamp in proof_times)):
        issues.append("Final review predates qualifying proof")
    minimum = plan["minimum_real_flows"] if _int(plan["minimum_real_flows"]) else 2
    if len(scenarios) < max(minimum, 3 if r["critical_change"] is True else 2):
        issues.append("Insufficient independent real-use flows")
    return _result("FAIL" if failed else "PARTIAL" if issues else "PASS", failed + issues)


def assess_release(plan, review, release):
    """PASS is a structural verdict, not a verification of external proof contents."""
    try:
        return _release(plan, review, release)
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return _result("PARTIAL", ["Malformed release record"])


def _strict_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate key")
        value[key] = item
    return value


def main():
    """Read one explicitly named JSON document; no writes or network."""
    import argparse
    parser = argparse.ArgumentParser(description="Structural quality gate")
    parser.add_argument("record")
    args = parser.parse_args()
    verdict = _result("PARTIAL", ["Malformed or oversized JSON input"])
    try:
        with open(args.record, "rb") as stream:
            raw = stream.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError("oversized input")
        record = json.loads(raw.decode("utf-8"), object_pairs_hook=_strict_object)
        if _record(record, "plan review release"):
            verdict = assess_release(record["plan"], record["review"], record["release"])
        elif _record(record, "plan review"):
            verdict = assess_plan(record["plan"], record["review"])
    except (OSError, ValueError, UnicodeError, RecursionError):
        pass
    print(json.dumps(verdict, ensure_ascii=True))
    return {"READY": 0, "PASS": 0, "FAIL": 3}.get(verdict["verdict"], 2)


if __name__ == "__main__":
    raise SystemExit(main())
