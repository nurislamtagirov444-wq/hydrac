"""Project sanitized, host-supplied connector observations without performing I/O.

Evidence references identify records; they do not authenticate their contents,
prove runtime identity, grant authority, or establish that a worker is live.
The host must supply opaque labels, never account identifiers or secrets.
"""

import re

from .hq_cli import EVIDENCE, PRIVATE_PATH, PRIV
from .team_policy import PLANNED_SLOTS
from .tool_router import ACTIONS, ID, MAX_TIME, SHA


_COLUMNS = (
    "connector", "capability", "action", "scope", "source", "status",
    "evidence_ref", "base_sha", "observed_at", "expires_at",
)
_KEY = ("connector", "capability", "action", "scope")
_SCOPES = frozenset(("hydrac", "public_docs", "capability_metadata", "project_metadata", "none"))
_SOURCES = frozenset((
    "catalog", "connector_metadata", "scoped_read", "prior_write",
    "official_docs", "host_report", "none",
))
_STATUSES = (
    "catalog", "connected", "scoped_read_verified", "actual_write_observed",
    "blocked", "unsupported", "unknown",
)
_NEGATIVE_SOURCES = frozenset((
    "catalog", "connector_metadata", "scoped_read", "official_docs", "host_report",
))
_ALLOWED_SOURCES = {
    "catalog": frozenset(("catalog", "official_docs")),
    "connected": frozenset(("connector_metadata",)),
    "scoped_read_verified": frozenset(("scoped_read",)),
    "actual_write_observed": frozenset(("prior_write",)),
    "blocked": _NEGATIVE_SOURCES,
    "unsupported": _NEGATIVE_SOURCES,
    "unknown": _SOURCES,
}
_POSITIVE = frozenset(_STATUSES[:4])
_REPO = "https://github.com/nurislamtagirov444-wq/hydrac/"
_WRITE_REF = re.compile(
    r"(?:commit/[0-9a-f]{40}|pull/[1-9][0-9]*#issuecomment-[1-9][0-9]*)",
    re.ASCII,
)

# Conservative shape checks on exported labels/links. Deliberately reject
# common prefixes even on synthetic strings; this is not secret discovery.
_CREDENTIAL_PREFIX = re.compile(
    r"gh[pousr]_|github_pat_|"
    r"(?:^|[^A-Za-z0-9])(?:sk-|glpat-|xox[baprs]-|hf_|npm_|pypi-|lin_api_|"
    r"(?:sk|rk|pk)_(?:live|test)_)|"
    r"(?:^|[^A-Za-z0-9])eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+",
    re.ASCII | re.IGNORECASE,
)
_CREDENTIAL_CASE = re.compile(
    r"(?:AKIA|ASIA)[A-Z0-9]{8,}|AIza[A-Za-z0-9_-]{8,}", re.ASCII,
)


def _credential_like(value):
    return bool(PRIV.search(value) or _CREDENTIAL_PREFIX.search(value)
                or _CREDENTIAL_CASE.search(value))


def _require(condition, code):
    if not condition:
        raise ValueError(code)


def _matches(pattern, value, limit):
    return type(value) is str and len(value) <= limit and pattern.fullmatch(value) is not None


def _member(value, choices):
    return type(value) is str and len(value) <= 96 and value in choices


def _time(value):
    return type(value) is int and 0 <= value <= MAX_TIME


def _repo_ref(value):
    if not _matches(EVIDENCE, value, 2048) or not value.startswith(_REPO):
        return False
    tail = value[len(_REPO):]
    if "?" in tail or any(part in ("", ".", "..") for part in tail.split("/")):
        return False
    # In addition to the existing repository-only grammar, do not export
    # secret-like paths. A valid link is still not authority to fetch it.
    if tail.startswith(("blob/", "tree/")) and PRIVATE_PATH.search(tail):
        return False
    return not PRIV.search(value)


def _ref_allowed(source, value):
    if source == "none":
        return value is None
    if type(value) is not str or _credential_like(value):
        return False
    if value.startswith("obs."):
        return _matches(ID, value, 96) and _matches(ID, value[4:], 92)
    return _repo_ref(value)


def project_inventory(records, *, base_sha, trusted_now):
    """Return a detached deterministic snapshot, or reject the whole input."""
    _require(_matches(SHA, base_sha, 40), "invalid_base_sha")
    _require(_time(trusted_now), "invalid_trusted_time")
    _require(type(records) is list and len(records) <= 256, "invalid_records")

    indexed = {}
    for record in records:
        _require(type(record) is dict and len(record) == len(_COLUMNS), "invalid_fields")
        _require(all(type(k) is str and k in _COLUMNS for k in record), "invalid_fields")
        row = {key: record[key] for key in _COLUMNS}

        _require(_matches(ID, row["connector"], 96), "invalid_connector")
        _require(_matches(ID, row["capability"], 96), "invalid_capability")
        _require(not _credential_like(row["connector"])
                 and not _credential_like(row["capability"]), "credential_shaped_label")
        action, scope = row["action"], row["scope"]
        source, status, ref = row["source"], row["status"], row["evidence_ref"]
        _require(_member(action, ACTIONS), "invalid_action")
        _require(_member(scope, _SCOPES), "invalid_scope")
        _require(_member(source, _SOURCES), "invalid_source")
        _require(_member(status, _STATUSES), "invalid_status")
        _require(source in _ALLOWED_SOURCES[status], "source_status_mismatch")
        _require(_ref_allowed(source, ref), "invalid_evidence_ref")

        if status == "scoped_read_verified":
            _require(action == "read" and scope != "none", "invalid_scoped_read")
        elif status == "actual_write_observed":
            _require(action in ("write", "send") and scope == "hydrac", "invalid_observed_write")
            _require(
                _repo_ref(ref) and _WRITE_REF.fullmatch(ref[len(_REPO):]) is not None,
                "invalid_write_evidence",
            )

        observed, expires = row["observed_at"], row["expires_at"]
        _require(_matches(SHA, row["base_sha"], 40), "invalid_record_sha")
        _require(_time(observed) and _time(expires), "invalid_record_time")
        _require(observed <= trusted_now and observed < expires, "invalid_time_window")
        stale = row["base_sha"] != base_sha or trusted_now >= expires
        row["stale"] = stale
        row["classification"] = "stale" if stale and status in _POSITIVE else status

        key = tuple(row[name] for name in _KEY)
        _require(key not in indexed, "duplicate_observation")
        indexed[key] = row

    rows = [indexed[key] for key in sorted(indexed)]
    by_status = dict.fromkeys(_STATUSES, 0)
    by_classification = dict.fromkeys((*_STATUSES, "stale"), 0)
    for row in rows:
        by_status[row["status"]] += 1
        by_classification[row["classification"]] += 1
    return {
        "schema": "ssfx.connector.inventory.v1",
        "base_sha": base_sha,
        "observed_at": trusted_now,
        "summary": {
            "total": len(rows),
            "by_status": by_status,
            "by_classification": by_classification,
            "stale": sum(row["stale"] for row in rows),
        },
        "rows": rows,
        "planned_workers": len(PLANNED_SLOTS),
        "verified_live_workers": None,
        "runtime_identity_attested": False,
        "route_candidates": [],
        "dispatch": False,
        "authority_granted": False,
    }
