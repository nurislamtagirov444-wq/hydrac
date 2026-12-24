"""Strict pure codec for public, read-only SSFX worker observations.

This is NOT telemetry, identity verification, a heartbeat, execution
receipt validation, worker availability, a scheduler, or a dispatch route.
Only the owner/coordinator supplies observed GitHub metadata. A valid
snapshot does not attest its provenance, publication SHA, controller
backend or correctness of reported work; no I/O or clock access here.
The caller supplies canonical UTC as-of explicitly for freshness.
"""
from datetime import datetime
import json
import re


SCHEMA="ssfx.worker_observation.v1"
PROJECT="nurislamtagirov444-wq/hydrac"
MAX_BYTES=16*1024
FRESH_SECONDS=1800
_ROWS=(("D1",4),("D2",3),("D3",2),("D4",9))
_ROOT=frozenset(("schema","project","generated_at","identity_verified",
                 "live_telemetry","active_workers","rows"))
_ROW=frozenset(("id","inbox_pr","last_work","last_status","controller"))
_RECORD=frozenset(("kind","id","at","source"))
_CONTROLLERS=frozenset(("local_return_verified","reported_return","unknown"))
_ID=re.compile(r"[1-9][0-9]{0,17}",re.ASCII)
_SOURCE=re.compile(r"[a-f0-9]{40}",re.ASCII)
_UTC=re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):"
                r"([0-9]{2}):([0-9]{2})Z",re.ASCII)


class ObservationError(ValueError):
    """Stable contract rejection; never includes untrusted metadata."""


def _need(ok,reason="invalid_worker_observation"):
    if not ok:
        raise ObservationError(reason)


def _exact(value,keys):
    _need(type(value) is dict and len(value)==len(keys)
          and all(type(k) is str for k in value)
          and value.keys()==keys,"invalid_fields")


def _literal(value,expected):
    return type(value) is str and value==expected


def _date(value):
    _need(type(value) is str and len(value)==20,"invalid_utc")
    match=_UTC.fullmatch(value)
    _need(match is not None,"invalid_utc")
    try:
        # Calendar validity, no normalization, no leap second. The lexical
        # form has already established exact UTC (no offset or local time).
        return datetime(*map(int,match.groups()))
    except ValueError:
        raise ObservationError("invalid_utc") from None


def observation_freshness(generated_at=None,as_of=None):
    """Pure age classification; missing/future/rollback/malformed = unknown."""
    try:
        age=(_date(as_of)-_date(generated_at)).total_seconds()
    except ObservationError:
        return "unknown"
    if age<0:
        return "unknown"
    return "fresh" if age<=FRESH_SECONDS else "stale"


def _record(value,kind,generated,seen,comments):
    if value is None:
        return None
    _exact(value,_RECORD)
    _need(_literal(value["kind"],kind),"wrong_record_kind")
    eid=value["id"]
    source=value["source"]
    _need(type(eid) is str and 1<=len(eid)<=18 and _ID.fullmatch(eid) is not None,
          "invalid_evidence_id")
    _need(type(source) is str and len(source)==40 and _SOURCE.fullmatch(source) is not None,
          "invalid_source_revision")
    at=value["at"]
    _need(_date(at)<=generated,"future_evidence")
    _need((kind,eid) not in seen,"duplicate_evidence")
    # GitHub run IDs and PR Conversation comment IDs are different namespaces.
    # Work results and status receipts both identify PR4 comments.
    if kind in ("work_result","status_receipt"):
        _need(eid not in comments,"duplicate_comment_evidence")
        comments.add(eid)
    seen.add((kind,eid))
    return {"kind":kind,"id":eid,"at":at,"source":source}


def _serialize(value):
    data=json.dumps(value,ensure_ascii=True,sort_keys=True,separators=(",",":"),
                    allow_nan=False).encode("ascii")
    _need(len(data)<=MAX_BYTES,"serialized_size")
    return data


def validate_observation(obj):
    """Validate exact builtin JSON shapes, returning a detached fixed document."""
    _exact(obj,_ROOT)
    _need(_literal(obj["schema"],SCHEMA) and _literal(obj["project"],PROJECT),
          "wrong_schema_or_project")
    _need(obj["identity_verified"] is False and obj["live_telemetry"] is False
          and obj["active_workers"] is None,"unsupported_live_claim")
    generated=_date(obj["generated_at"])
    rows=obj["rows"]
    _need(type(rows) is list and len(rows)==len(_ROWS),"invalid_rows")
    result_rows=[]
    seen=set()
    comments=set()
    for row,(role,pr) in zip(rows,_ROWS):
        _exact(row,_ROW)
        _need(_literal(row["id"],role) and type(row["inbox_pr"]) is int
              and row["inbox_pr"]==pr,"wrong_row_identity_or_order")
        mode=row["controller"]
        _need(type(mode) is str and mode in _CONTROLLERS,"invalid_controller_mode")
        _need(role=="D1" or mode!="local_return_verified","remote_controller_not_local")
        work=_record(row["last_work"],"ci_run" if role=="D1" else "work_result",
                     generated,seen,comments)
        if role=="D1":
            _need(row["last_status"] is None,"coordinator_status_not_supported")
            status=None
        else:
            status=_record(row["last_status"],"status_receipt",generated,seen,comments)
        result_rows.append({"id":role,"inbox_pr":pr,"last_work":work,
                            "last_status":status,"controller":mode})
    result={"schema":SCHEMA,"project":PROJECT,"generated_at":obj["generated_at"],
            "identity_verified":False,"live_telemetry":False,"active_workers":None,
            "rows":result_rows}
    # Traverse only the normalized fixed shape (arbitrary nested input,
    # subclass or cyclic object never reaches serialization).
    _serialize(result)
    return result


def encode_observation(validated):
    """Return canonical compact sorted-key ASCII JSON (UTF-8 subset), no LF."""
    return _serialize(validate_observation(validated))


def _depth(raw):
    # The grammar has at most four containers: root, rows, row, record.
    # Scan bounded bytes before parsing, ignoring bracket bytes in strings.
    # json.loads remains responsible for complete JSON syntax validation.
    level=0
    quoted=False
    escaped=False
    for ch in raw:
        if quoted:
            if escaped:
                escaped=False
            elif ch==92:  # backslash
                escaped=True
            elif ch==34:  # double quote
                quoted=False
        elif ch==34:
            quoted=True
        elif ch in (123,91):  # { [
            level+=1
            _need(level<=4,"json_depth")
        elif ch in (125,93):  # } ]
            level-=1
            _need(level>=0,"invalid_json")
    _need(not quoted and level==0,"invalid_json")


def _pairs(items):
    result={}
    for key,value in items:
        _need(key not in result,"duplicate_json_key")
        result[key]=value
    return result


def _int(token):
    # Inbox PRs are the ONLY numeric fields. Bound conversion before int()
    # so huge integer literals cannot consume arbitrary parser resources.
    _need(token in ("2","3","4","9"),"invalid_json_number")
    return int(token)


def _number(_):
    raise ObservationError("invalid_json_number")


def decode_observation(raw):
    """Bounded UTF-8 bytes only, duplicate/deep/nonfinite JSON rejected."""
    _need(type(raw) is bytes and 0<len(raw)<=MAX_BYTES,"raw_size_or_type")
    try:
        _depth(raw)
        obj=json.loads(raw.decode("utf-8",errors="strict"),object_pairs_hook=_pairs,
                       parse_int=_int,parse_float=_number,parse_constant=_number)
        return validate_observation(obj)
    except ObservationError:
        raise
    except (ValueError,TypeError,RecursionError,OverflowError):
        raise ObservationError("invalid_json") from None
