"""СС: offline reducer for a GitHub ledger. No network, subprocess or persistence.

The adapter must bind an authenticated source to a configured principal, order events
by immutable ledger sequence (never client time), and supply independent CI receipts.
Body fields, URLs and labels are not credentials. A shared login is one principal.
"""
import json
import re
from collections import Counter

ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}\Z")
TASK = re.compile(r"#?[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}\Z")
SHA = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})\Z")
SEG = re.compile(r"[A-Za-z0-9_.-]{1,100}\Z")
FIELDS = frozenset("protocol event_id from team to task kind status evidence base_sha".split())
KINDS = {"assign":"assigned", "ack":"acknowledged", "start":"running", "progress":"running",
         "block":"blocked", "submit":"review", "verify":"verified", "reject":"blocked",
         "cancel":"cancelled"}
RESERVED = {"CON", "PRN", "AUX", "NUL"} | {n+str(i) for n in ("COM","LPT") for i in range(1,10)}


class InvalidEvent(ValueError):
    """Invalid or unauthorized ledger transition; no state was changed."""


def need(ok, msg):
    if not ok:
        raise InvalidEvent(msg)


def parse_event(raw):
    """Decode bounded JSON; reject duplicate fields instead of silently overriding."""
    need(isinstance(raw, (bytes,str)), "expected UTF-8 JSON")
    try:
        data = raw.encode("utf-8") if isinstance(raw, str) else raw
        need(len(data) <= 8192, "event too large")
        def unique(pairs):
            obj = {}
            for key, value in pairs:
                need(key not in obj, "duplicate JSON key")
                obj[key] = value
            return obj
        return json.loads(data.decode("utf-8"), object_pairs_hook=unique)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as err:
        raise InvalidEvent("invalid JSON") from err


def path_ok(path):
    if not isinstance(path, str) or not path or len(path) > 240:
        return False
    return all(SEG.fullmatch(s) and s not in (".","..") and not s.endswith(".")
               and s.lower() != ".git" and s.split(".",1)[0].upper() not in RESERVED
               for s in path.split("/"))


def within(path, root):
    return path == root or path.startswith(root + "/")


class Ledger:
    """roster: {trusted_source: (sender_id, team_id, role)}; roles are distinct.
    assign.to is a team; operational events target the coordinator; verify/reject
    return to the owning team. Coordinator cancel ends local ownership, not a remote job.
    note can go to other teams without changing state.
    paths are repo-relative, case-sensitive POSIX paths/prefixes with no wildcards.
    apply returns True for an accepted new event, False for a byte-semantically
    identical replay from the same source. The adapter persists accepted events.
    """
    def __init__(self, roster, repository, max_events=10000):
        need(re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository), "bad repository")
        self.roster = dict(roster)
        senders, coord, teams = set(), [], set()
        for source, principal in self.roster.items():
            sender, team, role = principal
            need(isinstance(source,str) and source and ID.fullmatch(sender) and ID.fullmatch(team)
                 and sender not in senders and role in {"coordinator","lead","worker","verifier"}, "bad roster")
            senders.add(sender)
            if role == "coordinator":
                coord.append(sender)
            if role in {"lead","worker"}:
                teams.add(team)
        need(len(coord)==1 and coord[0] not in teams and 0 < max_events <= 100000, "bad coordinator/capacity")
        self.coordinator, self.teams = coord[0], teams
        self.max_events = max_events
        self.seen, self.tasks = {}, {}
        self.ref = re.compile(r"https://github\.com/" + re.escape(repository) +
                              r"/(?:pull/[1-9][0-9]*|issues/[1-9][0-9]*|commit/(?:[a-f0-9]{40}|[a-f0-9]{64})|actions/runs/[1-9][0-9]*(?:/job/[1-9][0-9]*)?)\Z")

    def apply(self, source, event, *, checked_ci=()):
        """checked_ci contains (task_id, base_sha, candidate_sha, CI_URL) receipts independently
        verified for the assigned PR head, its expected base and successful checks.
        User-provided strings alone must never be passed as checked_ci.
        """
        need(isinstance(event,dict) and FIELDS <= event.keys() <= FIELDS|{"message","paths"}, "schema")
        for key in FIELDS - {"evidence"}:
            need(type(event[key]) is str and len(event[key])<=80, "invalid field " + key)
        e = event
        need(e["protocol"]=="ssfx/1" and ID.fullmatch(e["event_id"]) and TASK.fullmatch(e["task"])
             and SHA.fullmatch(e["base_sha"]), "protocol/id/base")
        need(source in self.roster, "untrusted source")
        sender, team, role = self.roster[source]
        need((sender,team)==(e["from"],e["team"]), "sender mismatch")
        paths, evidence, msg = e.get("paths",[]), e["evidence"], e.get("message","")
        need(type(paths) is list and len(paths)<=16 and all(path_ok(p) for p in paths)
             and len(set(paths))==len(paths), "invalid paths")
        need(type(evidence) is list and len(evidence)<=8
             and all(type(r) is str and len(r)<=300 and self.ref.fullmatch(r) for r in evidence), "invalid evidence")
        need(type(msg) is str and len(msg)<=1000 and not any((ord(c)<32 and c not in "\n\t") or ord(c)==127 for c in msg), "invalid message")
        try:
            canonical=json.dumps(e,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode("utf-8")
        except (ValueError,TypeError,UnicodeError) as err:
            raise InvalidEvent("invalid event encoding") from err
        need(len(canonical)<=8192,"event too large")
        event_id, task, k, status, to = (e[x] for x in ("event_id","task","kind","status","to"))
        prior=self.seen.get(event_id)
        if prior is not None:
            need(prior==(source,canonical), "event ID collision")
            return False
        need(len(self.seen)<self.max_events,"ledger capacity")
        need(k=="note" or (k in KINDS and status==KINDS[k]),"kind/status mismatch")
        t=self.tasks.get(task)
        if k=="assign":
            need(role=="coordinator" and to in self.teams and t is None and paths, "invalid assignment")
            for old in self.tasks.values():
                if old["status"] not in {"verified","cancelled"}:
                    # Windows worktrees also need case-folded collision protection.
                    need(not any(within(p.lower(),q.lower()) or within(q.lower(),p.lower())
                                 for p in paths for q in old["paths"]), "path owned by an active task")
            self.tasks[task]={"team":to,"base_sha":e["base_sha"],"paths":tuple(paths),
                              "status":status,"started":set(),"evidence":(),"candidate_sha":None}
        else:
            need(t is not None and t["base_sha"]==e["base_sha"],"unknown task or stale base")
            need(all(any(within(p,q) for q in t["paths"]) for p in paths), "path not assigned")
            state=t["status"]
            if k=="cancel":
                # Cancelling releases path ownership, not a provider process or external effects.
                need(role=="coordinator" and to==t["team"] and state not in {"verified","cancelled"}
                     and not paths, "only the coordinator may cancel an active whole task")
                t["status"]=status
                t["evidence"]=tuple(evidence)
            elif k=="note":
                need(status==state and msg.strip() and (to in self.teams or to==self.coordinator)
                     and (role=="coordinator" or team==t["team"] or to==t["team"]), "invalid note")
            elif k in {"verify","reject"}:
                need(role=="verifier" and team!=t["team"] and state=="review" and to==t["team"], "independent verifier required")
                need(bool(evidence), "verifier evidence required")
                if k=="verify":
                    need(any("/actions/runs/" in r and (task,e["base_sha"],t["candidate_sha"],r) in checked_ci for r in evidence),
                         "independent successful CI receipt required")
                t["status"]=status
                t["evidence"]=tuple(evidence)
            else:
                need(role in {"lead","worker"} and t["team"]==team and to==self.coordinator, "not task team/coordinator target")
                allowed={"ack":{"assigned"}, "start":{"assigned","acknowledged","blocked","running"},
                         "progress":{"running"},"block":{"assigned","acknowledged","running"},"submit":{"running"}}
                need(state in allowed.get(k,set()), "invalid transition")
                if k in {"ack","block","submit"}:
                    need(role=="lead","team lead required")
                if k=="submit":
                    candidate=[r.rsplit("/",1)[1] for r in evidence if "/commit/" in r]
                    need(sum("/pull/" in r for r in evidence)==1 and len(candidate)==1 and bool(paths),"submission needs one PR, one head commit and changed paths")
                    t["candidate_sha"]=candidate[0]
                if k=="start":
                    t["started"].add(sender)
                if k=="progress":
                    need(sender in t["started"],"sender has not started")
                t["status"]=status
                t["evidence"]=tuple(evidence)
        self.seen[event_id]=(source,canonical)
        return True

    def summary(self):
        started=set().union(*(t["started"] for t in self.tasks.values()))
        return {"tasks":len(self.tasks),"accepted_events":len(self.seen),
                "states":dict(sorted(Counter(t["status"] for t in self.tasks.values()).items())),
                "workers_reported_started":len(started),
                "ci_verified_tasks":sum(t["status"]=="verified" for t in self.tasks.values())}
