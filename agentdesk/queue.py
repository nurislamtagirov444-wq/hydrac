"""SQLite atomic state transitions; never call an external service in a transaction."""
import json,sqlite3,time,uuid
from contextlib import contextmanager
class Error(ValueError): pass
def need(test,why):
    if not test: raise Error(why)
NEXT={'queued':{'preparing','cancelled'},'preparing':{'calling','failed','cancelled'},'calling':{'unknown','failed','proposed'},'proposed':{'testing','failed'},'testing':{'unknown','tested','failed'},'tested':{'unknown','committed','failed'}}
class Store:
    def __init__(self,path):
        self.db=sqlite3.connect(path,timeout=10,isolation_level=None);self.db.row_factory=sqlite3.Row
        self.db.executescript("""pragma journal_mode=WAL; pragma synchronous=FULL;pragma foreign_keys=ON;
        create table if not exists jobs(id integer primary key,root integer,parent integer unique references jobs(id),attempt integer,key text unique,title text not null,model text not null,effort text not null,state text not null,reason text default '',sent integer default 0,commit_started integer default 0);
        create table if not exists deps(job integer references jobs(id),dep integer references jobs(id),primary key(job,dep),check(job>dep));
        create table if not exists events(seq integer primary key,id integer references jobs(id),ts real,state text,note text);
        create table if not exists settings(k text primary key,v text);
        create table if not exists results(id integer primary key references jobs(id),data text);""")
    def close(self):self.db.close()
    @contextmanager
    def tx(self):
        self.db.execute('begin immediate')
        try:yield;self.db.commit()
        except BaseException:self.db.rollback();raise
    def setting(self,k,default=None):
        row=self.db.execute('select v from settings where k=?',(k,)).fetchone();return json.loads(row[0]) if row else default
    def set(self,k,v):self.db.execute('insert or replace into settings values(?,?)',(k,json.dumps(v)))
    def artifact(self,i):
        row=self.db.execute('select data from results where id=?',(i,)).fetchone();return json.loads(row[0]) if row else {}
    def record(self,i,**data):
        with self.tx():
            out=self.artifact(i);out.update(data);self.db.execute('insert or replace into results values(?,?)',(i,json.dumps(out)))
    def get(self,i):
        need(type(i) is int and 1 <= i < 2**63, "invalid SQLite job id")
        r=self.db.execute('select * from jobs where id=?',(i,)).fetchone();need(r,'unknown job')
        return dict(r,deps=[a[0] for a in self.db.execute('select dep from deps where job=? order by dep',(i,))])
    def list(self):return [self.get(i) for (i,) in self.db.execute('select id from jobs order by id')]
    def history(self,i):self.get(i);return [dict(x) for x in self.db.execute('select * from events where id=? order by seq',(i,))]
    def event(self,i,s,why):self.db.execute('insert into events(id,ts,state,note) values(?,?,?,?)',(i,time.time(),s,why))
    def _new(self,title,model,effort,ds,key,p=None):
        need(self.db.execute('select count(*) from jobs').fetchone()[0]<4096,'queue full')
        for d in ds:self.get(d)
        i=self.db.execute("insert into jobs(root,parent,attempt,key,title,model,effort,state) values(?,?,?,?,?,?,?,'queued')",(p['root'] if p else None,p['id'] if p else None,p['attempt']+1 if p else 1,key,title,model,effort)).lastrowid
        if not p:self.db.execute('update jobs set root=? where id=?',(i,i))
        self.db.executemany('insert into deps values(?,?)',[(i,x) for x in ds]);self.event(i,'queued','created');return i
    def create(self,title,model,effort,deps=(),attempt_key=None):
        key=uuid.uuid4().hex if attempt_key is None else attempt_key;ds=sorted(set(deps))
        for x,n in ((title,512),(model,128),(effort,32),(key,180)):need(isinstance(x,str) and bool(x.strip()) and len(x)<=n and '\x00' not in x,'invalid field')
        need(len(ds)<=32 and all(type(i) is int and i>0 for i in ds),'invalid dependencies')
        with self.tx():
            r=self.db.execute('select * from jobs where key=?',(key,)).fetchone()
            if r:
                j=self.get(r['id']);need(not j['parent'] and (title,model,effort,ds)==(j['title'],j['model'],j['effort'],j['deps']),'duplicate key conflict');return j['id']
            return self._new(title,model,effort,ds,key)
    def ready(self,i):
        return all(self.db.execute("select 1 from jobs where root=(select root from jobs where id=?) and state='committed'",(d,)).fetchone() for d in self.get(i)['deps'])
    def _move(self,i,old,new,why):
        need(new in NEXT.get(old,set()) and self.get(i)['state']==old,'stale/invalid transition')
        if new in ('calling','preparing'):need(self.ready(i),'dependency blocked')
        if new=='committed':need(self.get(i)['commit_started'],'missing commit intent')
        self.db.execute('update jobs set state=?,reason=?,sent=max(sent,?) where id=?',(new,why[:500],int(new=='calling'),i));self.event(i,new,why[:500]);return self.get(i)
    def move(self,i,old,new,why=''):
        with self.tx():return self._move(i,old,new,why)
    def claim(self,i=None):
        with self.tx():
            if i is not None:self.get(i)  # distinguish a missing ID from a known but blocked job
            for j in self.list():
                if j['state']=='queued' and (i is None or j['id']==i) and self.ready(j['id']):return self._move(j['id'],'queued','preparing','claimed')
            return None
    def dispatch(self,i,live,cap):
        with self.tx():
            if live:
                n=self.setting('live_calls_reserved',0);need(1<=cap<=100 and n<cap,'workspace provider attempt budget reached');self.set('live_calls_reserved',n+1)
            return self._move(i,'preparing','calling','provider attempt reserved')
    def cancel(self,i):
        with self.tx():
            j=self.get(i)
            if j['state']=='cancelled':return j
            need(j['state'] in ('queued','preparing') and not j['sent'],'too late to cancel');return self._move(i,j['state'],'cancelled','owner cancelled')
    def retry(self,i):
        with self.tx():
            j=self.get(i);need(j['state'] in ('failed','cancelled') and not j['sent'] and not j['commit_started'],'retry prohibited after possible dispatch')
            r=self.db.execute('select id from jobs where parent=?',(i,)).fetchone()
            if r:return r[0]
            need(j['attempt']<3,'retry limit');return self._new(j['title'],j['model'],j['effort'],j['deps'],uuid.uuid4().hex,j)
    def begin_commit(self,i):
        with self.tx():
            j=self.get(i);need(j['state']=='tested' and not j['commit_started'],'not ready for commit')
            self.db.execute('update jobs set commit_started=1 where id=?',(i,));self.event(i,'tested','commit intent')
    def recover(self):
        counts={'unknown':0,'failed':0}
        with self.tx():
            for j in self.list():
                s=j['state'];n='failed' if s=='preparing' else 'unknown' if s in ('calling','testing') or (s=='tested' and j['commit_started']) else None
                if n:self._move(j['id'],s,n,'interrupted; inspect before taking action');counts[n]+=1
        return counts
