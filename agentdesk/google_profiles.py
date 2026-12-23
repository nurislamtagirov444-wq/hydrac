"""Owner-run Google OAuth setup and local profile metadata (no API keys)."""
import contextlib, fcntl, json, os, re, secrets, shutil, stat, subprocess
from pathlib import Path
from .gemini_account import GeminiError, require, validproj, open_google_backend
SCOPE='https://www.googleapis.com/auth/cloud-platform,https://www.googleapis.com/auth/generative-language.retriever'
CLIENT=re.compile(r'[0-9]+-[A-Za-z0-9_-]+\.apps\.googleusercontent\.com\Z')

class GoogleProfiles:
    def __init__(self, root=None):
        self.root=Path(root) if root is not None else Path.home()/'.agentdesk-google'
        self.root.mkdir(mode=0o700,exist_ok=True)
        self._directory(self.root)
    def _directory(self,p):
        s=p.lstat()
        require(p.resolve(strict=True)==p.absolute() and stat.S_ISDIR(s.st_mode) and s.st_uid==os.getuid() and not(s.st_mode&0o077),'Private non-symlink Google profile directory required')
    def _dir(self,alias,create=False):
        require(isinstance(alias,str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,47}',alias),'invalid Google profile alias')
        p=self.root/alias
        if create:p.mkdir(mode=0o700,exist_ok=True)
        self._directory(p);return p
    @contextlib.contextmanager
    def lock(self,alias,create=False):
        p=self._dir(alias,create)
        fd=os.open(p/'.fx-lock',os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
        try:
            s=os.fstat(fd);require(stat.S_ISREG(s.st_mode) and s.st_uid==os.getuid() and s.st_nlink==1 and not(s.st_mode&0o077),'invalid lock')
            try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise GeminiError('Google profile busy') from None
            yield p
        finally:os.close(fd)
    def _read_json(self,path):
        s=path.lstat();require(path.resolve(strict=True)==path.absolute() and stat.S_ISREG(s.st_mode) and s.st_uid==os.getuid() and s.st_nlink==1 and not(s.st_mode&0o077) and 0<s.st_size<=131072,'private regular JSON required')
        with open(path,'rb') as f:return json.loads(f.read(131073))
    def metadata(self,p):
        d=self._read_json(p/'fx-profile.json')
        require(isinstance(d,dict) and set(d)=={'project','client_id'} and CLIENT.fullmatch(d.get('client_id','')),'invalid Google profile metadata')
        validproj(d['project']);return d
    def _save(self,p,d):
        tmp=p/('.new-'+secrets.token_hex(16))
        fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        try:
            with os.fdopen(fd,'w',encoding='utf-8') as f:json.dump(d,f);f.flush();os.fsync(f.fileno())
            os.replace(tmp,p/'fx-profile.json')
        finally:
            try:tmp.unlink()
            except FileNotFoundError:pass
    def profiles(self):
        return sorted(x.name for x in self.root.iterdir() if x.is_dir() and not x.is_symlink() and (x/'fx-profile.json').is_file() and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,47}',x.name))
    def connect(self,p,project,client_path,no_browser=False):
        project=validproj(project);f=Path(client_path).absolute();cfg=self._read_json(f)
        row=cfg.get('installed') if isinstance(cfg,dict) else None
        require(isinstance(row,dict) and row.get('project_id')==project and isinstance(row.get('client_id'),str) and CLIENT.fullmatch(row['client_id']) and row.get('auth_uri')=='https://accounts.google.com/o/oauth2/auth' and row.get('token_uri')=='https://oauth2.googleapis.com/token','Owner Desktop OAuth client must belong to selected project')
        spec={'project':project,'client_id':row['client_id']}
        if (p/'fx-profile.json').exists():require(self.metadata(p)==spec,'existing profile belongs to a different project/client')
        require(os.isatty(0),'Google login requires owner-controlled interactive terminal')
        exe=shutil.which('gcloud');require(exe,'install official Google Cloud CLI first')
        env={k:os.environ[k] for k in ('HOME','PATH','LANG','LC_ALL','TERM','DISPLAY','WAYLAND_DISPLAY','XDG_RUNTIME_DIR','DBUS_SESSION_BUS_ADDRESS') if k in os.environ}
        env.update(CLOUDSDK_CONFIG=str(p),CLOUDSDK_CORE_PROJECT=project)
        args=[exe,'auth','application-default','login','--client-id-file='+str(f),'--scopes='+SCOPE,'--project='+project]
        if no_browser:args.append('--no-browser')
        # Owner sees Google's login UI; this interactive command is not a JSON response.
        rc=subprocess.run(args,env=env,check=False).returncode
        require(rc==0,'Google authorization not completed')
        backend=open_google_backend(project,str(p/'application_default_credentials.json'),row['client_id'])
        backend._billing()
        self._save(p,spec)
        return {'provider':'gemini','profile':p.name,'project':project,'authenticated':True,'billing_disabled_observed':True,'consumer_plan':False}
    def backend(self,p):
        d=self.metadata(p);return open_google_backend(d['project'],str(p/'application_default_credentials.json'),d['client_id'])
    def logout(self,p):
        exe=shutil.which('gcloud');require(exe,'official Google Cloud CLI required to revoke ADC')
        env={k:os.environ[k] for k in ('HOME','PATH','LANG','LC_ALL','TERM') if k in os.environ};env['CLOUDSDK_CONFIG']=str(p)
        rc=subprocess.run([exe,'auth','application-default','revoke','--quiet'],env=env,check=False,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode
        require(rc==0,'credential revocation not confirmed; use Google Account connection settings')
        return {'provider':'gemini','profile':p.name,'local_adc_revoked':True}
