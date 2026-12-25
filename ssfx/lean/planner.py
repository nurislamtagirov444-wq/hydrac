"""Produce a local proposal, not a reservation or dispatch.

assigned_points is historic useful work; capacity_points is the amount currently
offered for a new task. Neither is provider quota. All inputs are snapshots.
"""
import re
from collections import deque

_DOTS = ("D1", "D2", "D3", "D4")
_WEIGHTS = dict(zip(_DOTS, (20, 40, 20, 20)))
_LOCKED = ("claimed", "delivered", "blocked", "unknown")
_DONE = ("closed", "verified")
_TASK_STATES = ("queued",) + _LOCKED + _DONE
_WORK_STATES = ("available", "busy", "unknown", "limited", "blocked")
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", re.ASCII)
_PART = re.compile(r"[A-Za-z0-9_.-]+", re.ASCII)
_DEVICE = re.compile(r"(?:CON|AUX|NUL|PRN|COM[1-9]|LPT[1-9])", re.I | re.ASCII)


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _fields(row, names):
    _require(type(row) is dict and row.keys() == set(names.split()), "invalid object fields")


def _int(value, minimum, maximum):
    _require(type(value) is int and minimum <= value <= maximum, "invalid integer")


def _text(value, options):
    _require(type(value) is str and value in options, "unknown enum value")


def _list(value):
    _require(type(value) is list, "expected list")
    return value


def _identifier(value):
    _require(type(value) is str and _ID.fullmatch(value), "invalid task ID")


def _scope(value):
    _require(type(value) is str and 0 < len(value) <= 240, "invalid path")
    bits = value.split("/")
    for p in bits:
        _require(_PART.fullmatch(p) and p not in (".", "..") and not p.endswith(".")
                 and not _DEVICE.fullmatch(p.split(".",1)[0]), "invalid path component")
    return tuple(p.lower() for p in bits)


class _Scopes:
    """Segment trie. A prefix is a directory boundary, not a string prefix."""
    def __init__(self):
        self.root = {}

    def conflicts(self, bits):
        node = self.root
        for bit in bits:
            if None in node:
                return True
            if bit not in node:
                return False
            node = node[bit]
        return bool(node)

    def lock(self, bits):
        node = self.root
        for bit in bits:
            node = node.setdefault(bit,{})
        node[None] = True


def _validate(snapshot):
    _fields(snapshot, "schema source_sha max_parallel workers tasks")
    _text(snapshot["schema"], ("ssfx.lean.plan.v1",))
    sha = snapshot["source_sha"]
    _require(type(sha) is str and re.fullmatch(r"[a-f0-9]{40}", sha), "invalid source_sha")
    _int(snapshot["max_parallel"],1,4)
    workers = {}
    for w in _list(snapshot["workers"]):
        _fields(w, "dot status observed assigned_points capacity_points")
        d = w["dot"]
        _text(d, _DOTS)
        _require(d not in workers, "duplicate worker")
        _text(w["status"],_WORK_STATES)
        _require(type(w["observed"]) is bool, "invalid observed")
        _int(w["assigned_points"],0,1_000_000)
        _int(w["capacity_points"],0,1_000_000)
        workers[d] = w
    _require(set(workers)==set(_DOTS), "expected exactly D1-D4")

    tasks, scopes = {}, {}
    for t in _list(snapshot["tasks"]):
        _fields(t, "id status owner allowed_dots privacy paths depends points")
        i=t["id"]
        _identifier(i)
        _require(i not in tasks, "duplicate task")
        _text(t["status"],_TASK_STATES)
        _text(t["privacy"],("private","public"))
        if t["owner"] is not None:
            _text(t["owner"],_DOTS)
        for key, check in (("allowed_dots",lambda d: _text(d,_DOTS)), ("depends",_identifier)):
            seen=set()
            for item in _list(t[key]):
                check(item)
                _require(item not in seen, "duplicate list entry")
                seen.add(item)
        _int(t["points"],1,100)
        row_scopes = tuple(_scope(p) for p in _list(t["paths"]))
        _require(row_scopes, "empty path scope")
        local = _Scopes()
        for bits in row_scopes:
            _require(not local.conflicts(bits),"overlapping paths in task")
            local.lock(bits)
        tasks[i],scopes[i]=t,row_scopes

    indegree, after = {}, {i:[] for i in tasks}
    for i, t in tasks.items():
        indegree[i]=len(t["depends"])
        for dep in t["depends"]:
            _require(dep in tasks,"unknown dependency")
            after[dep].append(i)
    ready = deque(i for i in tasks if not indegree[i])
    visited = 0
    while ready:
        i=ready.popleft()
        visited+=1
        for j in after[i]:
            indegree[j]-=1
            if not indegree[j]:
                ready.append(j)
    _require(visited==len(tasks),"dependency cycle")
    return workers,tasks,scopes


def plan(snapshot:dict)->dict:
    workers,tasks,scopes = _validate(snapshot)
    reserved=set()
    locks=_Scopes()
    active=0
    for i,t in tasks.items():
        if t["status"] in _LOCKED:
            active+=1
            if t["owner"] is not None:
                reserved.add(t["owner"])
            for p in scopes[i]:
                locks.lock(p)
    # A busy worker with no corresponding task must not manufacture a free slot.
    unmatched_busy=sum(1 for d in _DOTS if d not in reserved and workers[d]["status"]=="busy")
    slots=snapshot["max_parallel"]-active-unmatched_busy

    proposals,holds=[],[]
    def hold(i,reason):
        holds.append({"id":i,"reason":reason})

    for i in sorted(tasks, key=lambda x:(tasks[x]["owner"] is None, x)):
        t=tasks[i]
        if t["status"]!="queued":
            if t["status"] in ("unknown","blocked"):
                hold(i,"already_"+t["status"])
            continue
        if any(tasks[dep]["status"] not in _DONE for dep in t["depends"]):
            hold(i,"dependency_unfinished")
            continue
        if any(locks.conflicts(p) for p in scopes[i]):
            hold(i,"path_reserved")
            continue
        if slots<=0:
            hold(i,"parallel_limit")
            continue
        best=None
        for d in _DOTS:
            w=workers[d]
            if ((t["owner"] is not None and d!=t["owner"]) or
                (t["privacy"]=="private" and d!="D1") or d not in t["allowed_dots"] or
                d in reserved or not w["observed"] or w["status"]!="available" or
                w["capacity_points"] < t["points"]):
                continue
            if (best is None or
                w["assigned_points"]*_WEIGHTS[best] < workers[best]["assigned_points"]*_WEIGHTS[d]):
                best=d
        if best is None:
            hold(i,"owner_unavailable" if t["owner"] else "no_eligible_worker")
            continue
        proposals.append({"id":i,"dot":best,"paths":list(t["paths"]),"points":t["points"]})
        reserved.add(best)
        for p in scopes[i]:
            locks.lock(p)
        slots-=1
    return {"schema":"ssfx.lean.advice.v1","source_sha":snapshot["source_sha"],
            "advisory_only":True,"dispatch":False,"proposals":proposals,"holds":holds,
            "active":active,"closed":sum(t["status"]=="closed" for t in tasks.values()),
            "weights":dict(_WEIGHTS)}
