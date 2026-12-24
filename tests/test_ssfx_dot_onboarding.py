"""Synthetic one-shot Dot onboarding correlation, never an actual enrollment."""
from copy import deepcopy
import json
import unittest

from ssfx.dot_onboarding import validate_invitation,onboarding_prompt,correlate_enrollment

PROJECT="nurislamtagirov444-wq/hydrac"
SOURCE="a"*40
WORK="b"*40
ISSUED="2026-12-24T08:25:00Z"
EXPIRES="2026-12-24T09:25:00Z"
AS_OF="2026-12-24T08:27:00Z"


def invite():
    return {"schema":"ssfx.dot_join.v1","candidate":"D5","mailbox_pr":16,"reply_pr":4,
            "event":"join-D5-fixture","challenge":"c"*32,"source":SOURCE,
            "issued_at":ISSUED,"expires_at":EXPIRES}


def ack():
    i=invite()
    return {"schema":"ssfx.dot_join_ack.v1",**{k:i[k] for k in (
            "candidate","mailbox_pr","reply_pr","event","challenge","source")},
            "work_base":WORK,"kind":"STATUS_ONLY","outcome":"ACK"}


def comment(pr,eid,at):
    return {"project":PROJECT,"pr":pr,"id":eid,"created_at":at,"updated_at":at}


def previous():
    return {"candidate":"D6","mailbox_pr":17,"event":"join-D6-fixture","challenge":"d"*32,
            "source":SOURCE,"work_base":WORK,"input_id":"101","reply_id":"102","outcome":"correlated"}


class DotOnboardingTests(unittest.TestCase):
    def correlate(self,**changes):
        args={"invitation":invite(),"ack":ack(),"expected_work_base":WORK,
              "observed_input":comment(16,"201","2026-12-24T08:25:30Z"),
              "observed_reply":comment(4,"202","2026-12-24T08:26:00Z"),
              "as_of":AS_OF,"high_water":ISSUED,"history":[],"prior_outcome":"pending"}
        args.update(changes)
        return correlate_enrollment(**args)

    def rejected(self,**changes):
        with self.assertRaises(ValueError):
            self.correlate(**changes)

    def flags(self,result):
        for key in ("independent_identity","live_telemetry","dispatch","authority_granted","retry_allowed"):
            self.assertIs(result[key],False)

    def test_exact_invitation_and_self_contained_fixed_prompt(self):
        value=invite()
        self.assertEqual(validate_invitation(value,[]),value)
        self.assertIsNot(validate_invitation(value,[]),value)
        prompt=onboarding_prompt(value,WORK,[])
        for term in (PROJECT,"/pull/16","/pull/4","D5",value["event"],value["challenge"],
                     SOURCE,WORK,ISSUED,EXPIRES,"STATUS_ONLY","UNKNOWN"):
            self.assertIn(term,prompt)
        with self.assertRaises(ValueError):
            onboarding_prompt(value,"changed",[])

    def test_ack_returns_transport_only_append_without_mutating_prior(self):
        history=[previous()]
        before=deepcopy(history)
        result=self.correlate(history=history)
        self.flags(result)
        self.assertEqual(result["status"],"correlated")
        self.assertEqual(result["outcome"],"correlated")
        self.assertEqual(history,before)
        self.assertEqual(result["history"][:-1],before)
        self.assertEqual(result["history"][-1],{"candidate":"D5","mailbox_pr":16,
            "event":invite()["event"],"challenge":invite()["challenge"],"source":SOURCE,
            "work_base":WORK,"input_id":"201","reply_id":"202","outcome":"correlated"})
        self.rejected(history=result["history"])

    def test_unknown_ack_appends_hold_no_retry(self):
        a=ack()
        a["outcome"]="UNKNOWN"
        result=self.correlate(ack=a)
        self.flags(result)
        self.assertEqual(result["status"],"hold")
        self.assertEqual(result["outcome"],"unknown")
        self.assertEqual(result["history"][-1]["outcome"],"unknown")
        self.rejected(history=result["history"])

    def test_invalid_candidate_mailbox_event_challenge_source_and_shapes(self):
        for key,bad in (("candidate","D4"),("candidate","G5"),("candidate","D05"),
                        ("candidate","D33"),("mailbox_pr",15),("mailbox_pr",2147483648),
                        ("mailbox_pr",True),("mailbox_pr","16"),("reply_pr",3),
                        ("event","x"*97),("event","https://x"),("event",""),("challenge","c"*31),
                        ("challenge","C"*32),("challenge","c"*65),("source","a"*39),
                        ("source","A"*40),("schema","ssfx.dot_join.v2")):
            value=invite()
            value[key]=bad
            with self.assertRaises(ValueError):
                validate_invitation(value,[])
        value=invite()
        value["author"]="untrusted"
        with self.assertRaises(ValueError):
            validate_invitation(value,[])
        value=invite()
        del value["source"]
        with self.assertRaises(ValueError):
            validate_invitation(value,[])
        value=invite()
        value.update(candidate="D32",mailbox_pr=2147483647,challenge="d"*64)
        self.assertEqual(validate_invitation(value,[]),value)

    def test_invitation_expiry_canonical_utc_and_max_interval(self):
        for key,bad in (("issued_at","2026-02-29T08:25:00Z"),("issued_at",ISSUED+"\n"),
                        ("issued_at","2026-12-24T08:25:00+00:00"),
                        ("expires_at",ISSUED),("expires_at","2026-12-25T08:25:01Z"),
                        ("expires_at","2026-12-24T08:24:59Z"),("expires_at",None)):
            value=invite()
            value[key]=bad
            with self.assertRaises(ValueError):
                validate_invitation(value,[])
        value=invite()
        value["expires_at"]="2026-12-25T08:25:00Z"
        self.assertEqual(validate_invitation(value,[]),value)

    def test_ack_every_pin_and_kind_exact(self):
        for key,bad in (("schema","other"),("candidate","D6"),("mailbox_pr",17),
                        ("reply_pr",5),("event","other"),("challenge","d"*32),
                        ("source","d"*40),("work_base","d"*40),("kind","TASK"),
                        ("outcome","ack"),("outcome","WORK_COMPLETE")):
            a=ack()
            a[key]=bad
            self.rejected(ack=a)
        a=ack()
        a["body"]="hello"
        self.rejected(ack=a)
        self.rejected(expected_work_base="d"*40)

    def test_observed_input_reply_project_pr_ids_and_edits(self):
        for part,pr,eid,stamp in (("observed_input",16,"201","2026-12-24T08:25:30Z"),
                                  ("observed_reply",4,"202","2026-12-24T08:26:00Z")):
            for field,bad in (("project","other/repo"),("pr",5),("id","0201"),
                              ("id",201),("id","9"*19),("id","0"),
                              ("updated_at","2026-12-24T08:26:01Z")):
                c=comment(pr,eid,stamp)
                c[field]=bad
                self.rejected(**{part:c})
        self.rejected(observed_reply=comment(4,"201","2026-12-24T08:26:00Z"))
        good=self.correlate(observed_reply=comment(4,"202","2026-12-24T08:25:30Z"))
        self.assertEqual(good["status"],"correlated")

    def test_chronology_future_rollback_and_exclusive_deadline(self):
        self.rejected(observed_input=comment(16,"201","2026-12-24T08:24:59Z"))
        self.rejected(observed_reply=comment(4,"202","2026-12-24T08:25:29Z"))
        self.rejected(observed_reply=comment(4,"202","2026-12-24T08:27:01Z"))
        self.rejected(high_water="2026-12-24T08:27:01Z")
        self.rejected(high_water=None)
        result=self.correlate(observed_reply=comment(4,"202",EXPIRES),as_of=EXPIRES)
        self.assertEqual(result["status"],"hold")
        self.assertEqual(result["outcome"],"expired")
        self.assertEqual(result["history"],[])
        self.flags(result)
        result=self.correlate(as_of=EXPIRES)
        self.assertEqual(result["status"],"hold")
        self.flags(result)

    def test_terminal_prior_no_replay_or_append(self):
        for phase in ("unknown","expired","cancelled","revoked"):
            result=self.correlate(prior_outcome=phase)
            self.flags(result)
            self.assertEqual(result["status"],"hold")
            self.assertEqual(result["outcome"],phase)
            self.assertEqual(result["history"],[])
        self.rejected(prior_outcome="correlated")
        self.rejected(prior_outcome="working")

    def test_overlap_history_candidate_mailbox_nonce_event_or_comment_id(self):
        for field in ("candidate","mailbox_pr","event","challenge"):
            h=previous()
            h[field]=invite()[field]
            with self.assertRaises(ValueError):
                validate_invitation(invite(),[h])
            self.rejected(history=[h])
        for key in ("input_id","reply_id"):
            for value in ("201","202"):
                h=previous()
                h[key]=value
                self.rejected(history=[h])
        self.rejected(history=[previous(),previous()])
        self.rejected(history=[previous()]*65)

    def test_bounded_raw_parser_duplicate_keys_and_exact_json_types(self):
        value=invite()
        raw=json.dumps(value,separators=(",",":")).encode()
        self.assertEqual(validate_invitation(raw+b" "*(16384-len(raw)),[]),value)
        for bad in (raw+b" "*(16385-len(raw)),raw+b"{}",b"\xff",b"["*5000+b"]"*5000,
                    raw.replace(b'"candidate":',b'"candidate":"D6","candidate":',1),
                    raw.replace(b'"mailbox_pr":16',b'"mailbox_pr":16.0',1),
                    raw.replace(b'"candidate":',b'"\\u0063andidate":"D6","candidate":',1),
                    b'{"a":NaN}',bytearray(raw)):
            with self.assertRaises(ValueError):
                validate_invitation(bad,[])
        result=self.correlate(invitation=raw,ack=json.dumps(ack()).encode(),
             observed_input=json.dumps(comment(16,"201","2026-12-24T08:25:30Z")).encode(),
             observed_reply=json.dumps(comment(4,"202","2026-12-24T08:26:00Z")).encode(),
             history=b"[]")
        self.assertEqual(result["status"],"correlated")
        self.flags(result)

    def test_malformed_history_and_direct_cycles_rejected(self):
        for row in ({"candidate":"D6"},dict(previous(),reply_id="101"),
                    dict(previous(),outcome="working"),dict(previous(),secret="x")):
            self.rejected(history=[row])
        value=invite()
        value["candidate"]=value
        with self.assertRaises(ValueError):
            validate_invitation(value,[])
        history=[]
        history.append(history)
        self.rejected(history=history)


if __name__=="__main__":
    unittest.main()
