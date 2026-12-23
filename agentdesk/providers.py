"""Disabled-by-default integration with a trusted, owner-installed agent executable."""
import json,os,stat,tempfile,re
from pathlib import Path
from .queue import need
from .process import command
from .patches import source,name
FIX={'sum':('src/calc.py','return a - b','return a + b'),'slug':('src/text.py',"return text.strip().replace(' ', '-')","return text.strip().lower().replace(' ', '-')")}
def valid_id(s):return isinstance(s,str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:/@+\-]{0,119}',s)
def strict_json(raw, why):
    def obj(pairs):
        d={}
        for k,v in pairs:
            need(k not in d,why);d[k]=v
        return d
    def constant(_): need(False,why)
    try:
        text=raw.decode('utf-8') if isinstance(raw,bytes) else raw
        return json.loads(text,object_pairs_hook=obj,parse_constant=constant)
    except (ValueError,TypeError,UnicodeError,RecursionError):
        need(False,why)
def capability_pairs(rows):
    need(isinstance(rows,list) and 1<=len(rows)<=64,'invalid capability list')
    result=set()
    for row in rows:
        need(isinstance(row,dict) and set(row)=={'model','effort'} and valid_id(row['model']) and valid_id(row['effort']),'invalid capability entry')
        pair=(row['model'],row['effort']);need(pair not in result,'duplicate capability');result.add(pair)
    return result
def response_edits(edits,files):
    need(isinstance(edits,list) and 1<=len(edits)<=len(files),'invalid edit list')
    seen=set()
    for e in edits:
        need(isinstance(e,dict) and set(e)=={'path','before','after'},'invalid edit fields')
        path,a,b=e['path'],e['before'],e['after']
        need(isinstance(path,str) and path in files and path not in seen,'unexpected edit path');seen.add(path)
        need(isinstance(a,str) and a and isinstance(b,str) and a!=b and '\x00' not in b,'invalid edit text')
    return edits
def privatefile(path):
    p=Path(path).absolute();need(p==p.resolve(strict=True),'canonical config required')
    fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as f:
        st=os.fstat(f.fileno());need(stat.S_ISREG(st.st_mode) and st.st_uid==os.getuid() and st.st_nlink==1 and not st.st_mode&0o077 and st.st_size<=24576,'small owner-only regular config required')
        raw=f.read(24577);need(len(raw)<=24576,'oversized config')
    return strict_json(raw,'invalid config JSON')
def executable(value):
    p=Path(value);allowed=(Path('/usr/local/libexec/agentdesk'),Path.home()/'.local/libexec/agentdesk')
    need(p.is_absolute() and p.parent in allowed and re.fullmatch(r'agentdesk-provider-[A-Za-z0-9_-]+',p.name),'unapproved adapter path')
    need(p==p.resolve(strict=True) and p.is_file() and os.access(p,os.X_OK),'invalid executable')
    for el in [p,*p.parents]:
        st=el.stat();need(st.st_uid in (0,os.getuid()) and not st.st_mode&0o022,'unsafe adapter permissions')
    need(not p.stat().st_mode&(stat.S_ISUID|stat.S_ISGID),'setid not supported');return str(p)
class FixtureProvider:
    name='fixture';pairs={('fixture-v1','normal')}
    def require(self,m,e):need((m,e) in self.pairs,'unsupported exact model/effort')
    def propose(self,task,root):
        self.require(task['model'],task['effort']);need(task['title'] in FIX,'unsupported fixture')
        rel,a,b=FIX[task['title']];need(source(root,rel)[0].count(a)==1,'fixture does not match')
        return [dict(path=rel,before=a,after=b)]
class ExecProvider:
    name='exec'
    def __init__(self,cfg):
        need(isinstance(cfg,dict) and set(cfg)<={'executable','argv','capabilities','files','timeout','pass_api_key'},'bad adapter config')
        need(isinstance(cfg.get('executable'),str) and cfg['executable'],'missing adapter executable')
        self.exe=executable(cfg['executable']);self.args=cfg.get('argv',[])
        need(isinstance(self.args,list) and len(self.args)<=12 and all(isinstance(a,str) and re.fullmatch(r'[A-Za-z0-9_./:=,+@-]{1,128}',a) for a in self.args),'invalid fixed arguments')
        self.pairs=capability_pairs(cfg.get('capabilities'))
        files=cfg.get('files');need(isinstance(files,list) and 1<=len(files)<=8 and all(isinstance(s,str) for s in files) and len(set(files))==len(files),'invalid file scope')
        self.files=[name(f) for f in files];self.timeout=cfg.get('timeout',30);need(type(self.timeout) is int and 1<=self.timeout<=120,'timeout invalid')
        self.forward=cfg.get('pass_api_key',False);need(type(self.forward) is bool,'invalid env forwarding')
    def require(self,m,e):need((m,e) in self.pairs,'requested model/effort not configured')
    def exchange(self,body,forward=False):
        env={}
        if forward and self.forward and os.environ.get('AGENTDESK_PROVIDER_API_KEY'):env['AGENTDESK_PROVIDER_API_KEY']=os.environ['AGENTDESK_PROVIDER_API_KEY']
        with tempfile.TemporaryDirectory(prefix='agentdesk-provider-') as d:
            env.update(HOME=d,TMPDIR=d)
            rc,out,_=command([executable(self.exe),*self.args],d,env=env,data=json.dumps(body).encode(),timeout=self.timeout,limit=262144)
        need(rc==0,'adapter failed; no automatic retry')
        r=strict_json(out,'invalid adapter response JSON')
        need(isinstance(r,dict) and type(r.get('v')) is int and r['v']==1,'adapter version mismatch');return r
    def propose(self,t,root):
        self.require(t['model'],t['effort']);rows=self.exchange({'v':1,'op':'capabilities'}).get('capabilities',[])
        need((t['model'],t['effort']) in capability_pairs(rows),'wrapper did not attest requested parameters')
        files={f:source(root,f)[0] for f in self.files};need(sum(len(s.encode()) for s in files.values())<=131072,'source input too large')
        r=self.exchange({'v':1,'op':'propose','task':{k:t[k] for k in ('id','title','model','effort')},'files':files},True)
        need((r.get('model'),r.get('effort'))==(t['model'],t['effort']),'provider configuration not attested by wrapper');return response_edits(r.get('edits'),files)
def pairs(p):return [dict(model=m,effort=e) for m,e in sorted(p.pairs)]
