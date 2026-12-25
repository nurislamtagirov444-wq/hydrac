import hashlib
import pathlib
import sys
import tempfile
import unittest
import os
import time

try:
    from runner import run_once, safe_env
except ModuleNotFoundError as e:
    if e.name != 'runner':
        raise
    run_once = None
    safe_env = None

CAP = 8 * 1024 * 1024


class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.assertTrue(callable(run_once), 'runner not implemented')
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name).resolve()
        self.results = self.root / 'results'
        self.results.mkdir()
        self.exe = str(pathlib.Path(sys.executable).resolve())

    def call(self, source, job='J1', stdin=None, timeout=15, **kw):
        return run_once([self.exe, '-I', '-c', source], stdin,
                        str(self.root), str(self.results), job, timeout_s=timeout, **kw)

    def verify_shape(self, r, state, exit_code):
        self.assertEqual(r['state'], state)
        self.assertEqual(r['exit_code'], exit_code)
        self.assertIs(type(r['reason']), str)
        self.assertGreaterEqual(r['duration_ms'], 0)
        for k in ('result_path','stderr_path'):
            if r[k] is not None:
                p=pathlib.Path(r[k])
                self.assertEqual(p.parent, self.results)
                self.assertTrue(p.is_file())
                self.assertLessEqual(p.stat().st_size, CAP)

    def test_completed_and_stdin_exact_bytes(self):
        text = 'Привет, мир!\nsecond\x00line'
        source = "import sys,hashlib; sys.stdout.buffer.write(hashlib.sha256(sys.stdin.buffer.read()).hexdigest().encode()); sys.stderr.buffer.write(b'notice')"
        r = self.call(source, stdin=text)
        self.verify_shape(r,'completed',0)
        self.assertEqual(pathlib.Path(r['result_path']).read_text(),hashlib.sha256(text.encode()).hexdigest())
        self.assertEqual(pathlib.Path(r['stderr_path']).read_bytes(),b'notice')
        self.assertNotIn(text, repr(r))

    def test_nonzero_and_empty_stdout_are_unknown(self):
        r=self.call("import sys; sys.stdout.write('partial'); sys.exit(7)",job='FAIL')
        self.verify_shape(r,'unknown',None)
        self.assertEqual(pathlib.Path(r['result_path']).read_bytes(),b'partial')
        self.assertEqual(r.get('observed_exit_code'),7)
        r=self.call("pass",job='EMPTY')
        self.verify_shape(r,'unknown',None)
        self.assertEqual(pathlib.Path(r['result_path']).stat().st_size,0)

    def test_both_pipes_are_drained_and_exact_cap_allowed(self):
        source="import sys; sys.stdout.buffer.write(b'O'*(8*1024*1024)); sys.stderr.buffer.write(b'E'*(8*1024*1024))"
        r=self.call(source,job='EXACT',timeout=30)
        self.verify_shape(r,'completed',0)
        self.assertEqual(pathlib.Path(r['result_path']).stat().st_size,CAP)
        self.assertEqual(pathlib.Path(r['stderr_path']).stat().st_size,CAP)

    def test_stdout_overflow_caps_and_unknown(self):
        r=self.call("import sys,time; sys.stdout.buffer.write(b'x'*(8*1024*1024+65536)); sys.stdout.flush(); time.sleep(8)",job='OUT',timeout=20)
        self.verify_shape(r,'unknown',None)
        self.assertEqual(pathlib.Path(r['result_path']).stat().st_size,CAP)
        self.assertEqual(r['reason'],'stdout_limit')

    def test_stderr_overflow_caps_and_unknown(self):
        r=self.call("import sys,time; sys.stdout.write('already'); sys.stdout.flush(); sys.stderr.buffer.write(b'x'*(8*1024*1024+65536)); sys.stderr.flush(); time.sleep(8)",job='ERR',timeout=20)
        self.verify_shape(r,'unknown',None)
        self.assertEqual(pathlib.Path(r['stderr_path']).stat().st_size,CAP)
        self.assertEqual(r['reason'],'stderr_limit')

    def test_timeout_unknown_with_partial_file(self):
        start=time.monotonic()
        r=self.call("import sys,time; sys.stdout.write('partial'); sys.stdout.flush(); time.sleep(20)",job='SLOW',timeout=1)
        self.verify_shape(r,'unknown',None)
        self.assertEqual(r['reason'],'timeout')
        self.assertEqual(pathlib.Path(r['result_path']).read_bytes(),b'partial')
        self.assertLess(time.monotonic()-start,6)

    def test_stdin_backpressure_still_has_timeout(self):
        start=time.monotonic()
        r=self.call("import time; time.sleep(20)",stdin='x'*(2*1024*1024),job='BACKPRESSURE',timeout=1)
        self.verify_shape(r,'unknown',None)
        self.assertEqual(r['reason'],'timeout')
        self.assertLess(time.monotonic()-start,6)

    def test_reject_unsafe_job_ids(self):
        for job in ['../bad','..','CON','nul','COM1','LPT9','X/Y','A'*65,'','a:b','a.b',' a']:
            with self.subTest(job=job):
                r=self.call("raise AssertionError('not executed')",job=job)
                self.verify_shape(r,'known_failure',-1)
                self.assertIsNone(r['result_path'])
        self.assertEqual(list(self.results.iterdir()),[])

    def test_reject_scripts_relative_executable_and_bad_arguments(self):
        script=self.root/'evil.cmd'
        script.write_text('@echo no')
        for argv in ([str(script)], [pathlib.Path(self.exe).name], [self.exe,'\x00'],
                     [], 'not-list', [self.exe,123]):
            r=run_once(argv,None,str(self.root),str(self.results),'BAD')
            self.verify_shape(r,'known_failure',-1)
        self.assertEqual(list(self.results.iterdir()),[])

    def test_reject_invalid_dirs_and_timeout(self):
        cases=[(str(self.root/'does-not-exist'),str(self.results),5),
               (str(self.root),'relative',5),
               (str(self.root),str(self.results),0),
               (str(self.root),str(self.results),True)]
        for cwd,results,timeout in cases:
            r=run_once([self.exe,'-c','print(1)'],None,cwd,results,'BAD',timeout)
            self.verify_shape(r,'known_failure',-1)
        self.assertEqual(list(self.results.iterdir()),[])

    def test_never_overwrites_or_runs_after_conflict(self):
        marker=self.root/'spawned'
        original=self.results/'COL.stdout.txt'
        original.write_bytes(b'original')
        source="from pathlib import Path; Path("+repr(str(marker))+").write_text('spawned')"
        r=self.call(source,job='COL')
        self.verify_shape(r,'known_failure',-1)
        self.assertEqual(original.read_bytes(),b'original')
        self.assertFalse(marker.exists())
        self.assertIsNone(r['result_path'])

    def test_second_path_conflict_does_not_run(self):
        marker=self.root/'spawned2'
        original=self.results/'SECOND.stderr.txt'
        original.write_bytes(b'keep')
        source="from pathlib import Path; Path("+repr(str(marker))+").write_text('spawned')"
        r=self.call(source,job='SECOND')
        self.verify_shape(r,'known_failure',-1)
        self.assertEqual(original.read_bytes(),b'keep')
        self.assertFalse(marker.exists())

    def test_one_invocation_no_automatic_retry(self):
        marker=self.root/'count'
        source="from pathlib import Path; import sys; f=Path("+repr(str(marker))+"); f.write_bytes((f.read_bytes() if f.exists() else b'')+b'1'); sys.exit(3)"
        r=self.call(source,job='ONCE')
        self.verify_shape(r,'unknown',None)
        self.assertEqual(marker.read_bytes(),b'1')

    def test_descendant_pipe_holds_are_unknown_and_no_late_writes(self):
        marker=self.root/'descendant_done'
        child="import time; from pathlib import Path; time.sleep(2.7); Path("+repr(str(marker))+").write_text('done'); print('late')"
        source="import subprocess,sys; subprocess.Popen([sys.executable,'-I','-c',"+repr(child)+"]); print('parent')"
        r=self.call(source,job='DESC',timeout=10)
        self.verify_shape(r,'unknown',None)
        self.assertEqual(r['reason'],'pipe_unfinished')
        before=pathlib.Path(r['result_path']).read_bytes()
        self.assertEqual(before.strip(),b'parent')
        deadline=time.monotonic()+3
        while not marker.exists() and time.monotonic()<deadline:
            time.sleep(.05)
        self.assertTrue(marker.exists(),'runner must not terminate descendants')
        time.sleep(.2)
        self.assertEqual(pathlib.Path(r['result_path']).read_bytes(),before)

    def test_fake_executable_rejected(self):
        fake=self.root/'not-real.exe'
        fake.write_bytes(b'not a PE file')
        r=run_once([str(fake)],None,str(self.root),str(self.results),'FAKE')
        self.verify_shape(r,'known_failure',-1)
        self.assertEqual(list(self.results.iterdir()),[])

    def test_only_allowlisted_env_names_are_read(self):
        class DummyOnly(dict):
            def __getitem__(self,k):
                if k not in ('PATH','USERPROFILE','HOME','SystemRoot','TEMP','ProgramFiles(x86)','LANG'):
                    raise AssertionError('Denied dummy value was inspected')
                return super().__getitem__(k)
        source=DummyOnly({
            'PATH':'dummy-path','USERPROFILE':'dummy-home','HOME':'dummy-home',
            'SystemRoot':'dummy-system','TEMP':'dummy-temp','ProgramFiles(x86)':'dummy-programs','LANG':'ru_RU',
            'OPENAI_API_KEY':'dummy','openai_base_url':'dummy','CODEX_API_KEY':'dummy','CODEX_HOME':'dummy',
            'ANTHROPIC_AUTH_TOKEN':'dummy','CLAUDE_CODE_USE_VERTEX':'dummy','GOOGLE_API_KEY':'dummy',
            'GEMINI_API_KEY':'dummy','GOOGLE_APPLICATION_CREDENTIALS':'dummy',
            'CLOUDSDK_AUTH_ACCESS_TOKEN':'dummy','HTTPS_PROXY':'dummy','all_proxy':'dummy',
            'AWS_ENDPOINT_URL_CUSTOM':'dummy','AZURE_OPENAI_API_KEY':'dummy',
            'GITHUB_TOKEN':'dummy','SOME_UNLISTED_SECRET':'dummy','SLACK_BOT_TOKEN':'dummy',
            'SAFE_FIXTURE':'dummy','AZURE_DEVOPS_EXT_PAT':'dummy','NODE_OPTIONS':'dummy'})
        result=safe_env(source)
        self.assertEqual(result,{'PATH':'dummy-path','USERPROFILE':'dummy-home','HOME':'dummy-home',
            'SystemRoot':'dummy-system','TEMP':'dummy-temp','ProgramFiles(x86)':'dummy-programs','LANG':'ru_RU'})
        self.assertIn('GITHUB_TOKEN',source)
        self.assertIn('SOME_UNLISTED_SECRET',source)
        self.assertIn('OPENAI_API_KEY',source)

    @unittest.skipUnless(os.name=='nt','Windows DACL check')
    def test_result_file_has_protected_single_user_dacl(self):
        import win32api,win32con,win32security
        r=self.call("print('ok')",job='ACL')
        self.verify_shape(r,'completed',0)
        token=win32security.OpenProcessToken(win32api.GetCurrentProcess(),win32con.TOKEN_QUERY)
        try:
            sid=win32security.GetTokenInformation(token,win32security.TokenUser)[0]
            for k in ('result_path','stderr_path'):
                sd=win32security.GetNamedSecurityInfo(r[k],win32security.SE_FILE_OBJECT,win32security.DACL_SECURITY_INFORMATION)
                acl=sd.GetSecurityDescriptorDacl()
                self.assertEqual(acl.GetAceCount(),1)
                self.assertEqual(acl.GetAce(0)[2],sid)
                self.assertTrue(sd.GetSecurityDescriptorControl()[0] & win32security.SE_DACL_PROTECTED)
        finally:
            token.Close()


if __name__ == '__main__':
    unittest.main()
