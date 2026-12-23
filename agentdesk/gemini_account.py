"""Direct Google Gemini Developer API with explicit user OAuth project (not web plan)."""
import re
API = 'https://generativelanguage.googleapis.com/v1beta/models'
BILL = 'https://cloudbilling.googleapis.com/v1/projects/'
P = re.compile(r'[a-z][a-z0-9-]{4,28}[a-z0-9]\Z', re.ASCII)
M = re.compile(r'[a-z0-9][a-z0-9.-]{0,119}\Z', re.ASCII)
BASE = ('low','medium','high')
LEVELS = {
    'gemini-4-carbon': BASE, 'gemini-3.8-flash': BASE, 'gemini-3.1-pro-preview': BASE,
    'gemini-4-neon': (*BASE,'xhigh'), 'gemini-4-hydrogen': (*BASE,'xhigh'),
    'gemini-helium': ('minimal',*BASE,'xhigh'),
    'gemini-3.6-flash': ('minimal',*BASE), 'gemini-3.5-flash-lite': ('minimal',*BASE),
    'gemini-3.1-flash-lite': ('minimal',*BASE), 'gemini-3-flash-preview': ('minimal',*BASE),
    'gemini-3-pro-preview': ('low','high'),
}
# Model capabilities are not free-tier entitlements. In the 2026-12-23 pricing
# table, Neon has no free-tier text input/output. Never send on this backend.
NO_FREE_TEXT = frozenset({'gemini-4-neon'})

def _generation_config(effort):
    cfg = {'maxOutputTokens': 4096}
    if effort is not None:
        cfg['thinkingConfig'] = {'thinkingLevel': effort.upper(), 'includeThoughts': False}
    return cfg

class GeminiError(ValueError): pass
def require(ok, msg):
    if not ok: raise GeminiError(msg)
def validproj(p):
    require(isinstance(p,str) and P.fullmatch(p), 'Invalid Google project ID')
    return p

class GoogleUserBackend:
    def __init__(self, project, request):
        self.project, self._req = validproj(project), request
    def _billing(self):
        p = self.project
        d = self._req('GET', BILL+p+'/billingInfo')
        require(isinstance(d,dict) and d.get('projectId')==p and d.get('name')=='projects/'+p+'/billingInfo' and d.get('billingEnabled') is False and d.get('billingAccountName','')=='', 'No confirmation that selected project is unlinked and billing is disabled')
    def catalog(self):
        self._billing()
        found, seen, token = {}, set(), ''
        for _ in range(32):
            args={'pageSize':100}
            if token:args['pageToken']=token
            page=self._req('GET',API,params=args)
            require(isinstance(page,dict) and isinstance(page.get('models'),list),'Invalid Google model catalog')
            for row in page['models']:
                require(isinstance(row,dict),'Invalid catalog row')
                name=row.get('name');methods=row.get('supportedGenerationMethods',[])
                require(isinstance(name,str) and isinstance(methods,list),'Invalid catalog metadata')
                mid=name.removeprefix('models/')
                if name=='models/'+mid and M.fullmatch(mid) and 'generateContent' in methods and mid in LEVELS and mid not in NO_FREE_TEXT:
                    found[mid]=LEVELS[mid]
            token=page.get('nextPageToken','')
            require(isinstance(token,str) and len(token)<=8192 and token not in seen,'Invalid catalog continuation')
            if not token:return dict(sorted(found.items()))
            seen.add(token)
        raise GeminiError('Catalog exceeds pagination limit')
    def send(self, model, effort, prompt, *, confirmed=False, require_exact_version=False):
        require(confirmed is True,'Explicit send required')
        require(isinstance(model,str) and model in LEVELS and (effort is None or effort in LEVELS[model]), 'Unsupported exact model or thinking level')
        require(type(require_exact_version) is bool, 'Invalid model version policy')
        require(model not in NO_FREE_TEXT, 'Gemini Neon has no free Developer API text tier; no request sent')
        require(isinstance(prompt,str) and prompt.strip() and len(prompt.encode('utf-8'))<=65536,'Invalid prompt')
        meta=self._req('GET', API+'/'+model)
        require(isinstance(meta,dict) and meta.get('name')=='models/'+model and isinstance(meta.get('supportedGenerationMethods'),list) and 'generateContent' in meta['supportedGenerationMethods'],'Exact model unavailable for generateContent')
        body={'contents':[{'role':'user','parts':[{'text':prompt}]}], 'generationConfig':_generation_config(effort)}
        self._billing()
        d=self._req('POST',API+'/'+model+':generateContent',json=body)
        require(isinstance(d,dict), 'Invalid generation response; do not resend')
        rows=d.get('candidates');require(isinstance(rows,list) and len(rows)==1 and isinstance(rows[0],dict) and rows[0].get('finishReason')=='STOP','No complete text answer; do not resend')
        content=rows[0].get('content');parts=content.get('parts') if isinstance(content,dict) else None
        require(isinstance(parts,list),'Missing text answer; do not resend')
        out=''.join(v['text'] for v in parts if isinstance(v,dict) and not v.get('thought',False) and isinstance(v.get('text'),str))
        require(out.strip(),'Empty final text; do not resend')
        version = d.get('modelVersion')
        require(version is None or isinstance(version,str), 'Malformed model version; do not resend')
        # Treat unknown aliases/revisions as non-matches; never use a substring,
        # a prompt echo, request body, or token count to verify the response.
        comparison = 'missing' if not version else ('exact' if version == model else 'different')
        if require_exact_version:
            require(comparison == 'exact', 'Provider modelVersion missing or not an exact match; do not resend')
        return {'text': out, 'requested_model': model, 'reported_model_version': version,
                'model_version_comparison': comparison,
                'verification_policy': 'exact_reported_model' if require_exact_version else 'configuration_only',
                'requested_effort': effort, 'effort_attested': False}

import json as jsonlib
import os, stat
from pathlib import Path

def _user_adc(path, project, expected_client_id):
    from google.oauth2.credentials import Credentials
    p=Path(path); root=Path.home()/'.agentdesk-google'
    require(p.is_absolute() and p.parent.parent==root and p.name=='application_default_credentials.json' and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,47}',p.parent.name), 'Select an explicit app-specific ADC profile')
    require(p.resolve(strict=True)==p,'Symlinked ADC paths not allowed')
    for directory in (root,p.parent):
        s=directory.stat(); require(s.st_uid==os.getuid() and stat.S_ISDIR(s.st_mode) and not (s.st_mode&0o077),'Private ADC directories required')
    fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    try:
        s=os.fstat(fd); require(stat.S_ISREG(s.st_mode) and s.st_uid==os.getuid() and s.st_nlink==1 and not (s.st_mode&0o077) and 0<s.st_size<=131072,'Private regular ADC file required')
        try: cred=Credentials.from_authorized_user_file('/proc/self/fd/'+str(fd))
        except Exception: raise GeminiError('ADC is not a valid authorized-user credential') from None
    finally:os.close(fd)
    require(type(cred) is Credentials and isinstance(expected_client_id,str) and re.fullmatch(r'[0-9]+-[a-zA-Z0-9_-]+\.apps\.googleusercontent\.com',expected_client_id) and cred.client_id==expected_client_id and cred.universe_domain=='googleapis.com' and cred.quota_project_id in (None,project), 'Unexpected credential, client or quota project')
    return cred.with_quota_project(project)

def open_google_backend(project, adc_path, expected_client_id):
    import requests
    from google.auth.transport.requests import Request
    p=validproj(project)
    try: cred=_user_adc(adc_path,p,expected_client_id)
    except (OSError,ValueError): raise GeminiError('Cannot open dedicated ADC profile') from None
    class Direct(requests.Session):
        def __init__(self):
            super().__init__();self.trust_env=False
        def request(self,*a,**kw):
            kw['allow_redirects']=False
            return super().request(*a,**kw)
    def request(method,url,*,params=None,json=None):
        u=API+'/'; tail=url[len(u):] if url.startswith(u) else ''
        require((method=='GET' and (url==BILL+p+'/billingInfo' or url==API or tail in LEVELS)) or (method=='POST' and tail.endswith(':generateContent') and tail[:-len(':generateContent')] in LEVELS),'Invalid Google operation')
        try:
            with Direct() as s:
                authreq=Request(session=s); used=False
                def once(url,method='GET',**kw):
                    nonlocal used
                    require(not used and url=='https://oauth2.googleapis.com/token' and method=='POST','Unsupported authentication request or retry')
                    used=True;kw['timeout']=15;return authreq(url=url,method=method,**kw)
                headers={'Accept':'application/json'}
                cred.before_request(once,method,url,headers)
                require(headers.get('x-goog-user-project')==p,'Quota project not bound')
                with s.request(method,url,params=params,json=json,headers=headers,timeout=(8,90),stream=True) as resp:
                    require(resp.status_code==200,'Google HTTP '+str(resp.status_code)+'; no retry')
                    data=bytearray()
                    for block in resp.iter_content(16384):
                        require(len(data)+len(block)<=2*1024*1024,'Response exceeds limit; no retry'); data.extend(block)
                    return jsonlib.loads(data)
        except GeminiError:raise
        except Exception:
            raise GeminiError('Google call not confirmed; no retry' if method=='POST' else 'Google authentication or verification failed') from None
    return GoogleUserBackend(p,request)
