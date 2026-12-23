import json
import http.client
import threading
from http.server import HTTPServer
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from agentdesk.mobile_bridge import Bridge, Handler, parse_route, parse_profile_names
from agentdesk.mobile_inventory import profile_status


class Inventory(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup); self.h=Path(temp.name)
        self.db=sqlite3.connect(':memory:'); self.addCleanup(self.db.close)

    def write(self,path,value):
        path.write_text(json.dumps(value)); path.chmod(0o600)

    def test_chatgpt_sign_out_refresh_pending_and_missing(self):
        p=self.h/'.agentdesk-siwc-cli'; p.mkdir(mode=0o700)
        f=p/'work.profile.json';rec={'client_id':'local-client','sub':'private-id','session':None}
        self.assertEqual(profile_status('chatgpt','unknown',self.h),'not_connected')
        self.write(f,rec);self.assertEqual(profile_status('chatgpt','work',self.h),'not_connected')
        s={'client_id':'local-client','sub':'private-id','iss':'https://auth.openai.com','refresh_pending':False,'scopes':['resource.invoke','chatgpt.tokens.use.direct'],'expires_at':1,'refresh_token':'not-a-real-credential'};rec['session']=s
        self.write(f,rec);self.assertEqual(profile_status('chatgpt','work',self.h),'local_authorization_present')
        s['refresh_pending']=True;self.write(f,rec);self.assertEqual(profile_status('chatgpt','work',self.h),'local_state_unusable')
        f.chmod(0o644);self.assertEqual(profile_status('chatgpt','work',self.h),'local_state_unusable')
        self.assertEqual(profile_status('chatgpt','../work',self.h),'local_state_unusable')

    def test_google_metadata_is_not_login_and_handles_symlinks(self):
        root=self.h/'.agentdesk-google';root.mkdir(mode=0o700);p=root/'personal';p.mkdir(mode=0o700)
        meta={'project':'my-test-proj','client_id':'123-fake.apps.googleusercontent.com'}
        self.write(p/'fx-profile.json',meta)
        self.assertEqual(profile_status('gemini','personal',self.h),'not_connected')
        f=p/'application_default_credentials.json';adc={'type':'authorized_user','client_id':meta['client_id'],'refresh_token':'fake','client_secret':'fake2'};self.write(f,adc)
        self.assertEqual(profile_status('gemini','personal',self.h),'local_authorization_present')
        adc['client_id']='different';self.write(f,adc);self.assertEqual(profile_status('gemini','personal',self.h),'local_state_unusable')
        f.unlink();f.symlink_to(p/'fx-profile.json');self.assertEqual(profile_status('gemini','personal',self.h),'local_state_unusable')

    def test_only_allowlisted_routes_without_live_verification(self):
        routes=[('chatgpt','my-alias','owner-model','high')]
        names=parse_profile_names(['chatgpt:my-alias:Мой рабочий профиль'],routes)
        b=Bridge(self.db,routes,names=names)
        with patch('agentdesk.mobile_bridge.profile_status',return_value='local_authorization_present') as fn:
            rows=b.profiles()['profiles'];fn.assert_called_once_with('chatgpt','my-alias')
        self.assertEqual(rows,[{'provider':'chatgpt','profile':'my-alias','display_name':'Мой рабочий профиль','connected':True,'status':'local_authorization_present','verified_live':False,'models':[{'id':'owner-model','efforts':['high']}]}])
        with patch('agentdesk.mobile_bridge.profile_status',side_effect=AssertionError('demo read live storage')):
            self.assertTrue(all(x['display_name']==x['profile'] and x['status']=='demo' and not x['connected'] for x in Bridge(self.db).profiles()['profiles']))

    def test_routes_stay_addressable_on_android(self):
        self.assertEqual(parse_route('chatgpt:work:team/alias:model:high'),('chatgpt','work','team/alias:model','high'))
        for x in ('chatgpt:a.b:model:default','chatgpt:'+'a'*49+':m:high','chatgpt:ok:m:arbitrary','chatgpt:ok:--cmd:low','unknown:ok:m:default','gemini:pr:unknown-model:high'):
            with self.subTest(x=x),self.assertRaises(ValueError):parse_route(x)

    def test_labels_only_for_unique_allowed_paths(self):
        routes=[('chatgpt','main','m','default')]
        for names in (['chatgpt:other:A'],['chatgpt:main:a']*2,['chatgpt:main:'+'a'*81],['chatgpt:main: '],['chatgpt:main:a\nb'],['chatgpt:main:a\u202eb'],['bad']):
            with self.subTest(names=names),self.assertRaises(ValueError):parse_profile_names(names,routes)
        self.assertEqual(parse_profile_names(['chatgpt:main:Личный: 1'],routes),{('chatgpt','main'):'Личный: 1'})

    def test_inventory_requires_bearer_and_returns_no_credentials(self):
        bridge=Bridge(self.db,[('chatgpt','main','m','default')])
        with HTTPServer(('127.0.0.1',0),Handler) as server:
            server.token='t'*43;server.bridge=bridge
            worker=threading.Thread(target=server.serve_forever,args=(0.02,),daemon=True);worker.start()
            try:
                def get(headers):
                    conn=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=3)
                    try:
                        conn.request('GET','/v1/profiles',headers=headers)
                        response=conn.getresponse();return response.status,json.loads(response.read())
                    finally:conn.close()
                with patch('agentdesk.mobile_bridge.profile_status',return_value='not_connected') as check:
                    self.assertEqual(get({}), (401,{'error':'unauthorized'}))
                    check.assert_not_called()
                    code,result=get({'Authorization':'Bearer '+server.token});self.assertEqual(code,200)
                    self.assertEqual(set(result['profiles'][0]),{'provider','profile','display_name','connected','status','verified_live','models'})
                    self.assertIs(result['profiles'][0]['verified_live'],False)
                    check.assert_called_once_with('chatgpt','main')
            finally:
                server.shutdown();worker.join(3)
