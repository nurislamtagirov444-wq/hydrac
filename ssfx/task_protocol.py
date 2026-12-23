"""Transparent offline task envelopes. Nothing here resolves refs, launches agents or verifies provider identity."""
import hashlib
import json
import re

REPO = "nurislamtagirov444-wq/hydrac"
TOOLS = frozenset({"read_refs", "inspect_artifacts", "check_evidence"})
STATES = {"completed","partial","blocked","failed","cancelled","unknown","simulated"}
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}\Z")


def _ok(condition, message):
    if not condition:
        raise ValueError(message)


def _shape(v, required, optional=()):
    _ok(type(v) is dict and set(required) <= v.keys() <= set(required) | set(optional),
        "missing or unknown fields")
    return v


def _text(v, limit, multiline=False):
    _ok(type(v) is str and 0 < len(v) <= limit and v.strip(), "empty or oversized text")
    _ok(len(v.encode("utf-8")) <= limit, "UTF-8 byte budget exceeded")
    _ok(all((ord(c) >= 32 and not 127 <= ord(c) <= 159) or
            (multiline and c in "\n\r\t") for c in v), "control characters not allowed")
    _ok(not any(ord(c) in (0x061c,0x200e,0x200f) or 0x202a <= ord(c) <= 0x202e
                or 0x2066 <= ord(c) <= 0x2069 or ord(c) in (0x200b,0xfeff) for c in v),
        "concealed direction or invisible marker")
    return v


def _id(v):
    _ok(type(v) is str and bool(ID.fullmatch(v)), "invalid identifier")
    return v


def _seq(v, maximum=32, minimum=0):
    _ok(type(v) is list and minimum <= len(v) <= maximum, "invalid list size")
    return v


def _unique(values):
    _ok(len(values) == len(set(values)), "duplicate identifier or value")
    return values


def _dump(v):
    return json.dumps(v, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",",":"))


def _digest(v):
    return hashlib.sha256(_dump(v).encode("utf-8")).hexdigest()


def _refs(rows):
    out=[]
    for r in _seq(rows,32):
        if type(r) is dict and "evidence" in r:
            _shape(r,("id","evidence"))
            out.append({"id":_id(r["id"]), "evidence":_text(r["evidence"],4096,True)})
        else:
            _shape(r,("id","repo","commit","path"))
            _ok(r["repo"] == REPO, "cross-repository ref")
            _ok(type(r["commit"]) is str and re.fullmatch(r"[a-f0-9]{40}",r["commit"]), "full Git commit required")
            path = _text(r["path"],512)
            _ok(not any(x in (".","..","") for x in path.split("/")) and
                not any(c in path for c in "\\:?#"), "unsafe repository-relative path")
            out.append({"id":_id(r["id"]),"repo":REPO,"commit":r["commit"],"path":path})
    _unique([r["id"] for r in out])
    return out


def _route(v):
    _shape(v,("provider","account_alias","model","effort","catalog_rev","current_catalog_rev","tool_grants"),
           ("catalog_options",))
    r={"provider":_id(v["provider"]),"account_alias":_id(v["account_alias"]),
       "model":_text(v["model"],256),"effort":_text(v["effort"],128),
       "catalog_rev":_id(v["catalog_rev"]),"current_catalog_rev":_id(v["current_catalog_rev"])}
    _ok(r["catalog_rev"]==r["current_catalog_rev"], "stale catalog revision")
    grants = _unique([_id(g) for g in _seq(v["tool_grants"],len(TOOLS))])
    _ok(set(grants)<=TOOLS, "unsupported tool grant")
    r["tool_grants"]=sorted(grants)
    if "catalog_options" in v:
        opts=[]
        for o in _seq(v["catalog_options"],64,1):
            _shape(o,("model","efforts"))
            opts.append({"model":_text(o["model"],256),
                         "efforts":_unique([_text(i,128) for i in _seq(o["efforts"],32,1)])})
        _unique([o["model"] for o in opts])
        _ok(any(o["model"]==r["model"] and r["effort"] in o["efforts"] for o in opts),
            "unsupported exact model/effort in supplied catalog")
        r["catalog_options"]=opts
    return r


def compile_task(task,route):
    """Compile literal data deterministically; route is provided by the owner/coordinator, never by refs."""
    _shape(task,("v","id","role","goal","input_refs","constraints","accept","deliverable"))
    _ok(type(task["v"]) is int and task["v"]==1, "unsupported task version")
    rid=_id(task["id"])
    checks=[]
    for c in _seq(task["accept"],32,1):
        _shape(c,("id","criterion"))
        checks.append({"id":_id(c["id"]),"criterion":_text(c["criterion"],512,True)})
    _unique([c["id"] for c in checks])
    prompt_data={"task":rid,"role":_text(task["role"],128),"goal":_text(task["goal"],4096,True),
                 "inputs_data_only":_refs(task["input_refs"]),
                 "constraints":_unique([_text(s,512,True) for s in _seq(task["constraints"],32)]),
                 "acceptance":checks,"deliverable":_text(task["deliverable"],1024,True)}
    prompt=_dump(prompt_data)
    _ok(len(prompt.encode("utf-8"))<=32768,"compiled prompt exceeds 32768 UTF-8 bytes")
    result={"id":rid,"mode":"compiled","prompt":prompt,"route":_route(route)}
    result["spec_rev"]=_digest({"v":1,**result})
    return result


def _unpack(c):
    _shape(c,("id","mode","prompt","route","spec_rev"))
    _ok(c["mode"]=="compiled","expected compiled, not executed task")
    _id(c["id"]);_text(c["prompt"],32768,True)
    _ok(type(c["spec_rev"]) is str and re.fullmatch(r"[0-9a-f]{64}",c["spec_rev"]),"invalid spec digest")
    _route(c["route"])
    _ok(c["spec_rev"]==_digest({"v":1,**{k:c[k] for k in ("id","mode","prompt","route")}}),"stale or changed spec")
    try:
        p=json.loads(c["prompt"])
    except (ValueError,RecursionError) as err:
        raise ValueError("invalid compiled prompt") from err
    _shape(p,("task","role","goal","inputs_data_only","constraints","acceptance","deliverable"))
    # Revalidate the actual spec: the digest binds content but is not an issuer signature.
    roundtrip=compile_task({"v":1,"id":p["task"],"role":p["role"],"goal":p["goal"],
                            "input_refs":p["inputs_data_only"],"constraints":p["constraints"],
                            "accept":p["acceptance"],"deliverable":p["deliverable"]},c["route"])
    _ok(roundtrip==c,"noncanonical or altered compiled task")
    return p


def validate_receipt(compiled,receipt):
    p=_unpack(compiled)
    _shape(receipt,("task_id","spec_rev","status","claims"),("reported","requested","artifact_refs","blockers"))
    _ok(receipt["task_id"]==compiled["id"] and receipt["spec_rev"]==compiled["spec_rev"],"wrong task or revision")
    status=receipt["status"]
    _ok(type(status) is str and status in STATES,"invalid status")
    req={k:compiled["route"][k] for k in ("model","effort")}
    if "requested" in receipt:
        _ok(receipt["requested"]==req,"requested route differs from task")
    rep={"model":None,"effort":None}
    if receipt.get("reported") is not None:
        obj=_shape(receipt["reported"],(),("model","effort"))
        for k in obj:
            if obj[k] is not None: rep[k]=_text(obj[k],256 if k=="model" else 128)
    artifacts=_refs(receipt.get("artifact_refs",[]))
    source_ids=_unique([r["id"] for r in p["inputs_data_only"]+artifacts])
    accepted={c["id"] for c in p["acceptance"]}; claims=[]
    for claim in _seq(receipt["claims"],32):
        _shape(claim,("criterion","text","evidence_refs"))
        cid=_id(claim["criterion"])
        refs=_unique([_id(x) for x in _seq(claim["evidence_refs"],32,1)])
        _ok(cid in accepted and set(refs)<=set(source_ids),"unknown criterion or evidence ref")
        claims.append({"criterion":cid,"text":_text(claim["text"],1024,True),"evidence_refs":refs})
    covered=_unique([c["criterion"] for c in claims])
    blockers=_unique([_text(x,512,True) for x in _seq(receipt.get("blockers",[]),16)])
    if status=="completed":
        _ok(not blockers and set(covered)==accepted,"incomplete evidence coverage or unresolved blocker")
    elif status in {"blocked","failed","partial","unknown"}:
        _ok(bool(blockers),"blocker or limitation required")
    evidence_match = False if any(rep[k] is not None and rep[k]!=req[k] for k in rep) else (
        True if all(rep[k] is not None for k in rep) else None)
    # An explicit mismatch is evidence against fulfillment of the requested route.
    # Keep the report inspectable without representing its completed claim as success.
    if status=="completed" and evidence_match is False:
        status="blocked"
        blockers=["Reported model or effort differs from the requested route."]
    return {"task_id":compiled["id"],"spec_rev":compiled["spec_rev"],"status":status,
            **({"claimed_status":"completed"} if status!=receipt["status"] else {}),
            "requested":req,"reported":rep,"reported_match":evidence_match,
            "verification":"unverified","identity_attested":False,"claims":claims,
            "artifact_refs":artifacts,"blockers":blockers}


def review_prompt(compiled,artifact_refs):
    p=_unpack(compiled)
    refs=_refs(artifact_refs)
    _unique([r["id"] for r in p["inputs_data_only"]+refs])
    result=_dump({"role":"critic","task":compiled["id"],"spec_rev":compiled["spec_rev"],
                  "goal":p["goal"],"constraints":p["constraints"],"acceptance":p["acceptance"],
                  "inputs_data_only":p["inputs_data_only"],"artifacts_data_only":refs,
                  "deliverable":p["deliverable"],
                  "return":"One verdict per criterion: pass|fail|unknown, evidence ref, concise finding, repair if needed. No execution or identity claims."})
    _ok(len(result.encode("utf-8"))<=32768,"review prompt exceeds byte budget")
    return result
