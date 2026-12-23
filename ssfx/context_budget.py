"""Deterministic, local reader-context packing. No model, network, or authorization.

The caller supplies independently verified authority, recipient scopes, exact
current revision map, and the COMPLETE set of required IDs from the authoritative
current task envelope. The caller must independently approve the query, record
content and provenance references for the intended recipient. This module does
not interpret prose as authority, resolve sources, grant access, or modify a
compiled task/spec revision. Keep system instructions and the owner task envelope
outside this reader-data packer. The serialized recipient is a binding label,
not downstream security enforcement or a credential. Original scope membership
remains host-only; independently re-authorize all data before any forwarding.

The metric is UTF-8 bytes of the full serialized synthetic reader prompt, NOT
model tokens, billed tokens, cache savings, answer quality or IQ. Baseline uses
the same serializer and query for all authorized-current dependency-complete
records before cross-ID deduplication and selection. Identical replay deliveries
of the same record ID count once. Unavailable private material is not
counted in baseline or exposed in omitted metadata. Metadata returned alongside
the prompt is not included in the byte budget; do not silently append it.
"""
from dataclasses import dataclass
import json
import re

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}\Z", re.ASCII)
KINDS = ("goal", "constraint", "acceptance", "blocker", "uncertainty", "evidence", "context")
PINNED = frozenset(KINDS[:5])
AUTHORITIES = frozenset({"policy", "owner", "verified", "reported", "data"})
MAX_RECORDS = 512
MAX_RECORD_BYTES = 65536
MAX_TOTAL_BYTES = 4 * 1024 * 1024
MAX_BUDGET = 2 * 1024 * 1024
MAX_QUERY_BYTES = 16384


class ContextError(ValueError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _need(condition, code):
    if not condition:
        raise ContextError(code)


def _ident(value):
    _need(type(value) is str and _ID.fullmatch(value) is not None, "invalid_identifier")
    return value


def _size(text, limit=None):
    _need(type(text) is str, "invalid_text")
    try:
        n = len(text.encode("utf-8"))
    except UnicodeError as exc:
        raise ContextError("invalid_text") from exc
    if limit is not None:
        _need(n <= limit, "text_capacity")
    return n


def _ids(values, maximum=32, minimum=0):
    _need(type(values) in (tuple, list) and minimum <= len(values) <= maximum,
          "invalid_identifiers")
    ids = tuple(_ident(v) for v in values)
    _need(len(ids) == len(set(ids)), "duplicate_identifier")
    return tuple(sorted(ids))


@dataclass(frozen=True)
class ContextRecord:
    record_id: str
    revision: str
    kind: str
    authority: str
    scope: tuple
    content: str
    provenance: tuple
    depends_on: tuple = ()

    def __post_init__(self):
        _ident(self.record_id); _ident(self.revision)
        _need(type(self.kind) is str and self.kind in KINDS, "invalid_kind")
        _need(type(self.authority) is str and self.authority in AUTHORITIES, "invalid_authority")
        _need(_size(self.content, MAX_RECORD_BYTES) > 0, "empty_record")
        object.__setattr__(self, "scope", _ids(self.scope, minimum=1))
        object.__setattr__(self, "provenance", _ids(self.provenance, minimum=1))
        _need(type(self.depends_on) in (tuple, list) and len(self.depends_on) <= 32,
              "invalid_dependencies")
        deps = []
        for pair in self.depends_on:
            _need(type(pair) in (tuple, list) and len(pair) == 2, "invalid_dependencies")
            deps.append((_ident(pair[0]), _ident(pair[1])))
        _need(len(deps) == len(set(deps)), "duplicate_dependency")
        object.__setattr__(self, "depends_on", tuple(sorted(deps)))


def _terms(text):
    # Literal lexical overlap only; no semantic inference, authorization or negation rewriting.
    return frozenset(re.findall(r"\w+", text.casefold(), flags=re.UNICODE))


def _signature(record):
    # Preserve different provenance per origin. Require equality of role, exact
    # authority, scope, revision, content and dependencies, not semantic similarity.
    return (record.kind, record.authority, record.scope, record.revision,
            record.content, record.depends_on)


def _render_group(members):
    r = members[0]
    return {"kind": r.kind, "authority": r.authority, "revision": r.revision,
            "content": r.content, "depends_on": r.depends_on,
            "origins": [{"id": m.record_id, "provenance": m.provenance} for m in members]}


def _dump(recipient, query, rows):
    return json.dumps({"recipient": recipient, "query": query, "records": rows}, ensure_ascii=False,
                      sort_keys=True, separators=(",", ":"), allow_nan=False)


def _eligible(index):
    """Prune unavailable exact dependency closures; cycles among present refs are bounded."""
    available = set(index)
    while True:
        incomplete = {rid for rid in available if any(
            dep not in available or index[dep].revision != revision
            for dep, revision in index[rid].depends_on)}
        if not incomplete:
            return available
        available -= incomplete


def _closure(initial, edges):
    seen = set(initial)
    pending = list(seen)
    while pending:
        for dep in edges[pending.pop()]:
            if dep not in seen:
                seen.add(dep)
                pending.append(dep)
    return seen


def pack_context(records, *, recipient, query, current_revisions, required_ids, max_bytes):
    """Pack bounded whole records, or fail closed with no partial required output.

    Scope is exact (no wildcard), and the caller's current revision map is
    authoritative for selection. Supply every required ID from the authoritative
    current task envelope, including required records not present in the input.
    All authorized-current goal, constraint, acceptance, blocker and uncertainty
    records are also pinned, as are exact required dependencies. Optional evidence
    with no query overlap is omitted unless a selected record needs it. Return
    only origins and omitted IDs visible to the explicitly bound recipient at
    the current revision; never include other scope membership labels.
    """
    _ident(recipient); _size(query, MAX_QUERY_BYTES)
    _need(type(max_bytes) is int and 0 < max_bytes <= MAX_BUDGET, "invalid_budget")
    _need(type(records) in (tuple, list) and len(records) <= MAX_RECORDS,
          "record_capacity")
    _need(type(current_revisions) is dict and len(current_revisions) <= MAX_RECORDS,
          "invalid_revisions")
    for rid, revision in current_revisions.items():
        _ident(rid); _ident(revision)
    requested = set(_ids(required_ids, maximum=MAX_RECORDS))

    # Do not score, merge, or compare the body/metadata of inaccessible/stale
    # material. An inaccessible ID must not collide with a visible record.
    current = []
    index = {}
    total = 0
    for r in records:
        _need(type(r) is ContextRecord, "invalid_record")
        if recipient not in r.scope or current_revisions.get(r.record_id) != r.revision:
            continue
        prior = index.get(r.record_id)
        _need(prior is None or prior == r, "record_collision")
        if prior is not None:
            # Exact delivery replay is not a new logical record or byte baseline.
            continue
        index[r.record_id] = r
        total += _size(r.content)
        _need(total <= MAX_TOTAL_BYTES, "record_capacity")
        current.append(r)

    required = requested | {rid for rid, r in index.items() if r.kind in PINNED}
    available = _eligible(index)
    _need(required <= available, "required_unavailable")
    baseline_records = sorted((r for r in current if r.record_id in available),
                              key=lambda r: (KINDS.index(r.kind), r.record_id, r.revision))
    baseline_bytes = _size(_dump(recipient, query, [_render_group([r]) for r in baseline_records]))

    groups_by_signature = {}
    for rid in sorted(available):
        r = index[rid]
        groups_by_signature.setdefault(_signature(r), []).append(r)
    groups = {members[0].record_id: members for members in groups_by_signature.values()}
    group_of = {r.record_id: gid for gid, members in groups.items() for r in members}
    edges = {gid: {group_of[dep] for dep, _ in members[0].depends_on}
             for gid, members in groups.items()}
    mandatory = _closure({group_of[rid] for rid in required}, edges)
    terms = _terms(query)
    score = {gid: len(terms & _terms(members[0].content)) for gid, members in groups.items()}

    def order(gid):
        r = groups[gid][0]
        if gid in mandatory:
            return (0, KINDS.index(r.kind), gid, r.revision)
        return (1, -score[gid], gid, r.revision)

    def render(selection):
        return _dump(recipient, query, [_render_group(groups[gid]) for gid in sorted(selection, key=order)])

    selected = set(mandatory)
    prompt = render(selected)
    _need(_size(prompt) <= max_bytes, "required_overflow")
    for gid in sorted(groups, key=order):
        if gid in selected or score[gid] == 0:
            continue
        candidate = selected | _closure({gid}, edges)
        proposed = render(candidate)
        if _size(proposed) <= max_bytes:
            selected, prompt = candidate, proposed

    selected_ids = sorted(r.record_id for gid in selected for r in groups[gid])
    omitted = []
    for rid in sorted(set(index) - set(selected_ids)):
        reason = "dependency_unavailable" if rid not in available else (
            "irrelevant" if score[group_of[rid]] == 0 else "budget")
        omitted.append({"id": rid, "revision": index[rid].revision, "reason": reason})
    packed_bytes = _size(prompt)
    saved = baseline_bytes - packed_bytes
    return {"prompt": prompt, "metric": "utf8_bytes",
            "baseline_bytes": baseline_bytes, "packed_bytes": packed_bytes,
            "bytes_saved": saved, "reduced": saved > 0, "selected_ids": selected_ids,
            "omitted": omitted, "tokens_measured": False, "model_quality_measured": False}
