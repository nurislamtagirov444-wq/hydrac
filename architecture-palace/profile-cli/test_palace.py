import json, tempfile, subprocess, sys, unittest
from pathlib import Path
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
if __name__=="__main__": unittest.main()
