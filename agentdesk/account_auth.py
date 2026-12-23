"""Official local OAuth client registration; no existing browser/CLI secrets are read."""
import base64, hashlib, re, secrets, time, webbrowser, json, ssl, http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

ISS='https://auth.openai.com'
AUTHORIZE=ISS+'/api/accounts/authorize'
TOKEN_PATH='/api/accounts/oauth/token'
JWKS=ISS+'/.well-known/jwks.json'
RESOURCE='https://api.openai.com/v1'
DYN='dynamic_agent_client'
SCOPE='openid profile email offline_access resource.invoke chatgpt.tokens.use.direct'
APP='AgentDesk'

class AuthError(ValueError): pass
def require(ok,msg):
    if not ok: raise AuthError(msg)
def same(a,b):
    return isinstance(a,str) and isinstance(b,str) and secrets.compare_digest(a.encode(),b.encode())
def challenge(verifier):
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode('ascii')).digest()).rstrip(b'=').decode('ascii')
def issued(cid):
    return isinstance(cid,str) and cid!=DYN and re.fullmatch(r'[A-Za-z0-9._~-]{1,256}',cid) is not None
def callback_result(query,state,existing):
    try:q=parse_qs(query,strict_parsing=True,keep_blank_values=True,max_num_fields=16)
    except ValueError:raise AuthError('invalid callback') from None
    require(all(len(v)==1 for v in q.values()),'ambiguous callback')
    q={k:v[0] for k,v in q.items()};require(same(q.get('state'),state),'unrelated callback')
    if 'error' in q:raise AuthError('authorization declined or failed')
    cid=q.get('client_id',existing)
    require(issued(cid) and (not existing or same(cid,existing)),'invalid registration identity')
    code=q.get('code');require(isinstance(code,str) and 0<len(code)<=4096,'invalid authorization code')
    return cid,code

def verify_id(raw,client,nonce,expected_sub=None,keys=None):
    require(isinstance(raw,str) and 1<=len(raw)<=32768,'invalid ID token')
    try:import jwt
    except ImportError:raise AuthError('Install PyJWT[crypto] before account login') from None
    try:
        k=(keys or jwt.PyJWKClient(JWKS,timeout=10)).get_signing_key_from_jwt(raw).key
        claims=['iss','aud','exp','iat','sub']+(['nonce'] if nonce is not None else [])
        c=jwt.decode(raw,k,algorithms=['RS256'],issuer=ISS,audience=client,options={'require':claims})
    except (jwt.PyJWTError,ValueError,TypeError,OSError):
        raise AuthError('ID token verification failed') from None
    require(c['iss']==ISS and (nonce is None or same(c['nonce'],nonce)) and isinstance(c['sub'],str) and c['sub'].strip(),'identity mismatch')
    if 'azp' in c or (isinstance(c['aud'],list) and len(c['aud'])>1):
        require(same(c.get('azp'),client),'wrong authorized party')
    if expected_sub is not None:require(same(c['sub'],expected_sub),'different account; original profile unchanged')
    return c['sub']

def auth_http(path,form=None,allow_empty=False):
    require(path.startswith('/') and not path.startswith('//'),'invalid auth route')
    conn=http.client.HTTPSConnection('auth.openai.com',timeout=15,context=ssl.create_default_context())
    try:
        headers={'Accept':'application/json'}
        if form is not None:headers['Content-Type']='application/x-www-form-urlencoded'
        conn.request('GET' if form is None else 'POST',path,body=None if form is None else urlencode(form),headers=headers)
        r=conn.getresponse();require(r.status==200,'OpenAI authorization HTTP '+str(r.status)+'; no automatic retry')
        raw=r.read(65537);require(len(raw)<=65536,'oversized authorization response')
        if allow_empty and not raw:return {}
        result=json.loads(raw);require(isinstance(result,dict),'invalid authorization response');return result
    except AuthError:raise
    except (OSError,http.client.HTTPException,ValueError,UnicodeError,RecursionError):raise AuthError('authorization failed; no automatic retry') from None
    finally:conn.close()

def token_exchange(form): return auth_http(TOKEN_PATH,form)

class Loopback(HTTPServer):
    def get_request(self):
        sock,peer=super().get_request();sock.settimeout(2);return sock,peer
    def handle_error(self,*_):pass

def authorize(host,existing,open_browser=webbrowser.open):
    state=secrets.token_urlsafe(32);nonce=secrets.token_urlsafe(32);verifier=secrets.token_urlsafe(64);out=[]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*_):pass
        def reply(self,status):
            self.send_response(status);self.send_header('Cache-Control','no-store');self.send_header('Referrer-Policy','no-referrer')
            body=b'AgentDesk authorization received. Return to your terminal.' if status==200 else b'Authorization not accepted.'
            self.send_header('Content-Type','text/plain; charset=utf-8');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
        def do_GET(self):
            if len(self.path)>8192 or self.headers.get('Host')!=endpoint:return self.reply(400)
            u=urlsplit(self.path)
            if u.scheme or u.netloc or u.path!='/auth/callback' or u.fragment:return self.reply(404)
            try:q=parse_qs(u.query,max_num_fields=16,strict_parsing=True,keep_blank_values=True)
            except ValueError:return self.reply(400)
            if len(q.get('state',[]))!=1 or not same(q['state'][0],state):return self.reply(400)
            try:result=callback_result(u.query,state,existing)
            except (TypeError,ValueError):out.append(None);return self.reply(400)
            out.append(result);self.reply(200)
    with Loopback(('127.0.0.1',0),Handler) as server:
        endpoint='127.0.0.1:'+str(server.server_port);redirect='http://'+endpoint+'/auth/callback'
        args={'client_id':existing or DYN,'ext_agent_host_id':host,'redirect_uri':redirect,'scope':SCOPE,'resource':RESOURCE,'response_type':'code','state':state,'nonce':nonce,'code_challenge':challenge(verifier),'code_challenge_method':'S256'}
        if not existing:args['agent_name_hint']=APP
        require(open_browser(AUTHORIZE+'?'+urlencode(args)),'no system browser; sign-in not started')
        deadline=time.monotonic()+180;server.timeout=.3
        while not out and time.monotonic()<deadline:server.handle_request()
    require(out and out[0],'sign-in expired, declined or failed')
    cid,code=out[0];return cid,code,verifier,redirect,nonce

def connect(store,alias):
    old=store.registration(alias);existing,prior=(old if old else (None,None))
    cid,code,v,redirect,nonce=authorize(store.host,existing)
    store.remember_registration(alias,cid)
    t=token_exchange({'grant_type':'authorization_code','client_id':cid,'code':code,'code_verifier':v,'redirect_uri':redirect,'resource':RESOURCE})
    sub=verify_id(t.get('id_token'),cid,nonce,prior)
    typ=t.get('token_type');require(isinstance(typ,str) and typ.casefold()=='bearer' and isinstance(t.get('scope'),str),'invalid token response')
    scopes=sorted(set(t['scope'].split()));exp=t.get('expires_in')
    require(type(exp) is int and exp>0 and isinstance(t.get('access_token'),str) and t['access_token'],'missing token/expiry')
    if 'offline_access' in scopes:require(isinstance(t.get('refresh_token'),str) and t['refresh_token'],'missing refresh token')
    rec=dict(iss=ISS,sub=sub,client_id=cid,refresh_pending=False,id_token=t['id_token'],access_token=t['access_token'],refresh_token=t.get('refresh_token'),scopes=scopes,expires_at=int(time.time())+exp)
    store.save(alias,cid,sub,rec)
    return {'profile':alias,'connected':True,'plan_usage':{'resource.invoke','chatgpt.tokens.use.direct'}<=set(scopes)}

def obtain_session(store,alias):
    rec=store.read_session(alias)
    require(not rec.get('refresh_pending'),'refresh outcome unknown; reconnect selected profile')
    require({'resource.invoke','chatgpt.tokens.use.direct'}<=set(rec['scopes']),'plan permission not granted')
    if rec['expires_at']>time.time()+30:return rec
    require(isinstance(rec.get('refresh_token'),str) and rec['refresh_token'],'session expired; sign in again')
    store.save(alias,rec['client_id'],rec['sub'],dict(rec,refresh_pending=True))
    t=token_exchange({'grant_type':'refresh_token','client_id':rec['client_id'],'refresh_token':rec['refresh_token'],'resource':RESOURCE})
    expires=t.get('expires_in');typ=t.get('token_type')
    require(type(expires) is int and expires>0 and isinstance(typ,str) and typ.casefold()=='bearer','refresh response missing expiry/type')
    require(isinstance(t.get('access_token'),str) and t['access_token'],'refresh response missing access token')
    new=dict(rec,refresh_pending=False,access_token=t['access_token'],expires_at=int(time.time())+expires)
    if 'scope' in t:
        require(isinstance(t['scope'],str),'invalid refreshed scopes');new['scopes']=sorted(set(t['scope'].split()))
    if 'refresh_token' in t:
        require(isinstance(t['refresh_token'],str) and t['refresh_token'],'invalid replacement refresh token');new['refresh_token']=t['refresh_token']
    if 'id_token' in t:
        verify_id(t['id_token'],rec['client_id'],None,rec['sub']);new['id_token']=t['id_token']
    store.save(alias,rec['client_id'],rec['sub'],new)
    require({'resource.invoke','chatgpt.tokens.use.direct'}<=set(new['scopes']),'plan permission not granted')
    return new

def disconnect(store,alias):
    remote=False
    try:
        rec=store.read_session(alias)
        if rec.get('refresh_token'):
            conf=auth_http('/.well-known/openid-configuration');u=urlsplit(conf.get('revocation_endpoint',''))
            require(u.scheme=='https' and u.netloc=='auth.openai.com' and not u.query and not u.fragment,'invalid revocation endpoint')
            auth_http(u.path,{'token':rec['refresh_token'],'token_type_hint':'refresh_token','client_id':rec['client_id']},allow_empty=True);remote=True
    except (ValueError,OSError,KeyError,TypeError):pass
    finally:store.sign_out(alias)
    return {'profile':alias,'local_credentials_cleared':True,'remote_revocation_confirmed':remote}
