"""Bounded deterministic integration benchmarks for Z13; synthetic local fixtures only.

Latency uses observed local perf_counter_ns, not provider or network latency.
Sizes are UTF-8 bytes, not provider tokens or monetary savings.
"""
from collections import Counter, defaultdict
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import random
from tempfile import TemporaryDirectory
import time
import unittest

from ssfx.context_budget import ContextRecord, pack_context
from ssfx.task_protocol import compile_task
from ssfx.delivery_contract import validate_intent, validate_receipt, validate_compiled_intent, DeliveryError
from ssfx.coordination import InvalidEvent
from ssfx.relay_protocol import RelayStore
from ssfx.google_queue import GoogleQueue, QueueError
from ssfx.google_ui_receipt import validate_ui_preflight


SEED = 1301
FAMILIES = {"valid":16, "mismatch":16, "replay_order":16, "unknown_loss":16}
ROSTER = {
    "coord-fixture": ("coord-1", "coord-team", "coordinator"),
    "host-fixture": ("D2-01", "team-two", "worker"),
    "other-host": ("D3-01", "team-three", "worker"),
}
REPO = "fixture-owner/fixture-repo"
BASE = "a"*40
ROUTE = {"provider":"studio_ui", "account":"acct-fixture",
         "model":"gemini-4-neon", "effort":"high"}
CAP = {**ROUTE, "catalog_revision":"cat-1"}


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def journal():
    return {"schema":1,"tasks":[
        {"number":i,"reported":i<13,"implementation":"tested" if i<13 else
         ("in_progress" if i==13 else "queued"),"evidence":["synthetic-fixture"]}
        for i in range(1,15)]}


def case_fixture(family, i):
    # Independent deterministic inputs. No real account data or credential material.
    rng=random.Random(SEED+100*list(FAMILIES).index(family)+i)
    nonce="%032x" % rng.getrandbits(128)
    scope=("D2-01",)
    def row(rid,content,kind="context",authority="data",readers=scope,depends=()):
        return ContextRecord(record_id=rid,revision="v1",kind=kind,authority=authority,
                             scope=readers,content=content,provenance=("fixture-"+rid,),
                             depends_on=depends)
    pin=row("pin","Не отправлять вне изолированной синтетической проверки.","constraint","owner")
    goal=row("goal","Проверить синтетическую доставку %s-%d." % (family,i),"goal","owner",
             depends=(("pin","v1"),))
    note=row("note","Unrelated archive text " + "x"*600)
    hidden=row("hidden","SYNTHETIC_OTHER_SCOPE",readers=("D3-01",))
    packet=pack_context([pin,goal,note,hidden],recipient="D2-01",query="delivery fixture",
                        current_revisions={"pin":"v1","goal":"v1","note":"v1","hidden":"v1"},
                        required_ids=("pin","goal"),max_bytes=8192)
    if packet["selected_ids"]!=["goal","pin"] or "SYNTHETIC_OTHER_SCOPE" in packet["prompt"]:
        raise AssertionError("required context or recipient boundary changed")
    payload=packet["prompt"]+"\nSYNTHETIC-NONCE:"+nonce
    task_id="Z13-%s-%d" % (family,i)
    compiled=compile_task({"v":1,"id":task_id,"role":"reviewer","goal":goal.content,
        "input_refs":[{"id":"packed","evidence":packet["prompt"]}],"constraints":[pin.content],
        "accept":[{"id":"C1","criterion":"Synthetic digest and receipt match"}],
        "deliverable":"Synthetic observation only"},
        {"provider":ROUTE["provider"],"account_alias":ROUTE["account"],"model":ROUTE["model"],
         "effort":ROUTE["effort"],"catalog_rev":"cat-1","current_catalog_rev":"cat-1","tool_grants":[]})
    raw={"owner_task":13,"recipient":"D2-01","task_id":task_id,
         "spec_rev":compiled["spec_rev"],"source_sha":BASE,"provider":ROUTE["provider"],
         "account_alias":ROUTE["account"],"account_revision":"auth-1","model":ROUTE["model"],
         "effort":ROUTE["effort"],"catalog_rev":"cat-1","transport":"ui_observed",
         "host_id":"host-fixture","tab_id":"tab-fixture","chat_id":"chat-fixture",
         "payload_sha256":digest(payload),"nonce_sha256":digest(nonce),
         "operation_id":"op-%s-%d" % (family,i)}
    j=journal()
    intent=validate_intent(raw,j)
    if validate_compiled_intent(intent,compiled,payload.encode("utf-8")) is not True:
        raise AssertionError("compiled intent did not bind exact synthetic payload")
    config=validate_ui_preflight(request_id=raw["operation_id"],source="studio_ui",
        requested_model=ROUTE["model"],requested_effort="high",observed_model=ROUTE["model"],
        observed_effort_label="High",no_api_key_selected=True,
        expected_nonce_sha256=raw["nonce_sha256"],payload_sha256=raw["payload_sha256"],
        policy="ui_observed",ui_observation_authorized=True)
    return dict(raw=raw,intent=intent,journal=j,config=config,nonce=nonce,
                compiled=compiled,payload=payload.encode("utf-8"),
                payload_sha256=digest(payload),baseline_bytes=packet["baseline_bytes"],
                packed_bytes=packet["packed_bytes"],payload_bytes=len(payload.encode("utf-8")))


def receipt(fixture,outcome):
    raw=fixture["raw"]
    return {"intent_sha256":fixture["intent"].sha256,"operation_id":raw["operation_id"],
            "source":raw["host_id"],"outcome":outcome,"evidence_sha256":
                digest("synthetic-observation:"+raw["operation_id"]+":"+outcome)}


def nearest_rank(values, percentile):
    values=sorted(values)
    rank=(len(values)*percentile+99)//100
    return values[max(0,rank-1)]


class Z13DeliveryBenchmark(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.counts=Counter()
        cls.latencies=defaultdict(list)
        cls.bytes=Counter()

    def completed(self,family,fixture,start):
        cls=type(self)
        cls.counts[family]+=1
        cls.latencies[family].append(time.perf_counter_ns()-start)
        for key in ("baseline_bytes","packed_bytes","payload_bytes"):
            cls.bytes[key]+=fixture[key]

    @classmethod
    def tearDownClass(cls):
        count=sum(cls.counts.values())
        report={"seed":SEED,"cases_per_family":dict(cls.counts),"total":count,
                "failures":sum(FAMILIES.values())-count,
                "utf8_bytes":dict(cls.bytes),
                "local_latency_ns":{family:{"p50":nearest_rank(samples,50),
                                             "p95":nearest_rank(samples,95),
                                             "samples":len(samples)}
                                    for family,samples in cls.latencies.items()},
                "synthetic_only":True,"provider_calls":0,"tokens_measured":False,
                "provider_latency_measured":False,"identity_attested":False}
        print("Z13_DELIVERY_BENCHMARK "+json.dumps(report,sort_keys=True))
        if dict(cls.counts)!=FAMILIES or not 0<cls.bytes["packed_bytes"]<cls.bytes["baseline_bytes"]:
            raise AssertionError("Z13 benchmark count or independent byte control failed")


    def setup_stores(self,path,f):
        relay=RelayStore(Path(path)/"relay.db",ROSTER,REPO)
        queue=GoogleQueue(Path(path)/"queue.db")
        queue.configure(ROUTE["account"],requests_per_minute=30,max_inflight=1,
                        max_calls=2,max_units=10)
        queue.authorize_bound_ui(ROUTE["account"],owner_authorized=True)
        i=f["intent"]
        queue.enqueue_bound_ui(i,f["config"],ROUTE,journal=f["journal"],
            observed_binding=i.binding,observed_context=i.context_binding,
            reserve_units=5,catalog_revision=CAP["catalog_revision"])
        return relay,queue

    def claim_relay(self,relay,f):
        return relay.claim_delivery(f["raw"],f["journal"],trusted_source="coord-fixture")

    def record_relay(self,relay,f,outcome,binding=None,raw=None,context=None):
        if context is None and outcome!="unknown":
            context=f["intent"].context_binding
        return relay.record_delivery_receipt(f["intent"],raw or receipt(f,outcome),
            trusted_source=f["raw"]["host_id"],observed_binding=binding,observed_context=context)

    def claim_ui(self,queue,f,**changes):
        i=f["intent"]
        opts=dict(intent=i,journal=f["journal"],observed_binding=i.binding,
                  observed_context=i.context_binding,confirmed_payload_sha256=f["payload_sha256"])
        opts.update(changes)
        return queue.claim_bound_ui(i.operation_id,CAP,f["config"],**opts)

    def recheck_ui(self,queue,f,lease,**changes):
        i=f["intent"]
        opts=dict(capabilities=CAP,config=f["config"],intent=i,journal=f["journal"],
                  observed_binding=i.binding,observed_context=i.context_binding,
                  confirmed_payload_sha256=f["payload_sha256"])
        opts.update(changes)
        return queue.recheck_bound_ui(i.operation_id,lease,**opts)

    def finish_ui(self,queue,f,lease,outcome,**changes):
        i=f["intent"]
        opts=dict(intent=i,receipt=receipt(f,outcome),trusted_source=i.host_id)
        if outcome!="unknown":
            opts.update(observed_binding=i.binding,observed_context=i.context_binding)
        if outcome=="observed":
            opts.update(response_present=True,observed_nonce=f["nonce"])
        opts.update(changes)
        return queue.finish_bound_ui(i.operation_id,lease,**opts)

    def blocked(self,code,fn,*args,**kwargs):
        with self.assertRaises(QueueError) as cx:
            fn(*args,**kwargs)
        self.assertEqual(cx.exception.code,code)

    def test_valid_bound_delivery(self):
        for n in range(16):
            with self.subTest(case=n), TemporaryDirectory() as d:
                start=time.perf_counter_ns()
                f=case_fixture("valid",n);i=f["intent"];rid=i.operation_id
                relay,q=self.setup_stores(d,f)
                self.assertTrue(self.claim_relay(relay,f))
                self.assertEqual(relay.delivery_state(rid),"claimed")
                lease=self.claim_ui(q,f)["lease"]
                marker=self.recheck_ui(q,f,lease)
                self.assertTrue(marker["pre_send_consumed"])
                self.assertFalse(marker["dispatch_authorized"])
                parsed=validate_receipt(i,receipt(f,"observed"),trusted_source=i.host_id,
                                        observed_binding=i.binding,observed_context=i.context_binding)
                self.assertEqual(parsed["status"],"observed")
                self.assertFalse(parsed["identity_attested"])
                if n%2:
                    delivery_only=self.finish_ui(q,f,lease,"delivered")
                    self.assertEqual(delivery_only["state"],"unknown")
                    self.assertFalse(delivery_only["retry_allowed"])
                    self.assertTrue(self.record_relay(relay,f,"delivered",i.binding))
                    self.assertEqual(relay.delivery_state(rid),"delivered")
                    result=q.settle_bound_unknown(rid,intent=i,receipt=receipt(f,"observed"),
                        trusted_source=i.host_id,observed_binding=i.binding,
                        observed_context=i.context_binding,response_present=True,observed_nonce=f["nonce"])
                else:
                    result=self.finish_ui(q,f,lease,"observed")
                self.assertTrue(self.record_relay(relay,f,"observed",i.binding))
                self.assertEqual(RelayStore(Path(d)/"relay.db",ROSTER,REPO).delivery_state(rid),"observed")
                self.assertEqual(GoogleQueue(Path(d)/"queue.db").get(rid),result)
                self.assertEqual(result["state"],"received_ui_observed")
                for key in ("verified_live","model_identity_attested","retry_allowed"):
                    self.assertIs(result[key],False)
                self.completed("valid",f,start)

    def test_route_context_mismatch_fails_before_marker(self):
        mutations=[("account_alias","other-account"),("account_revision","auth-other"),
                   ("tab_id","tab-other"),("chat_id","chat-other"),
                   ("model","other-model"),("effort","xhigh"),
                   ("catalog_rev","cat-other"),("host_id","other-host"),
                   ("task_id","Z13-other"),("spec_rev","b"*64),
                   ("source_sha","b"*40),("operation_id","other-operation"),
                   ("payload_sha256","b"*64),("nonce_sha256","b"*64),
                   ("intent_sha256","b"*64),("task_id","Z13-missing")]
        for n,(field,value) in enumerate(mutations):
            with self.subTest(case=n,field=field), TemporaryDirectory() as d:
                start=time.perf_counter_ns()
                f=case_fixture("mismatch",n);i=f["intent"];rid=i.operation_id
                relay,q=self.setup_stores(d,f)
                self.assertTrue(self.claim_relay(relay,f))
                binding,ctx=i.binding,i.context_binding
                if n<8:
                    binding[field]=value
                    code="ui_route_binding_mismatch"
                else:
                    ctx[field]=value
                    code="ui_context_binding_mismatch"
                before=q.get(rid)
                self.blocked(code,self.claim_ui,q,f,observed_binding=binding,observed_context=ctx)
                self.assertEqual(q.get(rid),before)
                lease=self.claim_ui(q,f)["lease"]
                before=q.get(rid)
                self.blocked(code,self.recheck_ui,q,f,lease,observed_binding=binding,observed_context=ctx)
                self.assertEqual(q.get(rid),before)
                self.assertFalse(before["pre_send_consumed"])
                if n<8:
                    with self.assertRaises(DeliveryError):
                        self.record_relay(relay,f,"observed",binding)
                else:
                    with self.assertRaises(DeliveryError):
                        self.record_relay(relay,f,"observed",i.binding,context=ctx)
                    with self.assertRaises(DeliveryError):
                        validate_receipt(i,receipt(f,"observed"),trusted_source=i.host_id,
                                         observed_binding=i.binding,observed_context=ctx)
                    with self.assertRaises(DeliveryError):
                        validate_compiled_intent(i,f["compiled"],f["payload"]+b"x")
                self.assertEqual(relay.delivery_state(rid),"claimed")
                self.assertTrue(self.recheck_ui(q,f,lease)["pre_send_consumed"])
                before=q.get(rid)
                receipt_code="observed_binding_mismatch" if n<8 else "observed_context_mismatch"
                self.blocked(receipt_code,self.finish_ui,q,f,lease,"observed",
                             observed_binding=binding,observed_context=ctx)
                self.assertEqual(q.get(rid),before)
                self.completed("mismatch",f,start)

    def test_reorder_duplicate_and_restart(self):
        for n in range(16):
            with self.subTest(case=n), TemporaryDirectory() as d:
                start=time.perf_counter_ns()
                f=case_fixture("replay_order",n);i=f["intent"];rid=i.operation_id
                relay,q=self.setup_stores(d,f)
                with self.assertRaises(InvalidEvent):
                    self.record_relay(relay,f,"observed",i.binding)
                self.assertIsNone(relay.delivery_state(rid))
                self.assertTrue(self.claim_relay(relay,f))
                self.assertFalse(self.claim_relay(relay,f))
                lease=self.claim_ui(q,f)["lease"]
                self.blocked("not_queued",self.claim_ui,q,f)
                # A receipt is not a pre-send marker and cannot replace one.
                self.blocked("pre_send_not_consumed",self.finish_ui,q,f,lease,"observed")
                self.assertFalse(q.get(rid)["pre_send_consumed"])
                self.recheck_ui(q,f,lease)
                reopened=GoogleQueue(Path(d)/"queue.db")
                self.blocked("pre_send_already_consumed",self.recheck_ui,reopened,f,lease)
                self.finish_ui(reopened,f,lease,"observed")
                self.assertTrue(self.record_relay(relay,f,"observed",i.binding))
                reopened_relay=RelayStore(Path(d)/"relay.db",ROSTER,REPO)
                self.assertFalse(self.record_relay(reopened_relay,f,"observed",i.binding))
                self.assertFalse(self.claim_relay(reopened_relay,f))
                self.assertEqual(reopened_relay.delivery_state(rid),"observed")
                self.blocked("not_dispatching",self.finish_ui,reopened,f,lease,"observed")
                self.completed("replay_order",f,start)

    def test_unknown_loss_never_reissues(self):
        for n in range(16):
            with self.subTest(case=n), TemporaryDirectory() as d:
                start=time.perf_counter_ns()
                f=case_fixture("unknown_loss",n);i=f["intent"];rid=i.operation_id
                relay,q=self.setup_stores(d,f)
                self.assertTrue(self.claim_relay(relay,f))
                lease=self.claim_ui(q,f)["lease"]
                self.recheck_ui(q,f,lease)
                # Lost outcome: expire local worker with no fabricated observed response.
                reopened=GoogleQueue(Path(d)/"queue.db")
                held=reopened.recover(rid,worker_stopped=True)
                self.assertEqual(held["state"],"unknown")
                self.assertFalse(held["retry_allowed"])
                self.assertTrue(self.record_relay(relay,f,"unknown"))
                self.assertEqual(relay.delivery_state(rid),"unknown")
                bad_context=i.context_binding;bad_context["payload_sha256"]="b"*64
                with self.assertRaises(DeliveryError):
                    self.record_relay(relay,f,"unknown",context=bad_context)
                self.blocked("observed_context_mismatch",reopened.settle_bound_unknown,rid,
                             intent=i,receipt=receipt(f,"unknown"),trusted_source=i.host_id,
                             observed_context=bad_context)
                self.assertEqual(relay.delivery_state(rid),"unknown")
                self.assertEqual(reopened.get(rid)["state"],"unknown")
                self.assertFalse(self.claim_relay(relay,f))
                altered=deepcopy(f["raw"])
                altered["operation_id"]="different-%d" % n
                altered["nonce_sha256"]=digest("different-nonce-%d" % n)
                with self.assertRaises(InvalidEvent):
                    relay.claim_delivery(altered,f["journal"],trusted_source="coord-fixture")
                self.assertIsNone(relay.delivery_state(altered["operation_id"]))
                self.blocked("not_queued",self.claim_ui,reopened,f)
                self.blocked("ui_bound_mode_required",reopened.settle_unknown,rid,provider_settled=True)
                with self.assertRaises(InvalidEvent):
                    self.record_relay(relay,f,"delivered",i.binding)
                self.assertEqual(relay.delivery_state(rid),"unknown")
                self.assertEqual(reopened.get(rid)["state"],"unknown")
                # A correlated later observation settles only the original operation.
                if n%2==0:
                    out=reopened.settle_bound_unknown(rid,intent=i,receipt=receipt(f,"observed"),
                        trusted_source=i.host_id,observed_binding=i.binding,
                        observed_context=i.context_binding,response_present=True,observed_nonce=f["nonce"])
                    self.assertEqual(out["state"],"received_ui_observed")
                    self.assertFalse(out["retry_allowed"])
                    self.assertTrue(self.record_relay(relay,f,"observed",i.binding))
                    self.assertEqual(relay.delivery_state(rid),"observed")
                elif n%4==3:
                    out=reopened.settle_bound_unknown(rid,intent=i,receipt=receipt(f,"definitive_non_execution"),
                        trusted_source=i.host_id,observed_binding=i.binding,observed_context=i.context_binding)
                    self.assertEqual(out["state"],"known_failure")
                    self.assertFalse(out["retry_allowed"])
                    self.assertTrue(self.record_relay(relay,f,"definitive_non_execution",i.binding))
                    self.assertEqual(relay.delivery_state(rid),"definitive_non_execution")
                    self.assertFalse(self.claim_relay(relay,f))
                    self.blocked("not_queued",self.claim_ui,reopened,f)
                else:
                    self.assertFalse(self.record_relay(relay,f,"unknown"))
                self.completed("unknown_loss",f,start)


if __name__=="__main__":
    unittest.main()
