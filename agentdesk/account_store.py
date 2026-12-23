"""Private local Linux credential store; never share data directory or tokens."""
import contextlib, fcntl, json, os, re, secrets, stat, time, uuid
from pathlib import Path

class StoreError(ValueError): pass
def need(ok,msg):
    if not ok: raise StoreError(msg)

def valid_alias(a):
    need(isinstance(a,str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,47}',a),'invalid profile name');return a

class Store:
    def __init__(self,root=None):
        root=Path(root) if root is not None else Path.home()/'.agentdesk-siwc-cli'
        root.mkdir(mode=0o700,exist_ok=True)
        self.d=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW);self.held=None
        try:
            s=os.fstat(self.d);need(s.st_uid==os.getuid() and stat.S_IMODE(s.st_mode)==0o700,'private 0700 directory required')
            with self._lock('.host.lock'):
                rec=self._read('host.json')
                if rec is None:
                    rec={'id':'urn:uuid:'+str(uuid.uuid4())};self._write('host.json',rec)
                self.host=rec['id'];need(isinstance(self.host,str) and self.host.startswith('urn:uuid:'),'invalid host registration')
                uuid.UUID(self.host[9:])
        except BaseException: self.close();raise
    def __enter__(self):return self
    def __exit__(self,*_):self.close()
    def close(self):os.close(self.d)
    def _checked(self,fd):
        s=os.fstat(fd);need(stat.S_ISREG(s.st_mode) and s.st_uid==os.getuid() and s.st_nlink==1 and stat.S_IMODE(s.st_mode)==0o600,'expected owner-only regular 0600 file')
    @contextlib.contextmanager
    def _lock(self,n):
        fd=os.open(n,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK,0o600,dir_fd=self.d)
        try:
            self._checked(fd)
            try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError: raise StoreError('profile is busy') from None
            yield
        finally: os.close(fd)
    @contextlib.contextmanager
    def lock(self,a):
        valid_alias(a);need(self.held is None,'nested profile operation')
        with self._lock(a+'.lock'):
            self.held=a
            try: yield self
            finally:self.held=None
    @contextlib.contextmanager
    def _guard(self,a):
        valid_alias(a)
        if self.held is None:
            with self.lock(a):yield
        else:
            need(self.held==a,'wrong profile lock')
            yield
    def _read(self,n):
        try: fd=os.open(n,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=self.d)
        except FileNotFoundError: return None
        with os.fdopen(fd,'rb') as f:
            self._checked(fd);b=f.read(65537);need(len(b)<=65536,'oversized account record')
        try: rec=json.loads(b.decode('utf-8'));need(isinstance(rec,dict),'invalid account record');return rec
        except (ValueError,TypeError,RecursionError):raise StoreError('invalid account record') from None
    def _write(self,n,rec):
        b=json.dumps(rec,ensure_ascii=True,separators=(',',':'),allow_nan=False).encode('ascii');need(len(b)<=65536,'oversized account record')
        tmp='.new-'+secrets.token_hex(16)
        fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=self.d)
        try:
            with os.fdopen(fd,'wb') as f:f.write(b);f.flush();os.fsync(f.fileno())
            os.replace(tmp,n,src_dir_fd=self.d,dst_dir_fd=self.d);os.fsync(self.d)
        finally:
            try:os.unlink(tmp,dir_fd=self.d)
            except FileNotFoundError:pass
    def _get(self,a):
        need(valid_alias(a)==self.held,'profile lock required');return self._read(a+'.profile.json')
    def registration(self,a):
        with self._guard(a):
            rec=self._get(a)
            if rec:return rec['client_id'],rec['sub']
            pen=self._read(a+'.pending.json');return (pen['client_id'],None) if pen else None
    def remember_registration(self,a,cid):
        with self._guard(a):
            old=self.registration(a)
            if old:need(old[0]==cid,'registration conflict');return
            self._write(a+'.pending.json',{'client_id':cid})
    def save(self,a,cid,sub,rec):
        with self._guard(a):
            old=self.registration(a)
            need(old is None or old[0]==cid and old[1] in (None,sub),'selected identity changed')
            need(rec.get('iss')=='https://auth.openai.com' and rec.get('client_id')==cid and isinstance(sub,str) and sub and rec.get('sub')==sub,'invalid credential identity')
            self._write(a+'.profile.json',{'client_id':cid,'sub':sub,'session':rec})
            try:os.unlink(a+'.pending.json',dir_fd=self.d);os.fsync(self.d)
            except FileNotFoundError:pass
    def profiles(self):
        suffix='.profile.json';return sorted(x[:-len(suffix)] for x in os.listdir(self.d) if x.endswith(suffix) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,47}',x[:-len(suffix)]))
    def read_session(self,a):
        with self._guard(a):
            old=self._get(a);d=old and old.get('session');need(isinstance(d,dict),'sign in to this profile')
            need(d.get('client_id')==old['client_id'] and d.get('sub')==old['sub'] and d.get('iss')=='https://auth.openai.com','stored identity mismatch')
            return d
    def read_usable(self,a):
        d=self.read_session(a)
        need(not d.get('refresh_pending'),'refresh outcome unknown; reconnect selected profile')
        need({'resource.invoke','chatgpt.tokens.use.direct'}<=set(d['scopes']),'plan permission not granted')
        need(d['expires_at']>time.time()+30,'session expired; reconnect selected profile');return d
    def sign_out(self,a):
        with self._guard(a):
            old=self._get(a)
            if old:self._write(a+'.profile.json',{'client_id':old['client_id'],'sub':old['sub'],'session':None})
