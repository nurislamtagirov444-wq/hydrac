"""СС: offline reducer for a GitHub ledger. No network, subprocess or persistence.

The adapter must bind an authenticated source to a configured principal, order events
by immutable ledger sequence (never client time), and supply independent CI receipts.
Body fields, URLs and labels are not credentials. A shared login is one principal.
"""
import json
import re
from collections import Counter
from collections.abc import Mapping
from types import MappingProxyType

ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}\Z")
TASK = re.compile(r"#?[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}\Z")
SHA = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})\Z")
SEG = re.compile(r"[A-Za-z0-9_.-]{1,100}\Z")
FIELDS = frozenset("protocol event_id from team to task kind status evidence base_sha".split())
KINDS = {"assign":"assigned", "ack":"acknowledged", "start":"running", "progress":"running",
         "block":"blocked", "submit":"review", "verify":"verified", "reject":"blocked",
         "cancel":"cancelled"}
RESERVED = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    n+i for n in ("COM","LPT") for i in "123456789¹²³"}
_CONCEALED = {0x061c, 0x200b, 0x200e, 0x200f, 0xfeff}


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


def text_is_safe(value, allowed_controls=""):
    """Reject concealed direction/invisible markers and controls in untrusted text."""
    if type(value) is not str:
        return False
    for ch in value:
        n = ord(ch)
        if ch in allowed_controls:
            continue
        if n < 32 or 127 <= n <= 159 or n in _CONCEALED or 0x202a <= n <= 0x202e or 0x2066 <= n <= 0x2069:
            return False
    return True


def portable_repo_path(path, max_length=512):
    """Literal repository-relative path, avoiding Windows device/alias hazards.
    Ordinary Unicode and spaces inside a filename are valid for commit refs.
    Never URL-decode or interpret this as an arbitrary local filesystem path.
    """
    if type(path) is not str or not path or len(path) > max_length or not text_is_safe(path):
        return False
    try:
        path.encode("utf-8")
    except UnicodeError:
        return False
    for s in path.split("/"):
        if (not s or s in (".","..") or s.endswith((".", " ")) or s.lower() == ".git"
                or s.split(".",1)[0].rstrip(" .").upper() in RESERVED
                or any(c in s for c in '\\:?#<>|"*')
                or re.search(r"%(?:2e|2f|5c|25)", s, re.IGNORECASE)):
            return False
    return True


def path_ok(path):
    return portable_repo_path(path, 240) and all(SEG.fullmatch(s) for s in path.split("/"))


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
        need(type(repository) is str and re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository),
             "bad repository")
        need(isinstance(roster, Mapping) and 1 <= len(roster) <= 256, "bad roster")
        immutable = {}
        senders, coord, teams = set(), [], set()
        for source, principal in roster.items():
            need(type(principal) in (tuple,list) and len(principal)==3
                 and all(type(field) is str for field in principal), "bad roster")
            sender, team, role = principal
            need(type(source) is str and 0 < len(source) <= 256 and ID.fullmatch(sender) and ID.fullmatch(team)
                 and sender not in senders and role in {"coordinator","lead","worker","verifier"}, "bad roster")
            immutable[source] = (sender,team,role)
            senders.add(sender)
            if role == "coordinator":
                coord.append(sender)
            if role in {"lead","worker"}:
                teams.add(team)
        need(len(coord)==1 and coord[0] not in teams and type(max_events) is int
             and 0 < max_events <= 100000, "bad coordinator/capacity")
        self._roster = MappingProxyType(immutable)
        self._coordinator, self._teams = coord[0], frozenset(teams)
        self.max_events = max_events
        self.seen, self.tasks = {}, {}
        self.ref = re.compile(r"https://github\.com/" + re.escape(repository) +
                              r"/(?:pull/[1-9][0-9]*|issues/[1-9][0-9]*|commit/(?:[a-f0-9]{40}|[a-f0-9]{64})|actions/runs/[1-9][0-9]*(?:/job/[1-9][0-9]*)?)\Z")

    @property
    def roster(self):
        return self._roster

    @property
    def coordinator(self):
        return self._coordinator

    @property
    def teams(self):
        return self._teams

    def apply(self, source, event, *, checked_ci=()):
        """checked_ci contains (task_id, base_sha, candidate_sha, CI_URL) receipts independently
        verified for the submitted PR head, its expected base, changed paths and successful checks.
        The adapter must independently bind that PR; legacy four-tuples do not encode PR identity.
        User-provided strings alone must never be passed as checked_ci. No event grants dispatch.
        """
        return self._apply(source, event, checked_ci=checked_ci)

    def _apply(self, source, event, *, checked_ci=(), replay_legacy=False):
        # Only RelayStore's trusted durable replay may interpret already-persisted legacy
        # unbound rejection reports. New public operations always require submission binding.
        need(isinstance(event,dict) and FIELDS <= event.keys() <= FIELDS|{"message","paths","submission_id"}, "schema")
        for key in FIELDS - {"evidence"}:
            need(type(event[key]) is str and len(event[key])<=80, "invalid field " + key)
        e = event
        need(e["protocol"]=="ssfx/1" and ID.fullmatch(e["event_id"]) and TASK.fullmatch(e["task"])
             and SHA.fullmatch(e["base_sha"]), "protocol/id/base")
        need(type(source) is str and source in self.roster, "untrusted source")
        sender, team, role = self.roster[source]
        need((sender,team)==(e["from"],e["team"]), "sender mismatch")
        paths, evidence, msg = e.get("paths",[]), e["evidence"], e.get("message","")
        need(type(paths) is list and len(paths)<=16 and all(path_ok(p) for p in paths)
             and len(set(paths))==len(paths), "invalid paths")
        need(type(evidence) is list and len(evidence)<=8
             and all(type(r) is str and len(r)<=300 and self.ref.fullmatch(r) for r in evidence), "invalid evidence")
        need(type(msg) is str and len(msg)<=1000 and text_is_safe(msg, "\n\t"), "invalid message")
        if "submission_id" in e:
            need(e["kind"]=="reject" and type(e["submission_id"]) is str
                 and ID.fullmatch(e["submission_id"]), "invalid submission binding")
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
                              "status":status,"started":set(),"evidence":(),"candidate_sha":None,
                              "candidate_pr":None,"submission_id":None}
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
                elif "submission_id" in e:
                    need(e["submission_id"]==t["submission_id"], "stale review submission")
                    need(any("/commit/" in r and r.rsplit("/",1)[1]==t["candidate_sha"]
                             for r in evidence), "reject candidate evidence required")
                else:
                    need(replay_legacy, "reject submission binding required")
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
                    t["candidate_pr"]=next(r for r in evidence if "/pull/" in r)
                    t["submission_id"]=event_id
                if k=="start":
                    # Report-only recovery (including blocked -> running). External dispatch,
                    # retries, and alternate attempts must use the authorized watchdog hold;
                    # this report never resolves an unknown effect or creates a new lease.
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
