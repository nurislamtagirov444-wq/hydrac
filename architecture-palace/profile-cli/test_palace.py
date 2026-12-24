import json, tempfile, subprocess, sys, unittest, sqlite3
from pathlib import Path
from contextlib import closing
PROGRAM=Path(__file__).with_name("palace.py")
class CLI(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.config=self.root/"profiles.json"
        self.data={"profiles":[{"id":"a","provider":"fixture","auth":"fixture","credential_ref":"none","model":"fixture","effort":"none","servers":{"catalog":["read"],"build":["inspect"]}},{"id":"b","provider":"fixture","auth":"fixture","credential_ref":"none","model":"fixture","effort":"none","servers":{"catalog":["read"]}}]}
        self.write()
    def tearDown(self): self.tmp.cleanup()
    def write(self): self.config.write_text(json.dumps(self.data),encoding="utf-8")
    def cli(self,*args,ok=True):
        p=subprocess.run([sys.executable,str(PROGRAM),"--config",str(self.config),"--state",str(self.root/"state.sqlite3"),*args],capture_output=True,text=True,timeout=10)
        if ok: self.assertEqual(p.returncode,0,p.stderr)
        else: self.assertNotEqual(p.returncode,0,p.stdout)
        return json.loads(p.stdout) if ok else p.stderr
    def test_select_roundtrip(self):
        a=self.cli("select","a")
        b=self.cli("select","b")
        self.assertNotEqual(a["session_namespace"],b["session_namespace"])
        self.assertEqual(a,self.cli("select","a"))
        self.assertEqual(self.cli("status"),a)
    def test_list(self):
        self.assertEqual([x["id"] for x in self.cli("list")],["a","b"])
    def test_unknown_profile(self):
        self.cli("select","a");self.cli("select","missing",ok=False)
        self.assertEqual(self.cli("status")["id"],"a")
    def test_no_selection(self):
        self.assertIsNone(self.cli("status"))
    def test_grant_namespaced(self):
        self.cli("select","a")
        self.assertTrue(self.cli("check","build","inspect")["allowed"])
        self.assertFalse(self.cli("check","catalog","inspect")["allowed"])
        self.assertFalse(self.cli("check","catalog","write")["allowed"])
        self.cli("select","b")
        self.assertFalse(self.cli("check","build","inspect")["allowed"])
    def test_revocation(self):
        self.cli("select","a");self.data["profiles"][0]["servers"]={};self.write()
        self.assertFalse(self.cli("check","catalog","read")["allowed"])
    def test_config_bad_fields(self):
        self.data["profiles"][0]["api_key"]="secret_fixture";self.write()
        err=self.cli("list",ok=False)
        self.assertNotIn("secret_fixture",err)
    def test_duplicate_profile(self):
        self.data["profiles"].append(self.data["profiles"][0]);self.write()
        self.cli("list",ok=False)
    def test_path_traversal(self):
        self.data["profiles"][0]["id"]="../escape";self.write()
        self.cli("list",ok=False)
    def test_stale_selection(self):
        self.cli("select","a");self.data["profiles"]=self.data["profiles"][1:];self.write()
        self.cli("status",ok=False)
    def test_secret_literal(self):
        self.data["profiles"][0]["credential_ref"]="sk-fixture-secret";self.write()
        self.assertNotIn("sk-fixture-secret",self.cli("list",ok=False))
    def test_wildcard_grant(self):
        self.data["profiles"][0]["servers"]["catalog"]=["*"];self.write();self.cli("list",ok=False)
    def test_duplicate_json_key(self):
        self.config.write_text('{"profiles":[],"profiles":[]}',encoding="utf-8")
        self.cli("list",ok=False)
    def test_no_execution(self):
        self.cli("select","a")
        self.assertFalse(self.cli("check","catalog","read")["executes"])
    def test_expanded_grant_requires_reselect(self):
        self.cli("select","a")
        self.data["profiles"][0]["servers"]["catalog"].append("write");self.write()
        self.cli("check","catalog","write",ok=False)
        self.cli("select","a")
        self.assertTrue(self.cli("check","catalog","write")["allowed"])
    def test_mode_changed_requires_reselect(self):
        self.cli("select","a");self.data["profiles"][0]["model"]="changed";self.write()
        self.cli("status",ok=False)
    def test_revocation_cannot_restore_without_select(self):
        self.cli("select","a");self.data["profiles"][0]["servers"]={};self.write()
        self.assertFalse(self.cli("check","catalog","read")["allowed"])
        self.data["profiles"][0]["servers"]={"catalog":["read"]};self.write()
        self.cli("check","catalog","read",ok=False)
    def test_deep_json_generic_error(self):
        self.config.write_text("["*2000+"0"+"]"*2000,encoding="utf-8")
        err=self.cli("list",ok=False)
        self.assertNotIn("Traceback",err)
    def test_real_auth_plan_never_executes(self):
        self.data["profiles"][0].update(provider="example",auth="api_key",credential_ref="env:EXAMPLE_KEY")
        self.write();self.cli("select","a")
        r=self.cli("check","catalog","read")
        self.assertFalse(r["executes"]);self.assertEqual(r["execution"],"disabled")
    def test_corrupt_state_multiple_rows(self):
        db=self.root/"state.sqlite3"
        with closing(sqlite3.connect(db)) as c, c:
            c.execute("CREATE TABLE selection(slot INTEGER,profile_id TEXT,namespace TEXT,mode_pin TEXT,grants_pin TEXT)")
            c.executemany("INSERT INTO selection VALUES(1,?,?,NULL,NULL)",[("a","x"),("b","y")])
        self.cli("status",ok=False)
    def test_legacy_state_requires_reselect(self):
        db=self.root/"state.sqlite3"
        with closing(sqlite3.connect(db)) as c, c:
            c.execute("CREATE TABLE selection(slot INTEGER PRIMARY KEY,profile_id TEXT NOT NULL,namespace TEXT NOT NULL)")
            c.execute("INSERT INTO selection VALUES(1,'a','legacy')")
        self.cli("status",ok=False)
        self.assertEqual(self.cli("select","a")["id"],"a")
        self.assertEqual(self.cli("status")["id"],"a")
if __name__=="__main__": unittest.main()
