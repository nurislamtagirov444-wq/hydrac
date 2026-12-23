"""Offline Linux tests. All writes scoped to temporary directories and local refs."""
import concurrent.futures,contextlib,fcntl,io,json,os,sqlite3,subprocess,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from agentdesk.cli import main
from agentdesk.fixtures import seed_fixture_repo
from agentdesk.queue import Store,Error
from agentdesk.checks import run
from agentdesk.patches import validate_apply
from agentdesk.process import command
from agentdesk.providers import ExecProvider,FixtureProvider
class LinuxAcceptance(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='agentdesk acceptance ');self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name);self.repo=seed_fixture_repo(self.base/'source repo');self.db=self.base/'queue.db'
        self.head=self.git('rev-parse','HEAD');self.index=self.git('write-tree');self.cli('init','--repo',self.repo)
    def git(self,*args,repo=None):
        return subprocess.check_output(['git',*args],cwd=repo or self.repo,env={'PATH':'/usr/bin:/bin','HOME':'/nonexistent','GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':'/dev/null'},text=True).strip()
    def cli(self,op,*args,ok=True):
        b=io.StringIO()
        with contextlib.redirect_stdout(b):rc=main([op,'--db',str(self.db),*map(str,args)])
        self.assertEqual(rc==0,ok,(op,b.getvalue()));return json.loads(b.getvalue())
    def add(self,kind='sum',key='A',*extra):
        return self.cli('add','--kind',kind,'--key',key,*extra)['id']
    def tearDown(self):
        self.assertEqual(self.git('symbolic-ref','--short','HEAD'),'main');self.assertEqual(self.git('rev-parse','HEAD'),self.head)
        self.assertEqual(self.git('write-tree'),self.index);self.assertEqual(self.git('remote'),'')
    def exercise(self,kind,file):
        i=self.add(kind);res=self.cli('run');r=res['result']
        self.assertEqual(res['task']['state'],'tested');self.assertEqual(r['before']['exit_code'],1);self.assertEqual(r['after']['exit_code'],0)
        self.assertEqual(r['paths'],[file]);self.assertEqual(self.git('rev-parse','HEAD',repo=r['worktree']),self.head)
        self.assertIn(file,self.cli('diff','--id',i)['diff']);receipt=self.cli('commit','--id',i)
        self.assertEqual(self.git('rev-parse',receipt['commit']+'^'),self.head)
        self.assertEqual(self.git('diff-tree','--no-commit-id','--name-only','-r',receipt['commit']),file)
        print('RECEIPT',kind,'baseline=1 after=0 commit='+receipt['commit'],'main_unchanged='+self.head)
    def test_sum(self):self.exercise('sum','src/calc.py')
    def test_slug(self):self.exercise('slug','src/text.py')
    def test_doctor_and_capabilities(self):
        self.assertEqual(self.cli('doctor')['provider'],'fixture');self.assertFalse(self.cli('capabilities')['actual_model_verified'])
        self.cli('add','--kind','sum','--key','X','--model','missing',ok=False)
        self.cli('add','--kind','sum','--key','X','--effort','ultra',ok=False)
    def test_dedup(self):
        i=self.add();self.assertEqual(i,self.add());self.cli('add','--kind','slug','--key','A',ok=False)
    def test_dependency_barrier(self):
        i=self.add();j=self.add('slug','B','--depends',i);self.cli('run','--id',i);self.assertTrue(self.cli('run','--id',j)['idle'])
        self.cli('commit','--id',i);self.assertEqual(self.cli('run','--id',j)['task']['id'],j)
    def test_self_and_future_deps_refused(self):
        for d in (1,9):self.cli('add','--key','A','--depends',d,ok=False)
        self.assertEqual(self.cli('list')['tasks'],[])
    def test_cancel_retry(self):
        i=self.add();self.cli('cancel','--id',i);self.assertTrue(self.cli('run')['idle'])
        j=self.cli('retry','--id',i)['id'];self.assertNotEqual(i,j);self.assertEqual(self.cli('retry','--id',i)['id'],j)
    def test_recover_unknown(self):
        i=self.add();s=Store(self.db);s.claim(i);s.dispatch(i,False,0);s.close()
        self.assertEqual(self.cli('recover')['unknown'],1);self.cli('retry','--id',i,ok=False);self.assertTrue(self.cli('run')['idle'])
        s=Store(self.db)
        try:
            with self.assertRaises(Error):s.move(i,'calling','proposed','late receipt')
        finally:s.close()
    def test_uncertain_commit_not_repeated(self):
        i=self.add();self.cli('run');s=Store(self.db);s.begin_commit(i);s.close()
        self.assertEqual(self.cli('recover')['unknown'],1);self.cli('commit','--id',i,ok=False)
    def test_exclusive_recovery(self):
        with open(str(self.db)+'.worker','a') as f:
            fcntl.flock(f,fcntl.LOCK_SH);self.cli('recover',ok=False)
    def test_double_claim(self):
        i=self.add()
        def claim(_):
            st=Store(self.db)
            try:return st.claim(i)
            finally:st.close()
        with concurrent.futures.ThreadPoolExecutor(2) as ex:claims=list(ex.map(claim,range(2)))
        self.assertEqual(sum(r is not None for r in claims),1)
    def test_dirty_source(self):
        (self.repo/'untracked.txt').write_text('must stay');i=self.add();self.cli('run',ok=False)
        self.assertEqual(self.cli('show','--id',i)['task']['state'],'failed');self.assertTrue((self.repo/'untracked.txt').is_file())
    def test_review_changed_refused(self):
        i=self.add();r=self.cli('run')['result'];(Path(r['worktree'])/'src/calc.py').write_text('changed')
        self.cli('commit','--id',i,ok=False);self.assertEqual(self.git('rev-parse','HEAD',repo=r['worktree']),self.head)
    def test_symlink_traversal(self):
        outside=self.base/'outside.py';outside.write_text('safe');p=self.repo/'src/link.py';p.symlink_to(outside)
        for rel in ['../outside.py','src/link.py','.git/config']:
            with self.assertRaises((ValueError,OSError)):validate_apply(self.repo,[{'path':rel,'before':'safe','after':'no'}],[rel])
        self.assertEqual(outside.read_text(),'safe')
    def test_atomic_batch_rollback(self):
        a,b=self.repo/'src/calc.py',self.repo/'src/text.py';before=[a.read_text(),b.read_text()]
        edits=[dict(path='src/calc.py',before='a - b',after='a + b'),dict(path='src/text.py',before='text.strip()',after='text.lower()')]
        real=os.replace;count=[0]
        def fail2(src,dst):
            count[0]+=1
            if count[0]==2:raise OSError('injected fixture failure')
            real(src,dst)
        with patch('agentdesk.patches.os.replace',side_effect=fail2):
            with self.assertRaises(OSError):validate_apply(self.repo,edits,[e['path'] for e in edits])
        self.assertEqual([a.read_text(),b.read_text()],before)
    def test_invalid_multiedit(self):
        old=(self.repo/'src/calc.py').read_text();ed=[dict(path='src/calc.py',before='a - b',after='a + b'),dict(path='src/text.py',before='absent',after='zzz')]
        with self.assertRaises(ValueError):validate_apply(self.repo,ed,[e['path'] for e in ed])
        self.assertEqual((self.repo/'src/calc.py').read_text(),old)
    def test_no_exec_of_project(self):
        marker=self.base/'never';(self.repo/'src/calc.py').write_text(f"open({str(marker)!r},'w')\ndef pair_sum(a,b):\n return a+b\n")
        self.assertFalse(run('sum',self.repo)['ok']);self.assertFalse(marker.exists())
    def test_budget_and_no_transport(self):
        i=self.add();s=Store(self.db);s.claim(i)
        try:
            with self.assertRaises(ValueError):s.dispatch(i,True,0)
            s.dispatch(i,True,1);s.move(i,'calling','unknown','simulated interrupted call')
            j=s.create('slug','fixture-v1','normal',attempt_key='b');s.claim(j)
            with self.assertRaises(ValueError):s.dispatch(j,True,1)
            self.assertEqual(s.setting('live_calls_reserved'),1)
        finally:s.close()
    def test_unauthorized_provider(self):
        with self.assertRaises(ValueError):ExecProvider(dict(executable='/bin/sh',capabilities=[],files=[]))
    def test_process_timeout_and_bounds(self):
        with self.assertRaises((TimeoutError,subprocess.TimeoutExpired)):command(['/bin/sleep','2'],self.base,timeout=.1)
        with self.assertRaises(ValueError):command(['/usr/bin/printf','0123456789'],self.base,limit=4)
    def test_owner_check_requires_explicit_opt_in(self):
        i=self.add();self.cli('run');self.cli('check','--id',i,'--owner-argv',self.base/'none',ok=False)
    def test_unsafe_git_config_refused(self):
        self.git('config','filter.example.clean','false')
        try:self.cli('doctor',ok=False)
        finally:self.git('config','--unset','filter.example.clean')
if __name__=='__main__':unittest.main()
