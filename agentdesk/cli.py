"""Human-reviewed, single-attempt, offline-first CLI. Every output is JSON."""
import argparse,fcntl,hashlib,json,os,secrets,sqlite3,sys,stat
from contextlib import contextmanager
from pathlib import Path
from .queue import Store,Error,need,NEXT
from .gitrepo import Repo,digest
from .checks import run as check
from .providers import FIX,FixtureProvider,ExecProvider,pairs,privatefile
from .patches import validate_apply
from .fixtures import seed_fixture_repo
class Parser(argparse.ArgumentParser):
    def error(self,message):raise Error(message)
def arguments(args):
    p=Parser(prog='agentdesk',description='Linux Git repair queue. Local only by default.')
    sp=p.add_subparsers(dest='op',required=True)
    for k in ('init','demo','add','list','summary','show','run','check','commit','diff','cancel','retry','recover','doctor','capabilities'):
        s=sp.add_parser(k)
        if k not in ('demo',):s.add_argument('--db',required=k!='capabilities')
        if k in ('init','demo'):s.add_argument('--repo',required=True)
        if k=='init':s.add_argument('--provider-config',help='optional trusted fixed-argv provider config, outside repository')
        if k=='add':
            s.add_argument('--kind',default='sum',help='fixture: sum|slug; exec: a task title');s.add_argument('--model',default='fixture-v1');s.add_argument('--effort',default='normal');s.add_argument('--key',required=True);s.add_argument('--depends',action='append',type=int,default=[])
        if k in ('commit','check','diff','show','cancel','retry'):s.add_argument('--id',required=True,type=int)
        if k=='run':
            s.add_argument('--id',type=int);s.add_argument('--allow-live',action='store_true');s.add_argument('--max-calls',type=int,default=0,help='explicit lifetime attempt ceiling for this workspace')
        if k=='check':s.add_argument('--owner-argv',required=True,help='owner-only JSON config file outside repo');s.add_argument('--allow-unsandboxed-test',action='store_true')
    return p.parse_args(args)
def outside(p,root):return p!=root and root not in p.parents
def clean_path(value):
    p=Path(value).absolute();need(p==p.resolve() and p.parent.is_dir(),'canonical path with existing parent required');return p
def ownerdir(p):
    st=p.stat();need(st.st_uid==os.getuid() and not st.st_mode&0o022,'state directory must be owned and not group/world writable')
@contextmanager
def worker(db,exclusive=False):
    fd=os.open(str(db)+'.worker',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        try:fcntl.flock(fd,(fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)|fcntl.LOCK_NB)
        except BlockingIOError:raise Error('workers active; recovery refused')
        yield
    finally:os.close(fd)
def props(a,st):
    desc=st.setting('config')
    if not desc:return FixtureProvider()
    p=Path(desc['path']);c=privatefile(p);need(digest(json.dumps(c,sort_keys=True).encode())==desc['hash'],'provider configuration changed; reauthorize a new workspace')
    return ExecProvider(c)
def scope(p,t):
    if p.name=='fixture':
        need(t in FIX,'unsupported fixture title');return [FIX[t][0]]
    return p.files
def tag(st,i):return st.setting('namespace')+'-'+str(i)
def checked(st,repo,p,i,kind,argv=None):
    a=st.artifact(i);wt=repo.managed(tag(st,i));need(set(repo.changed(wt))==set(a['paths']),'changed paths differ from reviewed scope')
    need(digest(repo.diff(wt))==a['patch_sha256'],'proposal changed before testing')
    st.move(i,'proposed','testing','local check started')
    try:
        test=check(kind,wt,argv)
        if kind=='owner':
            # Avoid retaining potentially sensitive process text; receipt records digest and status.
            test=dict(test,stdout_sha256=digest(test['stdout'].encode()),stderr_sha256=digest(test['stderr'].encode()),stdout='',stderr='')
        need(digest(repo.diff(wt))==a['patch_sha256'],'working tree changed during tests')
        st.record(i,after=test)
        if not test['ok']:st.move(i,'testing','failed','test did not pass');raise Error('test failed: see show')
        st.move(i,'testing','tested','test passed; commit requires explicit owner action')
    except Exception:
        if st.get(i)['state']=='testing':st.move(i,'testing','unknown','interrupted or changed during check')
        raise
    return {'task':st.get(i),'result':st.artifact(i)}
def runone(a,st,repo,provider):
    live=provider.name=='exec'
    if live:need(a.allow_live and 1<=a.max_calls<=100,'exec requires --allow-live and workspace --max-calls (1..100)')
    job=st.claim(a.id)
    if not job:return {'idle':True,'reason':'no eligible queued job'}
    i=job['id'];t=job['title'];tagid=tag(st,i)
    try:
        provider.require(job['model'],job['effort']);paths=scope(provider,t);wt=repo.prepare(tagid)
        prior=None if live else check(t,wt)
        st.record(i,worktree=str(wt),branch='agentdesk/'+tagid,base=repo.gitcmd(wt,'rev-parse','HEAD').decode().strip(),paths=paths,before=prior)
        st.dispatch(i,live,a.max_calls)
        edits=provider.propose(job,wt)
        changed=validate_apply(wt,edits,paths)
        need(changed and set(changed)==set(repo.changed(wt)),'unexpected worktree changes')
        patch=repo.diff(wt);need(patch,'empty patch');st.record(i,paths=changed,patch_sha256=digest(patch),provider=provider.name,configuration_evidence='local fixture' if not live else 'wrapper-reported, not independently verified')
        st.move(i,'calling','proposed','patch staged in isolated worktree')
        if live:return {'task':st.get(i),'message':'Review diff; no repository code was run. Use check for an explicitly trusted command.'}
        return checked(st,repo,provider,i,t)
    except Exception:
        old=st.get(i)['state']
        if old=='preparing':st.move(i,old,'failed','pre-dispatch failure')
        elif old=='calling':st.move(i,old,'unknown' if live else 'failed','inspect worktree; no automatic retry')
        raise
def workspace_summary(path):
    """One read-only WAL snapshot; never initialize schema, claim jobs or open the checkout."""
    db = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=10,
                         isolation_level=None)
    try:
        db.execute('BEGIN')
        need(db.execute("SELECT 1 FROM settings WHERE k='repo'").fetchone(),
             'not an initialized workspace')
        states = set(NEXT).union(*NEXT.values())
        counts = dict.fromkeys(sorted(states), 0)
        eligible, blocked = [], []
        # A retry satisfying its logical root unblocks dependants of any prior attempt.
        rows = db.execute("""
            WITH done(root) AS (SELECT DISTINCT root FROM jobs WHERE state='committed'),
                 waiting(id) AS (
                   SELECT DISTINCT edge.job FROM deps edge
                   JOIN jobs original ON original.id=edge.dep
                   LEFT JOIN done ON done.root=original.root
                   WHERE done.root IS NULL)
            SELECT jobs.id, jobs.state, waiting.id IS NOT NULL
            FROM jobs LEFT JOIN waiting ON waiting.id=jobs.id ORDER BY jobs.id
        """)
        for task_id, state, waits in rows:
            need(state in counts, 'invalid persisted task state')
            counts[state] += 1
            if state == 'queued':
                (blocked if waits else eligible).append(task_id)
        row = db.execute("SELECT v FROM settings WHERE k='live_calls_reserved'").fetchone()
        reserved = json.loads(row[0]) if row else 0
        need(type(reserved) is int and reserved >= 0, 'invalid reserved call count')
        return dict(counts=counts, eligible_ids=eligible, blocked_ids=blocked,
                    reserved_live_calls=reserved)
    finally:
        db.close()

def execute(a):
    op=a.op;os.umask(0o077)
    if op=='demo':return {'repo':str(seed_fixture_repo(a.repo))}
    if op=='capabilities' and not a.db:return {'active':'fixture','pairs':pairs(FixtureProvider()),'live':False}
    db=clean_path(a.db);ownerdir(db.parent)
    if op=='init':
        repo=Repo(a.repo);need(outside(db,repo.root) and outside(db,repo.pool),'DB must be outside source/worktrees');need(not os.path.lexists(db),'refusing to overwrite database')
        cf=None
        if a.provider_config:
            path=clean_path(a.provider_config);need(outside(path,repo.root) and outside(path,repo.pool),'config outside repo required');c=privatefile(path);ExecProvider(c)
            cf={'path':str(path),'hash':digest(json.dumps(c,sort_keys=True).encode())}
        fd=os.open(db,os.O_EXCL|os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600);os.close(fd)
        st=Store(db)
        try:
            with st.tx():st.set('repo',str(repo.root));st.set('namespace',secrets.token_hex(4));st.set('config',cf)
            return {'db':str(db),'repo':str(repo.root),'provider':'exec' if cf else 'fixture'}
        finally:st.close()
    need(db.is_file() and db.stat().st_uid==os.getuid() and not db.stat().st_mode&0o077,'missing/private DB (0600) required')
    if op=='summary':return workspace_summary(db)
    st=Store(db)
    try:
        need(st.setting('repo'),'not an initialized workspace')
        if op=='list':return {'tasks':st.list()}
        if op=='show':return {'task':st.get(a.id),'result':st.artifact(a.id),'events':st.history(a.id)}
        if op=='retry':return {'id':st.retry(a.id)}
        if op=='cancel':return st.cancel(a.id)
        if op=='recover':
            with worker(db,True):return st.recover()
        repo=Repo(st.setting('repo'));p=props(a,st)
        if op=='doctor':return {'repo':str(repo.root),'python':sys.version.split()[0],'git':repo.gitcmd(repo.root,'--version').decode().strip(),'provider':p.name,'network_checked':False,'reserved_live_calls':st.setting('live_calls_reserved',0)}
        if op=='capabilities':return {'provider':p.name,'pairs':pairs(p),'capabilities_source':'configured (wrapper only verifies on explicit run)' if p.name=='exec' else 'builtin fixture','actual_model_verified':False}
        if op=='add':
            p.require(a.model,a.effort);scope(p,a.kind);return {'id':st.create(a.kind,a.model,a.effort,a.depends,a.key)}
        with worker(db):
            if op=='run':return runone(a,st,repo,p)
            j=st.get(a.id);rec=st.artifact(a.id);wt=repo.managed(tag(st,a.id))
            if op=='diff':
                need(set(repo.changed(wt))<=set(rec.get('paths',[])),'unexpected file: diff suppressed');d=repo.diff(wt);return {'id':a.id,'sha256':digest(d),'diff':d.decode('utf-8','replace')}
            if op=='check':
                need(a.allow_unsandboxed_test and j['state']=='proposed','explicit unsandboxed owner opt-in and proposed task required')
                cfg=clean_path(a.owner_argv);need(outside(cfg,repo.root) and outside(cfg,repo.pool),'test config must be outside repo and worktrees')
                return checked(st,repo,p,a.id,'owner',privatefile(cfg))
            if op=='commit':
                need(j['state']=='tested' and not j['commit_started'] and set(repo.changed(wt))==set(rec['paths']) and digest(repo.diff(wt))==rec['patch_sha256'],'untested or changed diff: commit refused')
                st.begin_commit(a.id)
                try:sha=repo.commit(wt,tag(st,a.id),rec['patch_sha256']);st.record(a.id,commit=sha);st.move(a.id,'tested','committed',sha)
                except Exception:
                    if st.get(a.id)['state']=='tested':st.move(a.id,'tested','unknown','commit outcome uncertain; inspect branch')
                    raise
                return {'id':a.id,'commit':sha,'branch':rec['branch'],'merged':False}
        raise Error('unknown action')
    finally:st.close()
def main(argv=None):
    if argv is None:argv=sys.argv[1:]
    if argv and argv[0]=='mobile-bridge':
        from .mobile_bridge import main as bridge_main
        return bridge_main(argv[1:])
    if argv and argv[0]=='fx':
        from .fx_cli import fx_main
        return fx_main(argv[1:])
    try:
        v=execute(arguments(argv));print(json.dumps(v,ensure_ascii=True));return 0
    except (ValueError,TypeError,OSError,sqlite3.Error,KeyError,RuntimeError) as e:
        note=str(e) if isinstance(e,Error) else type(e).__name__
        print(json.dumps({'error':note[:350]},ensure_ascii=True));return 2
