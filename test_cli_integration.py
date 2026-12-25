"""Independent offline integration tests for OfficialCLI.

The only child processes are explicit Python fixtures supplied through a test
dependency injection. No provider requests, authorization, accounts or
credential stores are accessed. Synthetic catalog/route values are test-only.
"""
import builtins
import contextlib
from dataclasses import replace
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

import agent_cli
from agent_cli import Plan, make_plan, execute, public_plan
from jobs import JobStore
from runner import run_once

PROMPT = "INTEGRATION-ONLY synthetic prompt 79abca — проверить; & | %NOEXPAND%\nline two"
CATALOG = {"codex": {"fixture-codex-model": ["high"]},
           "agy": {"fixture-agy-model": ["xhigh"]},
           "claude": {"fixture-claude-model": ["high"]}}
PY = str(Path(sys.executable).resolve())
PY_SHA = hashlib.sha256(Path(PY).read_bytes()).hexdigest()
CAP = 8 * 1024 * 1024
DIGEST = hashlib.sha256(PROMPT.encode("utf-8")).hexdigest()
USAGE = {"input_tokens":10,"cached_input_tokens":0,"cache_write_input_tokens":0,
         "output_tokens":5,"reasoning_output_tokens":0}


def codex_events(text="Synthetic answer"):
    return [{"type":"thread.started","thread_id":"fixture-thread"},
            {"type":"turn.started"},
            {"type":"item.completed","item":{"id":"item_1","type":"agent_message","text":text}},
            {"type":"turn.completed","usage":dict(USAGE)}]


def fixture_print(events):
    # This serializes only synthetic JSONL; no provider process or account.
    return "print("+repr("\n".join(json.dumps(e) for e in events))+")"


class Integration(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="official-cli-qa-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.workspace = self.root / "workspace"
        self.results = self.root / "results"
        self.workspace.mkdir()
        self.results.mkdir()
        self.ledger = self.root / "jobs.db"
        self.store = JobStore(self.ledger)
        self.prompt_file = self.workspace / "task.txt"
        self.prompt_file.write_bytes(PROMPT.encode("utf-8"))
        # Inert, never executable; used ONLY for validation of a plan's local route
        # identity without dependence on a machine's installed account providers.
        self.route_file = self.root / "codex.exe"
        self.route_file.write_bytes(b"synthetic inert route metadata fixture, no executable code")
        self.route = dict(executable=str(self.route_file),
                          sha256=hashlib.sha256(self.route_file.read_bytes()).hexdigest(),
                          version="0.177.1")
        self.calls = []

    def make(self, **kw):
        values=dict(provider="codex", route=self.route, catalog=CATALOG,model="fixture-codex-model",
                    effort="high",mode="read-only",workspace=str(self.workspace),
                    prompt_file=str(self.prompt_file),job_id="plan-only",profile_label="qa-current",
                    result_dir=str(self.results),timeout_s=8)
        return make_plan(**dict(values, **kw))

    def fixture(self, job_id, code, args=(), timeout=10, prompt=PROMPT, cwd=None):
        # Manual Plan with Python executable only in test; public production
        # CLI cannot request arbitrary executable or model routes.
        return Plan(job_id,"codex","qa-current",str(cwd or self.workspace),
                    hashlib.sha256(prompt.encode("utf-8")).hexdigest(),"fixture-codex-model",
                    "high","read-only",(PY,"-I","-B","-c",code,*args),prompt,
                    str(self.results),timeout,PY,PY_SHA,sys.version.split()[0])

    def runner_checked(self,argv,stdin_text,cwd,result_dir,job_id,timeout_s):
        self.calls.append(job_id)
        now=JobStore(self.ledger).get(job_id)
        self.assertIsNotNone(now)
        self.assertEqual(now["state"],"running","durable claim must precede launch")
        self.assertEqual(str(argv[0]),PY,"only explicit Python fixture may launch")
        self.assertEqual(now["prompt_sha256"],hashlib.sha256(stdin_text.encode("utf-8")).hexdigest())
        return run_once(list(argv),stdin_text,cwd,result_dir,job_id,timeout_s)

    def simulate(self, plan, runner=None, auth=lambda _: True, store=None):
        return execute(plan,store or self.store,runner_fn=runner or self.runner_checked,auth_checker=auth)

    def output(self, result):
        self.assertIsNotNone(result["result_path"])
        path = Path(result["result_path"])
        self.assertTrue(path.is_file())
        self.assertEqual(path.parent.resolve(), self.results)
        self.assertLessEqual(path.stat().st_size, CAP)
        return path.read_bytes()

    def ledger_excludes_prompt(self, prompt=PROMPT):
        raw = prompt.encode("utf-8")
        for p in self.root.glob("jobs.db*"):
            if p.is_file():
                self.assertNotIn(raw, p.read_bytes(), str(p))
        rows = self.store.list()
        self.assertNotIn(prompt, json.dumps(rows, ensure_ascii=False))
        return rows

    def test_pure_plan_redacts_prompt_and_never_touches_auth_or_process(self):
        originals=(builtins.open,io.open,os.open)
        sensitive_parts=("auth.json","credentials.json","cookies","login.json","token.json",
                         ".codex\\auth",".claude\\credentials",".gemini\\oauth")
        def protect(opener):
            def checked(filename,*args,**kwargs):
                if isinstance(filename,(str,bytes,os.PathLike)):
                    name=os.fsdecode(filename).lower()
                    if any(part in name for part in sensitive_parts):
                        self.fail("attempted credential/cookie file read")
                return opener(filename,*args,**kwargs)
            return checked
        env_type=type(os.environ)
        real_getitem=env_type.__getitem__
        forbidden={"OPENAI_API_KEY","ANTHROPIC_API_KEY","GEMINI_API_KEY","GOOGLE_API_KEY",
                   "CODEX_API_KEY","ANTHROPIC_AUTH_TOKEN","GEMINI_ACCESS_TOKEN"}
        def safe_getitem(env,key):
            if str(key).upper() in forbidden:
                self.fail("attempted credential environment read")
            return real_getitem(env,key)
        with contextlib.ExitStack() as stack:
            for module, name, original in [(builtins,"open",originals[0]),(io,"open",originals[1]),(os,"open",originals[2])]:
                stack.enter_context(mock.patch.object(module,name,protect(original)))
            stack.enter_context(mock.patch.object(env_type,"__getitem__",safe_getitem))
            popen=stack.enter_context(mock.patch.object(subprocess,"Popen",side_effect=AssertionError("provider launched")))
            launch=stack.enter_context(mock.patch.object(subprocess,"run",side_effect=AssertionError("provider launched")))
            system=stack.enter_context(mock.patch.object(os,"system",side_effect=AssertionError("shell launched")))
            p=self.make()
            redacted=json.dumps(public_plan(p),ensure_ascii=False)
        self.assertEqual(p.prompt_sha256,DIGEST)
        self.assertEqual(p.stdin_text,PROMPT)
        self.assertNotIn(PROMPT,redacted)
        self.assertNotIn("INTEGRATION-ONLY",redacted)
        self.assertEqual(self.store.list(),[])
        self.assertEqual(list(self.results.iterdir()),[])
        for f in (popen,launch,system):f.assert_not_called()

    def test_prompt_bom_and_plain_input_have_identical_canonical_digest(self):
        plain=self.make(job_id="plain")
        self.prompt_file.write_bytes(b"\xef\xbb\xbf"+PROMPT.encode("utf-8"))
        bom=self.make(job_id="bom")
        self.assertEqual(plain.stdin_text,bom.stdin_text)
        self.assertEqual(plain.prompt_sha256,bom.prompt_sha256)
        self.assertEqual(bom.prompt_sha256,DIGEST)

    def test_legacy_bom_digest_running_or_unknown_blocks_plain_prompt(self):
        for state in ("running","unknown"):
            with self.subTest(state=state):
                prompt=PROMPT+" "+state
                self.prompt_file.write_bytes(prompt.encode("utf-8"))
                plan=self.make(job_id="new-"+state)
                legacy=hashlib.sha256(b"\xef\xbb\xbf"+prompt.encode("utf-8")).hexdigest()
                # Separate fixture journals: a legitimate running reservation
                # in one subcase must not interfere with the UNKNOWN subcase.
                ledger=self.root/("legacy-"+state+".db")
                store=JobStore(ledger)
                store.claim("legacy-"+state,"codex","qa-current",str(self.workspace),
                            legacy,plan.model,plan.effort,plan.mode)
                if state=="unknown":
                    store.finish("legacy-"+state,state,None,None)
                runner=mock.Mock(return_value={"state":"known_failure","exit_code":-1})
                auth=mock.Mock(return_value=True)
                with self.assertRaisesRegex(ValueError,"unresolved"):
                    self.simulate(plan,runner=runner,auth=auth,store=JobStore(ledger))
                runner.assert_not_called()
                auth.assert_not_called()
                self.assertIsNone(store.get(plan.job_id))
                self.assertEqual(store.get("legacy-"+state)["state"],state)

    def test_invalid_plan_never_claims_or_launches(self):
        for changes in (dict(catalog={}),dict(model="not-in-catalog"),dict(effort="ultra"),
                        dict(mode="danger-full-access"),dict(workspace=str(self.root/"missing"))):
            with self.subTest(changes=changes):
                with mock.patch.object(subprocess,"Popen",side_effect=AssertionError("provider launched")) as proc:
                    with self.assertRaises((ValueError,FileNotFoundError)):
                        self.make(**changes)
                    proc.assert_not_called()
        self.assertEqual(self.store.list(),[])

    def test_auth_false_does_not_claim_or_launch(self):
        plan=self.fixture("blocked","raise AssertionError('not executed')")
        never=mock.Mock(side_effect=AssertionError("unauthorized runner launch"))
        r=self.simulate(plan,runner=never,auth=lambda _:False)
        self.assertEqual(r["state"],"blocked")
        never.assert_not_called()
        self.assertIsNone(self.store.get(plan.job_id))
        self.assertEqual(list(self.results.iterdir()),[])

    def test_literal_input_success_then_duplicate_and_collision_never_run(self):
        payload='literal & echo WRONG > injected.txt | %PATH% "quoted"'
        plan=self.fixture("literal",
            "import sys,json; text=sys.argv[1]+'\\n'+sys.stdin.buffer.read().decode('utf-8'); "
            "events="+repr(codex_events())+"; events[2]['item']['text']=text; "
            "sys.stdout.buffer.write(('\\n'.join(json.dumps(e,ensure_ascii=False) for e in events)+'\\n').encode('utf-8'))",
            args=[payload])
        self.assertEqual(self.simulate(plan)["state"],"completed")
        row=self.store.get(plan.job_id)
        self.assertEqual(row["state"],"completed")
        self.assertEqual(row["exit_code"],0)
        events=[json.loads(line) for line in self.output(row).decode("utf-8").splitlines()]
        self.assertEqual(events[2]["item"]["text"],payload+"\n"+PROMPT)
        self.assertEqual(events[-1],{"type":"turn.completed","usage":USAGE})
        self.assertFalse((self.workspace/"injected.txt").exists())
        self.ledger_excludes_prompt()
        never=mock.Mock(side_effect=AssertionError("duplicate launched"))
        fresh=JobStore(self.ledger)
        for candidate in (plan,replace(plan,stdin_text="different synthetic task",
                                        prompt_sha256=hashlib.sha256(b"different synthetic task").hexdigest())):
            with self.assertRaises(ValueError):
                self.simulate(candidate,runner=never,store=fresh)
        never.assert_not_called()
        self.assertEqual(self.calls,["literal"])
        self.assertEqual(fresh.get(plan.job_id),row)

    def test_zero_exit_with_plain_text_is_not_official_terminal_receipt(self):
        plan=self.fixture("no-receipt","print('successful-looking but not a Codex terminal receipt')")
        self.assertEqual(self.simulate(plan)["state"],"unknown")
        row=self.store.get(plan.job_id)
        self.assertEqual(row["state"],"unknown")
        never=mock.Mock(side_effect=AssertionError("unknown plain output retried"))
        with self.assertRaises(ValueError):
            self.simulate(plan,runner=never)
        never.assert_not_called()
        self.assertEqual(self.calls,["no-receipt"])

    def test_conflicting_official_terminal_events_remain_unknown(self):
        plan=self.fixture("conflicting-receipt","import json; print(json.dumps({'type':'turn.completed'})); print(json.dumps({'type':'turn.failed'}))")
        self.assertEqual(self.simulate(plan)["state"],"unknown")
        self.assertEqual(self.store.get(plan.job_id)["state"],"unknown")

    def test_codex_receipt_requires_complete_ordered_evidence(self):
        valid=codex_events()
        invalid=[
            [{"type":"turn.completed"}],
            valid[1:], valid[:1]+valid[2:], valid[:2]+valid[3:],
            valid[:-1]+[{"type":"turn.completed"}],
            valid[:-1]+[{"type":"turn.completed","usage":dict(USAGE,output_tokens=-1)}],
            valid[:-1]+[{"type":"turn.completed","usage":dict(USAGE,output_tokens=True)}],
            valid[:-1]+[{"type":"turn.completed","usage":dict(USAGE,output_tokens=0)}],
            valid[:-1]+[{"type":"turn.completed","usage":dict(USAGE,input_tokens=0)}],
            valid[:2]+[{"type":"item.completed","item":{"id":"item_1","type":"agent_message","text":""}}]+valid[-1:],
            valid[:2]+[{"type":"item.completed","item":{"type":"agent_message","text":"ok"}}]+valid[-1:],
            valid[:2]+[valid[1]]+valid[2:],
            valid[:3]+[valid[2]]+valid[-1:],
            valid[:2]+[{"type":"unknown.event"}]+valid[2:],
            valid+[{"type":"item.completed","item":{"id":"item_2","type":"agent_message","text":"late"}}],
        ]
        p=self.results/"receipt.jsonl"
        p.write_text("\n".join(json.dumps(e) for e in valid),encoding="utf-8")
        self.assertTrue(agent_cli._complete_receipt("codex",str(p),str(self.results)))
        for events in invalid:
            with self.subTest(events=events):
                p.write_text("\n".join(json.dumps(e) for e in events),encoding="utf-8")
                self.assertFalse(agent_cli._complete_receipt("codex",str(p),str(self.results)))
        duplicate=json.dumps(valid[-1])[:-1]+',"type":"turn.completed"}'
        p.write_text("\n".join([*(json.dumps(e) for e in valid[:-1]),duplicate]),encoding="utf-8")
        self.assertFalse(agent_cli._complete_receipt("codex",str(p),str(self.results)))

    def test_lone_terminal_is_unknown_in_real_fixture_run(self):
        plan=self.fixture("incomplete-terminal","print('{\"type\":\"turn.completed\"}')")
        r=self.simulate(plan)
        self.assertEqual(r["state"],"unknown")
        self.assertEqual(self.store.get(plan.job_id)["state"],"unknown")

    def test_receipt_classification_for_other_supported_providers(self):
        cases=[
            ("agy","xhigh","plan",{"event":"result","result":{"status":"SUCCESS"}}),
            ("claude","high","plan",{"type":"result","subtype":"success","is_error":False}),
        ]
        for provider,effort,mode,receipt in cases:
            with self.subTest(provider=provider):
                fixture=self.fixture("receipt-"+provider,"import sys; print(sys.argv[1])",
                                     args=[json.dumps(receipt)])
                fixture=replace(fixture,provider=provider,model="fixture-"+provider+"-model",
                                effort=effort,mode=mode)
                self.assertEqual(self.simulate(fixture)["state"],"completed")
                self.assertEqual(self.store.get(fixture.job_id)["state"],"completed")
        self.ledger_excludes_prompt()

    def test_duplicate_success_receipt_is_not_proof(self):
        plan=self.fixture("duplicate-receipt","import json; r=json.dumps({'type':'turn.completed'}); print(r); print(r)")
        self.assertEqual(self.simulate(plan)["state"],"unknown")
        self.assertEqual(self.store.get(plan.job_id)["state"],"unknown")

    def test_timeout_unknown_sticky_across_store_restart(self):
        plan=self.fixture("timeout","import time; print('started', flush=True); time.sleep(8)",timeout=1)
        self.assertEqual(self.simulate(plan)["state"],"unknown")
        saved=self.store.get(plan.job_id)
        self.assertEqual(saved["state"],"unknown")
        self.assertIsNone(saved["exit_code"])
        fresh=JobStore(self.ledger)
        never=mock.Mock(side_effect=AssertionError("UNKNOWN retried"))
        with self.assertRaises(ValueError):
            self.simulate(plan,runner=never,store=fresh)
        never.assert_not_called()
        self.assertEqual(self.calls,["timeout"])
        self.assertEqual(saved,fresh.get(plan.job_id))
        self.ledger_excludes_prompt()

    def test_overflow_is_unknown_not_completed_and_not_retryable(self):
        plan=self.fixture("overflow",
            "import sys; d=b'x'*1048576\nfor _ in range(10):\n sys.stdout.buffer.write(d); sys.stdout.buffer.flush()",
            timeout=12)
        self.assertEqual(self.simulate(plan)["state"],"unknown")
        row=self.store.get(plan.job_id)
        self.assertEqual(row["state"],"unknown")
        self.assertIsNone(row["exit_code"])
        names=list(self.results.glob("overflow*"))
        self.assertTrue(names,"bounded diagnostic evidence")
        for f in names:
            self.assertLessEqual(f.stat().st_size,CAP,f.name)
        with self.assertRaises(ValueError):
            self.simulate(plan,runner=mock.Mock(side_effect=AssertionError("overflow retried")))
        self.assertEqual(self.calls,["overflow"])

    def test_invalid_cwd_prevents_spawn_even_after_planning(self):
        stale=self.root/"disappearing-workspace"
        stale.mkdir()
        plan=self.fixture("stale-cwd","from pathlib import Path; Path('spawned').write_text('yes')",cwd=stale)
        stale.rmdir()
        with mock.patch.object(subprocess,"Popen",side_effect=AssertionError("spawned")) as proc:
            try:
                result=self.simulate(plan)
            except ValueError:
                # Rejecting invalidated cwd before claim is also safe.
                result={"state":"blocked"}
            self.assertIn(result["state"],("known_failure","blocked"))
            proc.assert_not_called()
        row=self.store.get(plan.job_id)
        if row is not None:self.assertEqual(row["state"],"known_failure")
        self.assertEqual(list(self.results.iterdir()),[])

    def test_runner_exception_after_claim_unknown_sticky(self):
        plan=self.fixture("runner-crash","raise AssertionError('not needed')")
        def crash(*args,**kwargs):
            self.assertEqual(self.store.get(plan.job_id)["state"],"running")
            raise RuntimeError("controlled failure after entering runner")
        r=self.simulate(plan,runner=crash)
        self.assertEqual(r["state"],"unknown")
        self.assertEqual(self.store.get(plan.job_id)["state"],"unknown")
        never=mock.Mock(side_effect=AssertionError("crashed job retried"))
        with self.assertRaises(ValueError):
            self.simulate(plan,runner=never)
        never.assert_not_called()
        self.ledger_excludes_prompt()


    def test_doctor_rejects_replaced_binary_even_when_size_and_mtime_match(self):
        """A metadata-preserving binary replacement never reaches the auth probe."""
        pinned = self.route_file.read_bytes()
        original = self.route_file.stat()
        route = dict(self.route, size=original.st_size, mtime_ns=original.st_mtime_ns)
        routes = {"codex": route}
        # Positive control: exact inert fixture identity hits only a MOCK probe.
        with mock.patch.object(agent_cli, "_auth_status", return_value="subscription") as check_auth:
            rows = agent_cli._doctor(routes)
            codex = next(r for r in rows if r["provider"] == "codex")
            self.assertTrue(codex["installed"])
            self.assertEqual(codex["auth"], "subscription")
            check_auth.assert_called_once_with("codex", str(self.route_file))
            check_auth.reset_mock()
            modified = bytes([pinned[0] ^ 1]) + pinned[1:]
            self.route_file.write_bytes(modified)
            os.utime(self.route_file, ns=(original.st_atime_ns, original.st_mtime_ns))
            new = self.route_file.stat()
            self.assertEqual(new.st_size, original.st_size)
            self.assertEqual(new.st_mtime_ns, original.st_mtime_ns)
            self.assertNotEqual(hashlib.sha256(self.route_file.read_bytes()).hexdigest(), route["sha256"])
            rows = agent_cli._doctor(routes)
            codex = next(r for r in rows if r["provider"] == "codex")
            self.assertTrue(codex["installed"])
            self.assertEqual(codex["auth"], "binary_changed")
            check_auth.assert_not_called()

    def test_completed_and_unknown_replay_never_checks_auth_again(self):
        """Even account-status probing is unnecessary for a used job ID."""
        for state, source in (
            ("completed", fixture_print(codex_events())),
            ("unknown", "print('not a terminal receipt')"),
        ):
            with self.subTest(state=state):
                plan = self.fixture("auth-once-"+state, source)
                auth = mock.Mock(return_value=True)
                self.assertEqual(self.simulate(plan, auth=auth)["state"], state)
                auth.assert_called_once_with(plan)
                never = mock.Mock(side_effect=AssertionError("replay attempted runner launch"))
                with self.assertRaises(ValueError):
                    self.simulate(plan, runner=never, auth=auth, store=JobStore(self.ledger))
                auth.assert_called_once_with(plan)
                never.assert_not_called()
                self.assertEqual(self.store.get(plan.job_id)["state"], state)


    def test_catalog_receipt_ttl_version_and_hash_gate(self):
        """Actual live CLI must stop before any execution on stale/mismatched receipt."""
        now = 1_900_000_000
        models = CATALOG["codex"]
        good = dict(route_sha256=self.route["sha256"],
                    route_version=self.route["version"],
                    catalog_sha256=agent_cli._catalog_digest(models),
                    checked_unix=now)
        def valid(route=self.route,catalog=CATALOG,receipt=good):
            return agent_cli._catalog_valid("codex",route,catalog,{"codex":receipt})
        with mock.patch.object(agent_cli.time,"time",return_value=now):
            self.assertTrue(valid())
            self.assertTrue(valid(receipt=dict(good,checked_unix=now-86400)))
            for receipt in (
                dict(good,checked_unix=now-86401),
                dict(good,checked_unix=now+1),
                dict(good,checked_unix=True),
                dict(good,checked_unix=float(now)),
                dict(good,route_version="0.174.0"),
                dict(good,route_sha256="b"*64),
                dict(good,catalog_sha256="c"*64),
                {},
            ):
                with self.subTest(receipt=receipt):
                    self.assertFalse(valid(receipt=receipt))
            self.assertFalse(valid(route=dict(self.route,version="0.177.2")))
            self.assertFalse(valid(route=dict(self.route,sha256="9"*64)))
            self.assertFalse(valid(catalog={"codex":{"fixture-codex-model":["high","xhigh"]}}))
            self.assertFalse(valid(catalog={}))
            # Real CLI preflight (no auth or execution) with a physically written
            # temporary config, first stale then interrupted-write digest mismatch.
            cli_dir=self.root/"isolated-cli"
            cli_dir.mkdir()
            (cli_dir/"routes.json").write_text(json.dumps({"codex":self.route}),encoding="utf-8")
            (cli_dir/"catalog.json").write_text(json.dumps(CATALOG),encoding="utf-8")
            args=["run","--provider","codex","--model","fixture-codex-model","--effort","high",
                  "--mode","read-only","--workspace",str(self.workspace),"--prompt-file",str(self.prompt_file),
                  "--job-id","must-not-run","--execute"]
            with mock.patch.object(agent_cli,"ROOT",cli_dir):
                for receipt in (dict(good,checked_unix=now-86401), dict(good,catalog_sha256="f"*64)):
                    (cli_dir/"catalog_receipts.json").write_text(json.dumps({"codex":receipt}),encoding="utf-8")
                    stderr=io.StringIO()
                    with mock.patch.object(agent_cli,"execute",side_effect=AssertionError("stale catalog executed")) as never:
                        with contextlib.redirect_stderr(stderr),contextlib.redirect_stdout(io.StringIO()):
                            self.assertEqual(agent_cli.main(args),2)
                        never.assert_not_called()
                    out=json.loads(stderr.getvalue())
                    self.assertEqual(out["state"],"blocked")
                    self.assertIn("confirmed catalog is missing, stale or changed",out["reason"])
                    self.assertFalse((cli_dir/"state").exists(),"preflight must not claim or create state")

    def test_catalog_refresh_refuses_bad_provider_metadata_without_writes(self):
        """Fake provider modules are explicit test-only imports, never model calls."""
        now=1_900_000_000
        catalog_path=self.root/"catalog.json"
        receipt_path=self.root/"catalog_receipts.json"
        existing={"codex":{"fixture-codex-model":["high"]},"agy":{"fixture-agy-model":["xhigh"]}}
        previous={"codex":{"route_sha256":self.route["sha256"],"route_version":self.route["version"],
                           "catalog_sha256":agent_cli._catalog_digest(existing["codex"]),
                           "checked_unix":now}}
        catalog_path.write_text(json.dumps(existing),encoding="utf-8")
        receipt_path.write_text(json.dumps(previous),encoding="utf-8")
        first_bytes=(catalog_path.read_bytes(),receipt_path.read_bytes())
        codex_module=types.ModuleType("catalog_probe")
        codex_module.refresh_codex=mock.Mock()
        agy_module=types.ModuleType("agy_catalog")
        agy_module.refresh_agy=mock.Mock()
        with mock.patch.object(agent_cli,"ROOT",self.root), mock.patch.object(agent_cli.time,"time",return_value=now), mock.patch.dict(sys.modules,{"catalog_probe":codex_module,"agy_catalog":agy_module}):
            for provider,module_call in (("codex",codex_module.refresh_codex),("agy",agy_module.refresh_agy)):
                for answer in (None,{"state":"blocked","reason":"not logged in"},
                               {"state":"ok","models":[]},{"state":"ok","models":{}},
                               {"state":"ok","models":{"bad model":["high"],"empty":[],"fixture-model":["invalid-effort"]}}):
                    with self.subTest(provider=provider,answer=answer):
                        module_call.reset_mock()
                        module_call.return_value=answer
                        with mock.patch.object(agent_cli,"_atomic_json",side_effect=AssertionError("bad metadata wrote files")) as no_write:
                            out=agent_cli.refresh_catalog(provider,self.route,existing)
                            self.assertEqual(out["state"],"blocked")
                            no_write.assert_not_called()
                        module_call.assert_called_once_with(self.route)
                        self.assertEqual((catalog_path.read_bytes(),receipt_path.read_bytes()),first_bytes)
            # Positive control: only supported rows persist; unrelated provider unchanged.
            codex_module.refresh_codex.return_value={"state":"ok","models":{"fixture-fresh-model":["high"],"bad model":["high"],"fixture-invalid":["invalid-effort"]},"quota":"unknown","source":"test metadata"}
            out=agent_cli.refresh_catalog("codex",self.route,existing)
            self.assertEqual(out["state"],"ok")
            saved=json.loads(catalog_path.read_text(encoding="utf-8"))
            receipts=json.loads(receipt_path.read_text(encoding="utf-8"))
            self.assertEqual(saved,{"codex":{"fixture-fresh-model":["high"]},"agy":existing["agy"]})
            self.assertEqual(receipts["codex"]["checked_unix"],now)
            self.assertTrue(agent_cli._catalog_valid("codex",self.route,saved,receipts))
            # Crash between atomic catalog/receipt writes: new catalog exists,
            # old receipt remains, digest gate must reject the split state.
            codex_module.refresh_codex.return_value={"state":"ok","models":{"fixture-next-model":["high"]}}
            atomic=agent_cli._atomic_json
            def interrupt(target,data):
                if target==receipt_path:
                    raise OSError("controlled receipt write failure")
                return atomic(target,data)
            with mock.patch.object(agent_cli,"_atomic_json",side_effect=interrupt):
                with self.assertRaises(OSError):
                    agent_cli.refresh_catalog("codex",self.route,saved)
            changed=json.loads(catalog_path.read_text(encoding="utf-8"))
            remaining=json.loads(receipt_path.read_text(encoding="utf-8"))
            self.assertEqual(changed["codex"],{"fixture-next-model":["high"]})
            self.assertEqual(remaining,receipts)
            self.assertFalse(agent_cli._catalog_valid("codex",self.route,changed,remaining))
            self.assertEqual(list(self.root.glob("*.tmp")),[])

    def test_gpt63_astra_variants_require_newer_native_codex(self):
        for model in ("gpt-6.3-astra","gpt-6.3-astra-max","gpt-6.3-astra-preview"):
            with self.subTest(model=model):
                catalog={"codex":{model:["high"]}}
                with mock.patch.object(subprocess,"Popen",side_effect=AssertionError("plan launched process")) as launch:
                    with self.assertRaisesRegex(ValueError,r"0\.177\.1"):
                        self.make(route=dict(self.route,version="0.174.0"),model=model,catalog=catalog)
                    # Positive control proves the old-version refusal, not an
                    # unrelated bad route/model/catalog precondition.
                    plan=self.make(route=dict(self.route,version="0.177.1"),model=model,catalog=catalog)
                    self.assertEqual(plan.model,model)
                    self.assertEqual(plan.version,"0.177.1")
                    launch.assert_not_called()
        self.assertEqual(self.store.list(),[])


    def test_workspace_cannot_touch_cli_state_or_contain_trusted_binary(self):
        cli_dir=self.root/"cli-private"
        cli_child=cli_dir/"state"
        cli_child.mkdir(parents=True)
        tools=self.root/"official-tools"
        tools.mkdir()
        trusted=tools/"codex.exe"
        trusted.write_bytes(b"inert separate fixture")
        route=dict(self.route,executable=str(trusted),sha256=hashlib.sha256(trusted.read_bytes()).hexdigest())
        with mock.patch.object(agent_cli,"ROOT",cli_dir), mock.patch.object(subprocess,"Popen",side_effect=AssertionError("provider spawned")) as spawn:
            for candidate in (cli_dir,cli_child,self.root):
                with self.subTest(candidate=candidate), self.assertRaisesRegex(ValueError,"workspace must not overlap"):
                    agent_cli._safe_workspace(candidate,trusted)
            with self.assertRaisesRegex(ValueError,"trusted provider executable"):
                agent_cli._safe_workspace(tools,trusted)
            with self.assertRaisesRegex(ValueError,"trusted provider executable"):
                agent_cli._safe_workspace(trusted,trusted)
            self.assertIsNone(agent_cli._safe_workspace(self.workspace,trusted))
            # End-to-end plan path guard, not just direct helper.
            inside=cli_child/"qa-task.txt"
            inside.write_text(PROMPT,encoding="utf-8")
            with self.assertRaisesRegex(ValueError,"workspace must not overlap"):
                self.make(route=route,workspace=str(cli_child),prompt_file=str(inside))
            inside_bin=tools/"qa-task.txt"
            inside_bin.write_text(PROMPT,encoding="utf-8")
            with self.assertRaisesRegex(ValueError,"trusted provider executable"):
                self.make(route=route,workspace=str(tools),prompt_file=str(inside_bin))
            self.assertEqual(self.make(route=route).workspace,str(self.workspace))
            spawn.assert_not_called()
        self.assertEqual(self.store.list(),[])

    def test_bound_live_gate_requires_real_ordinary_subscription_window_and_codex(self):
        quota={"known":True,"ordinary_usage_allowed":True,
               "primary":{"used_percent":10,"window_minutes":300,"resets_at":None},"secondary":None}
        row={"account_fingerprint":"a"*64,"quota":quota}
        self.assertTrue(agent_cli._bound_live_gate("codex",row))
        for bad in (
            {}, {"quota":quota}, dict(row,account_fingerprint=None),
            dict(row,account_fingerprint="not-a-fingerprint"),dict(row,account_fingerprint="A"*64),
            dict(row,quota={"ordinary_usage_allowed":False}),
            dict(row,quota={"ordinary_usage_allowed":1}),
            dict(row,quota={"ordinary_usage_allowed":None}),
            dict(row,quota={"ordinary_usage_allowed":True}),
            dict(row,quota=dict(quota,known=False)),
            dict(row,quota=dict(quota,primary=None,secondary=None)),
            dict(row,quota=dict(quota,primary={"used_percent":-1,"window_minutes":300,"resets_at":None})),
            dict(row,quota=dict(quota,primary={"used_percent":True,"window_minutes":300,"resets_at":None})),
            dict(row,quota=dict(quota,primary={"used_percent":float("nan"),"window_minutes":300,"resets_at":None})),
            dict(row,quota=dict(quota,primary={"used_percent":5,"window_minutes":False,"resets_at":None})),
            dict(row,quota=dict(quota,primary={"used_percent":5,"window_minutes":300,"resets_at":-1})),
            dict(row,quota={}),
            dict(row,quota=dict(quota,primary={"used_percent":100})),
            dict(row,quota=dict(quota,secondary={"remaining_percent":0})),
        ):
            with self.subTest(bad=bad):
                self.assertFalse(agent_cli._bound_live_gate("codex",bad))
        for provider in ("agy","claude"):
            self.assertFalse(agent_cli._bound_live_gate(provider,row))

        # Production run path for non-Codex and unbound Codex never reaches execute.
        cli_dir=self.root/"gate-cli"
        cli_dir.mkdir()
        now=1_900_000_000
        with mock.patch.object(agent_cli,"ROOT",cli_dir),mock.patch.object(agent_cli.time,"time",return_value=now):
            for provider,mode,effort in (("agy","plan","xhigh"),("claude","plan","high"),("codex","read-only","high")):
                exe=self.root/(provider+".exe")
                if not exe.exists(): exe.write_bytes(b"inert gate fixture")
                route=dict(self.route,executable=str(exe),sha256=hashlib.sha256(exe.read_bytes()).hexdigest())
                catalog={provider:CATALOG[provider]}
                model=next(iter(catalog[provider]))
                receipt={"route_sha256":route["sha256"],"route_version":route["version"],
                         "catalog_sha256":agent_cli._catalog_digest(catalog[provider]),"checked_unix":now,
                         "quota":quota,"account_fingerprint":None if provider=="codex" else "a"*64}
                for filename,document in (("routes.json",{provider:route}),("catalog.json",catalog),("catalog_receipts.json",{provider:receipt})):
                    (cli_dir/filename).write_text(json.dumps(document),encoding="utf-8")
                args=["run","--provider",provider,"--model",model,"--effort",effort,"--mode",mode,
                      "--workspace",str(self.workspace),"--prompt-file",str(self.prompt_file),"--job-id","gate",
                      "--execute"]
                err=io.StringIO()
                with mock.patch.object(agent_cli,"execute",side_effect=AssertionError("unbound account executed")) as never:
                    with contextlib.redirect_stderr(err),contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(agent_cli.main(args),2)
                    never.assert_not_called()
                denied=json.loads(err.getvalue())
                self.assertEqual(denied["state"],"blocked")
                self.assertIn("account binding or ordinary subscription usage",denied["reason"])
                self.assertFalse((cli_dir/"state").exists())

    def test_fresh_bound_account_model_effort_and_quota_revalidated(self):
        fingerprint="a"*64
        quota={"known":True,"ordinary_usage_allowed":True,
               "primary":{"used_percent":20,"window_minutes":300,"resets_at":None},"secondary":None}
        row={"account_fingerprint":fingerprint,"quota":quota}
        plan=self.make()
        good={"status":"ok","account_fingerprint":fingerprint,
              "quota":quota,"catalog":{plan.model:[plan.effort]}}
        module=types.ModuleType("catalog_probe")
        module.refresh_codex=mock.Mock(return_value=good)
        with mock.patch.dict(sys.modules,{"catalog_probe":module}):
            self.assertTrue(agent_cli._fresh_bound_codex(plan,self.route,row))
            module.refresh_codex.assert_called_once_with(self.route)
            for bad in (
                dict(good,status="blocked"),
                dict(good,account_fingerprint="b"*64),
                dict(good,account_fingerprint=None),
                dict(good,catalog={"other-model":[plan.effort]}),
                dict(good,catalog={plan.model:["xhigh"]}),
                dict(good,catalog={plan.model:["HIGH"]}),
                dict(good,quota={"ordinary_usage_allowed":False}),
                dict(good,quota={"ordinary_usage_allowed":True}),
                dict(good,quota=dict(quota,known=False)),
                dict(good,quota=dict(quota,primary=None,secondary=None)),
                dict(good,quota=dict(quota,primary={"used_percent":True,"window_minutes":300,"resets_at":None})),
                dict(good,quota={"ordinary_usage_allowed":True,"secondary":{"used_percent":100}}),
                dict(good,quota={"ordinary_usage_allowed":1}),
            ):
                with self.subTest(bad=bad):
                    module.refresh_codex.reset_mock()
                    module.refresh_codex.return_value=bad
                    self.assertFalse(agent_cli._fresh_bound_codex(plan,self.route,row))
                    module.refresh_codex.assert_called_once_with(self.route)
            module.refresh_codex.reset_mock()
            self.assertFalse(agent_cli._fresh_bound_codex(plan,self.route,dict(row,account_fingerprint=None)))
            self.assertFalse(agent_cli._fresh_bound_codex(replace(plan,provider="agy"),self.route,row))
            module.refresh_codex.assert_not_called()
            # Actual CLI + real execute + injected *metadata* mismatch, no runner/auth process:
            cli_dir=self.root/"fresh-check-cli"
            cli_dir.mkdir()
            now=1_900_000_000
            receipt=dict(row,route_sha256=self.route["sha256"],route_version=self.route["version"],
                         catalog_sha256=agent_cli._catalog_digest(CATALOG["codex"]),checked_unix=now)
            for filename,document in (("routes.json",{"codex":self.route}),("catalog.json",CATALOG),
                                      ("catalog_receipts.json",{"codex":receipt})):
                (cli_dir/filename).write_text(json.dumps(document),encoding="utf-8")
            args=["run","--provider","codex","--model",plan.model,"--effort",plan.effort,"--mode","read-only",
                  "--workspace",str(self.workspace),"--prompt-file",str(self.prompt_file),"--job-id","fresh-mismatch","--execute"]
            module.refresh_codex.return_value=dict(good,account_fingerprint="b"*64)
            module.refresh_codex.reset_mock()
            stdout=io.StringIO()
            with mock.patch.object(agent_cli,"ROOT",cli_dir),mock.patch.object(agent_cli.time,"time",return_value=now),mock.patch.object(subprocess,"Popen",side_effect=AssertionError("model spawned")) as never:
                with contextlib.redirect_stdout(stdout),contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(agent_cli.main(args),2)
                never.assert_not_called()
            module.refresh_codex.assert_called_once_with(self.route)
            self.assertEqual(json.loads(stdout.getvalue())["state"],"blocked")
            self.assertEqual(JobStore(cli_dir/"state"/"jobs.sqlite3").list(),[])


if __name__=="__main__":
    unittest.main()
