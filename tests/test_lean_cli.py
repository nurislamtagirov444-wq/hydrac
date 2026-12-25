import contextlib, copy, io, json, tempfile, unittest, os, subprocess, sys
from pathlib import Path
from ssfx.lean.cli import evaluate, load_request, main

SHA = "ad8a3f61df0867e60f8e027f6f6910aa35f50b12"
DOTS = ["D1", "D2", "D3", "D4"]
def request():
    return {"schema":"ssfx.lean.request.v1",
        "snapshot":{"schema":"ssfx.lean.plan.v1","source_sha":SHA,"max_parallel":2,
            "workers":[{"dot":d,"status":"available","observed":True,
                "assigned_points":0,"capacity_points":10} for d in DOTS],
            "tasks":[{"id":"R1","status":"queued","owner":"D2","allowed_dots":["D2"],
                "privacy":"public","paths":["docs/review.md"],"depends":[],"points":2},
                {"id":"R2","status":"queued","owner":"D3","allowed_dots":["D3"],
                "privacy":"public","paths":["docs/ux.md"],"depends":[],"points":1}]},
        "records":[], "watch":{"now":1735144000,"last_health":1735143999,"active_count":0,
            "event_id":None,"seen_event_ids":[],"deadline":None,"stop":False,"unknown":False},
        "card_inputs":[]}
class CLI(unittest.TestCase):
    def test_two_independent_proposals_no_dispatch(self):
        req=request(); before=copy.deepcopy(req); out=evaluate(req)
        self.assertEqual(req,before)
        self.assertEqual(out["advice"]["proposals"],[{"id":"R1","dot":"D2","paths":["docs/review.md"],"points":2},{"id":"R2","dot":"D3","paths":["docs/ux.md"],"points":1}])
        self.assertFalse(out["advice"]["dispatch"]); self.assertFalse(out["watch"]["dispatch"])
        self.assertEqual(out["cards"],[]); self.assertIn("Дот",out["owner_report"])
    def test_unknown_hold_no_repeat(self):
        req=request(); req["snapshot"]["tasks"][0]["status"]="unknown";req["snapshot"]["tasks"][1]["paths"]=["docs/review.md"]
        req["watch"]["unknown"]=True
        a=evaluate(req);self.assertEqual(a["advice"]["proposals"],[])
        self.assertEqual(a["watch"]["action"],"hold")
    def test_global_holds_suppress_independent_proposals(self):
        for update in ({"stop":True}, {"unknown":True}, {"last_health":1735144001},
                       {"active_count":1,"deadline":None}):
            with self.subTest(update=update):
                req=request(); req["watch"].update(update)
                out=evaluate(req)
                self.assertEqual(out["watch"]["action"],"hold")
                self.assertEqual(out["advice"]["proposals"],[])
                self.assertEqual(out["advice"]["holds"],[
                    {"id":"R1","reason":"global_hold"},{"id":"R2","reason":"global_hold"}])
                self.assertEqual(out["cards"],[])
    def test_global_hold_forbids_card_even_with_valid_scope(self):
        req=request(); req["watch"]["stop"]=True
        req["card_inputs"]=[{"public_ok":True,"task":{"id":"R1","goal":"Review operations",
            "acceptance":"Return verified findings","constraints":["No external effect"],
            "paths":["docs/review.md"],"evidence":["https://github.com/nurislamtagirov444-wq/hydrac/blob/"+SHA+"/README.md"],"privacy":"public"}}]
        with self.assertRaises(ValueError): evaluate(req)
    def test_card_only_explicit_same_scope(self):
        req=request();req["card_inputs"]=[{"public_ok":True,"task":{"id":"R1","goal":"Review operations","acceptance":"Return verified findings","constraints":["No external effect"],"paths":["docs/review.md"],"evidence":["https://github.com/nurislamtagirov444-wq/hydrac/blob/"+SHA+"/README.md"],"privacy":"public"}}]
        ans=evaluate(req);self.assertEqual(len(ans["cards"]),1);self.assertFalse(ans["cards"][0]["draft"]["dispatch"])
        req["card_inputs"][0]["task"]["paths"]=["docs/ux.md"]
        with self.assertRaises(ValueError):evaluate(req)
    def test_reject_duplicate_and_nonfinite(self):
        for bad in ['{"a":1,"a":2}', '{"a":NaN}']:
            with tempfile.TemporaryDirectory() as d:
                p=Path(d)/"input.json";p.write_text(bad,encoding="utf-8")
                with self.assertRaises(ValueError):load_request(p)
    def test_cli_writes_utf8_even_with_legacy_console(self):
        env=dict(os.environ, PYTHONIOENCODING='cp1252')
        root=Path(__file__).resolve().parents[1]
        result=subprocess.run([sys.executable,'-B','-m','ssfx.lean','fixtures/actual-review.json'],
                              cwd=root,env=env,capture_output=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr.decode('ascii','replace'))
        self.assertIn('Принято результатов:',result.stdout.decode('utf-8'))

    def test_missing_and_invalid_shape_safe_cli(self):
        req=request();req["secret_extra"]="do not echo this"; out=io.StringIO(); err=io.StringIO()
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"input.json";p.write_text(json.dumps(req),encoding="utf-8")
            with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
                self.assertEqual(main([str(p)]),2)
        self.assertEqual(out.getvalue(),""); self.assertNotIn("do not echo this",err.getvalue())
if __name__=="__main__":unittest.main()
