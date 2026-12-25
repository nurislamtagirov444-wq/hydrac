import unittest
from catalog_probe import parse_models, parse_rate_limits, account_fingerprint, _validate_catalog

def row(model,levels,hidden=False):
    return {"id":model,"model":model,"hidden":hidden,
            "supportedReasoningEfforts":[{"reasoningEffort":x,"description":"not retained"} for x in levels]}

class ProbeTests(unittest.TestCase):
    def test_exact_visible_options(self):
        src={"data":[row("gpt-6.2-astra",["low","high","xhigh"]),row("gpt-6.3-astra",["max"]),row("gpt-6-hidden",["high"],True)],"nextCursor":None}
        got=parse_models(src)
        self.assertEqual(got,{"gpt-6.2-astra":["low","high","xhigh"],"gpt-6.3-astra":["max"]})
        self.assertNotIn("gpt-6-hidden",got)
    def test_refuse_partial_and_malformed(self):
        for v in [{"data":[row("gpt-6",["high"])],"nextCursor":"opaque"},
                  {"data":[row("gpt-6",["bad"])],"nextCursor":None},
                  {"data":[row("gpt-6",["high","high"])],"nextCursor":None},
                  {"data":[row("gpt-6",["high"]),row("gpt-6",["low"])],"nextCursor":None},
                  {"data":[row("secret_key_abc",["high"])],"nextCursor":None},
                  {"data":[{"id":"gpt-6","model":"gpt-6","supportedReasoningEfforts":[]}],"nextCursor":None}]:
            with self.assertRaises(ValueError): parse_models(v)
    def test_rate_fields_only(self):
        raw={"accountId":"SECRET", "ordinaryUsageAllowed":False,
             "rateLimits":{"primary":{"usedPercent":73,"windowDurationMins":300,"resetsAt":1799999999},"secondary":None,"credits":{"balance":"PRIVATE"}}}
        got=parse_rate_limits(raw)
        self.assertEqual(got,{"known":True,"ordinary_usage_allowed":False,"primary":{"used_percent":73,"window_minutes":300,"resets_at":1799999999},"secondary":None})
        self.assertNotIn("SECRET",str(got));self.assertNotIn("PRIVATE",str(got))
    def test_no_inferred_usage_permission(self):
        got=parse_rate_limits({"rateLimits":{"primary":{"usedPercent":0,"windowDurationMins":300,"resetsAt":None},"secondary":None}})
        self.assertIsNone(got["ordinary_usage_allowed"])
    def test_reject_bad_numeric_types(self):
        for pct in [True, float("nan"), -1, 101, "1"]:
            with self.assertRaises(ValueError):
                parse_rate_limits({"rateLimits":{"primary":{"usedPercent":pct,"windowDurationMins":300,"resetsAt":None},"secondary":None}})
    def test_account_binding(self):
        a={"account":{"type":"chatgpt","email":"private@example.test","workspaceName":"A"},"userId":"user-a"}
        f=account_fingerprint(a,a,{"accountId":"workspace-one"})
        self.assertRegex(f,r"^[a-f0-9]{64}$")
        self.assertNotEqual(f,account_fingerprint(a,a,{"accountId":"workspace-two"}))
        self.assertIsNone(account_fingerprint(a,a,{"accountId":None}))
        self.assertIsNone(account_fingerprint(dict(a,userId=None),dict(a,userId=None),{"accountId":"workspace-one"}))
        with self.assertRaises(ValueError):account_fingerprint(a,dict(a,userId="user-b"),{"accountId":"workspace-one"})
        with self.assertRaises(ValueError):account_fingerprint(a,{"account":{"type":"apiKey"}},{})

    def test_catalog_guard(self):
        _validate_catalog({"agy":{},"codex":{"gpt-6.2-astra":["high"]},"claude":{}})
        for obj in [{"codex":{}},{"agy":{},"codex":{"gpt-6":["unknown"]},"claude":{}},{"agy":{},"codex":{},"claude":{},"token":"abc"}]:
            with self.assertRaises(ValueError): _validate_catalog(obj)

if __name__=="__main__": unittest.main()
