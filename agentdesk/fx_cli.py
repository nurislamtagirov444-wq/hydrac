"""FX: machine-readable Linux account commands, explicit sends only."""
import argparse, json, os, sys
from .account_store import Store, StoreError
from .account_auth import AuthError, connect, obtain_session, disconnect, authorize
from .account_chat import AccountChat, ChatError

class Parser(argparse.ArgumentParser):
    def error(self,message):raise ValueError(message)
def fx_main(argv=None):
    p=Parser(prog='agentdesk fx',description='Local ChatGPT account connector; no API keys')
    sub=p.add_subparsers(dest='op',required=True)
    for op in ('profiles','login','models','send','logout'):
        s=sub.add_parser(op);s.add_argument('--provider',default='chatgpt',choices=['chatgpt'])
        if op!='profiles':s.add_argument('--profile',required=True)
        if op=='send':
            s.add_argument('--model',required=True);s.add_argument('--effort',default='default')
            s.add_argument('--allow-live',action='store_true');s.add_argument('--max-turns',type=int,default=0)
    try:
        a=p.parse_args(argv);os.umask(0o077)
        if a.op=='send':
            if not (a.allow_live and a.max_turns==1):raise ValueError('explicit --allow-live --max-turns 1 required; plan usage may consume quota/credits')
            prompt=sys.stdin.read(65537)
            if not prompt.strip() or len(prompt.encode('utf-8'))>65536:raise ValueError('provide bounded message on stdin')
        with Store() as st:
            if a.op=='profiles':out={'provider':'chatgpt','profiles':st.profiles()}
            else:
                with st.lock(a.profile):
                    if a.op=='login':
                        try:import jwt,cryptography
                        except ImportError:raise AuthError('Install PyJWT[crypto] before account login') from None
                        print('Continue with ChatGPT in your system browser. Authorize the selected account and plan usage. Never share passwords or codes.',file=sys.stderr)
                        out=connect(st,a.profile)
                    elif a.op=='logout':out=disconnect(st,a.profile)
                    else:
                        ses=obtain_session(st,a.profile);api=AccountChat(ses['access_token'],ses['scopes'])
                        if a.op=='models':out={'provider':'chatgpt','profile':a.profile,'models':api.models(),'actual_inference_verified':False}
                        else:
                            effort=None if a.effort=='default' else a.effort
                            out=api.chat(a.model,effort,[{'role':'user','content':prompt}],approve_usage=True)
                            out.update(provider='chatgpt',profile=a.profile)
        print(json.dumps(out,ensure_ascii=True));return 0
    except (ValueError,OSError,KeyError,TypeError,RuntimeError) as e:
        note=str(e) if isinstance(e,(AuthError,StoreError,ChatError)) or type(e) is ValueError else type(e).__name__
        print(json.dumps({'error':note[:350]},ensure_ascii=True));return 2

if __name__=='__main__':raise SystemExit(fx_main())
