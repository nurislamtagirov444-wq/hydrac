import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path


class Distribution(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix='agentdesk packaged ')
        cls.addClassCleanup(tmp.cleanup)
        cls.stage = Path(tmp.name) / 'source'
        cls.stage.mkdir()
        root = Path(__file__).resolve().parents[1]
        inputs = [root/'build.py', root/'requirements-fx.txt', *root.glob('*.md'), *root.glob('agentdesk/*.py'),
                  *root.glob('tests/test_*.py'), *root.glob('.github/workflows/*.yml')]
        for p in inputs:
            target = cls.stage/p.relative_to(root)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, target)
        subprocess.run([sys.executable, '-I', 'build.py'], cwd=cls.stage,
                       stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=30)
        cls.pyz = cls.stage/'release/agentdesk.pyz'
        cls.sourcezip = cls.stage/'release/agentdesk-source.zip'

    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix='чистый каталог ')
        self.addCleanup(t.cleanup)
        self.cwd = Path(t.name)
        self.home = self.cwd/'home'; self.home.mkdir()
        self.repo = self.cwd/'test repo'
        self.db = self.cwd/'queue.db'
        self.env = dict(PATH='/usr/bin:/bin', HOME=str(self.home), LC_ALL='C.UTF-8',
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', GIT_TERMINAL_PROMPT='0')

    def cli(self, op, *args, ok=True):
        r = subprocess.run([sys.executable, '-I', str(self.pyz), op, *map(str,args)], cwd=self.cwd,
                           env=self.env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode == 0, ok, (op,r.stdout,r.stderr))
        self.assertNotIn('Traceback', r.stderr)
        result = json.loads(r.stdout)
        self.assertIsInstance(result, dict)
        if not ok: self.assertTrue(result.get('error'))
        return result

    def dbcli(self, op, *args, **kw):
        return self.cli(op, '--db', self.db, *args, **kw)

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.repo, env=self.env,
                                       text=True, timeout=15).strip()

    def init(self):
        self.cli('demo','--repo',self.repo)
        self.dbcli('init','--repo',self.repo)

    def test_pyz_portable_two_job_flow(self):
        self.init()
        initial = self.git('rev-parse','HEAD')
        self.assertEqual(self.git('remote'), '')
        self.assertFalse(self.dbcli('capabilities')['actual_model_verified'])
        first = self.dbcli('add','--kind','sum','--key','one')['id']
        second = self.dbcli('add','--kind','slug','--key','two','--depends',first)['id']
        self.assertTrue(self.dbcli('run','--id',second)['idle'])
        snapshot = self.dbcli('summary')
        self.assertEqual(snapshot['eligible_ids'], [first])
        self.assertEqual(snapshot['blocked_ids'], [second])
        self.assertEqual(snapshot['reserved_live_calls'], 0)
        for tid, path in [(first,'src/calc.py'), (second,'src/text.py')]:
            job = self.dbcli('run','--id',tid)
            self.assertEqual(job['task']['id'], tid)
            self.assertEqual((job['result']['before']['exit_code'],job['result']['after']['exit_code']), (1,0))
            self.assertIn(path,self.dbcli('diff','--id',tid)['diff'])
            receipt = self.dbcli('commit','--id',tid)
            self.assertIs(receipt['merged'], False)
            self.assertEqual(self.git('rev-parse',receipt['commit']+'^'), initial)
            self.assertEqual(self.git('diff-tree','--no-commit-id','--name-only','-r',receipt['commit']),path)
            self.assertEqual(self.dbcli('show','--id',tid)['task']['state'],'committed')
        self.assertTrue(self.dbcli('run')['idle'])
        self.assertEqual(self.dbcli('summary')['counts']['committed'], 2)
        self.assertEqual(self.git('rev-parse','HEAD'), initial)
        self.assertEqual(self.git('status','--porcelain','--untracked-files=all'), '')

    def test_refused_init_and_demo_preserve_sentinels(self):
        self.cli('demo','--repo',self.repo)
        initial = self.git('rev-parse','HEAD')
        self.db.write_bytes(b'do not truncate\x00')
        self.dbcli('init','--repo',self.repo,ok=False)
        self.assertEqual(self.db.read_bytes(),b'do not truncate\x00')
        nonempty = self.cwd/'existing'; nonempty.mkdir()
        (nonempty/'keep').write_bytes(b'keep')
        self.cli('demo','--repo',nonempty,ok=False)
        self.assertEqual([x.name for x in nonempty.iterdir()],['keep'])
        self.assertEqual((nonempty/'keep').read_bytes(),b'keep')
        self.assertEqual(self.git('rev-parse','HEAD'),initial)
        self.assertEqual(self.git('status','--porcelain'), '')

    def test_source_can_rebuild_same_archives(self):
        dst = self.cwd/'unpacked'; dst.mkdir()
        with zipfile.ZipFile(self.sourcezip) as z:
            entries = z.namelist()
            self.assertEqual(len(entries),len(set(entries)))
            self.assertIn('tests/test_distribution.py',entries)
            self.assertTrue(all(not Path(s).is_absolute() and '..' not in Path(s).parts for s in entries))
            z.extractall(dst)
        subprocess.run([sys.executable,'-I','build.py'],cwd=dst,env=self.env,
                       stdin=subprocess.DEVNULL,capture_output=True,check=True,timeout=30)
        for original in (self.pyz,self.sourcezip):
            new = dst/'release'/original.name
            self.assertEqual(hashlib.sha256(original.read_bytes()).digest(),hashlib.sha256(new.read_bytes()).digest())

    def test_unknown_id_is_not_idle(self):
        self.init()
        self.assertTrue(self.dbcli('run')['idle'])
        self.dbcli('run','--id','999999',ok=False)
        self.assertEqual(self.dbcli('list')['tasks'],[])

    def test_fx_zipapp_machine_readable_no_live_permission(self):
        self.assertEqual(self.cli('fx','profiles')['profiles'],[])
        result=self.cli('fx','send','--profile','nonexistent','--model','gpt-6.2-astra',ok=False)
        self.assertIn('--allow-live',result['error'])
