"""Local-only FX companion. Run python -m agentdesk.mobile_bridge --help."""
import argparse
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import sqlite3
import stat
import time
import uuid
import unicodedata
from .mobile_inventory import profile_status
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

class Failure(Exception):
    def __init__(self,status,code):self.status,self.code=status,code

def require(condition,status=400,code='invalid_request'):
    if not condition:raise Failure(status,code)

def account_send(p,alias,model,effort,prompt):
    effort=None if effort=='default' else effort
    if p=='gemini':
        from .google_profiles import GoogleProfiles
        profiles=GoogleProfiles()
        with profiles.lock(alias) as folder:
            return profiles.backend(folder).send(model,effort,prompt,confirmed=True)
    from .account_store import Store
    from .account_auth import obtain_session
    from .account_chat import AccountChat
    with Store() as store,store.lock(alias):
        session=obtain_session(store,alias)
        client=AccountChat(session['access_token'],session['scopes'])
        return client.chat(model,effort,[{'role':'user','content':prompt}],approve_usage=True)

DEMO=[('chatgpt','default','demo-chatgpt','default'),('gemini','default','demo-gemini','default')]

def parse_route(raw):
    try:
        provider,alias,rest=raw.split(':',2);model,effort=rest.rsplit(':',1)
    except ValueError:
        raise ValueError('invalid --route (expected PROVIDER:PROFILE:MODEL:EFFORT)') from None
    if (provider not in ('chatgpt','gemini')
            or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,47}',alias)
            or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}',model)
            or effort not in ('default','none','minimal','low','medium','high','xhigh','max')):
        raise ValueError('invalid --route provider, profile, model, or effort')
    if provider=='gemini':
        from .gemini_account import LEVELS
        if model not in LEVELS or (effort!='default' and effort not in LEVELS[model]):
            raise ValueError('unsupported Gemini model/effort in --route')
    return provider,alias,model,effort


def parse_profile_names(values, routes):
    allowed = {r[:2] for r in routes}
    names = {}
    if len(values) > 64: raise ValueError('too many --profile-name entries')
    for raw in values:
        parts=raw.split(':',2)
        if len(parts)!=3: raise ValueError('expected PROVIDER:PROFILE:DISPLAY_NAME')
        p,a,label=parts
        if (p,a) not in allowed or (p,a) in names: raise ValueError('profile name must match a unique configured route')
        if not label.strip() or len(label)>80 or any(unicodedata.category(c).startswith('C') or c in '\u2028\u2029' for c in label):
            raise ValueError('invalid display name (1 to 80 visible characters)')
        names[p,a]=label
    return names

class Bridge:
    def __init__(self,db,routes=(),sender=account_send,names=None):
        self.mode='live' if routes else 'demo'
        self.routes=tuple(sorted(set(routes or DEMO)))
        self.names=dict(names or {})
        self.db,self.sender=db,sender
        db.execute('PRAGMA synchronous=FULL')
        db.execute('CREATE TABLE IF NOT EXISTS calls (id TEXT PRIMARY KEY, digest TEXT NOT NULL, answer TEXT)')
        db.commit()

    def providers(self):
        return {'mode':self.mode,'providers':[{'id':p,'profile':a} for p,a in sorted({r[:2] for r in self.routes})]}

    def profiles(self):
        rows=[]
        for p,a in sorted({r[:2] for r in self.routes}):
            status=profile_status(p,a) if self.mode=='live' else 'demo'
            rows.append({'provider':p,'profile':a,'display_name':self.names.get((p,a),a),'connected':status=='local_authorization_present','status':status,'verified_live':False,'models':self.models(p,a)['models']})
        return {'mode':self.mode,'profiles':rows}

    def models(self,provider,profile):
        models={}
        for p,a,m,e in self.routes:
            if (p,a)==(provider,profile):models.setdefault(m,[]).append(e)
        require(bool(models),404,'profile_not_configured')
        return {'mode':self.mode,'models':[{'id':m,'efforts':es} for m,es in models.items()]}

    def send(self,key,body):
        try:
            u=uuid.UUID(key);require(u.version==4 and str(u)==key)
        except (ValueError,TypeError,AttributeError):raise Failure(400,'invalid_request_id') from None
        fields={'provider','profile','model','effort','prompt','allow_live','max_turns'}
        require(type(body) is dict and fields <= body.keys() <= fields|{'request_id'})
        require(body.get('request_id',key)==key)
        route=tuple(body[k] for k in ('provider','profile','model','effort'))
        require(all(isinstance(x,str) for x in route) and route in self.routes,403,'route_not_allowed')
        prompt=body['prompt']
        require(isinstance(prompt,str) and prompt.strip() and len(prompt.encode('utf-8'))<=8192)
        require(type(body['max_turns']) is int and body['max_turns']==1 and type(body['allow_live']) is bool)
        require(self.mode=='demo' or body['allow_live'],403,'explicit_live_consent_required')
        payload=[self.mode,list(route),prompt,body['allow_live'],1]
        digest=hashlib.sha256(json.dumps(payload,ensure_ascii=True,separators=(',',':')).encode()).hexdigest()
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            row=self.db.execute('SELECT digest,answer FROM calls WHERE id=?',(key,)).fetchone()
            if row:
                require(hmac.compare_digest(row[0],digest),409,'idempotency_conflict')
                require(row[1] is not None,409,'outcome_unknown_do_not_resend')
                cached=json.loads(row[1])
                # Old persisted replies may predate verification status. Reclassify on replay.
                if self.mode=='live':cached['status']=live_status(route,cached.get('text'),cached.get('receipt',{}))
                return cached
            count=self.db.execute('SELECT count(*) FROM calls').fetchone()[0]
            require(count<4096,507,'local_receipt_store_full')
            self.db.execute('INSERT INTO calls(id,digest) VALUES(?,?)',(key,digest))
        try:
            result=self.sender(*route,prompt) if self.mode=='live' else 'DEMO: no account contacted.'
            if isinstance(result,dict):
                receipt={k:result[k] for k in ('requested_model','requested_effort','reported_model','reported_effort','reported_model_version','model_match','effort_match','effort_attested','model_version_comparison','verification_policy','outcome','sse_coherent') if k in result}
                text=result.get('text')
            else:
                receipt={};text=result
            if not isinstance(text,str) or not text.strip() or len(text.encode('utf-8'))>65536:raise ValueError('invalid reply')
            reply={'mode':self.mode,'status':live_status(route,text,receipt) if self.mode=='live' else 'done','text':text,'receipt':receipt}
            with self.db:self.db.execute('UPDATE calls SET answer=? WHERE id=?',(json.dumps(reply,ensure_ascii=True),key))
        except Exception:raise Failure(502,'outcome_unknown_do_not_resend') from None
        return reply

def live_status(route,text,receipt):
    if not isinstance(text,str) or not text.strip() or not isinstance(receipt,dict):return 'outcome_unknown'
    if receipt.get('outcome')=='refused':return 'refused'
    if 'outcome' in receipt and receipt['outcome']!='completed':return 'outcome_unknown'
    provider,_,model,effort=route
    if receipt.get('requested_model') not in (None, model):return 'completed_mismatch'
    requested_effort=None if effort=='default' else effort
    if receipt.get('requested_effort') not in (None,requested_effort):return 'completed_mismatch'
    reported=receipt.get('reported_model_version') if provider=='gemini' else receipt.get('reported_model')
    if (reported is not None and reported!=model or receipt.get('model_version_comparison')=='different'
            or receipt.get('model_match') is False or receipt.get('effort_match') is False
            or requested_effort is not None and receipt.get('reported_effort') not in (None,requested_effort)):
        return 'completed_mismatch'
    model_verified=(reported==model and receipt.get('requested_model')==model and
                    (receipt.get('model_version_comparison')=='exact' if provider=='gemini' else receipt.get('model_match') is True))
    effort_verified=requested_effort is None or (receipt.get('effort_attested') is True and receipt.get('reported_effort')==requested_effort
                                                and receipt.get('requested_effort')==requested_effort and receipt.get('effort_match') is True)
    coherent=(provider!='chatgpt' or (receipt.get('outcome')=='completed' and receipt.get('sse_coherent') is True))
    return 'done' if model_verified and effort_verified and coherent else 'completed_unverified'


class DeadlineReader(io.RawIOBase):
    """Bound time spent receiving a single request; not a provider timeout."""
    def __init__(self,raw,sock,deadline,clock=time.monotonic):
        super().__init__()
        self.raw,self.sock,self.deadline,self.clock=raw,sock,deadline,clock
    def readable(self):return True
    def readinto(self,buf):
        remaining=self.deadline-self.clock()
        if remaining<=0:raise TimeoutError('request read deadline')
        self.sock.settimeout(min(8,remaining))
        return self.raw.readinto(buf)
    def close(self):
        try:self.raw.close()
        finally:super().close()


def unique(pairs):
    value={}
    for key,item in pairs:
        require(key not in value);value[key]=item
    return value

class Handler(BaseHTTPRequestHandler):
    timeout=8
    server_version='FX'
    sys_version=''
    def setup(self):
        super().setup()
        self.rfile.close()
        self.rfile=io.BufferedReader(DeadlineReader(self.connection.makefile('rb',buffering=0),self.connection,time.monotonic()+self.timeout))
    def log_message(self,*args):pass
    def reply(self,status,data):
        self.connection.settimeout(self.timeout)
        raw=json.dumps(data,ensure_ascii=True,separators=(',',':')).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Content-Length',str(len(raw)))
        self.send_header('Cache-Control','no-store')
        self.send_header('Connection','close')
        self.end_headers()
        if self.command!='HEAD':self.wfile.write(raw)
        self.close_connection=True

    def serve(self):
        try:
            auth=self.headers.get_all('Authorization') or []
            expected=('Bearer '+self.server.token).encode()
            require(len(auth)==1 and hmac.compare_digest(auth[0].encode(),expected),401,'unauthorized')
            require(not self.headers.get_all('Origin'),403,'browser_origin_rejected')
            host=self.headers.get_all('Host') or []
            port=self.server.server_port
            require(len(host)==1 and host[0] in ('127.0.0.1:'+str(port),'localhost:'+str(port)),403,'invalid_local_host')
            require(not self.headers.get_all('Transfer-Encoding') and not self.headers.get_all('Content-Encoding'))
            require(len(self.path)<=2048 and self.path.startswith('/') and not self.path.startswith('//'))
            url=urlsplit(self.path);b=self.server.bridge
            if self.command=='GET' and url.path=='/v1/providers' and not url.query:out=b.providers()
            elif self.command=='GET' and url.path=='/v1/profiles' and not url.query:out=b.profiles()
            elif self.command=='GET' and url.path=='/v1/models':
                q=parse_qs(url.query,strict_parsing=True,max_num_fields=2)
                require(set(q)=={'provider','profile'} and all(len(v)==1 for v in q.values()))
                out=b.models(q['provider'][0],q['profile'][0])
            elif self.command=='POST' and url.path=='/v1/send' and not url.query:
                require(self.headers.get_content_type()=='application/json',415,'expected_json')
                lengths=self.headers.get_all('Content-Length') or []
                require(len(lengths)==1 and re.fullmatch(r'[0-9]{1,6}',lengths[0]))
                n=int(lengths[0]);require(0<n<=32768,413,'body_too_large')
                ids=self.headers.get_all('Idempotency-Key') or []
                require(len(ids)==1,400,'idempotency_key_required')
                raw=self.rfile.read(n);require(len(raw)==n)
                body=json.loads(raw.decode('utf-8'),object_pairs_hook=unique)
                out=b.send(ids[0],body)
            else:raise Failure(404,'unknown_endpoint')
            status=200
        except Failure as err:status,out=err.status,{'error':err.code}
        except (ValueError,TypeError,RecursionError):status,out=400,{'error':'invalid_request'}
        except (OSError,sqlite3.Error):status,out=503,{'error':'local_service_unavailable'}
        self.reply(status,out)
    do_GET=do_POST=do_HEAD=do_OPTIONS=do_PUT=do_DELETE=do_PATCH=do_TRACE=serve
    def __getattr__(self,name):
        if name.startswith('do_'):return self.serve
        raise AttributeError(name)

def secure_file(p):
    s=p.lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_mode & 0o077 or s.st_uid!=os.getuid() or s.st_nlink!=1:raise ValueError('insecure state file')

def main(argv=None):
    parser=argparse.ArgumentParser(description='Linux loopback bridge; DEMO unless both --allow-live and --route are given. HTTPS only through a private, authenticated owner proxy. Set upstream Host to 127.0.0.1:<port>.')
    parser.add_argument('--port',type=int,default=8790)
    parser.add_argument('--state',type=Path,default=Path.home()/'.agentdesk-mobile')
    parser.add_argument('--allow-live',action='store_true')
    parser.add_argument('--route',action='append',default=[],metavar='PROVIDER:PROFILE:MODEL:EFFORT')
    parser.add_argument('--profile-name',action='append',default=[],metavar='PROVIDER:PROFILE:DISPLAY_NAME', help='Optional local label for an explicitly routed profile (quote spaces).')
    a=parser.parse_args(argv);os.umask(0o077)
    if a.allow_live!=bool(a.route) or len(a.route)>64 or not 1<=a.port<=65535:parser.error('specify --allow-live and exact --route together; valid port required')
    try:
        routes=[parse_route(raw) for raw in a.route]
        names=parse_profile_names(a.profile_name,routes)
    except ValueError as exc: parser.error(str(exc))
    a.state.mkdir(mode=0o700,parents=True,exist_ok=True)
    s=a.state.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_mode&0o077 or s.st_uid!=os.getuid():parser.error('state directory must be owned by you and mode 0700')
    token=a.state/'pairing-token';receipt=a.state/'receipts.sqlite3'
    try:
        with token.open('x') as out:out.write(secrets.token_urlsafe(32)+'\n')
    except FileExistsError:pass
    secure_file(token)
    if os.path.lexists(receipt):secure_file(receipt)
    token_value=token.read_text(encoding='ascii').strip()
    if not re.fullmatch(r'[A-Za-z0-9_-]{43}',token_value):parser.error('invalid private pairing-token file')
    db=sqlite3.connect(receipt)
    try:
        with HTTPServer(('127.0.0.1',a.port),Handler) as http:
            http.token=token_value;http.bridge=Bridge(db,routes,names=names)
            print('FX '+http.bridge.mode+' on loopback port '+str(a.port)+'; pairing secret is in your private state directory.',flush=True)
            http.serve_forever()
    finally:db.close()

if __name__=='__main__':main()
