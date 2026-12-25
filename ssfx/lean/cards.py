"""Build a bounded local draft. No IO, lookup, authority grant, SSFX/1 envelope or dispatch."""
import json
import re
import unicodedata

_TASK = {"id", "privacy", "paths", "goal", "acceptance", "constraints", "evidence"}
_PROPOSAL = {"id", "dot", "paths", "points"}
_REPO = "https://github.com/nurislamtagirov444-wq/hydrac/"
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_SHA = re.compile(r"[0-9a-f]{40}")
_SEG = re.compile(r"[A-Za-z0-9._-]+")
_DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", re.I)
# Deliberately conservative heuristics, not a guarantee of data-loss prevention.
_SECRET = re.compile(
    r"(?i)(?:-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|"
    r"\b(?:password|passwd|secret|access[_ -]?token|refresh[_ -]?token|token|api[_ -]?key|"
    r"cookie|authorization|пароль|токен|секрет)\s*['\"]?\s*[:=]\s*\S|"
    r"\bBearer\s+[A-Za-z0-9._~+/-]+|"
    r"(?:gh[pousr]_|github_pat_|glpat-|sk-(?:proj-)?)[A-Za-z0-9_-]{12,}|"
    r"AKIA[A-Z0-9]{16}|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)"
)
_URL = re.compile(r"(?i)(?:[a-z][a-z0-9+.-]*://|www\.|(?:mailto|file|javascript|data):)")

def _require(ok, label):
    if not ok:
        raise ValueError("Invalid card: " + label)

def _shape(v, keys, label):
    _require(type(v) is dict and v.keys() == keys, label)

def _strings(v, limit, label, check):
    _require(type(v) is list and len(v) <= limit, label)
    return [check(x) for x in v]

def _prose(v, limit):
    _require(type(v) is str and 0 < len(v) <= limit and v == v.strip(), "text")
    _require(not any(unicodedata.category(c) in {"Cc","Cf","Cs"} for c in v), "text characters")
    _require(len(v.encode("utf-8")) <= limit, "text size")
    _require(not _SECRET.search(v) and not _URL.search(v), "text content")
    return v

def _path(v):
    _require(type(v) is str and 0 < len(v) <= 240, "path")
    for s in v.split("/"):
        low = s.lower()
        _require(_SEG.fullmatch(s) and not s.endswith(".") and
                 not _DEVICE.fullmatch(s) and low not in {".git", ".ssh", ".aws", ".env", ".netrc",
                 ".npmrc", ".pypirc", "credentials.json", "id_rsa", "id_ed25519"}
                 and not low.startswith(".env.") and not _SECRET.search(s), "path segment")
    return v

def _paths(v):
    paths = _strings(v, 32, "paths", _path)
    folded = [s.lower() for s in paths]
    _require(paths and len(set(folded)) == len(folded), "empty or duplicate paths")
    ordered = set(folded)
    for path in folded:
        seg = path.split("/")
        _require(not any("/".join(seg[:i]) in ordered for i in range(1,len(seg))), "overlap")
    return paths

def _evidence(v):
    _require(type(v) is str and len(v)<=512 and v.startswith(_REPO), "evidence origin")
    tail = v[len(_REPO):]
    if re.fullmatch(r"(?:issues|pull|actions/runs)/[1-9][0-9]{0,19}|commit/[0-9a-f]{40}", tail):
        return v
    m = re.fullmatch(r"(?:blob|tree)/[0-9a-f]{40}/(.+)", tail)
    _require(m, "evidence location")
    _path(m.group(1))
    return v

def build_card(task:dict, proposal:dict, source_sha:str, public_ok:bool)->dict:
    """Approval is caller-supplied classification for this draft only, not permission to send."""
    _shape(task, _TASK, "task schema")
    _shape(proposal, _PROPOSAL, "proposal schema")
    _require(public_ok is True and type(task["privacy"]) is str and task["privacy"] == "public",
             "public draft approval")
    _require(type(source_sha) is str and _SHA.fullmatch(source_sha), "source SHA")
    t_id = task["id"]
    _require(type(t_id) is str and _ID.fullmatch(t_id) and not _SECRET.search(t_id), "task ID")
    _require(type(proposal["id"]) is str and proposal["id"] == t_id, "task binding")
    paths = _paths(task["paths"])
    _require(_paths(proposal["paths"]) == paths, "proposal scope")
    dot, points = proposal["dot"], proposal["points"]
    _require(type(dot) is str and dot in ("D1","D2","D3","D4"), "dot")
    _require(type(points) is int and 1 <= points <= 100, "points")
    draft = dict(schema="ssfx.lean.card.v1", draft_only=True, dispatch=False, source_sha=source_sha,
                 id=t_id, dot=dot, points=points, goal=_prose(task["goal"],2048),
                 acceptance=_prose(task["acceptance"],2048), paths=paths,
                 constraints=_strings(task["constraints"],16,"constraints",lambda s: _prose(s,512)),
                 evidence=_strings(task["evidence"],16,"evidence",_evidence))
    compact = json.dumps(draft, ensure_ascii=False, sort_keys=True, separators=(",",":"))
    pretty = json.dumps(draft, ensure_ascii=False, sort_keys=True, indent=2)
    compact_bytes, pretty_bytes = len(compact.encode("utf-8")), len(pretty.encode("utf-8"))
    return dict(draft=draft, compact=compact, pretty_bytes=pretty_bytes,
                compact_bytes=compact_bytes, byte_delta=pretty_bytes-compact_bytes)
