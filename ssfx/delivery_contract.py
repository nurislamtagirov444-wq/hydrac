"""Pure Z13 delivery binding. No storage, I/O, dispatch, polling or authorization.
A trusted host must authenticate independently, bind the actual local account
authorization incarnation and target tab/chat, and compare the current owner
journal, exact compiled task and payload. Opaque labels are correlation fields,
not credentials or proof of identity. Never persist full prompts or secrets here.
"""
from dataclasses import dataclass, fields
import hashlib
import hmac
import json
import re

from .task_journal import validate as validate_journal
from .task_protocol import _unpack

class DeliveryError(ValueError):
    def __init__(self, code):
        super().__init__(code)
        self.code=code

def _need(condition,code):
    if not condition:raise DeliveryError(code)

_ID=re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}\Z",re.ASCII)
_MODEL=re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,255}\Z",re.ASCII)
_SHA40=re.compile(r"[a-f0-9]{40}\Z",re.ASCII)
_SHA64=re.compile(r"[a-f0-9]{64}\Z",re.ASCII)
_TRANSPORTS=frozenset({"dot_mailbox","ui_observed","documented_api","fixture"})
# Explicit UI lane names are not API provider capability claims.
_UI=frozenset({"studio_ui","studio_web","aistudio","ai_studio","aistudio_ui","ai_studio_ui",
               "aistudio_web","ai_studio_web","google_ai_studio","aninexus","aninexus_ui",
               "gemini_ui","gemini_apps","gemini_web","chatgpt_ui","chatgpt_web","chatgpt_apps","dot_ui","dot_web"})
_RECIPIENTS=frozenset({f"D{team}-{i:02}" for team,count in ((1,7),(2,5),(3,5)) for i in range(1,count+1)}|{"D1","D2","D3"})
_BINDING=("provider","account_alias","account_revision","model","effort","catalog_rev","transport","host_id","tab_id","chat_id")
_CONTEXT=("task_id","spec_rev","source_sha","operation_id","payload_sha256","nonce_sha256")
_RECEIPT=frozenset({"intent_sha256","operation_id","source","outcome","evidence_sha256"})
_OUTCOMES=frozenset({"delivered","observed","unknown","definitive_non_execution"})

def _ident(value):
    return type(value) is str and _ID.fullmatch(value) is not None

def _hex(value,pattern):
    return type(value) is str and pattern.fullmatch(value) is not None

def _canonical(value):
    return json.dumps(value,ensure_ascii=True,allow_nan=False,sort_keys=True,separators=(",",":")).encode("ascii")

@dataclass(frozen=True)
class DeliveryIntent:
    owner_task: int
    recipient: str
    task_id: str
    spec_rev: str
    source_sha: str
    provider: str
    account_alias: str
    account_revision: str
    model: str
    effort: str
    catalog_rev: str
    transport: str
    host_id: str
    tab_id: str | None
    chat_id: str | None
    payload_sha256: str
    nonce_sha256: str
    operation_id: str

    def __post_init__(self):
        _need(type(self.owner_task) is int and 1<=self.owner_task<=10000,"invalid_owner_task")
        _need(type(self.recipient) is str and self.recipient in _RECIPIENTS,"invalid_recipient")
        prefix=f"Z{self.owner_task}"
        _need(_ident(self.task_id) and (self.task_id==prefix or self.task_id.startswith(prefix+"-") and len(self.task_id)>len(prefix)+1),"wrong_task_lineage")
        for value in (self.provider,self.account_alias,self.account_revision,self.effort,self.catalog_rev,self.host_id,self.operation_id):
            _need(_ident(value),"invalid_opaque_id")
        _need(type(self.model) is str and _MODEL.fullmatch(self.model) is not None
              and all(p not in ("",".","..") for p in self.model.split("/"))
              and "://" not in self.model,"invalid_model")
        _need(_hex(self.source_sha,_SHA40) and _hex(self.spec_rev,_SHA64),"invalid_revision")
        _need(_hex(self.payload_sha256,_SHA64) and _hex(self.nonce_sha256,_SHA64),"invalid_digest")
        _need(type(self.transport) is str and self.transport in _TRANSPORTS,"unsupported_transport")
        lane=self.provider.lower().replace("-","_").replace(".","_")
        if self.transport=="ui_observed":
            _need(lane in _UI and _ident(self.tab_id) and _ident(self.chat_id),"ui_binding_required")
        else:
            _need(self.tab_id is None and self.chat_id is None,"unexpected_ui_binding")
            _need(lane not in _UI or self.transport=="fixture","ui_provider_wrong_transport")

    def as_dict(self):
        return {f.name:getattr(self,f.name) for f in fields(self)}

    @property
    def sha256(self):
        return hashlib.sha256(_canonical(self.as_dict())).hexdigest()

    @property
    def binding(self):
        return {k:getattr(self,k) for k in _BINDING}

    @property
    def context_binding(self):
        return {**{k:getattr(self,k) for k in _CONTEXT},"intent_sha256":self.sha256}

_INTENT=frozenset(f.name for f in fields(DeliveryIntent))

def validate_intent(raw,journal):
    """Check exact shape and active owner task. The supplied journal is host-trusted input."""
    _need(type(raw) is dict and set(raw)==_INTENT,"invalid_intent_fields")
    intent=DeliveryIntent(**raw)
    try:current=validate_journal(journal)
    except (ValueError,TypeError,KeyError,AttributeError,RecursionError):raise DeliveryError("invalid_journal") from None
    _need(current==intent.owner_task and journal["tasks"][current-1]["implementation"]=="in_progress","owner_task_not_active")
    _need(len(_canonical(intent.as_dict()))<=4096,"intent_size")
    return intent

def validate_compiled_intent(intent,compiled,payload_bytes):
    """Check canonical compiled task and the exact submitted byte digest.
    Does not prove host account, permissions, source Git contents, or successful execution.
    A host must still validate its actual rendered context and nonce before sending.
    """
    _need(type(intent) is DeliveryIntent,"validated_intent_required")
    try:_unpack(compiled)
    except (ValueError,TypeError,KeyError,UnicodeError,RecursionError):raise DeliveryError("invalid_compiled_task") from None
    _need(compiled["id"]==intent.task_id and compiled["spec_rev"]==intent.spec_rev,"compiled_task_mismatch")
    for key in ("provider","account_alias","model","effort","catalog_rev"):
        _need(compiled["route"][key]==getattr(intent,key),"compiled_route_mismatch")
    _need(type(payload_bytes) is bytes and 0<len(payload_bytes)<=65536,"invalid_payload")
    _need(hmac.compare_digest(hashlib.sha256(payload_bytes).hexdigest(),intent.payload_sha256),"payload_digest_mismatch")
    return True

def validate_receipt(intent,raw,*,trusted_source,observed_binding,observed_context):
    """Correlate a host-supplied receipt; never independently attest a provider.
    Identity/authentication, independently observing the route and actual context,
    and evidence classification remain the caller's duty; echoing the intended metadata
    is not observation. Non-UI mailbox/API chat continuity is not established by this
    contract. Unknown and even definitive-non-execution do not authorize a retry.
    """
    _need(type(intent) is DeliveryIntent,"validated_intent_required")
    _need(type(raw) is dict and set(raw)==_RECEIPT,"invalid_receipt_fields")
    _need(_hex(raw["intent_sha256"],_SHA64) and hmac.compare_digest(raw["intent_sha256"],intent.sha256),"receipt_intent_mismatch")
    _need(_ident(raw["operation_id"]) and raw["operation_id"]==intent.operation_id,"receipt_operation_mismatch")
    _need(_ident(trusted_source) and trusted_source==intent.host_id and _ident(raw["source"]) and raw["source"]==trusted_source,"receipt_source_mismatch")
    outcome=raw["outcome"]
    _need(type(outcome) is str and outcome in _OUTCOMES and _hex(raw["evidence_sha256"],_SHA64),"invalid_receipt_outcome")
    if observed_binding is None:
        _need(outcome=="unknown","observed_binding_required")
    else:
        _need(type(observed_binding) is dict and set(observed_binding)==set(_BINDING)
              and all(type(observed_binding[k]) is type(v) and observed_binding[k]==v for k,v in intent.binding.items()),"observed_binding_mismatch")
    if observed_context is None:
        _need(outcome=="unknown","observed_context_required")
    else:
        expected=intent.context_binding
        _need(type(observed_context) is dict and set(observed_context)==set(expected)
              and all(type(observed_context[k]) is type(v) and observed_context[k]==v for k,v in expected.items()),"observed_context_mismatch")
    return {"intent_sha256":intent.sha256,"operation_id":intent.operation_id,"source":trusted_source,
            "status":outcome,"evidence_sha256":raw["evidence_sha256"],"verified_live":False,
            "identity_attested":False,"retry_allowed":False}
