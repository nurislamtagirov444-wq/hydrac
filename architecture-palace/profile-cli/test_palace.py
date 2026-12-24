import json, tempfile, subprocess, sys, unittest, sqlite3, os
from pathlib import Path
from contextlib import closing
PROGRAM=Path(__file__).with_name("palace.py")
class CLI(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name).resolve()
        self.config=self.root/"profiles.json"
        self.data={"profiles":[{"id":"a","provider":"fixture","auth":"fixture","credential_ref":"none","model":"fixture","effort":"none","servers":{"catalog":["read"],"build":["inspect"]}},{"id":"b","provider":"fixture","auth":"fixture","credential_ref":"none","model":"fixture","effort":"none","servers":{"catalog":["read"]}}]}
        self.write()
    def tearDown(self): self.tmp.cleanup()
    def write(self): self.config.write_text(json.dumps(self.data),encoding="utf-8")
    def cli(self,*args,ok=True,state=None):
        db = state if state is not None else self.root/"state.sqlite3"
        p=subprocess.run([sys.executable,str(PROGRAM),"--config",str(self.config),"--state",str(db),*args],capture_output=True,text=True,timeout=10)
        if ok: self.assertEqual(p.returncode,0,p.stderr)
        else:
            self.assertNotEqual(p.returncode,0,p.stdout)
            self.assertFalse(p.stdout)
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
        self.assertFalse((self.root/"state.sqlite3").exists())
        self.assertFalse(self.cli("check","catalog","read")["allowed"])
        self.assertFalse((self.root/"state.sqlite3").exists())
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
    def assert_foreign_preserved(self, path):
        original = path.read_bytes()
        files = set(p.name for p in path.parent.iterdir())
        for args in (("status",),("check","catalog","read"),("select","a")):
            with self.subTest(path=path.name,args=args):
                error=self.cli(*args,ok=False,state=path)
                self.assertIn("new separate --state filename",error)
                self.assertEqual(original,path.read_bytes())
                self.assertEqual(files,set(p.name for p in path.parent.iterdir()))

    def test_legacy_state_requires_new_filename(self):
        db=self.root/"state.sqlite3"
        with closing(sqlite3.connect(db)) as c, c:
            c.execute("CREATE TABLE selection(slot INTEGER PRIMARY KEY,profile_id TEXT NOT NULL,namespace TEXT NOT NULL)")
            c.execute("INSERT INTO selection VALUES(1,'a','legacy')")
        self.assert_foreign_preserved(db)
        fresh=self.root/"new-state.sqlite3"
        self.assertEqual(self.cli("select","a",state=fresh)["id"],"a")
        self.assertEqual(self.cli("status",state=fresh)["id"],"a")
        self.assert_foreign_preserved(db)

    def test_unrelated_database_remains_byte_identical(self):
        db=self.root/"state.sqlite3"
        with closing(sqlite3.connect(db)) as c, c:
            c.execute("CREATE TABLE tasks(task_id TEXT PRIMARY KEY)")
            c.execute("INSERT INTO tasks VALUES('untouched')")
        self.assert_foreign_preserved(db)

    def test_unmarked_exact_schema_denied(self):
        db=self.root/"state.sqlite3"
        self.cli("select","a")
        with closing(sqlite3.connect(db)) as c, c:
            c.execute("PRAGMA application_id=0")
            c.execute("PRAGMA user_version=0")
        self.assert_foreign_preserved(db)

    def test_marked_database_with_foreign_object_denied(self):
        db=self.root/"state.sqlite3"
        self.cli("select","a")
        with closing(sqlite3.connect(db)) as c, c:
            c.execute("CREATE TRIGGER foreign_trigger AFTER UPDATE ON selection BEGIN SELECT 1; END")
        self.assert_foreign_preserved(db)

    def test_wrong_schema_version_denied(self):
        db=self.root/"state.sqlite3"
        self.cli("select","a")
        with closing(sqlite3.connect(db)) as c, c:
            c.execute("PRAGMA user_version=2")
        self.assert_foreign_preserved(db)

    def test_marked_database_with_unexpected_sidecar_denied(self):
        db=self.root/"state.sqlite3"
        self.cli("select","a")
        sidecar=db.with_name(db.name+"-journal")
        sidecar.write_bytes(b"fixture sidecar must not be recovered or removed")
        self.assert_foreign_preserved(db)
        self.assertEqual(sidecar.read_bytes(),b"fixture sidecar must not be recovered or removed")

    def test_preexisting_empty_or_non_database_file_denied(self):
        for name,value in (("empty.sqlite3",b""),("not-sqlite.sqlite3",b"fixture other content")):
            db=self.root/name
            db.write_bytes(value)
            self.assert_foreign_preserved(db)

    def test_symlink_to_valid_state_denied_without_mutation(self):
        db=self.root/"state.sqlite3"
        self.cli("select","a")
        link=self.root/"alias.sqlite3"
        try:
            link.symlink_to(db)
        except (OSError,NotImplementedError):
            self.skipTest("symlink creation unavailable on this host")
        self.assert_foreign_preserved(link)
        self.assertTrue(link.is_symlink())

    def test_hardlink_to_valid_state_denied_without_mutation(self):
        db=self.root/"state.sqlite3"
        self.cli("select","a")
        alias=self.root/"alias.sqlite3"
        try:
            os.link(db,alias)
        except (OSError,NotImplementedError):
            self.skipTest("hardlink creation unavailable on this host")
        self.assert_foreign_preserved(alias)

if __name__=="__main__": unittest.main()
