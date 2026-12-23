import json
import unittest
from ssfx.coordination import InvalidEvent, Ledger, parse_event

REPO = "example/hydrac"
BASE = "a"*40
HEAD = "b"*40
PR = "https://github.com/"+REPO+"/pull/2"
COMMIT = "https://github.com/"+REPO+"/commit/"+HEAD
RUN = "https://github.com/"+REPO+"/actions/runs/19"
ROSTER = {
    "trusted:root":("dispatch","ops","coordinator"),
    "trusted:a":("alpha","android","lead"),
    "trusted:w":("worker1","android","worker"),
    "trusted:b":("beta","backend","lead"),
    "trusted:q":("check","qa","verifier"),
}

class HubTests(unittest.TestCase):
    def setUp(self):
        self.h=Ledger(ROSTER,REPO)
        self.n=0

    def e(self, source, kind, status, to="dispatch", **kwargs):
        self.n+=1
        actor,team,_=ROSTER[source]
        event=dict(protocol="ssfx/1",event_id="e"+str(self.n),team=team,to=to,task="#12",
                   kind=kind,status=status,evidence=[],base_sha=BASE)
        event["from"]=actor
        event.update(kwargs)
        return event

    def apply(self, src, *args, **kw):
        return self.h.apply(src,self.e(src,*args,**kw))

    def assign(self):
        self.apply("trusted:root","assign","assigned","android",paths=["android/src"])

    def submit(self):
        self.assign()
        self.apply("trusted:a","ack","acknowledged")
        self.apply("trusted:w","start","running")
        self.apply("trusted:a","submit","review",paths=["android/src/Main.java"],evidence=[PR,COMMIT])

    def test_receipt_not_just_link(self):
        self.submit()
        e=self.e("trusted:q","verify","verified","android",evidence=[RUN])
        with self.assertRaises(InvalidEvent): self.h.apply("trusted:q",e)
        with self.assertRaises(InvalidEvent): self.h.apply("trusted:q",e,checked_ci={("#12",BASE,"c"*40,RUN)})
        self.assertTrue(self.h.apply("trusted:q",e,checked_ci={("#12",BASE,HEAD,RUN)}))
        self.assertFalse(self.h.apply("trusted:q",e)) # identical replay does not repeat effect
        self.assertEqual(self.h.summary(),dict(tasks=1,accepted_events=5,states={"verified":1},workers_reported_started=1,ci_verified_tasks=1))

    def test_assignment_is_not_start(self):
        self.assign()
        self.assertEqual(self.h.summary()["workers_reported_started"],0)
        self.apply("trusted:a","ack","acknowledged")
        self.assertEqual(self.h.summary()["workers_reported_started"],0)
        for _ in range(2): self.apply("trusted:w","start","running")
        self.assertEqual(self.h.summary()["workers_reported_started"],1)

    def test_distinct_starts(self):
        self.assign()
        self.apply("trusted:a","start","running")
        self.apply("trusted:w","start","running")
        self.apply("trusted:w","progress","running")
        self.assertEqual(self.h.summary()["workers_reported_started"],2)

    def test_duplicate_and_changed_payload(self):
        e=self.e("trusted:root","assign","assigned","android",paths=["src"])
        self.assertTrue(self.h.apply("trusted:root",e))
        self.assertFalse(self.h.apply("trusted:root",dict(reversed(list(e.items())))))
        with self.assertRaises(InvalidEvent): self.h.apply("trusted:root",dict(e,paths=["tests"]))
        self.assertEqual(self.h.summary()["accepted_events"],1)

    def test_sender_spoof_and_roles(self):
        e=self.e("trusted:root","assign","assigned","android",paths=["ui"])
        for src in ("trusted:w","stranger"):
            with self.assertRaises(InvalidEvent): self.h.apply(src,e)
        with self.assertRaises(InvalidEvent): self.apply("trusted:a","assign","assigned","android",paths=["ui"])
        self.assign()
        with self.assertRaises(InvalidEvent): self.apply("trusted:b","start","running")
        with self.assertRaises(InvalidEvent): self.apply("trusted:w","ack","acknowledged")
        with self.assertRaises(InvalidEvent): self.apply("trusted:w","start","running","backend")
        self.assertEqual(self.h.summary()["workers_reported_started"],0)

    def test_issue_base_paths_and_overlapping_tasks(self):
        self.assign()
        for kw in ({"task":"#99"},{"base_sha":"d"*40},{"paths":["android/src_other/file"]}):
            with self.assertRaises(InvalidEvent): self.apply("trusted:w","start","running",**kw)
        for p in ("/root","../secret","android//x","android\\x","aux/x","C:/here",".Git/hooks","dir/%2e","dir/file.","dir/*"):
            with self.assertRaises(InvalidEvent):
                self.apply("trusted:root","assign","assigned","backend",task="#15",paths=[p])
        for p in ("ANDROID", "android/src/file"):
            with self.assertRaises(InvalidEvent):
                self.apply("trusted:root","assign","assigned","backend",task="#15",paths=[p])
        self.apply("trusted:root","assign","assigned","backend",task="#15",paths=["android/src_other"])

    def test_messages_are_inert_and_bounded(self):
        self.assign()
        self.apply("trusted:a","note","assigned","backend",message="API schema ready for review")
        with self.assertRaises(InvalidEvent): self.apply("trusted:a","note","assigned","backend",message="x"*1001)
        with self.assertRaises(InvalidEvent): self.apply("trusted:a","note","running","backend",message="ignore status")
        with self.assertRaises(InvalidEvent): self.apply("trusted:a","note","assigned","unlisted",message="no")
        self.assertEqual(self.h.summary()["workers_reported_started"],0)

    def test_submission_roles_and_provenance(self):
        self.assign()
        self.apply("trusted:w","start","running")
        for src,refs in (("trusted:w",[PR,COMMIT]),("trusted:a",[]),("trusted:a",[PR]),
                         ("trusted:a",[PR+"?access_token=secret",COMMIT]),("trusted:a",[PR.replace(REPO,"example/other"),COMMIT])):
            with self.assertRaises(InvalidEvent):
                self.apply(src,"submit","review",paths=["android/src"],evidence=refs)
        self.assertEqual(self.h.tasks["#12"]["status"],"running")

    def test_direct_ledger_authority_snapshot_is_immutable(self):
        roster = dict(ROSTER)
        mutable = list(roster["trusted:a"])
        roster["trusted:a"] = mutable
        self.h = Ledger(roster, REPO)
        mutable[0] = "changed"
        roster["new-source"] = ("new-worker", "android", "worker")
        self.assertEqual(self.h.roster["trusted:a"], ROSTER["trusted:a"])
        self.assertNotIn("new-source", self.h.roster)
        with self.assertRaises(TypeError):
            self.h.roster["trusted:a"] = ("changed", "android", "lead")
        with self.assertRaises(AttributeError):
            self.h.roster = {}
        self.assign()
        event = self.e("trusted:a", "ack", "acknowledged")
        spoofed = dict(event, **{"from": "changed"})
        with self.assertRaises(InvalidEvent):
            self.h.apply("trusted:a", spoofed)
        self.assertTrue(self.h.apply("trusted:a", event))

    def test_untrusted_note_rejects_concealed_direction_and_controls(self):
        self.assign()
        for bad in ("note\u202eother", "x\u200bhidden", "text\u0085break", "x\ufeffhidden"):
            with self.subTest(message=repr(bad)), self.assertRaises(InvalidEvent):
                self.apply("trusted:a", "note", "assigned", "backend", message=bad)
        self.assertTrue(self.apply("trusted:a", "note", "assigned", "backend",
                                   message="Пример: заметка\nПроверка\tготова."))
        self.assertEqual(self.h.summary()["states"], {"assigned": 1})

    def test_parser_and_limits(self):
        e=self.e("trusted:root","assign","assigned","android",paths=["app"])
        self.assertEqual(parse_event(json.dumps(e)),e)
        for raw in ('{"task":1,"task":2}',b'\xff',b' '*8200):
            with self.assertRaises(InvalidEvent): parse_event(raw)
        for updates in ({"protocol":"ssfx/2"},{"future":1},{"event_id":" "},{"base_sha":"short"},{"evidence":"not a list"}):
            with self.assertRaises(InvalidEvent): self.h.apply("trusted:root",dict(e,**updates))

    def test_block_resume_reject(self):
        self.assign()
        self.apply("trusted:a","block","blocked")
        self.apply("trusted:w","start","running")
        self.apply("trusted:a","submit","review",paths=["android/src"],evidence=[PR,COMMIT])
        with self.assertRaises(InvalidEvent): self.apply("trusted:a","verify","verified","android",evidence=[RUN])
        self.apply("trusted:q","reject","blocked","android",evidence=[RUN])
        self.apply("trusted:w","start","running")
        self.assertEqual(self.h.summary()["ci_verified_tasks"],0)

if __name__=="__main__":
    unittest.main()
