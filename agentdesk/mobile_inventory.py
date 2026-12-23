"""Local FX profile inventory. No network, locks, writes, discovery or account identifiers."""
import contextlib
import json
import os
import re
import stat
import time
from pathlib import Path


@contextlib.contextmanager
def private_dir(name,parent=None):
    fd=os.open(name,os.O_DIRECTORY|os.O_NOFOLLOW|os.O_RDONLY,dir_fd=parent)
    try:
        s=os.fstat(fd)
        if s.st_uid!=os.getuid() or s.st_mode&0o077: raise ValueError('unsafe directory')
        yield fd
    finally: os.close(fd)


def record(directory,name):
    fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory)
    with os.fdopen(fd,'rb') as f:
        s=os.fstat(f.fileno())
        if not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid() or s.st_mode&0o077 or s.st_nlink!=1 or not 0<s.st_size<=131072: raise ValueError('unsafe record')
        raw=f.read(131073)
    if len(raw)>131072: raise ValueError('oversize')
    d=json.loads(raw)
    if type(d) is not dict: raise ValueError('bad record')
    return d


def present(v):
    return isinstance(v,str) and bool(v.strip())


def profile_status(provider,alias,home=None):
    """Returns a coarse enum only. Cached material can be expired/revoked remotely."""
    if not isinstance(alias,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,47}',alias):return 'local_state_unusable'
    home=Path.home() if home is None else Path(home)
    try:
        if provider=='chatgpt':
            with private_dir(home/'.agentdesk-siwc-cli') as root:
                rec=record(root,alias+'.profile.json')
            s=rec['session']
            if s is None:return 'not_connected'
            ready=(isinstance(s,dict) and present(rec.get('client_id')) and present(rec.get('sub')) and s.get('client_id')==rec['client_id'] and s.get('sub')==rec['sub'] and s.get('iss')=='https://auth.openai.com' and s.get('refresh_pending') is False and isinstance(s.get('scopes'),list) and {'resource.invoke','chatgpt.tokens.use.direct'}<=set(s['scopes']) and type(s.get('expires_at')) in (int,float) and ((s['expires_at']>time.time()+30 and present(s.get('access_token'))) or present(s.get('refresh_token'))))
        elif provider=='gemini':
            with private_dir(home/'.agentdesk-google') as root, private_dir(alias,root) as d:
                meta=record(d,'fx-profile.json'); adc=record(d,'application_default_credentials.json')
            client=meta.get('client_id');project=meta.get('project')
            ready=(present(client) and re.fullmatch(r'[0-9]+-[A-Za-z0-9_-]+\.apps\.googleusercontent\.com',client) and present(project) and re.fullmatch(r'[a-z][a-z0-9-]{4,28}[a-z0-9]',project) and adc.get('type')=='authorized_user' and adc.get('client_id')==client and present(adc.get('refresh_token')) and present(adc.get('client_secret')) and adc.get('universe_domain','googleapis.com')=='googleapis.com' and adc.get('token_uri','https://oauth2.googleapis.com/token')=='https://oauth2.googleapis.com/token' and adc.get('quota_project_id') in (None,project))
        else:return 'local_state_unusable'
        return 'local_authorization_present' if ready else 'local_state_unusable'
    except FileNotFoundError:return 'not_connected'
    except (OSError,ValueError,TypeError,KeyError,RecursionError):return 'local_state_unusable'
