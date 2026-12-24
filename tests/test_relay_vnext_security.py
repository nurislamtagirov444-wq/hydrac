"""Offline authorization boundary tests. No network, credentials, or external accounts."""
import importlib
import json
import unittest
from dataclasses import replace


class RelaySecurityTests(unittest.TestCase):
    def setUp(self):
        try:
            self.s = importlib.import_module("ssfx.relay_vnext.security")
        except ModuleNotFoundError as e:
            if e.name not in {"ssfx.relay_vnext", "ssfx.relay_vnext.security"}:
                raise
            self.fail("fixture relay authorization boundary is not implemented")

    def record(self, method="claim", **changes):
        r = {"v": 1, "method": method, "project": "p", "queue": "q"}
        if method not in {"whoami", "enroll", "inbox", "submit"}:
            r["task"] = "t"
        if method not in {"whoami", "inbox", "status"}:
            r.update(key="k1", version=0)
        return {**r, **changes}

    def parse(self, r):
        return self.s.decode_request(json.dumps(r).encode())

    def denied(self, code, fn, *args, **kwargs):
        with self.assertRaises(self.s.SecurityError) as cm:
            fn(*args, **kwargs)
        self.assertEqual(cm.exception.code, code)

    def inputs(self, subject="w", role="worker", channel="member"):
        return dict(identity=self.s.HostIdentity(subject, 4, channel),
                    grant=self.s.Grant(subject, "p", "q", role, 4),
                    assignment=self.s.Assignment("p", "q", "t", "w", "o", "r", "a"))

    def test_strict_envelope_preserves_key_and_version(self):
        r = self.record()
        self.assertEqual(self.parse(r), r)

    def test_duplicate_keys_at_any_depth_and_nonfinite_numbers(self):
        for raw in (b'{"v":1,"v":1}', b'{"a":{"b":1,"b":2}}'):
            self.denied("duplicate_key", self.s.decode_request, raw)
        for token in (b"NaN", b"Infinity", b"-Infinity", b"1e500"):
            self.denied("invalid_number", self.s.decode_request, b'{"v":'+token+b"}")

    def test_frame_is_bounded_bytes_and_invalid_json_is_not_accepted(self):
        self.denied("frame_size", self.s.decode_request, b" " * 65537)
        for raw in (b"\xff", b"{}", b"[]", b"{", b'{"v":1}{}', b"["*1600 + b"]"*1600):
            with self.subTest(raw_len=len(raw)):
                with self.assertRaises(self.s.SecurityError):
                    self.s.decode_request(raw)
        self.denied("invalid_frame", self.s.decode_request, '{"v":1}')

    def test_method_specific_fields_version_types_and_identity_injection(self):
        valid = self.record()
        for r in ({**valid, "v": True}, {**valid, "v": 2},
                  {**valid, "method": "report.noop"}, {**valid, "version": True},
                  {**valid, "version": -1}, {**valid, "version": 1.0},
                  {**valid, "role": "owner"}, {**valid, "subject": "r"},
                  {**valid, "project": "../p"}, {**valid, "queue": ""},
                  {**valid, "task": ["t"]}, {**valid, "key": "x"*97},
                  self.record("whoami", task="t"), self.record("status", version=1),
                  self.record("inbox", key="opaque"),
                  {k:v for k,v in valid.items() if k != "task"},
                  {k:v for k,v in valid.items() if k != "key"}):
            with self.subTest(r=r):
                self.denied("invalid_request", self.parse, r)

    def test_owner_coordinator_and_worker_do_not_inherit_other_roles(self):
        for method, subject, role in (("enroll","boss","owner"), ("submit","c","coordinator"),
                                      ("claim","w","worker"), ("report.heartbeat","w","worker"),
                                      ("report.fail","w","worker"), ("report.result","w","worker")):
            r = self.parse(self.record(method))
            self.assertIsNone(self.s.authorize(r, **self.inputs(subject, role)))
        for method, subject, role in (("enroll","c","coordinator"),("submit","boss","owner"),
                                      ("claim","boss","owner"),("report.verify","w","worker"),
                                      ("report.arm","w","worker"),("report.receipt","w","worker")):
            self.denied("denied", self.s.authorize, self.parse(self.record(method)),
                        **self.inputs(subject, role))

    def test_host_grant_is_current_unrevoked_and_bound_to_subject_project_queue(self):
        r = self.record()
        kw = self.inputs()
        for changes in ({"subject":"other"}, {"project":"other"}, {"queue":"other"},
                        {"epoch":5}, {"epoch":True}, {"revoked":True}, {"revoked":0},
                        {"role":"unknown"}):
            self.denied("denied", self.s.authorize, r,
                        **{**kw, "grant":replace(kw["grant"], **changes)})
        self.denied("denied", self.s.authorize, r, **{**kw, "identity":{"subject":"w","epoch":4}})
        self.denied("denied", self.s.authorize, r, **{**kw, "grant":None})

    def test_host_assignment_required_and_foreign_is_indistinguishable_from_missing(self):
        r = self.record("status")
        inputs = self.inputs()
        a = inputs["assignment"]
        for candidate in (None, replace(a, task="x"), replace(a, project="x"),
                          replace(a, queue="x"), replace(a, worker="x")):
            self.denied("denied", self.s.authorize, r, **{**inputs, "assignment":candidate})
        self.assertIsNone(self.s.authorize(r, **inputs))

    def test_independent_reviewer_observer_and_internal_adapter(self):
        for method, subject, role, channel in (
            ("report.verify","r","reviewer","member"),
            ("report.receipt","o","observer","internal"),
            ("report.arm","a","adapter","internal")):
            self.assertIsNone(self.s.authorize(self.record(method), **self.inputs(subject,role,channel)))
        for method, subject, role, channel in (
            ("report.verify","w","reviewer","member"), ("report.receipt","w","observer","internal"),
            ("report.arm","w","adapter","internal"), ("report.arm","other","adapter","internal"),
            ("report.arm","r","adapter","internal"), ("report.arm","a","adapter","member"),
            ("report.receipt","o","observer","member"), ("claim","c","worker","member"),
            ("report.verify","unassigned","reviewer","member")):
            self.denied("denied", self.s.authorize, self.record(method), **self.inputs(subject,role,channel))
        for worker, observer, reviewer in (("w","w","r"),("w","o","w"),("w","r","r")):
            kw = self.inputs("r","reviewer")
            kw["assignment"] = self.s.Assignment("p","q","t",worker,observer,reviewer)
            self.denied("denied", self.s.authorize, self.record("report.verify"), **kw)

    def test_arm_requires_explicit_current_adapter_binding(self):
        r = self.record("report.arm")
        kw = self.inputs("a","adapter","internal")
        for a in (self.s.Assignment("p","q","t","w","o","r"),
                  replace(kw["assignment"], task="other"),
                  replace(kw["assignment"], adapter="o"),
                  replace(kw["assignment"], adapter="r")):
            self.denied("denied", self.s.authorize, r, **{**kw, "assignment":a})

    def test_rotated_epoch_rejects_reuse_of_previously_valid_request(self):
        r = self.record("report.verify")
        kw = self.inputs("r","reviewer")
        self.assertIsNone(self.s.authorize(r, **kw))
        kw["grant"] = replace(kw["grant"], epoch=5)
        self.denied("denied", self.s.authorize, r, **kw)
        kw["identity"] = replace(kw["identity"], epoch=5)
        self.assertIsNone(self.s.authorize(r, **kw))
        kw["grant"] = replace(kw["grant"], revoked=True)
        self.denied("denied", self.s.authorize, r, **kw)

    def test_reads_authorize_one_scoped_operation_not_a_wildcard_export(self):
        for role, subject in (("worker","w"),("coordinator","c"),("reviewer","r")):
            for method in ("whoami","inbox","status"):
                self.assertIsNone(self.s.authorize(self.record(method), **self.inputs(subject,role)))
        self.denied("denied", self.s.authorize, self.record("inbox"), **self.inputs("o","observer"))
        self.denied("denied", self.s.authorize, self.record("status"), **self.inputs("other","reviewer"))

    def test_authorize_also_rejects_malformed_predecoded_requests(self):
        kw = self.inputs()
        self.denied("invalid_request", self.s.authorize, self.record(identity="w"), **kw)


if __name__ == "__main__":
    unittest.main()
