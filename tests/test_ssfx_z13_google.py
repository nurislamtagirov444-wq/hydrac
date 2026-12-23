"""Synthetic Z13 bound UI queue tests; no provider, login, network or dispatch."""
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ssfx.delivery_contract import validate_intent
from ssfx.google_queue import GoogleQueue, QueueError
from ssfx.google_ui_receipt import validate_ui_preflight

NONCE = "a" * 32
def digest(value):
    return hashlib.sha256(value.encode("ascii")).hexdigest()

def active_journal():
    return {"schema": 1, "tasks": [
        {"number": i, "reported": i < 13,
         "implementation": "tested" if i < 13 else "in_progress",
         "evidence": ["fixture"]} for i in range(1,14)]}

def fixture():
    journal = active_journal()
    raw = {"owner_task": 13, "recipient": "D1-01", "task_id": "Z13-google",
           "spec_rev": "b"*64, "source_sha": "c"*40, "provider": "studio_ui",
           "account_alias": "fixture-account", "account_revision": "acct-v1",
           "model": "gemini-4-neon", "effort": "xhigh", "catalog_rev": "v1",
           "transport": "ui_observed", "host_id": "host-a", "tab_id": "tab-a",
           "chat_id": "chat-a", "payload_sha256": digest("fixture:"+NONCE),
           "nonce_sha256": digest(NONCE), "operation_id": "op-a"}
    intent = validate_intent(raw, journal)
    config = validate_ui_preflight(request_id=intent.operation_id, source="studio_ui",
        requested_model=intent.model, requested_effort=intent.effort,
        observed_model=intent.model, observed_effort_label="Extra High",
        no_api_key_selected=True, expected_nonce_sha256=intent.nonce_sha256,
        payload_sha256=intent.payload_sha256, policy="ui_observed",
        ui_observation_authorized=True)
    route = {"provider":intent.provider,"account":intent.account_alias,
             "model":intent.model,"effort":intent.effort}
    return journal,intent,config,route

class BoundGoogleTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"queue.db";self.q=GoogleQueue(self.path)
        self.j,self.i,self.cfg,self.route=fixture()
        self.cap={**self.route,"catalog_revision":"v1"}
        self.q.configure(self.i.account_alias,requests_per_minute=30,max_inflight=1,
                         max_calls=5,max_units=50)
        self.q.authorize_bound_ui(self.i.account_alias,owner_authorized=True)

    def rejected(self,code,fn,*args,**kwargs):
        with self.assertRaises(QueueError) as cx:fn(*args,**kwargs)
        self.assertEqual(cx.exception.code,code)

    def common(self,**changes):
        args=dict(intent=self.i,journal=self.j,observed_binding=self.i.binding,
                  observed_context=self.i.context_binding)
        args.update(changes);return args

    def enqueue(self,**changes):
        args=self.common(**changes);intent=args.pop("intent")
        return self.q.enqueue_bound_ui(intent,self.cfg,self.route,
            reserve_units=5,catalog_revision="v1",**args)

    def claim(self,**changes):
        return self.q.claim_bound_ui(self.i.operation_id,self.cap,self.cfg,
            confirmed_payload_sha256=self.i.payload_sha256,**self.common(**changes))

    def consume(self,lease,**changes):
        return self.q.recheck_bound_ui(self.i.operation_id,lease,capabilities=self.cap,
            config=self.cfg,confirmed_payload_sha256=self.i.payload_sha256,**self.common(**changes))

    def receipt(self,outcome):
        return {"intent_sha256":self.i.sha256,"operation_id":self.i.operation_id,
                "source":self.i.host_id,"outcome":outcome,"evidence_sha256":digest(outcome)}

    def settle(self,lease=None,outcome="observed",**changes):
        args=dict(intent=self.i,receipt=self.receipt(outcome),trusted_source=self.i.host_id,
                  observed_binding=self.i.binding,observed_context=self.i.context_binding)
        if outcome=="observed":
            args.update(response_present=True,observed_nonce=NONCE)
        args.update(changes)
        if lease is None:return self.q.settle_bound_unknown(self.i.operation_id,**args)
        return self.q.finish_bound_ui(self.i.operation_id,lease,**args)

    def test_exact_attempt_and_durable_one_shot(self):
        self.assertEqual(self.enqueue()["state"],"queued")
        self.assertEqual(self.enqueue()["state"],"queued")
        self.rejected("ui_bound_mode_required",self.q.claim_ui,self.i.operation_id,
                      self.cap,self.cfg,confirmed_payload_sha256=self.i.payload_sha256)
        lease=self.claim()["lease"]
        self.rejected("not_queued",self.claim)
        self.rejected("ui_bound_mode_required",self.q.finish_ui,self.i.operation_id,
                      lease,outcome="unknown",response_present=False)
        self.assertTrue(self.consume(lease)["pre_send_consumed"])
        self.q=GoogleQueue(self.path)
        self.rejected("pre_send_already_consumed",self.consume,lease)
        self.assertEqual(self.settle(lease)["state"],"received_ui_observed")
        self.rejected("not_dispatching",self.settle,lease)
        out=self.q.get(self.i.operation_id)
        self.assertFalse(out["retry_allowed"]);self.assertFalse(out["verified_live"])
        self.assertFalse(out["model_identity_attested"])

    def test_wrong_tab_chat_account_context_never_consume(self):
        for key in ("tab_id","chat_id","account_alias","account_revision","host_id"):
            self.rejected("ui_route_binding_mismatch",self.enqueue,
                          observed_binding={**self.i.binding,key:"other"})
        self.rejected("ui_context_binding_mismatch",self.enqueue,
                      observed_context={**self.i.context_binding,"spec_rev":"e"*64})
        self.enqueue()
        self.rejected("ui_context_binding_mismatch",self.claim,
                      observed_context={**self.i.context_binding,"payload_sha256":"e"*64})
        lease=self.claim()["lease"]
        self.rejected("ui_route_binding_mismatch",self.consume,lease,
                      observed_binding={**self.i.binding,"tab_id":"other"})
        self.assertFalse(self.q.get(self.i.operation_id)["pre_send_consumed"])
        self.assertTrue(self.consume(lease)["pre_send_consumed"])
        self.rejected("ui_context_binding_mismatch",self.settle,lease,
                      observed_context={**self.i.context_binding,"source_sha":"e"*40})
        self.assertEqual(self.settle(lease)["state"],"received_ui_observed")

    def test_revocation_and_unknown_hold_no_legacy_fallback(self):
        self.enqueue()
        lease=self.claim()["lease"]
        self.q.revoke_ui(self.i.account_alias)
        self.rejected("ui_observation_not_authorized",self.consume,lease)
        self.q.authorize_bound_ui(self.i.account_alias,owner_authorized=True)
        self.consume(lease)
        self.assertEqual(self.q.recover(self.i.operation_id,worker_stopped=True)["state"],"unknown")
        self.rejected("not_queued",self.claim)
        self.rejected("ui_bound_mode_required",self.q.settle_unknown,self.i.operation_id,
                      provider_settled=True)
        self.rejected("ui_bound_mode_required",self.q.enqueue_ui,self.cfg,self.route,
                      reserve_units=5,catalog_revision="v1")
        self.assertEqual(self.settle(outcome="unknown",observed_binding=None,
                                    observed_context=None)["state"],"unknown")
        self.assertEqual(self.settle()["state"],"received_ui_observed")

    def test_nonce_mismatch_and_old_exact_readback(self):
        self.enqueue();lease=self.claim()["lease"];self.consume(lease)
        self.assertEqual(self.settle(lease,observed_nonce="b"*32)["state"],"unknown")
        self.assertEqual(self.settle()["state"],"received_ui_observed")
        self.rejected("not_unknown",self.settle)

if __name__=="__main__":unittest.main()
