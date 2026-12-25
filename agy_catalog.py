"""Conservative, read-only Antigravity catalog/usage evidence.

The two exact Neon mappings are from Google's model documentation:
https://antigravity.google/docs/models/
No other model or effort is inferred from a name, suffix, or display text.
The actual account must first be verified by the pinned official executable.
This module returns sanitized evidence only; it never writes a catalog.
"""
from datetime import datetime
import json
import math
import re


_MAX_TEXT = 512 * 1024
_PIN = re.compile(r"[0-9a-f]{64}")
_MAPPING = {"gemini-4-neon-xhigh":"xhigh", "gemini-4-neon":"high"}
# Recognizable model-family tokens only; no arbitrary account aliases.
_MODEL = re.compile(r"(?:(?:google|anthropic|openai|deepseek|meta|mistral)/)?"
                    r"(?:gemini|claude|gpt|deepseek|llama|mistral|qwen|grok|o[134])"
                    r"(?:[-.][a-z0-9][a-z0-9._-]{0,87})")
_EFFORT_ORDER = ("minimal","low","medium","high","xhigh","ultra","max")
_SGR = re.compile(r"\x1b\[[0-9;]*m")
_NEGATIVE = re.compile(r"(?i)\b(?:unavailable|disabled|unsupported|not\s+available|not\s+enabled|"
                       r"not\s+supported|not\s+found|not\s+recognized|not\s+a\s+valid|invalid|unrecognized|"
                       r"quota\s+exhausted|deprecated|restricted|blocked|inactive)\b")
_DENIED_SECTION = re.compile(r"(?i)^(?:(?:unavailable|disabled|inactive|unsupported|restricted|blocked)\s+models|models\s+(?:unavailable|disabled|inactive|unsupported|restricted|blocked))\s*:?$")
_ALLOWED_SECTION = re.compile(r"(?i)^(?:(?:available|enabled|active)\s+models|models\s+(?:available|enabled|active))\s*:?$")
_SECRET_ID = re.compile(r"(?i)(?:gh[pousr]_|github_pat_|glpat-|sk-(?:proj-)?)[a-z0-9_-]{12,}")
_AUTH_LOST = re.compile(r"(?i)\b(?:not logged in|not authenticated|not signed in|"
                        r"no active account|login required|permission denied|unauthorized)\b")
_EFFORT_LABEL = re.compile(r"(?i)\b(?:supported[\s_-]+efforts?|(?:reasoning|thinking)"
                            r"(?:[\s_-]+(?:effort|level))?|efforts?)\s*[:=]\s*([^;|\t]+)")
_RESET_ISO = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}"
                        r"(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})")


def _bounded(text):
    return type(text) is str and len(text) <= _MAX_TEXT


def _model_id(token):
    token = token.strip()
    if token.startswith("\x60") and token.endswith("\x60") and len(token)>2:
        token=token[1:-1]
    if len(token)<=96 and _MODEL.fullmatch(token) and ".." not in token and not _SECRET_ID.search(token):
        return token
    return None


def _levels(value):
    value=value.strip()
    if value.startswith("[") and value.endswith("]"):
        value=value[1:-1].strip()
    if not value:
        return set()
    parts=re.split(r"[\s,/]+", value.casefold())
    if not parts or any(p not in _EFFORT_ORDER for p in parts):
        return set()
    return set(parts)


def _head(s):
    return re.sub(r"[\s_-]+"," ",s.strip().strip("\x60").casefold())


def _plain(line):
    line = _SGR.sub("",line).strip()
    if any(ord(c)<32 and c!="\t" or ord(c)==127 for c in line):
        return ""
    # Recognized bullet markers must be separated from the ID.
    line = re.sub(r"^(?:[-*•✓✔]|\[[xX]\])\s+","",line,count=1)
    return line


def _row_id(line):
    # The identifier must begin the row, not be mentioned inside prose.
    m=re.match(r"^(\x60[^\x60]+\x60|[a-z0-9][a-z0-9./_-]*)(?=\s|:\s|$)",line)
    if not m:
        return None
    return _model_id(m.group(1))


def _tables(line):
    if "|" not in line and "│" not in line and "┃" not in line:
        return []
    return [s.strip() for s in line.replace("│","|").replace("┃","|").strip("|").split("|")]


def _col(headers, names):
    return next((i for i,h in enumerate(headers) if h in names),None)


def parse_models(text):
    """Return exact model IDs and evidenced efforts; unrecognized rows are ignored."""
    if not _bounded(text) or _AUTH_LOST.search(_SGR.sub("",text)):
        return {}
    found={}
    denied=set()
    header=None
    section_denied=False
    for raw in text.splitlines():
        line=_plain(raw)
        if not line:
            continue
        if _DENIED_SECTION.fullmatch(line):
            section_denied=True
            header=None
            continue
        if _ALLOWED_SECTION.fullmatch(line):
            section_denied=False
            header=None
            continue
        model=None
        evidence=set()
        effort_present=False
        negative=section_denied or bool(_NEGATIVE.search(line))
        cells=_tables(line)
        if cells:
            headers=[_head(c) for c in cells]
            id_col=_col(headers,{"model id","model","id","identifier","model identifier"})
            effort_col=_col(headers,{"effort","efforts","supported efforts","reasoning effort",
                                     "reasoning level","thinking effort","thinking level"})
            status_col=_col(headers,{"availability","status","available","enabled"})
            if id_col is not None and (effort_col is not None or status_col is not None
                                      or len(cells)>1):
                header=(id_col,effort_col,status_col,len(cells))
                continue
            if all(re.fullmatch(r"[-: =]*",c) for c in cells):
                continue
            if header is not None:
                id_col,effort_col,status_col,count=header
                if len(cells)!=count:
                    continue
                model=_model_id(cells[id_col])
                if effort_col is not None:
                    effort_present=True
                    evidence=_levels(cells[effort_col])
                if status_col is not None:
                    status=_head(cells[status_col])
                    if status not in {"available","enabled","yes","true","ready","active","ok"}:
                        negative=True
            else:
                model=_model_id(cells[0])
        else:
            header=None
            model=_row_id(line)
        if model is None:
            continue
        explicit=_EFFORT_LABEL.search(line)
        if explicit:
            effort_present=True
            if not evidence:
                evidence=_levels(explicit.group(1))
        if negative:
            denied.add(model)
            found.pop(model,None)
            continue
        if model in denied:
            continue
        if model in _MAPPING:
            mapped=_MAPPING[model]
            if effort_present and mapped not in evidence:
                # A contradictory observed row is not a confirmed mapping.
                denied.add(model)
                found.pop(model,None)
                continue
            evidence={mapped}
        if evidence:
            found.setdefault(model,set()).update(evidence)
    return {k:[level for level in _EFFORT_ORDER if level in found[k]] for k in sorted(found)}


def _unknown_quota(reason="usage_shape_unverified"):
    return {"state":"unknown","unit":None,"reason":reason}


def _unique_pairs(pairs):
    out={}
    for k,v in pairs:
        if k in out:
            raise ValueError("duplicate key")
        out[k]=v
    return out


def _no_nonfinite(_):
    raise ValueError("nonfinite")


def _reset(value):
    if type(value) is not str or not _RESET_ISO.fullmatch(value):
        return False
    try:
        dt=datetime.fromisoformat(value.replace("Z","+00:00"))
        return dt.tzinfo is not None
    except (ValueError,TypeError):
        return False


def parse_usage(text):
    """Accept only explicit percent fields and a validated optional ISO reset.

    This is deliberately not a reconstruction of a provider response schema.
    Untested/other response shapes, fractions, unspecified units and numeric
    reset times are UNKNOWN rather than guessed. No identity fields are returned.
    """
    if not _bounded(text):
        return _unknown_quota()
    try:
        obj=json.loads(text.strip(),object_pairs_hook=_unique_pairs,parse_constant=_no_nonfinite)
    except (ValueError,TypeError,RecursionError):
        return _unknown_quota()
    if type(obj) is not dict:
        return _unknown_quota()
    if set(obj)=={"quota"} and type(obj["quota"]) is dict:
        obj=obj["quota"]
    aliases={"usedPercent":"used_percent","percentUsed":"used_percent","used_percent":"used_percent",
             "remainingPercent":"remaining_percent","percentRemaining":"remaining_percent",
             "remaining_percent":"remaining_percent","resetAt":"reset_at","resetTime":"reset_at",
             "reset_at":"reset_at","reset_time":"reset_at"}
    values={}
    for k,v in obj.items():
        dest=aliases.get(k)
        if dest is None or dest in values:
            return _unknown_quota()
        if dest=="reset_at":
            if not _reset(v):
                return _unknown_quota()
        elif type(v) not in (int,float) or not 0<=v<=100 or not math.isfinite(v):
            return _unknown_quota()
        values[dest]=v
    if not ({"used_percent","remaining_percent"} & values.keys()):
        return _unknown_quota()
    if {"used_percent","remaining_percent"} <= values.keys():
        if not math.isclose(values["used_percent"]+values["remaining_percent"],100,rel_tol=0,abs_tol=0.1):
            return _unknown_quota()
    return {"state":"known","unit":"percent",**values}


def _result(state, reason, models=None, quota=None):
    return {"state":state,"models":{} if models is None else models,
            "quota":_unknown_quota("not_probed") if quota is None else quota,
            "reason":reason}


def refresh_agy(route:dict)->dict:
    # Lazy import allows agent_cli to expose this function without cyclic startup.
    import agent_cli
    if type(route) is not dict or route.get("provider","agy")!="agy":
        return _result("blocked","invalid_route")
    pin=route.get("sha256")
    if type(pin) is not str or not _PIN.fullmatch(pin):
        return _result("blocked","invalid_route_pin")
    try:
        path=agent_cli.local_path(route.get("executable",""))
        if not path.is_file():
            return _result("blocked","official_executable_unavailable")
        exe=str(path)
    except (OSError,ValueError,TypeError):
        return _result("blocked","official_executable_unavailable")

    def pinned():
        try:
            return agent_cli._sha(exe)==pin
        except (OSError,ValueError,TypeError):
            return False

    if not pinned():
        return _result("blocked","binary_changed")
    try:
        auth=agent_cli._auth_status("agy",exe)
    except Exception:
        auth=None
    if auth!="subscription":
        # Deliberately never probe a list or quota after unverified auth.
        return _result("blocked","native_subscription_login_unverified")
    if not pinned():
        return _result("blocked","binary_changed")
    try:
        status,raw=agent_cli._probe([exe,"models"])
    except Exception:
        status,raw=None,""
    if _bounded(raw) and _AUTH_LOST.search(_SGR.sub("",raw)):
        return _result("blocked","native_subscription_login_unverified")
    models=parse_models(raw) if type(status) is int and status==0 else {}
    if not pinned():
        return _result("blocked","binary_changed")
    try:
        status,raw=agent_cli._probe([exe,"usage","--json"])
    except Exception:
        status,raw=None,""
    if _bounded(raw) and _AUTH_LOST.search(_SGR.sub("",raw)):
        return _result("blocked","native_subscription_login_unverified")
    quota=parse_usage(raw) if type(status) is int and status==0 else _unknown_quota("usage_probe_unavailable")
    if models:
        reason="models_verified" if quota["state"]=="known" else "models_verified_quota_unknown"
        return _result("ok",reason,models,quota)
    return _result("unknown","no_confirmed_models",{},quota)
