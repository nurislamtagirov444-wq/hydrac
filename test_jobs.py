from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from jobs import JobStore

MODULE_DIR = str(Path(__file__).resolve().parent)
DIGEST = hashlib.sha256(b"synthetic prompt not stored").hexdigest()


class JobStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.path = self.root / "jobs.db"
        self.store = JobStore(self.path)
        self.intent = dict(job_id="job-1", provider="codex", profile_label="personal-a",
                           workspace=str(self.root), prompt_sha256=DIGEST,
                           model="openai/gpt-example#variant", effort="high", mode="read-only")

    def claim(self, **changes):
        request = dict(self.intent, **changes)
        return self.store.claim(**request)

    def test_running_durable_and_metadata_only(self):
        r = self.claim()
        for key, value in self.intent.items():
            self.assertEqual(value, r[key])
        self.assertEqual(r["state"], "running")
        self.assertIsNone(r["exit_code"])
        self.assertIsNone(r["result_path"])
        self.assertEqual(r, JobStore(self.path).get(r["job_id"]))
        self.assertEqual([r], self.store.list())
        b = self.path.read_bytes()
        self.assertNotIn(b"synthetic prompt not stored", b)
        self.assertIn(DIGEST.encode("ascii"), b)

    def test_duplicate_identical_and_different(self):
        original = self.claim()
        with self.assertRaises(ValueError):
            self.claim()
        with self.assertRaises(ValueError):
            self.claim(prompt_sha256="b"*64)
        with self.assertRaises(ValueError):
            JobStore(self.path).claim(**dict(self.intent, effort="low"))
        self.assertEqual(original, self.store.get("job-1"))

    def test_unresolved_intent_locks_new_ids_providers_and_aliases(self):
        original=self.claim()
        aliases=[str(self.root)]
        if self.root.drive:
            aliases.extend([str(self.root).swapcase(),str(self.root).replace("\\","/")])
        for n,workspace in enumerate(aliases):
            with self.subTest(workspace=n),self.assertRaises(ValueError):
                self.claim(job_id="alternate-"+str(n),provider="agy",profile_label="other-plan",
                           workspace=workspace,model="gemini-4-neon",effort="xhigh",mode="plan")
        self.assertEqual(self.store.list(),[original])
        unknown=self.store.finish("job-1","unknown",None,None)
        fresh=JobStore(self.path)
        with self.assertRaises(ValueError):
            fresh.claim(**dict(self.intent,job_id="after-restart",provider="claude",
                               profile_label="another",workspace=str(self.root).replace("\\","/")))
        self.assertEqual(fresh.list(),[unknown])

    def test_independent_read_tasks_and_disjoint_providers_remain_possible(self):
        self.claim()
        self.claim(job_id="different-digest",provider="agy",prompt_sha256="a"*64)
        self.claim(job_id="different-workspace",provider="claude",workspace=str(self.root/"another"))
        self.assertEqual(len(self.store.list()),3)

    def test_windows_unicode_casefold_and_slashes(self):
        self.claim(workspace="C:\\Work\\Ёлка")
        with self.assertRaises(ValueError):
            self.claim(job_id="alias",workspace="c:/work/ёлка",provider="agy")

    def test_resolved_outcomes_allow_new_explicit_job_id(self):
        self.claim()
        self.store.finish("job-1","known_failure",7,None)
        self.claim(job_id="second-explicit")
        self.store.finish("second-explicit","completed",0,None)
        self.claim(job_id="third-explicit")
        self.assertEqual(len(self.store.list()),3)

    def test_finish_terminal_once(self):
        self.claim()
        result = str(self.root / "result.txt")
        complete = self.store.finish("job-1", "completed", 0, result)
        self.assertEqual(complete["state"], "completed")
        self.assertEqual(complete["exit_code"], 0)
        self.assertEqual(complete["result_path"], result)
        self.assertEqual(complete, JobStore(self.path).get("job-1"))
        with self.assertRaises(ValueError):
            self.store.finish("job-1", "known_failure", 2, None)
        with self.assertRaises(ValueError):
            self.claim()
        self.assertEqual(complete, self.store.get("job-1"))

    def test_failure_and_unknown_sticky(self):
        self.claim(job_id="failed")
        self.store.finish("failed","known_failure",7,None)
        self.claim(job_id="unknown")
        u = self.store.finish("unknown","unknown",None,None)
        self.assertEqual(u["state"], "unknown")
        fresh=JobStore(self.path)
        for id_ in ("failed","unknown"):
            with self.assertRaises(ValueError):
                fresh.claim(**dict(self.intent,job_id=id_))
            with self.assertRaises(ValueError):
                fresh.finish(id_,"completed",0,None)
        self.assertEqual(u,fresh.get("unknown"))

    def test_unknown_observed_nonzero_is_not_retry_permission(self):
        self.claim()
        r=self.store.finish("job-1","unknown",124,None)
        self.assertEqual(r["exit_code"],124)
        self.assertEqual(r["state"],"unknown")
        with self.assertRaises(ValueError):
            self.claim()

    def test_invalid_claims_leave_no_record(self):
        bad = [
            ("job_id","../x"),("job_id",""),("job_id","a"*200),("job_id",1),
            ("provider","CODE X"),("provider","a@b.test"),
            ("profile_label","person@example.test"),("profile_label","github_pat_"+"x"*35),
            ("workspace","relative/path"),("workspace",str(self.root/".."/"Else")),
            ("workspace",r"\\somehost\share"),("workspace",str(self.root/"password=synthetic")),
            ("prompt_sha256","x"*64),("prompt_sha256","a"*63),("prompt_sha256","A"*64),
            ("model","https://example.test"),("model",""),("effort","a b"),("mode",None),
        ]
        for k,v in bad:
            with self.subTest(field=k),self.assertRaises(ValueError):
                self.claim(**{k:v})
        self.assertEqual([], self.store.list())

    def test_invalid_finish_leaves_running(self):
        original = self.claim()
        for state,code,path in (("running", None, None),("completed",None,None),
                ("completed",1,None),("known_failure",0,None),
                ("known_failure",None,None),("completed",False,None),
                ("unknown","124",None),("unknown",None,"relative.txt"),
                ("unknown",None,str(self.root/"token=synthetic"))):
            with self.subTest(state=state,code=code,path=path),self.assertRaises(ValueError):
                self.store.finish("job-1",state,code,path)
            self.assertEqual(original,self.store.get("job-1"))
        with self.assertRaises(ValueError):
            self.store.finish("missing","unknown",None,None)

    def test_get_and_list_bounds(self):
        self.assertIsNone(self.store.get("absent"))
        self.claim(job_id="first")
        self.claim(job_id="second", provider="agy", prompt_sha256="b"*64)
        self.assertEqual(len(self.store.list(1)),1)
        self.assertEqual({r["job_id"] for r in self.store.list(2)},{"first","second"})
        for limit in (True,0,-1,None,"1",1001):
            with self.subTest(limit=limit),self.assertRaises(ValueError):
                self.store.list(limit)
        with self.assertRaises(ValueError):
            self.store.get("../bad")

    def test_foreign_db_not_migrated(self):
        other = self.root / "other.db"
        with closing(sqlite3.connect(other)) as conn, conn:
            conn.execute("CREATE TABLE unrelated(note TEXT)")
            conn.execute("INSERT INTO unrelated VALUES('other data')")
        old=other.read_bytes()
        with self.assertRaises(ValueError):
            JobStore(other)
        self.assertEqual(old,other.read_bytes())
        with closing(sqlite3.connect(other)) as conn:
            self.assertEqual(conn.execute("SELECT note FROM unrelated").fetchone()[0],"other data")

    def test_empty_existing_file_not_adopted(self):
        other=self.root/"empty.db"
        other.write_bytes(b"")
        with self.assertRaises(ValueError):
            JobStore(other)
        self.assertEqual(other.read_bytes(),b"")

    def test_schema_changed_after_creation_not_adopted(self):
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("CREATE TABLE unexpected(flag TEXT)")
        old=self.path.read_bytes()
        with self.assertRaises(ValueError):
            self.claim()
        self.assertEqual(old,self.path.read_bytes())
        with self.assertRaises(ValueError):
            JobStore(self.path)

    def test_subprocess_restart_and_duplicate(self):
        code = ("import json,sys; from jobs import JobStore;"
                "s=JobStore(sys.argv[1]);"
                "print(json.dumps(s.claim(**json.loads(sys.argv[2]))))")
        args=[sys.executable,"-B","-c",code,str(self.path),json.dumps(self.intent)]
        child=subprocess.run(args,cwd=MODULE_DIR,check=True,capture_output=True,text=True,timeout=10)
        r=json.loads(child.stdout)
        self.assertEqual(r["state"],"running")
        self.assertEqual(r,self.store.get("job-1"))
        self.store.finish("job-1","unknown",None,None)
        retry=subprocess.run(args,cwd=MODULE_DIR,capture_output=True,text=True,timeout=10)
        self.assertNotEqual(retry.returncode,0)
        self.assertIn("ValueError",retry.stderr)
        self.assertEqual(self.store.get("job-1")["state"],"unknown")

    def test_two_processes_different_ids_same_unresolved_intent(self):
        code = ("import json,sys; from jobs import JobStore;"
                "s=JobStore(sys.argv[1]);"
                "s.claim(**json.loads(sys.argv[2]))")
        args=[sys.executable,"-B","-c",code,str(self.path)]
        p1=subprocess.Popen(args+[json.dumps(self.intent)],cwd=MODULE_DIR,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        p2=subprocess.Popen(args+[json.dumps(dict(self.intent,job_id="new-id",provider="agy",
                            profile_label="other",workspace=str(self.root).replace("\\","/")))],
                            cwd=MODULE_DIR,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        try:
            p1.communicate(timeout=10)
            p2.communicate(timeout=10)
            self.assertEqual(sorted([p1.returncode==0,p2.returncode==0]),[False,True])
            self.assertEqual(len(self.store.list()),1)
        finally:
            for p in (p1,p2):
                if p.poll() is None:
                    p.kill()
                    p.communicate()

    def test_two_processes_same_id_exactly_one_claim(self):
        code = ("import json,sys; from jobs import JobStore;"
                "s=JobStore(sys.argv[1]);"
                "s.claim(**json.loads(sys.argv[2]))")
        args=[sys.executable,"-B","-c",code,str(self.path),json.dumps(self.intent)]
        p1=subprocess.Popen(args,cwd=MODULE_DIR,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        p2=subprocess.Popen(args,cwd=MODULE_DIR,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        try:
            p1.communicate(timeout=10)
            p2.communicate(timeout=10)
            self.assertEqual(sorted([p1.returncode==0,p2.returncode==0]),[False,True])
            self.assertEqual(len(self.store.list()),1)
        finally:
            for p in (p1,p2):
                if p.poll() is None:
                    p.kill()
                    p.communicate()

    def test_account_reservation_running_and_unknown_survives_restart(self):
        prior = self.claim()
        for profile in ("personal-a", "PERSONAL-A"):
            with self.subTest(profile=profile), self.assertRaises(ValueError):
                self.claim(job_id="unrelated-task", prompt_sha256="b"*64,
                           workspace=str(self.root/"elsewhere"), profile_label=profile)
        self.assertEqual(self.store.list(), [prior])
        unknown = self.store.finish("job-1", "unknown", None, None)
        reopened = JobStore(self.path)
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            reopened.claim(**dict(self.intent, job_id="after-restart", prompt_sha256="c"*64,
                                  workspace=str(self.root/"other")))
        self.assertEqual(reopened.list(), [unknown])
        self.assertEqual(self.path.read_bytes(), before)

    def test_account_reservation_released_on_known_terminal(self):
        for terminal, code in (("completed", 0), ("known_failure", 3)):
            jid = "before-" + terminal
            self.claim(job_id=jid)
            self.store.finish(jid, terminal, code, None)
        self.assertEqual(self.claim(job_id="independent")["state"], "running")

    def test_write_scope_overlap_in_either_direction(self):
        for k, (first, second, first_mode, second_mode) in enumerate((
                ("/work", "/work", "workspace-write", "read-only"),
                ("/work", "/work/child", "workspace-write", "read-only"),
                ("/work/child", "/work", "read-only", "workspace-write"),
                ("/work/child", "/work", "workspace-write", "plan"),
                ("/work", "/work/child", "plan", "workspace-write"))):
            with self.subTest(first=first, second=second, first_mode=first_mode, second_mode=second_mode):
                s = JobStore(self.root/("overlap-%s.db" % k))
                s.claim(**dict(self.intent, workspace=first, mode=first_mode))
                with self.assertRaises(ValueError):
                    s.claim(**dict(self.intent, job_id="second", provider="agy", profile_label="other",
                                   workspace=second, prompt_sha256="b"*64, mode=second_mode))
                terminal = s.finish("job-1", "unknown", None, None)
                with self.assertRaises(ValueError):
                    JobStore(s.path).claim(**dict(self.intent, job_id="different-id", provider="claude",
                        profile_label="other", workspace=second, prompt_sha256="c"*64, mode=second_mode))
                self.assertEqual(s.list(), [terminal])

    def test_windows_write_scope_case_slashes_and_component_boundary(self):
        first = self.claim(workspace="C:\\Work\\App", mode="workspace-write")
        with self.assertRaises(ValueError):
            self.claim(job_id="overlap", provider="agy", workspace="c:/WORK/app/child",
                       prompt_sha256="b"*64, mode="read-only")
        self.claim(job_id="disjoint", provider="agy", workspace="c:/work/app2",
                   prompt_sha256="b"*64, mode="workspace-write")
        self.assertEqual(self.store.get("job-1"), first)
        self.assertEqual(len(self.store.list()), 2)

    def test_posix_scope_case_preserved_and_root_overlap(self):
        self.claim(workspace="/work/App", mode="workspace-write")
        self.claim(job_id="case-distinct", provider="agy", workspace="/work/app",
                   prompt_sha256="b"*64, mode="workspace-write")
        with self.assertRaises(ValueError):
            self.claim(job_id="ancestor", provider="claude", workspace="/",
                       prompt_sha256="c"*64, mode="read-only")

    def test_legacy_unrecognized_mode_is_conservative_hold(self):
        self.claim(workspace="/legacy")
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("UPDATE jobs SET mode='legacy-other-mode'")
        unknown = self.store.finish("job-1", "unknown", None, None)
        self.assertEqual(unknown["mode"], "legacy-other-mode")
        with self.assertRaises(ValueError):
            self.claim(job_id="overlap", provider="agy", workspace="/legacy/sub",
                       prompt_sha256="b"*64, mode="read-only")
        self.claim(job_id="independent", provider="agy", workspace="/independent",
                   prompt_sha256="b"*64, mode="read-only")

    def test_new_unrecognized_mode_refused(self):
        with self.assertRaises(ValueError):
            self.claim(mode="legacy-other-mode")
        self.assertEqual(self.store.list(), [])

    def test_legacy_digest_alias_remains_held_across_profiles(self):
        self.claim(prompt_sha256="a"*64)
        self.store.finish("job-1","unknown",None,None)
        with self.assertRaises(ValueError):
            self.claim(job_id="legacy-alias", provider="agy", profile_label="new",
                       prompt_sha256="b"*64, legacy_prompt_sha256="a"*64)
        self.assertEqual(len(self.store.list()), 1)
        for digest in ("bad", "A"*64, True, 1):
            with self.subTest(digest=digest), self.assertRaises(ValueError):
                self.claim(job_id="invalid", provider="agy", profile_label="new",
                           prompt_sha256="b"*64, legacy_prompt_sha256=digest)
        self.claim(job_id="unrelated", provider="agy", profile_label="new",
                   prompt_sha256="b"*64,legacy_prompt_sha256="a"*64,workspace="/separate")
        self.assertEqual(len(self.store.list()), 2)

    def test_claim_reservation_race_across_two_processes(self):
        code = ("import json,sys; from jobs import JobStore;"
                "s=JobStore(sys.argv[1]);"
                "s.claim(**json.loads(sys.argv[2]))")
        for kind in ("account", "workspace"):
            with self.subTest(kind=kind):
                path = self.root/("race-"+kind+".db")
                s = JobStore(path)
                left = dict(self.intent, workspace="/race/first",
                            mode="workspace-write" if kind=="workspace" else "read-only")
                right = dict(left, job_id="newer", prompt_sha256="b"*64)
                if kind=="account":
                    right["workspace"]="/different"
                else:
                    right.update(provider="agy", workspace="/race", mode="read-only")
                args = [sys.executable, "-B", "-c", code, str(path)]
                a = subprocess.Popen(args+[json.dumps(left)], cwd=MODULE_DIR,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                b = subprocess.Popen(args+[json.dumps(right)], cwd=MODULE_DIR,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                try:
                    a.communicate(timeout=10)
                    b.communicate(timeout=10)
                    self.assertEqual(sorted([a.returncode==0,b.returncode==0]), [False,True])
                    self.assertEqual(len(s.list()), 1)
                finally:
                    for p in (a,b):
                        if p.poll() is None:
                            p.kill()
                            p.communicate()



if __name__ == "__main__":
    unittest.main()
