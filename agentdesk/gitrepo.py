"""Trusted local ordinary Git repositories only. Worktrees are NOT a sandbox."""
import fcntl,hashlib,os,re,shutil,stat,tempfile
from contextlib import contextmanager
from pathlib import Path
from .process import command
from .queue import need
KEYS=re.compile(r'core\.(?:repositoryformatversion|filemode|bare|logallrefupdates|ignorecase|precomposeunicode|symlinks|autocrlf|eol|trustctime|checkstat|quotepath|protectntfs|protecthfs)|extensions\.objectformat|user\.(?:email|name)|init\.defaultbranch|branch\..+\.(?:remote|merge|description)|remote\..+\.(?:url|pushurl|fetch|tagopt)')
def tag(x):
    x=str(x);need(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,62}',x),'invalid task id');return x
def digest(b):return hashlib.sha256(b).hexdigest()
class Repo:
    def __init__(self,root):
        self.root=Path(root).absolute();p=self.root;self.ad=p/'.git'
        need(p.resolve(strict=True)==p and p.is_dir() and p!=p.parent,'canonical repository required')
        self.git=shutil.which('git',path='/usr/bin:/bin:/usr/local/bin');need(self.git,'git missing')
        self.pool=p.parent/('.agentdesk-worktrees-'+digest(os.fsencode(str(p)))[:16])
        self.guard();need(self.gitcmd(p,'rev-parse','--show-toplevel').rstrip(b'\n')==os.fsencode(str(p)),'not repository root')
    def gitcmd(self,cwd,*args,index=None):
        env={'GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':'/dev/null','GIT_ATTR_NOSYSTEM':'1','GIT_TERMINAL_PROMPT':'0','GIT_ALLOW_PROTOCOL':'','GIT_NO_LAZY_FETCH':'1','GIT_NO_REPLACE_OBJECTS':'1','GIT_OPTIONAL_LOCKS':'0','GIT_AUTHOR_NAME':'AgentDesk','GIT_COMMITTER_NAME':'AgentDesk','GIT_AUTHOR_EMAIL':'agentdesk@localhost.invalid','GIT_COMMITTER_EMAIL':'agentdesk@localhost.invalid'}
        if index:env['GIT_INDEX_FILE']=str(index)
        c=[self.git,'--no-pager']
        for setting in ['core.hooksPath=/dev/null','core.attributesFile=/dev/null','core.excludesFile=/dev/null','core.fsmonitor=false','core.untrackedCache=false','commit.gpgSign=false','protocol.allow=never','submodule.recurse=false','gc.auto=0','maintenance.auto=false','diff.renames=false']:c+=['-c',setting]
        rc,out,_=command(c+list(args),cwd,env=env);need(rc==0,'git '+args[0]+' failed: '+str(rc));return out
    def guard(self):
        a=self.ad;cfg=a/'config'
        need(a.is_dir() and not a.is_symlink() and a.stat().st_uid==os.geteuid(),'ordinary user-owned .git required')
        need(cfg.is_file() and not cfg.is_symlink() and cfg.stat().st_size<=262144,'invalid .git/config')
        for n in ('config.worktree','objects/info/alternates','objects/info/http-alternates','info/grafts'):need(not os.path.lexists(a/n),'unsupported Git object store or config')
        names=self.gitcmd(self.root,'config','--file',str(cfg),'--no-includes','--null','--name-only','--list')
        need(all(KEYS.fullmatch(x.decode('ascii').lower()) for x in names.split(b'\0') if x),'untrusted repo config; filters/includes not supported')
    @contextmanager
    def lock(self):
        self.pool.mkdir(exist_ok=True,mode=0o700);st=self.pool.lstat();need(stat.S_ISDIR(st.st_mode) and st.st_uid==os.geteuid() and not st.st_mode&0o077,'unsafe worktree pool')
        fd=os.open(self.pool/'.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX);self.guard();yield
        finally:os.close(fd)
    def managed(self,i):
        t=tag(i);p=self.pool/t
        need(p.is_dir() and p.resolve()==p and (p/'.git').is_file() and not (p/'.git').is_symlink(),'worktree unavailable')
        link=(p/'.git').read_bytes();need(len(link)<4096 and link.startswith(b'gitdir: '),'gitdir invalid')
        admin=(p/os.fsdecode(link[8:].strip())).resolve()
        need(admin.parent==self.ad/'worktrees' and (admin/'gitdir').read_text().strip()==str(p/'.git'),'gitdir mismatch')
        need(not any(os.path.lexists(admin/s) for s in ('config.worktree','MERGE_HEAD','CHERRY_PICK_HEAD','REVERT_HEAD','rebase-merge','rebase-apply')),'worktree busy')
        need(self.gitcmd(p,'symbolic-ref','HEAD').strip()==('refs/heads/agentdesk/'+t).encode(),'branch mismatch')
        return p
    def prepare(self,i,base='HEAD'):
        t=tag(i);need(base=='HEAD','only current main checkout HEAD allowed')
        with self.lock():
            p=self.pool/t;need(not os.path.lexists(p),'worktree already exists')
            rows=self.gitcmd(self.root,'ls-tree','-r','-z','HEAD');need(not any(s.startswith(b'160000 ') for s in rows.split(b'\0')),'submodules unsupported')
            need(not self.gitcmd(self.root,'status','--porcelain=v1','-z','--untracked-files=all','--ignore-submodules=all'),'source checkout dirty; no reset applied')
            sha=self.gitcmd(self.root,'rev-parse','--verify','HEAD^{commit}').strip().decode()
            self.gitcmd(self.root,'worktree','add','--no-track','-b','agentdesk/'+t,str(p),sha);return self.managed(t)
    def changed(self,p):
        with self.lock():
            p=self.managed(Path(p).name)
            return sorted(os.fsdecode(row[3:]) for row in self.gitcmd(p,'status','--porcelain=v1','-z','--no-renames','--untracked-files=all','--ignore-submodules=all').split(b'\0') if row)
    def _index(self,p,idx):
        self.gitcmd(p,'read-tree','HEAD',index=idx);self.gitcmd(p,'add','-A','--','.',index=idx)
        need(not any(r.startswith(b'160000 ') for r in self.gitcmd(p,'ls-files','--stage','-z',index=idx).split(b'\0')),'nested repository forbidden')
        return self.gitcmd(p,'diff','--cached','--binary','--full-index','--no-textconv','--no-ext-diff','--no-renames','HEAD','--',index=idx)
    def diff(self,p):
        with self.lock(),tempfile.TemporaryDirectory(dir=self.pool) as d:return self._index(self.managed(Path(p).name),Path(d)/'idx')
    def commit(self,p,i,expected):
        with self.lock(),tempfile.TemporaryDirectory(dir=self.pool) as d:
            need(Path(p)==self.managed(i),'wrong worktree');idx=Path(d)/'idx';patch=self._index(p,idx);need(patch and digest(patch)==expected,'diff changed since test')
            tree=self.gitcmd(p,'write-tree',index=idx)
            need(not self.gitcmd(p,'diff','--cached','--name-only','-z','--no-ext-diff','--no-textconv','HEAD','--'),'worktree has staged edits; index left untouched')
            self.gitcmd(p,'add','-A','--','.');need(self.gitcmd(p,'write-tree')==tree,'concurrent change; stop')
            self.gitcmd(p,'commit','--no-gpg-sign','--no-verify','--no-status','-m','agentdesk: '+tag(i))
            return self.gitcmd(p,'rev-parse','--verify','HEAD^{commit}').strip().decode()
