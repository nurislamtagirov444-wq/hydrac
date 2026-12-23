"""FX: machine-readable Linux account commands, explicit sends only."""
import argparse, json, os, sys
from .account_store import Store, StoreError
from .account_auth import AuthError, connect, obtain_session, disconnect
from .account_chat import AccountChat, ChatError
from .gemini_account import GeminiError
from .google_profiles import GoogleProfiles

class Parser(argparse.ArgumentParser):
    def error(self,message):raise ValueError(message)
def fx_main(argv=None):
    p=Parser(prog='agentdesk fx',description='FX: official local account connectors for ChatGPT and Gemini; no API keys')
    sub=p.add_subparsers(dest='op',required=True)
    for op in ('providers','profiles','login','models','send','logout'):
        s=sub.add_parser(op);s.add_argument('--provider',default='chatgpt',choices=['chatgpt','gemini'])
        if op not in ('providers','profiles'):s.add_argument('--profile',required=True)
        if op=='login':
            s.add_argument('--project');s.add_argument('--client-id-file');s.add_argument('--no-browser',action='store_true')
        if op=='send':
            s.add_argument('--model',required=True);s.add_argument('--effort',default='default')
            s.add_argument('--require-exact-version',action='store_true',help='Gemini: reject answer unless Google reports exactly the requested model ID (does not verify applied thinking)')
            s.add_argument('--allow-live',action='store_true');s.add_argument('--max-turns',type=int,default=0)
    try:
        a=p.parse_args(argv);os.umask(0o077)
        if a.op=='send':
            if not (a.allow_live and a.max_turns==1):raise ValueError('explicit --allow-live --max-turns 1 required; plan usage may consume quota/credits')
            if a.require_exact_version and a.provider!='gemini':raise ValueError('--require-exact-version applies only to Gemini')
            prompt=sys.stdin.read(65537)
            if not prompt.strip() or len(prompt.encode('utf-8'))>65536:raise ValueError('provide bounded message on stdin')
        if a.op=='providers':
            out={'providers':[{'id':'chatgpt','auth':'official local ChatGPT account OAuth','quota':'ChatGPT plan','requires_api_key':False},{'id':'gemini','auth':'Google authorized user project OAuth','quota':'dedicated unbilled Cloud project, free eligibility not guaranteed','requires_api_key':False,'consumer_plan':False}],'commands':['profiles','login','models','send','logout'],'send_requires':['--allow-live','--max-turns 1'],'prompt':'stdin','output':'JSON'}
            print(json.dumps(out,ensure_ascii=True));return 0
        if a.provider=='gemini':
            if a.op=='login' and (not a.project or not a.client_id_file):raise GeminiError('Google OAuth login requires --project and --client-id-file (Desktop OAuth app, not API key)')
            profiles=GoogleProfiles()
            if a.op=='profiles':out={'provider':'gemini','profiles':profiles.profiles()}
            else:
                with profiles.lock(a.profile,create=a.op=='login') as folder:
                    if a.op=='login':
                        if not a.project or not a.client_id_file:raise GeminiError('Google OAuth login requires --project and --client-id-file (Desktop OAuth app, not API key)')
                        out=profiles.connect(folder,a.project,a.client_id_file,a.no_browser)
                    elif a.op=='logout':out=profiles.logout(folder)
                    else:
                        api=profiles.backend(folder)
                        if a.op=='models':out={'provider':'gemini','profile':a.profile,'models':api.catalog(),'actual_inference_verified':False}
                        else:
                            out=api.send(a.model,None if a.effort=='default' else a.effort,prompt,confirmed=True,**({'require_exact_version':True} if a.require_exact_version else {}));out.update(provider='gemini',profile=a.profile)
            print(json.dumps(out,ensure_ascii=True));return 0
        if a.op=='login' and (a.project or a.client_id_file or a.no_browser):raise ValueError('These login options apply only to Gemini')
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
    except (ValueError,OSError,KeyError,TypeError,RuntimeError,ImportError) as e:
        note=str(e) if isinstance(e,(AuthError,StoreError,ChatError,GeminiError)) or type(e) is ValueError else type(e).__name__
        print(json.dumps({'error':note[:350]},ensure_ascii=True));return 2

if __name__=='__main__':raise SystemExit(fx_main())
