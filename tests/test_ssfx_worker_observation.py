"""Fixed public observation schema: metadata only, not worker identity/telemetry."""
from copy import deepcopy
import json
import unittest

from ssfx.worker_observation import (
    decode_observation, encode_observation, validate_observation, observation_freshness,
)

STAMP="2026-12-24T08:03:00Z"
SOURCE="a"*40
PROJECT="nurislamtagirov444-wq/hydrac"


def record(kind,eid,at=STAMP,source=SOURCE):
    return {"kind":kind,"id":eid,"at":at,"source":source}


def sample():
    return {"schema":"ssfx.worker_observation.v1","project":PROJECT,"generated_at":STAMP,
            "identity_verified":False,"live_telemetry":False,"active_workers":None,
            "rows":[
                {"id":"D1","inbox_pr":4,"last_work":record("ci_run","123"),
                 "last_status":None,"controller":"local_return_verified"},
                {"id":"D2","inbox_pr":3,"last_work":record("work_result","456"),
                 "last_status":record("status_receipt","789"),"controller":"reported_return"},
                {"id":"D3","inbox_pr":2,"last_work":record("work_result","457"),
                 "last_status":None,"controller":"reported_return"},
                {"id":"D4","inbox_pr":9,"last_work":None,
                 "last_status":record("status_receipt","790"),"controller":"unknown"},
            ]}


class WorkerObservationTests(unittest.TestCase):
    def deny(self,value):
        with self.assertRaises(ValueError):
            validate_observation(value)
        with self.assertRaises(ValueError):
            encode_observation(value)

    def test_roundtrip_fixed_values_and_deterministic_order(self):
        value=sample()
        expected=json.dumps(value,ensure_ascii=True,sort_keys=True,separators=(",",":")).encode("ascii")
        self.assertEqual(validate_observation(value),value)
        self.assertEqual(encode_observation(value),expected)
        reordered=dict(reversed(list(value.items())))
        reordered["rows"]=[dict(reversed(list(r.items()))) for r in value["rows"]]
        self.assertEqual(encode_observation(reordered),expected)
        self.assertEqual(decode_observation(expected),value)
        self.assertEqual(decode_observation(json.dumps(value,indent=2).encode()),value)

    def test_validation_copy_and_null_history(self):
        value=sample()
        for row in value["rows"]:
            row.update(last_work=None,last_status=None,controller="unknown")
        validated=validate_observation(value)
        self.assertEqual(validated,value)
        self.assertIsNot(validated,value)
        self.assertIsNot(validated["rows"][0],value["rows"][0])
        value["rows"][0]["id"]="changed"
        self.assertEqual(validated["rows"][0]["id"],"D1")

    def test_exact_root_literals_no_claims_or_extra_keys(self):
        for key,bad in (("schema","ssfx.worker_observation.v2"),("project","other/repo"),
                        ("identity_verified",True),("identity_verified",0),
                        ("live_telemetry",True),("live_telemetry","false"),
                        ("active_workers",0),("active_workers",[]),("generated_at",None)):
            value=sample()
            value[key]=bad
            self.deny(value)
        for key in sample():
            value=sample()
            del value[key]
            self.deny(value)
        value=sample()
        value["active_count"]=4
        self.deny(value)

    def test_exact_rows_order_and_pr_integers(self):
        for changed in ([],[sample()["rows"][0]]*4,tuple(sample()["rows"]),
                        list(reversed(sample()["rows"])),sample()["rows"]+[{}]):
            value=sample()
            value["rows"]=changed
            self.deny(value)
        for key,bad in (("id","G1"),("id","D3"),("inbox_pr","3"),("inbox_pr",3.0),
                        ("inbox_pr",True),("inbox_pr",9),("controller","working")):
            value=sample()
            value["rows"][1][key]=bad
            self.deny(value)
        value=sample()
        value["rows"][1]["body"]="free text"
        self.deny(value)
        value=sample()
        del value["rows"][1]["controller"]
        self.deny(value)

    def test_remote_controller_cannot_be_local_verified(self):
        for idx in (1,2,3):
            value=sample()
            value["rows"][idx]["controller"]="local_return_verified"
            self.deny(value)

    def test_role_specific_record_kinds_and_d1_no_status(self):
        for idx,key,kind in ((0,"last_work","work_result"),(0,"last_status","status_receipt"),
                            (1,"last_work","ci_run"),(3,"last_status","work_result")):
            value=sample()
            value["rows"][idx][key]=record(kind,"1001")
            self.deny(value)
        value=sample()
        value["rows"][1]["last_work"]["url"]="https://example.test/"
        self.deny(value)
        value=sample()
        del value["rows"][1]["last_work"]["source"]
        self.deny(value)

    def test_record_id_source_and_type_boundaries(self):
        for eid in ("0","01","",1,True,"1"*19,"-1","+1","1.0","1e3","١","1/../../x","<script>"):
            value=sample()
            value["rows"][2]["last_work"]["id"]=eid
            self.deny(value)
        for source in ("A"*40,"a"*39,"a"*41,"g"*40,123,"https://x","a"*39+"\n"):
            value=sample()
            value["rows"][2]["last_work"]["source"]=source
            self.deny(value)
        value=sample()
        value["rows"][2]["last_work"]["id"]="999999999999999999"
        self.assertEqual(validate_observation(value),value)

    def test_duplicate_evidence_within_kind_and_comment_namespace(self):
        for idx,key,kind,eid in ((2,"last_work","work_result","456"),
                               (3,"last_status","status_receipt","789"),
                               (3,"last_status","status_receipt","456"),
                               (2,"last_work","work_result","789")):
            value=sample()
            value["rows"][idx][key]=record(kind,eid)
            self.deny(value)
        value=sample()
        value["rows"][2]["last_work"]["id"]="123" # run and comment namespaces separate
        self.assertEqual(validate_observation(value),value)

    def test_canonical_utc_and_no_future_details(self):
        for bad in ("2026-02-29T00:00:00Z","2024-02-30T00:00:00Z","0000-01-01T00:00:00Z",
                    "2026-12-24T24:00:00Z","2026-12-24T08:03:60Z","2026-12-24T08:03:00+00:00",
                    "2026-12-24t08:03:00z","2026-12-24T08:03:00.0Z","2026-1-24T08:03:00Z",
                    "2026-12-24 08:03:00Z",STAMP+"\n"):
            value=sample()
            value["generated_at"]=bad
            self.deny(value)
            value=sample()
            value["rows"][1]["last_status"]["at"]=bad
            self.deny(value)
        value=sample()
        value["rows"][1]["last_status"]["at"]="2026-12-24T08:03:01Z"
        self.deny(value)
        value["rows"][1]["last_status"]["at"]="2024-02-29T23:59:59Z"
        self.assertEqual(validate_observation(value),value)

    def test_freshness_boundaries_and_clock_rollback(self):
        for now,want in ((STAMP,"fresh"),("2026-12-24T08:33:00Z","fresh"),
                         ("2026-12-24T08:33:01Z","stale"),("2026-12-24T08:02:59Z","unknown"),
                         (None,"unknown"),("invalid","unknown"),(0,"unknown")):
            self.assertEqual(observation_freshness(STAMP,now),want)
        self.assertEqual(observation_freshness(None,STAMP),"unknown")
        self.assertEqual(observation_freshness("2024-02-29T23:59:59Z","2024-03-01T00:00:00Z"),"fresh")

    def test_decode_duplicate_keys_at_root_row_and_record(self):
        raw=encode_observation(sample())
        for needle,replacement in ((b'"project":',b'"project":"ignored","project":'),
                                   (b'"controller":',b'"controller":"unknown","controller":'),
                                   (b'"kind":',b'"kind":"ci_run","kind":')):
            with self.assertRaises(ValueError):
                decode_observation(raw.replace(needle,replacement,1))
        escaped=raw.replace(b'"project":',b'"\\u0070roject":"ignored","project":',1)
        with self.assertRaises(ValueError):
            decode_observation(escaped)

    def test_decode_utf8_malformed_deep_and_size(self):
        raw=encode_observation(sample())
        limit=16*1024
        self.assertEqual(decode_observation(raw+b" "*(limit-len(raw))),sample())
        for bad in (raw+b" "*(limit+1-len(raw)),b"",b"\xff",b"\xef\xbb\xbf"+raw,
                    raw+b"{}",b'{"x":NaN}',b'{"x":Infinity}',b"["*5000+b"]"*5000,
                    raw.replace(b'"inbox_pr":3',b'"inbox_pr":3e0',1),
                    raw.replace(b'"inbox_pr":3',b'"inbox_pr":03',1),
                    raw.replace(b'"inbox_pr":3',b'"inbox_pr":'+b'9'*5000,1),
                    raw.decode(),bytearray(raw),memoryview(raw)):
            with self.assertRaises(ValueError):
                decode_observation(bad)

    def test_direct_objects_subclasses_cycles_and_unexpected_types(self):
        class StrangeDict(dict):
            pass
        class StrangeStr(str):
            pass
        self.deny(StrangeDict(sample()))
        value=sample()
        value["rows"][1]["id"]=StrangeStr("D2")
        self.deny(value)
        value=sample()
        value["rows"][1]["last_work"]=value
        self.deny(value)
        value=sample()
        value["rows"][1]["controller"]={"self":value}
        self.deny(value)


if __name__=="__main__":
    unittest.main()
