"""Pure Z17 evidence-index projection. Inputs are decoded JSON, not paths.

A trusted caller selects the canonical journal and its expected commit. Comparing
the declared SHA does not authenticate either input, fetch a ref, or prove that
it is latest. Reject duplicate JSON keys at the decoding boundary. Link labels,
availability, and prose are supplied metadata, never receipt or image validation.
"""
import re

from .hq_cli import ACCEPTANCE, JOURNAL_FIELDS, PRIVATE_PATH, TASK_FIELDS, clean
from .task_journal import validate as validate_journal
from .task_protocol import REPO


class AuditError(ValueError):
    """Stable diagnostic; never includes untrusted input."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


_SCHEMA = "ssfx.z17.evidence.v1"
_TOP = frozenset(("schema", "base_sha", "tasks"))
_ROW = frozenset(("number", "short_title", "summary", "evidence", "visual_status",
                  "visual", "limitations"))
_LINK = frozenset(("label", "url", "kind", "availability"))
_KINDS = ("source", "ci", "artifact", "receipt", "other")
_AVAIL = ("verified_metadata", "reported")
_SHA = re.compile(r"[a-f0-9]{40}")
_PREFIX = "https://github.com/" + REPO + "/"
_ID = r"[1-9][0-9]{0,19}"
_ACTION = re.compile(r"actions/runs/" + _ID + r"(?:/(?:job|attempts|artifacts)/" + _ID + r")?")
_DISCUSSION = re.compile(r"(?:issues|pull)/" + _ID + r"(?:#issuecomment-" + _ID + r")?")
_VISUAL_SUFFIX = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".avif", ".bmp",
                  ".tif", ".tiff", ".apng", ".pdf", ".mp4", ".webm", ".mov")
_LINE = re.compile(r"L" + _ID + r"(?:-L" + _ID + r")?")
_SEG = re.compile(r"[A-Za-z0-9_.-]{1,255}")
# Keep URLs in typed link fields. Free text is not a second path or contact field.
_PRIVATE_TEXT = re.compile(
    r"(?i)://|(?:^|[\s(\x22'])/(?:[A-Za-z0-9_.-]+)(?:/|\b)|[A-Z]:[\\/]|"
    r"\\\\|(?:^|[\s(])~[/\\]|[\w.+-]{1,64}@[\w.-]{1,253}\.[A-Z]{2,}|(?:^|\s)@[A-Za-z0-9_]+|"
    r"\b(?:github_pat_[A-Za-z0-9_]+|gh[pousr]_[A-Za-z0-9]+|sk-[A-Za-z0-9_-]{16,})"
)


def _require(ok, code):
    if not ok:
        raise AuditError(code)


def _fields(value, keys, code):
    _require(type(value) is dict and len(value) == len(keys)
             and all(type(k) is str and len(k) <= 64 for k in value)
             and value.keys() == keys, code)


def _array(value, minimum, maximum, code):
    _require(type(value) is list and minimum <= len(value) <= maximum, code)
    return value


def _text(value, limit, code):
    _require(type(value) is str and 0 < len(value) <= limit, code)
    try:
        clean(value, limit)
    except ValueError:
        raise AuditError(code) from None
    _require(not _PRIVATE_TEXT.search(value), code)


def _url(value):
    """Accept only a small literal GitHub resource grammar; never follow a URL."""
    _require(type(value) is str and len(value) <= 2048 and value.startswith(_PREFIX),
             "invalid_link")
    tail = value[len(_PREFIX):]
    if _ACTION.fullmatch(tail):
        return "artifact" if "/artifacts/" in tail else "run"
    if _DISCUSSION.fullmatch(tail):
        return "discussion"
    if tail.startswith("commit/") and _SHA.fullmatch(tail[7:]):
        return "commit"

    path, sep, fragment = tail.partition("#")
    parts = path.split("/")
    _require(parts[0] in ("blob", "tree")
             and len(parts) >= (3 if parts[0] == "blob" else 2)
             and all(_SEG.fullmatch(p) and p not in (".", "..") and not p.endswith(".")
                     and p.lower() != ".git" for p in parts[1:])
             and not PRIVATE_PATH.search("/" + "/".join(parts[1:]))
             and not _PRIVATE_TEXT.search(path)
             and (not sep or (parts[0] == "blob" and _LINE.fullmatch(fragment))),
             "invalid_link")
    return parts[0]


def _links(value, *, visual):
    code = "invalid_visual" if visual else "invalid_link"
    items = _array(value, 0 if visual else 1, 64, code)
    refs, kinds = set(), set()
    for item in items:
        _fields(item, _LINK, "invalid_link")
        _text(item["label"], 256, "invalid_link")
        kind, avail = item["kind"], item["availability"]
        _require(type(kind) is str and kind in _KINDS and type(avail) is str
                 and avail in _AVAIL, "invalid_link")
        url = item["url"]
        resource = _url(url)
        if kind == "source":
            _require(resource in ("tree", "blob", "commit", "discussion"), "invalid_link")
        if visual:
            # Blob contents and artifact bundles are NOT downloaded or rendered.
            _require(kind == "artifact" and avail == "verified_metadata"
                     and (resource == "artifact"
                          or (resource == "blob" and "#" not in url
                              and url.lower().endswith(_VISUAL_SUFFIX))), "invalid_visual")
        _require(url not in refs, code)
        refs.add(url)
        kinds.add(kind)
    if not visual:
        _require("source" in kinds, "invalid_link")
    return refs


def _journal_input(value, budget, depth=0):
    """Cheap bounds before invoking the shared validator on JSON-like input."""
    budget[0] -= 1
    _require(budget[0] >= 0, "invalid_journal")
    if type(value) is dict:
        _require(depth < 5 and len(value) <= 16, "invalid_journal")
        for key, item in value.items():
            _require(type(key) is str and len(key) <= 64, "invalid_journal")
            _journal_input(item, budget, depth + 1)
    elif type(value) is list:
        _require(depth < 5 and len(value) <= 64, "invalid_journal")
        for item in value:
            _journal_input(item, budget, depth + 1)
    elif type(value) is str:
        _require(len(value) <= 2048, "invalid_journal")
    else:
        _require(type(value) in (int, bool), "invalid_journal")


def _canonical_rows(journal):
    # Reuse the canonical state machine and HQ field/acceptance vocabularies,
    # not HQ's older URL grammar (which omits Actions artifact and line links).
    _require(type(journal) is dict and {"schema", "tasks"} <= journal.keys() <= JOURNAL_FIELDS,
             "invalid_journal")
    rows = _array(journal["tasks"], 17, 17, "invalid_journal")
    _journal_input(journal, [4096])
    try:
        for field in ("scope", "rule"):
            if field in journal:
                clean(journal[field], 1024)
        if "separate_projects" in journal:
            for proj in _array(journal["separate_projects"], 0, 16, "invalid_journal"):
                _fields(proj, {"id", "status", "note"}, "invalid_journal")
                for key, limit in (("id", 64), ("status", 64), ("note", 1024)):
                    clean(proj[key], limit)
        next_unreported = validate_journal(journal)
        for task in rows:
            _fields(task, TASK_FIELDS, "invalid_journal")
            clean(task["title"], 256)
            clean(task["remaining"], 2048, True)
            state = task["acceptance"]
            _require(type(state) is str and state in ACCEPTANCE and
                     task["reported"] == (state != "pending"), "invalid_journal")
            for ref in task["evidence"]:
                _url(ref)
    except (ValueError, KeyError, TypeError, AttributeError, IndexError, OverflowError):
        raise AuditError("invalid_journal") from None
    return rows, next_unreported


def validate_final_audit(index, journal, *, expected_base):
    """Validate schema and declared source consistency; return safe counts only.

    Supply the expected commit independently of the index. The canonical journal
    supplies all report/acceptance classes, even when an index label says something
    different. Literal reference overlap is diagnostic, not semantic provenance:
    a useful independently pinned permalink need not equal a historical branch URL.
    """
    _require(type(expected_base) is str and _SHA.fullmatch(expected_base), "invalid_base")
    _fields(index, _TOP, "invalid_index")
    _require(type(index["schema"]) is str and index["schema"] == _SCHEMA, "invalid_index")
    _require(type(index["base_sha"]) is str and index["base_sha"] == expected_base,
             "invalid_base")
    rows = _array(index["tasks"], 17, 17, "invalid_index")
    canonical, next_unreported = _canonical_rows(journal)

    acceptance, linked_rows, shared_refs, no_shared = {}, 0, 0, 0
    for number, (row, task) in enumerate(zip(rows, canonical), 1):
        _fields(row, _ROW, "invalid_row")
        _require(type(row["number"]) is int and row["number"] == number, "invalid_row")
        _text(row["short_title"], 256, "invalid_row")
        _text(row["summary"], 4096, "invalid_row")
        limits = _array(row["limitations"], 0, 32, "invalid_row")
        for limitation in limits:
            _text(limitation, 2048, "invalid_row")
        refs = _links(row["evidence"], visual=False)
        visual_refs = _links(row["visual"], visual=True)
        status = row["visual_status"]
        _require(type(status) is str and status == ("artifact_link" if visual_refs else "no_visual"),
                 "invalid_visual")
        if number == 17 and not task["reported"]:
            # Preliminary inputs should describe what is missing. Later integration
            # may add real CI/PNG metadata before the canonical report is filed.
            _require(bool(limits), "invalid_row")
        linked_rows += bool(visual_refs)
        shared = len(refs.intersection(task["evidence"]))
        shared_refs += shared
        no_shared += shared == 0
        state = task["acceptance"]
        acceptance[state] = acceptance.get(state, 0) + 1
    return {
        "source_base": expected_base, "task_count": len(canonical),
        "reported_count": sum(t["reported"] for t in canonical),
        "next_unreported": next_unreported, "acceptance_counts": acceptance,
        "visual_link_count": linked_rows, "no_visual_count": len(rows) - linked_rows,
        "journal_ref_matches": shared_refs, "rows_without_literal_journal_ref": no_shared,
        "dispatch": False, "latest_verified": False, "product_acceptance_verified": False,
        "evidence_verified_here": False,
    }
