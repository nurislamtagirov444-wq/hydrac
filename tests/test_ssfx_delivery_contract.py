import dataclasses
import hashlib
import unittest

from ssfx.delivery_contract import DeliveryError, DeliveryIntent, validate_intent, validate_receipt, validate_compiled_intent
from ssfx.task_protocol import compile_task

def journal():
    return {"schema":1,"tasks":[{"number":1,"reported":False,"implementation":"in_progress","evidence":["fixture"]},
        {"number":2,"reported":False,"implementation":"queued","evidence":["fixture"]}]}

def raw(**changes):
    v={"owner_task":1,"recipient":"D2-01","task_id":"Z1-probe","spec_rev":"1"*64,"source_sha":"2"*40,
        "provider":"studio_ui","account_alias":"acct-fixture","account_revision":"auth-1","model":"gemini-4-neon","effort":"high",
        "catalog_rev":"cat-1","transport":"ui_observed","host_id":"host-fixture","tab_id":"tab-fixture","chat_id":"chat-fixture",
        "payload_sha256":"3"*64,"nonce_sha256":"4"*64,"operation_id":"op-fixture"}
    v.update(changes);return v

def receipt(i,**changes):
    v={"intent_sha256":i.sha256,"operation_id":i.operation_id,"source":i.host_id,
       "outcome":"observed","evidence_sha256":"5"*64}
    v.update(changes);return v

class DeliveryContractTests(unittest.TestCase):
    def make(self,**changes):return validate_intent(raw(**changes),journal())
    def test_exact_immutable_intent_and_context(self):
        i=self.make();self.assertEqual(i.as_dict(),raw())
        self.assertEqual(i.sha256,validate_intent(dict(reversed(list(raw().items()))),journal()).sha256)
        self.assertEqual(i.context_binding["intent_sha256"],i.sha256)
        i.binding["tab_id"]="different";i.context_binding["operation_id"]="different"
        self.assertEqual(i.tab_id,"tab-fixture");self.assertEqual(i.operation_id,"op-fixture")
        with self.assertRaises(dataclasses.FrozenInstanceError):i.tab_id="new"
        self.assertEqual(DeliveryIntent(**i.as_dict()),i)
    def test_every_bound_field_changes_digest(self):
        baseline=self.make()
        for name,value in [("recipient","D3-01"),("task_id","Z1-other"),("spec_rev","6"*64),("source_sha","6"*40),
            ("account_alias","acct-other"),("account_revision","auth-2"),("provider","aninexus"),("model","gemini-other"),
            ("effort","xhigh"),("catalog_rev","cat-2"),("host_id","host-other"),("tab_id","tab-other"),("chat_id","chat-other"),
            ("payload_sha256","6"*64),("nonce_sha256","6"*64),("operation_id","op-other")]:
            with self.subTest(field=name):self.assertNotEqual(self.make(**{name:value}).sha256,baseline.sha256)
    def test_future_task_missing_route_and_private_fields_rejected(self):
        for changes in [{"owner_task":2,"task_id":"Z2"},{"owner_task":True},{"task_id":"Z10"},{"recipient":"D2-06"},
            {"transport":"unknown"},{"tab_id":None},{"chat_id":None},{"account_revision":""},{"host_id":"https://host"},
            {"source_sha":"HEAD"},{"spec_rev":"f"*40},{"payload_sha256":"f"*63},{"nonce_sha256":"F"*64},
            {"api_key":"private"},{"model":"x"*257},{"account_alias":"x"*97},{"effort":"a\nb"}]:
            with self.subTest(fields=list(changes)),self.assertRaises(DeliveryError):self.make(**changes)
        j=journal();j["tasks"][0]["implementation"]="queued"
        with self.assertRaises(DeliveryError):validate_intent(raw(),j)
        j=journal();j["tasks"][1]["implementation"]="in_progress"
        with self.assertRaises(DeliveryError):validate_intent(raw(),j)
    def test_non_ui_cannot_reuse_ui_route(self):
        with self.assertRaises(DeliveryError):self.make(transport="documented_api",tab_id=None,chat_id=None)
        with self.assertRaises(DeliveryError):self.make(transport="documented_api",provider="gemini")
        i=self.make(transport="documented_api",provider="gemini",tab_id=None,chat_id=None)
        self.assertIsNone(i.chat_id)
    def test_receipt_requires_same_intent_operation_trusted_source_and_route(self):
        i=self.make()
        valid=validate_receipt(i,receipt(i),trusted_source=i.host_id,observed_binding=i.binding,observed_context=i.context_binding)
        self.assertEqual(valid["status"],"observed")
        self.assertFalse(valid["verified_live"]);self.assertFalse(valid["identity_attested"]);self.assertFalse(valid["retry_allowed"])
        for ch in [{"intent_sha256":"6"*64},{"operation_id":"other"},{"source":"other"},{"outcome":"done"},{"evidence_sha256":"bad"},{"runtime_model":"claimed"}]:
            with self.subTest(fields=list(ch)),self.assertRaises(DeliveryError):
                validate_receipt(i,receipt(i,**ch),trusted_source=i.host_id,observed_binding=i.binding,observed_context=i.context_binding)
        for k in i.binding:
            b=i.binding;b[k]="different"
            with self.subTest(binding=k),self.assertRaises(DeliveryError):
                validate_receipt(i,receipt(i),trusted_source=i.host_id,observed_binding=b,observed_context=i.context_binding)
        with self.assertRaises(DeliveryError):validate_receipt(i,receipt(i),trusted_source="another-host",observed_binding=i.binding,observed_context=i.context_binding)
        with self.assertRaises(DeliveryError):validate_receipt(i,receipt(i),trusted_source=i.host_id,observed_binding=None,observed_context=None)
    def test_receipt_requires_exact_independently_observed_context(self):
        i=self.make()
        for k in i.context_binding:
            b=i.context_binding;b[k]="different"
            for outcome in ("delivered","observed","definitive_non_execution","unknown"):
                with self.subTest(field=k,outcome=outcome),self.assertRaises(DeliveryError):
                    validate_receipt(i,receipt(i,outcome=outcome),trusted_source=i.host_id,observed_binding=i.binding,observed_context=b)
        with self.assertRaises(DeliveryError):
            validate_receipt(i,receipt(i),trusted_source=i.host_id,observed_binding=i.binding,observed_context=None)
        with self.assertRaises(DeliveryError):
            validate_receipt(i,receipt(i),trusted_source=i.host_id,observed_binding=None,observed_context=i.context_binding)
    def test_unknown_does_not_authorize_retry(self):
        i=self.make()
        r=validate_receipt(i,receipt(i,outcome="unknown"),trusted_source=i.host_id,observed_binding=None,observed_context=None)
        self.assertEqual(r["status"],"unknown");self.assertFalse(r["retry_allowed"])
        r=validate_receipt(i,receipt(i,outcome="definitive_non_execution"),trusted_source=i.host_id,observed_binding=i.binding,observed_context=i.context_binding)
        self.assertFalse(r["retry_allowed"])
    def test_compiled_task_and_payload_binding(self):
        c=compile_task({"v":1,"id":"Z1-probe","role":"worker","goal":"fixture", "input_refs":[],"constraints":["No live requests"],
            "accept":[{"id":"check","criterion":"offline only"}],"deliverable":"receipt"},
            {"provider":"studio_ui","account_alias":"acct-fixture","model":"gemini-4-neon","effort":"high","catalog_rev":"cat-1",
            "current_catalog_rev":"cat-1","tool_grants":[]})
        payload=c["prompt"].encode("utf-8")
        i=self.make(spec_rev=c["spec_rev"],payload_sha256=hashlib.sha256(payload).hexdigest())
        self.assertTrue(validate_compiled_intent(i,c,payload))
        with self.assertRaises(DeliveryError):validate_compiled_intent(i,c,payload+b"!")
        with self.assertRaises(DeliveryError):validate_compiled_intent(self.make(),c,payload)
        c["prompt"]="changed"
        with self.assertRaises(DeliveryError):validate_compiled_intent(i,c,payload)
