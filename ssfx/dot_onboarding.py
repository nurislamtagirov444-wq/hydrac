"""Pure one-shot Dot onboarding invitation/STATUS_ONLY correlation.

No enrollment, account identity, reservation, scheduling, PR creation,
permission, transport, wake, dispatch, retry, randomness, I/O or clock.
All fields are public synthetic labels or nonsecret correlation metadata.
Host MUST have explicit owner approval, independently verified existing
unused/nonreserved mailbox and registry, immutable original invitation and
work-base pin, independently observed exact unedited comments, trusted
UTC clock/high-water and authoritative prior state. This code cannot
establish those facts. The host must reserve once before external effects
and use CAS/transaction to recheck phase/history and persist results/holds.
Two callers with identical stale state can both validate; no atomic
persistence or exactly-once operation is provided. Never rerun UNKNOWN.
Historical COORD01, numbered journal and roster are not modified.

Every document argument accepts exact built-in JSON objects or bounded
strict UTF-8 bytes (not arbitrary text). History list is <=64 rows; raw
documents <=16KiB. No author/body/URL/free-text input fields. Terminal
records contain actual observed input/reply IDs only; host keeps a separate
authoritative phase/reservation for expiry/cancellation with missing IDs.
"""
from datetime import datetime
import json
import re


PROJECT="nurislamtagirov444-wq/hydrac"
REPLY_PR=4
INVITE_SCHEMA="ssfx.dot_join.v1"
ACK_SCHEMA="ssfx.dot_join_ack.v1"
MAX_BYTES=16*1024
MAX_HISTORY=64
_SEATS=frozenset("D"+str(n) for n in range(5,33))
_EVENT=re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}",re.ASCII)
_CHALLENGE=re.compile(r"[0-9a-f]{32,64}",re.ASCII)
_SHA=re.compile(r"[0-9a-f]{40}",re.ASCII)
_ID=re.compile(r"[1-9][0-9]{0,17}",re.ASCII)
_DATE=re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):"
                 r"([0-9]{2}):([0-9]{2})Z",re.ASCII)
_INVITE=frozenset(("schema","candidate","mailbox_pr","reply_pr","event","challenge",
                  "source","issued_at","expires_at"))
_ACK=frozenset(("schema","candidate","mailbox_pr","reply_pr","event","challenge",
               "source","work_base","kind","outcome"))
_COMMENT=frozenset(("project","pr","id","created_at","updated_at"))
_HISTORY=frozenset(("candidate","mailbox_pr","event","challenge","source","work_base",
                   "input_id","reply_id","outcome"))
_TERMINAL=frozenset(("unknown","expired","cancelled","revoked","correlated"))


class OnboardingError(ValueError):
    """Stable contract rejection; never includes untrusted input fields."""


def _need(ok,reason="invalid_dot_onboarding"):
    if not ok:
        raise OnboardingError(reason)


def _keys(obj,fields):
    _need(type(obj) is dict and len(obj)==len(fields)
          and all(type(k) is str for k in obj) and obj.keys()==fields,"invalid_fields")


def _same(actual,expected):
    return type(actual) is type(expected) and actual==expected


def _member(value,options):
    return type(value) is str and value in options


def _matches(value,pattern,minimum,maximum):
    return type(value) is str and minimum<=len(value)<=maximum and pattern.fullmatch(value) is not None


def _sha(value):
    _need(_matches(value,_SHA,40,40),"invalid_sha")
    return value


def _id(value):
    _need(_matches(value,_ID,1,18),"invalid_comment_id")
    return value


def _date(value):
    _need(type(value) is str and len(value)==20,"invalid_utc")
    m=_DATE.fullmatch(value)
    _need(m is not None,"invalid_utc")
    try:
        return datetime(*map(int,m.groups()))
    except ValueError:
        raise OnboardingError("invalid_utc") from None


def _pairs(items):
    result={}
    for k,v in items:
        _need(k not in result,"duplicate_json_key")
        result[k]=v
    return result


def _number(_):
    raise OnboardingError("invalid_json_number")


def _integer(token):
    _need(len(token)<=10 and token.isascii() and token.isdigit(),"invalid_json_integer")
    return int(token)


def _decode(value):
    if type(value) is not bytes:
        return value
    _need(0<len(value)<=MAX_BYTES,"raw_size")
    level=0
    quoted=False
    escaped=False
    for ch in value:
        if quoted:
            if escaped:
                escaped=False
            elif ch==92:
                escaped=True
            elif ch==34:
                quoted=False
        elif ch==34:
            quoted=True
        elif ch in (123,91):
            level+=1
            _need(level<=2,"json_depth")
        elif ch in (125,93):
            level-=1
            _need(level>=0,"invalid_json")
    _need(not quoted and level==0,"invalid_json")
    try:
        return json.loads(value.decode("utf-8",errors="strict"),object_pairs_hook=_pairs,
                          parse_int=_integer,parse_float=_number,parse_constant=_number)
    except OnboardingError:
        raise
    except (ValueError,TypeError,OverflowError,RecursionError):
        raise OnboardingError("invalid_json") from None


def _fields(obj):
    _need(_member(obj["candidate"],_SEATS),"invalid_candidate")
    _need(type(obj["mailbox_pr"]) is int and 16<=obj["mailbox_pr"]<=2147483647,
          "invalid_or_reserved_mailbox")
    _need(_matches(obj["event"],_EVENT,1,96),"invalid_event")
    _need(_matches(obj["challenge"],_CHALLENGE,32,64),"invalid_challenge")
    _sha(obj["source"])


def _history(history):
    history=_decode(history)
    _need(type(history) is list and len(history)<=MAX_HISTORY,"history_bound")
    result=[]
    occupied={k:set() for k in ("candidate","mailbox_pr","event","challenge","comment")}
    for row in history:
        _keys(row,_HISTORY)
        _fields(row)
        _sha(row["work_base"])
        _need(_member(row["outcome"],_TERMINAL),"invalid_history_outcome")
        for key in ("candidate","mailbox_pr","event","challenge"):
            _need(row[key] not in occupied[key],"overlapping_history")
            occupied[key].add(row[key])
        for key in ("input_id","reply_id"):
            eid=_id(row[key])
            _need(eid not in occupied["comment"],"overlapping_comment_history")
            occupied["comment"].add(eid)
        result.append(dict(row))
    return result,occupied


def _invite(invitation,occupied):
    invitation=_decode(invitation)
    _keys(invitation,_INVITE)
    _need(_same(invitation["schema"],INVITE_SCHEMA) and
          _same(invitation["reply_pr"],REPLY_PR),"invalid_invitation_schema")
    _fields(invitation)
    issued=_date(invitation["issued_at"])
    expires=_date(invitation["expires_at"])
    _need(0<(expires-issued).total_seconds()<=86400,"invalid_invitation_interval")
    for key in ("candidate","mailbox_pr","event","challenge"):
        _need(invitation[key] not in occupied[key],"invitation_already_reserved")
    return dict(invitation)


def validate_invitation(invitation,history):
    """Validate shape/interval and collision against the supplied history."""
    rows,occupied=_history(history)
    _need(len(rows)<MAX_HISTORY,"history_full")
    return _invite(invitation,occupied)


def _expected(invitation,expected_work_base,outcome):
    return {"schema":ACK_SCHEMA,**{k:invitation[k] for k in (
            "candidate","mailbox_pr","reply_pr","event","challenge","source")},
            "work_base":_sha(expected_work_base),"kind":"STATUS_ONLY","outcome":outcome}


def _json(obj):
    return json.dumps(obj,ensure_ascii=True,sort_keys=True,separators=(",",":"),allow_nan=False)


def onboarding_prompt(invitation,expected_work_base,history):
    """Generate ONE paste-ready status-only prompt, never send or reserve."""
    i=validate_invitation(invitation,history)
    a=_expected(i,expected_work_base,"ACK")
    root="https://github.com/"+PROJECT+"/pull/"
    return (
        "SSFX synthetic transport-only onboarding; owner-authorized existing GitHub mailbox only.\n"
        "Candidate is a logical label, not account identity or active-worker attestation.\n"
        "Use only an already-authorized access route and the owner's immutable pinned invitation. "
        "Do not grant access, create a PR/account, install anything, run a provider, dispatch work "
        "or retry an unknown result.\n"
        "Read the exact invitation in "+root+str(i["mailbox_pr"])+" and match all pins below.\n"
        "Invitation: "+_json(i)+"\n"
        "Host-pinned work_base: "+expected_work_base+"\n"
        "If the owner explicitly authorized a single response and all pins match before expiry, "
        "return only one STATUS_ONLY JSON object to "+root+str(REPLY_PR)+". "
        "Use outcome UNKNOWN instead of ACK if uncertain; do not send another receipt. "
        "If access or pins cannot be verified or posting is not authorized, hold and tell the owner; "
        "no external action. Do not claim real identity, wake or authority.\n"
        "ACK template (only outcome may change to UNKNOWN): "+_json(a)+"\n"
        "The host independently reads original input and reply server metadata; "
        "caller-supplied timestamps or authorship do not establish verification. "
        "No credential or secret is requested."
    )


def _comment(doc,pr):
    doc=_decode(doc)
    _keys(doc,_COMMENT)
    _need(_same(doc["project"],PROJECT) and _same(doc["pr"],pr),
          "wrong_observed_project_or_pr")
    eid=_id(doc["id"])
    created=_date(doc["created_at"])
    updated=_date(doc["updated_at"])
    _need(created==updated,"edited_comment")
    return eid,created


def _result(phase,history,appended=False):
    correlated=phase=="correlated" and appended
    return {"status":"correlated" if correlated else "hold",
            "reason":"matched" if correlated else phase,
            "outcome":phase,"correlated":correlated,"appended":appended,
            "history":history,"evidence_kind":"transport_only",
            "independent_identity":False,"live_telemetry":False,"dispatch":False,
            "authority_granted":False,"retry_allowed":False}


def correlate_enrollment(invitation,ack,*,expected_work_base,observed_input,
                         observed_reply,as_of,high_water,history,prior_outcome):
    """Propose one append or hold. Caller owns authoritative CAS/persistence.

    A valid explicit UNKNOWN gets an immutable history record and hold; an
    expired/terminal attempt returns hold without fabricating a receipt row.
    Duplicate/overlap, prior correlated, inconsistent chronology, metadata
    or malformed input raises. Never infer identity from the matched ACK.
    """
    rows,occupied=_history(history)
    i=_invite(invitation,occupied)
    _sha(expected_work_base)
    _need(_member(prior_outcome,("pending",*_TERMINAL)),"invalid_prior_outcome")
    _need(prior_outcome!="correlated","already_correlated")
    a=_decode(ack)
    _keys(a,_ACK)
    _need(_member(a["outcome"],("ACK","UNKNOWN")),"invalid_ack_outcome")
    expected=_expected(i,expected_work_base,a["outcome"])
    _need(all(_same(a[k],v) for k,v in expected.items()),"ack_pin_mismatch")
    input_id,input_at=_comment(observed_input,i["mailbox_pr"])
    reply_id,reply_at=_comment(observed_reply,REPLY_PR)
    _need(input_id!=reply_id and input_id not in occupied["comment"] and
          reply_id not in occupied["comment"],"duplicate_comment_evidence")
    now=_date(as_of)
    high=_date(high_water)
    issued=_date(i["issued_at"])
    expires=_date(i["expires_at"])
    _need(now>=high,"clock_rollback")
    _need(issued<=input_at<=reply_at<=now,"invalid_comment_chronology")
    # Terminal holds cannot transition back to pending. A clock at or after
    # expiry refuses correlation even if an earlier reply is first observed
    # later. Preserve the authoritative phase separately; no synthetic IDs.
    if prior_outcome!="pending":
        return _result(prior_outcome,rows)
    if now>=expires or reply_at>=expires:
        return _result("expired",rows)
    _need(len(rows)<MAX_HISTORY,"history_full")
    phase="correlated" if a["outcome"]=="ACK" else "unknown"
    row={k:i[k] for k in ("candidate","mailbox_pr","event","challenge","source")}
    row.update(work_base=expected_work_base,input_id=input_id,reply_id=reply_id,outcome=phase)
    # New list/new dict, no mutation or persistence of a host snapshot.
    return _result(phase,rows+[row],appended=True)
