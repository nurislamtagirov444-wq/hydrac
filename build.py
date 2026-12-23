"""Offline reproducible packaging with an explicit source allowlist. No credentials or repository bundled."""
import stat,zipfile,hashlib
from pathlib import Path
root=Path(__file__).resolve().parent
modules=['__init__','__main__','queue','process','gitrepo','patches','providers','checks','fixtures','cli','account_auth','account_store','account_chat','fx_cli','gemini_account','google_profiles','mobile_bridge']
sources=['agentdesk/'+n+'.py' for n in modules]
out=root/'release';out.mkdir(exist_ok=True)
def put(z,path,data):
    inf=zipfile.ZipInfo(path,(2025,1,1,0,0,0));inf.external_attr=(stat.S_IFREG|0o644)<<16;inf.compress_type=zipfile.ZIP_DEFLATED;z.writestr(inf,data)
for name,files in [('agentdesk.pyz',sources),('agentdesk-source.zip',sources+['build.py','tests/test_agentdesk.py','tests/test_queue_v2.py','tests/test_provider_contract.py','tests/test_patch_recovery_v2.py','tests/test_git_v2.py','tests/test_process_v2.py','tests/test_distribution.py','tests/test_account_auth.py','tests/test_account_chat.py','tests/test_gemini_account.py','tests/test_mobile_bridge.py','README.md','ANDROID_FX.md','ACCOUNT_FX.md','requirements-fx.txt','TESTING.md','.github/workflows/ci.yml'])]:
    with zipfile.ZipFile(out/name,'w') as z:
        if name.endswith('.pyz'):put(z,'__main__.py',b'from agentdesk.cli import main\nraise SystemExit(main())\n')
        for f in files:put(z,f,(root/f).read_bytes())
    print(name,(out/name).stat().st_size,hashlib.sha256((out/name).read_bytes()).hexdigest())
