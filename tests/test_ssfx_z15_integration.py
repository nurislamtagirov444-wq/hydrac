"""Bounded deterministic Z15 continuity integration; synthetic local observations only."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import random
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import socket
from http.client import HTTPConnection

from ssfx.coordination import InvalidEvent
from ssfx.delivery_contract import validate_intent
from ssfx.relay_protocol import RelayStore
import test_ssfx_z15_continuity as d2
import test_ssfx_z15_channel as d3
from ssfx.continuity_channel import ChannelReceiver, ChannelError, make_envelope, canonical_envelope, sign, make_server, send_once
from ssfx.continuity_audit import project_audit
from ssfx.continuity_handoff import recommend_handoff


SEED=1501
FAMILIES={key:8 for key in ("reservation","concurrency","budget","prearm",
                           "unknown","channel","handoff","audit")}


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class ContinuityIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.counts=Counter()

    @classmethod
    def tearDownClass(cls):
        count=sum(cls.counts.values())
        print("Z15_CONTINUITY "+json.dumps({"seed":SEED,"cases_per_family":dict(cls.counts),
              "total":count,"failures":sum(FAMILIES.values())-count,"synthetic_only":True,
              "provider_calls":0,"dispatch_authorized":False,"identity_attested":False},sort_keys=True))
        if dict(cls.counts)!=FAMILIES:
            raise AssertionError("Z15 scenario coverage mismatch")

    def complete(self,family):
        type(self).counts[family]+=1

    def store(self,path):
        return RelayStore(Path(path)/"relay.db",d2.ROSTER,d2.REPO)

    def job(self,i,case,kind,budget=3,path=None):
        raw,opts=d2.job(i,path=path or f"ssfx/synthetic-{kind}-{case}-{i}",budget=budget)
        opts["lease_id"]=digest(f"lease-{kind}-{case}-{i}")
        return raw,opts

    def reserve(self,store,j,now=100,**changes):
        raw,opts=j
        args=dict(opts,pool="fixture-pool",budget_limit=10,capacity_limit=2,now=now,expires_at=now+20)
        args.update(changes)
        return store.reserve_continuity(raw,d2.JOURNAL,**args)

    def arm(self,store,j,now=101,**changes):
        raw,opts=j
        args=dict(opts,now=now,authorized=True)
        args.update(changes)
        return store.arm_continuity(raw,d2.JOURNAL,**args)

    def release(self,store,j,reason,now=121,**changes):
        raw,opts=j
        args=dict(trusted_source=d2.COORD,lease_id=opts["lease_id"],reason=reason,now=now)
        args.update(changes)
        return store.release_continuity(raw["operation_id"],**args)

    def state(self,store,j,now=102):
        row=store.continuity_state(j[0]["operation_id"],now=now)
        if row is not None:
            self.assertIs(row["dispatch_authorized"],False)
            self.assertIs(row["retry_allowed"],False)
            self.assertIs(row["verified_live"],False)
        return row

    def receipt(self,store,j,outcome):
        intent=validate_intent(j[0],d2.JOURNAL)
        raw={"intent_sha256":intent.sha256,"operation_id":intent.operation_id,
             "source":intent.host_id,"outcome":outcome,"evidence_sha256":
                digest(f"synthetic-{intent.operation_id}-{outcome}")}
        return store.record_delivery_receipt(intent,raw,trusted_source=intent.host_id,
            observed_binding=None if outcome=="unknown" else intent.binding,
            observed_context=None if outcome=="unknown" else intent.context_binding)

    def blocked(self,code,fn,*args,**kwargs):
        with self.assertRaises(InvalidEvent) as cx:fn(*args,**kwargs)
        self.assertEqual(str(cx.exception),code)

    def receiver(self,store,*jobs):
        approvals={}
        keys={d2.COORD:bytes.fromhex(digest("synthetic-coordinator-key"))}
        for j in jobs:
            intent=validate_intent(j[0],d2.JOURNAL)
            approvals[intent.operation_id]=(intent,d2.COORD)
            keys[intent.host_id]=bytes.fromhex(digest("synthetic-host-key-"+intent.host_id))
        return ChannelReceiver(store,lambda:d2.JOURNAL,approvals,keys),keys

    def envelope(self,j,kind="task",evidence=None):
        intent=validate_intent(j[0],d2.JOURNAL)
        return make_envelope(kind,d2.COORD if kind=="task" else intent.host_id,
            kind+":"+intent.operation_id,intent,None if kind=="task" else
            (evidence or digest("synthetic-"+kind+"-"+intent.operation_id)))

    def receive(self,receiver,keys,envelope):
        wire=canonical_envelope(envelope)
        out=receiver.receive(wire,sign(wire,keys[envelope["source"]]))
        self.assertIs(out["execution_verified"],False)
        self.assertIs(out["retry_allowed"],False)
        return out

    def test_reserved_channel_and_strict_observation(self):
        for i in range(8):
            with self.subTest(case=i), TemporaryDirectory() as d:
                store=self.store(d);j=self.job(1,i,"reservation")
                self.assertTrue(self.reserve(store,j))
                receiver,keys=self.receiver(store,j)
                self.assertTrue(self.arm(store,j))
                task=self.envelope(j)
                with d3.serving(make_server(receiver)) as port:
                    result=send_once(port,task,keys[d2.COORD],timeout=2)
                self.assertEqual(result["status"],"duplicate")
                self.assertIs(result["execution_verified"],False)
                self.assertIs(result["retry_allowed"],False)
                self.assertEqual(self.state(store,j)["state"],"unknown")
                self.assertEqual(self.receive(receiver,keys,self.envelope(j,"ack"))["status"],"recorded")
                self.assertEqual(self.state(store,j)["state"],"unknown")
                self.assertTrue(self.receipt(store,j,"observed"))
                self.assertEqual(self.state(store,j)["state"],"observed")
                self.assertTrue(self.state(store,j)["holds_resources"])
                self.assertEqual(self.store(d).snapshot()["runtime_verified_workers"],0)
                self.complete("reservation")

    def test_concurrent_reservations_then_metadata(self):
        for i in range(8):
            with self.subTest(case=i), TemporaryDirectory() as d:
                store=self.store(d)
                jobs=[self.job(1,i,"concurrency",path="ssfx/shared"),
                      self.job(2,i,"concurrency",path="ssfx/shared/child")]
                def claim(j):
                    try:return self.reserve(store,j)
                    except InvalidEvent as exc:return str(exc)
                with ThreadPoolExecutor(max_workers=2) as pool:
                    outcomes=[f.result(timeout=10) for f in [pool.submit(claim,j) for j in jobs]]
                self.assertEqual(outcomes.count(True),1)
                self.assertEqual(outcomes.count("continuity_path_conflict"),1)
                winner=jobs[outcomes.index(True)];loser=jobs[outcomes.index("continuity_path_conflict")]
                self.assertIsNone(self.state(store,loser))
                def arm_once(_):
                    try:return self.arm(store,winner)
                    except InvalidEvent as exc:return str(exc)
                with ThreadPoolExecutor(max_workers=4) as pool:
                    armed=[future.result(timeout=10) for future in [pool.submit(arm_once,k) for k in range(4)]]
                self.assertEqual(armed.count(True),1)
                self.assertEqual(armed.count("continuity_not_reserved"),3)
                receiver,keys=self.receiver(store,winner)
                self.assertEqual(self.receive(receiver,keys,self.envelope(winner,"health"))["status"],"recorded")
                self.assertEqual(self.state(self.store(d),winner)["state"],"unknown")
                self.assertIsNone(self.store(d).delivery_state(loser[0]["operation_id"]))
                self.complete("concurrency")

    def test_budget_not_replenished_by_receipts(self):
        for i in range(8):
            with self.subTest(case=i), TemporaryDirectory() as d:
                store=self.store(d)
                j=self.job(1,i,"budget",budget=1+i)
                k=self.job(2,i,"budget",budget=2)
                third=self.job(3,i,"budget",budget=1)
                limit=3+i
                self.assertTrue(self.reserve(store,j,budget_limit=limit,capacity_limit=3))
                self.assertTrue(self.arm(store,j))
                rec,keys=self.receiver(store,j)
                self.receive(rec,keys,self.envelope(j,"ack"))
                self.assertTrue(self.receipt(store,j,"observed"))
                self.assertTrue(self.reserve(store,k,budget_limit=limit,capacity_limit=1,now=103))
                self.assertTrue(self.arm(store,k,now=104))
                self.assertTrue(self.receipt(store,k,"observed"))
                self.blocked("continuity_budget_exceeded",self.reserve,store,third,
                             budget_limit=limit,capacity_limit=1,now=105)
                self.assertIsNone(self.state(store,third,now=106))
                self.complete("budget")

    def test_expired_prearm_fence_survives_metadata(self):
        for i in range(8):
            with self.subTest(case=i), TemporaryDirectory() as d:
                store=self.store(d);j=self.job(1,i,"prearm")
                self.assertTrue(self.reserve(store,j))
                rec,keys=self.receiver(store,j)
                self.receive(rec,keys,self.envelope(j,"health"))
                self.assertEqual(self.state(store,j,now=120)["reason"],"lease_expired_unarmed")
                self.assertTrue(self.state(store,j,now=120)["holds_resources"])
                self.assertTrue(store.checkpoint_continuity(j[0]["operation_id"],trusted_source=d2.COORD,
                                                         lease_id=j[1]["lease_id"],now=120))
                self.blocked("continuity_clock_rollback",self.arm,self.store(d),j,now=119)
                self.blocked("continuity_lease_expired",self.arm,store,j,now=120)
                self.assertTrue(self.release(store,j,"expired",now=121))
                renewed=deepcopy(j);renewed[1]["lease_id"]=digest(f"renew-{i}")
                self.assertTrue(self.reserve(store,renewed,now=122))
                self.blocked("continuity_lease_mismatch",self.arm,store,j,now=123)
                self.assertTrue(self.arm(store,renewed,now=123))
                self.assertEqual(self.state(self.store(d),j,now=124)["state"],"unknown")
                self.complete("prearm")

    def test_armed_lost_channel_response_is_held(self):
        for i in range(8):
            with self.subTest(case=i), TemporaryDirectory() as d:
                store=self.store(d);j=self.job(1,i,"unknown")
                self.assertTrue(self.reserve(store,j))
                self.assertTrue(self.arm(store,j))
                rec,keys=self.receiver(store,j)
                # A non-listening loopback port simulates transport loss. Exactly one
                # attempted local POST; no external endpoint and no blind retry.
                with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as sock:
                    sock.bind(("127.0.0.1",0))
                    out=send_once(sock.getsockname()[1],self.envelope(j),keys[d2.COORD],timeout=1)
                self.assertEqual(out["status"],"unknown")
                self.assertFalse(out["retry_allowed"])
                self.assertEqual(self.state(self.store(d),j,now=199)["state"],"unknown")
                self.receive(rec,keys,self.envelope(j,"health"))
                self.assertEqual(self.state(store,j,now=199)["state"],"unknown")
                self.blocked("continuity_hold_unknown",self.release,store,j,"expired",now=199)
                other=self.job(2,i,"unknown",path=f"ssfx/synthetic-unknown-{i}-1/child")
                with self.assertRaises(InvalidEvent):self.reserve(store,other,now=200)
                self.assertIsNone(store.delivery_state(other[0]["operation_id"]))
                self.complete("unknown")

    def test_channel_integrity_does_not_change_checkpoint(self):
        for i in range(8):
            with self.subTest(case=i), TemporaryDirectory() as d:
                store=self.store(d);j=self.job(1,i,"channel")
                self.reserve(store,j);self.arm(store,j)
                rec,keys=self.receiver(store,j)
                ack=self.envelope(j,"ack")
                wire=canonical_envelope(ack)
                changed=self.envelope(j,"ack",digest(f"tampered-{i}"))
                with self.assertRaises(ChannelError):
                    rec.receive(canonical_envelope(changed),sign(wire,keys[ack["source"]]))
                self.assertEqual(store.snapshot()["unverified_deliveries"],0)
                # Malformed real loopback HTTP request: authenticated body remains
                # inert when transport framing/origin/host/signature is invalid.
                with d3.serving(make_server(rec)) as port:
                    conn=HTTPConnection("127.0.0.1",port,timeout=2)
                    try:
                        conn.putrequest("POST","/v1/envelope",skip_host=True,skip_accept_encoding=True)
                        conn.putheader("Host","invalid.example" if i%4==0 else f"127.0.0.1:{port}")
                        conn.putheader("Content-Type","application/json")
                        conn.putheader("Content-Length",str(len(wire)))
                        conn.putheader("X-SSFX-MAC",sign(wire,keys[ack["source"]]))
                        if i%4==1:conn.putheader("Origin","https://example.invalid")
                        elif i%4==2:conn.putheader("Content-Length",str(len(wire)))
                        elif i%4==3:conn.putheader("Transfer-Encoding","chunked")
                        conn.endheaders(wire)
                        response=conn.getresponse();self.assertTrue(400<=response.status<500);response.read()
                    finally:conn.close()
                self.assertEqual(store.snapshot()["unverified_deliveries"],0)
                self.assertEqual(self.receive(rec,keys,ack)["status"],"recorded")
                self.assertEqual(self.receive(rec,keys,ack)["status"],"duplicate")
                with self.assertRaises(ChannelError):
                    self.receive(rec,keys,changed)
                self.assertEqual(store.snapshot()["unverified_deliveries"],1)
                self.assertEqual(self.state(store,j)["state"],"unknown")
                self.complete("channel")

    def test_channel_first_is_not_continuity_permission(self):
        for i in range(8):
            with self.subTest(case=i), TemporaryDirectory() as d:
                store=self.store(d);j=self.job(1,i,"handoff")
                rec,keys=self.receiver(store,j)
                with self.assertRaises(ChannelError):
                    self.receive(rec,keys,self.envelope(j,"ack"))
                self.assertIsNone(store.delivery_state(j[0]["operation_id"]))
                def audit_recovery(state):
                    journal={"schema":1,"tasks":[{"number":1,"title":"Synthetic legacy recovery",
                        "reported":False,"implementation":"in_progress","acceptance":"pending",
                        "evidence":[f"https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/{200+i}"],
                        "remaining":"Local fixture only."}]}
                    row={"task":1,"operation_id":j[0]["operation_id"],"revision":d2.BASE,
                         "checked_at":"2026-12-23T12:00:00Z","relay_state":state,"watchdog_state":None}
                    result=project_audit(journal,revision=d2.BASE,observed_at="2026-12-23T12:00:01Z",
                                         recoveries=[row],max_age_s=60)
                    self.assertEqual(result["recoveries"][0]["recommendation"],"hold_unknown")
                    self.assertIs(result["retry_allowed"],False)
                    self.assertIs(result["dispatch"],False)
                audit_recovery(store.delivery_state(j[0]["operation_id"]))
                # Metadata-only legacy claim cannot later be upgraded into a fresh
                # supposedly never-sent continuity attempt.
                self.assertEqual(self.receive(rec,keys,self.envelope(j))["status"],"recorded")
                self.assertEqual(self.receive(rec,keys,self.envelope(j,"ack"))["status"],"recorded")
                self.blocked("continuity_legacy_claim_unknown",self.reserve,store,j)
                self.assertIsNone(self.state(store,j))
                self.assertEqual(store.delivery_state(j[0]["operation_id"]),"claimed")
                self.assertTrue(self.receipt(store,j,"delivered"))
                self.assertEqual(store.delivery_state(j[0]["operation_id"]),"delivered")
                audit_recovery(store.delivery_state(j[0]["operation_id"]))
                # A legacy-only claim is not positive proof that the original work
                # was never attempted. Recommend only a distinct, disjoint candidate
                # while carrying the original unresolved principal/path hold.
                prior=validate_intent(j[0],d2.JOURNAL)
                candidate=self.job(2,i,"handoff")
                raw,opts=candidate
                request={"owner_task":1,"task_id":raw["task_id"],"base_sha":d2.BASE,
                         "paths":opts["plan"]["paths"],"dependencies":[],"budget":opts["plan"]["budget"],
                         "required_capabilities":opts["plan"]["required_capabilities"]}
                def capacity(role,principal):
                    return {"role":role,"principal":principal,"local_confirmed":True,"acknowledged":True,
                            "available":True,"capabilities":["read_refs"],"budget_remaining":20}
                auth={opts["plan"]["worker"]:capacity("worker",opts["worker_principal"]),
                      opts["plan"]["reviewer"]:capacity("reviewer",opts["reviewer_principal"])}
                proof={"kind":"untouched_independent","task_id":raw["task_id"],"base_sha":d2.BASE,
                       "authority_revision":opts["authority_revision"],"observed_at":90,"expires_at":110,
                       "evidence_ref":"synthetic-independent-proof","prior_intent_digest":prior.sha256,
                       "prior_paths":j[1]["plan"]["paths"],"prior_principal":j[1]["worker_principal"],
                       "new_operation_id":raw["operation_id"],"new_nonce_sha256":raw["nonce_sha256"],
                       "independent_confirmed":True,"lineage_authorized":True}
                active=[{"task_id":prior.task_id,"worker":prior.recipient,"reviewer":j[1]["plan"]["reviewer"],
                         "worker_principal":j[1]["worker_principal"],"reviewer_principal":j[1]["reviewer_principal"],
                         "paths":j[1]["plan"]["paths"]}]
                args=dict(authority=auth,active_assignments=active,completed_dependencies=[],expected_base=d2.BASE,
                          approved_paths=request["paths"],authority_revision=opts["authority_revision"],now=100,
                          prior_intent=prior,prior_projection=self.state(store,j),
                          candidate_projection=self.state(store,candidate),proof=proof)
                missing=recommend_handoff(request,d2.JOURNAL,**{**args,"proof":None})
                self.assertEqual(missing["reason"],"positive_proof_required")
                dropped=recommend_handoff(request,d2.JOURNAL,**{**args,"active_assignments":[]})
                self.assertEqual(dropped["reason"],"prior_hold_not_accounted")
                reused=recommend_handoff(request,d2.JOURNAL,**{**args,"proof":{**proof,"new_operation_id":prior.operation_id}})
                self.assertEqual(reused["reason"],"lineage_mismatch")
                out=recommend_handoff(request,d2.JOURNAL,**args)
                self.assertEqual(out["reason"],"distinct_untouched_plan")
                self.assertEqual(out["plan"]["worker"],opts["plan"]["worker"])
                for result in (missing,dropped,reused,out):
                    for key in ("dispatch","authority_granted","retry_allowed"):self.assertIs(result[key],False)
                self.assertEqual(store.delivery_state(prior.operation_id),"delivered")
                self.assertIsNone(self.state(store,candidate))
                self.assertEqual(store.snapshot()["runtime_verified_tasks"],0)
                self.complete("handoff")

    def test_audit_projects_exact_local_checkpoint_without_authority(self):
        for i in range(8):
            with self.subTest(case=i), TemporaryDirectory() as d:
                store=self.store(d);j=self.job(1,i,"audit")
                self.assertTrue(self.reserve(store,j))
                if i%4!=0:
                    self.assertTrue(self.arm(store,j))
                    rec,keys=self.receiver(store,j)
                    self.receive(rec,keys,self.envelope(j,"ack"))
                    if i%4==2:self.assertTrue(self.receipt(store,j,"observed"))
                    if i%4==3:self.assertTrue(self.receipt(store,j,"definitive_non_execution"))
                row=self.state(store,j)
                strict=store.delivery_state(j[0]["operation_id"])
                self.assertEqual(row["intent_digest"],validate_intent(j[0],d2.JOURNAL).sha256)
                # Enrich the same synthetic owner journal with the audit schema's
                # public fixture metadata; no private record or external lookup.
                journal={"schema":1,"tasks":[{"number":1,"title":"Synthetic continuity review",
                         "reported":False,"implementation":"in_progress","acceptance":"pending",
                         "evidence":[f"https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/{100+i}"],
                         "remaining":"Local fixture only."}]}
                before=deepcopy(journal)
                recovery={"task":row["owner_task"],"operation_id":row["operation_id"],
                          "revision":d2.BASE if i<4 else "f"*40,
                          "checked_at":"2026-12-23T12:00:00Z",
                          "relay_state":strict,"watchdog_state":None}
                audit=project_audit(journal,revision=d2.BASE,observed_at="2026-12-23T12:00:01Z",
                                    recoveries=[recovery],max_age_s=60)
                self.assertEqual(journal,before)
                self.assertEqual(audit["recoveries"][0]["operation_id"],row["operation_id"])
                expected=("hold_unknown" if strict in ("claimed","unknown") else
                          ("hold_stale" if i>=4 else "review_only"))
                self.assertEqual(audit["recoveries"][0]["recommendation"],expected)
                self.assertIs(audit["recoveries"][0]["retry_allowed"],False)
                for flag in ("dispatch","authority_granted","retry_allowed"):
                    self.assertIs(audit[flag],False)
                self.assertIsNone(audit["verified_live_workers"])
                self.assertEqual(audit["planned_workers"],17)
                self.assertEqual(audit["evidence_checks"][0]["classification"],"reported_only")
                self.assertEqual(store.continuity_state(j[0]["operation_id"],now=102),row)
                self.complete("audit")


if __name__=="__main__":
    unittest.main()
