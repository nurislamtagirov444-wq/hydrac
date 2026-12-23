import os, stat, tempfile, time, unittest
from pathlib import Path
from unittest.mock import patch
from agentdesk.account_auth import AuthError, callback_result, challenge, connect
from agentdesk.account_store import Store, StoreError

class AccountAuth(unittest.TestCase):
    def test_pkce_known_vector(self):
        self.assertEqual(challenge('dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk'), 'E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM')
    def test_callback_requires_correct_state_unique_fields_and_issued_client(self):
        self.assertEqual(callback_result('state=ok&code=c&client_id=oaiapp_A','ok',None),('oaiapp_A','c'))
        for q in ['state=no&code=c&client_id=oaiapp_A','state=ok&code=c','state=ok&code=c&client_id=dynamic_agent_client','state=ok&code=c&code=d&client_id=oaiapp_A','state=ok&error=access_denied']:
            with self.subTest(q=q), self.assertRaises((AuthError,ValueError)):
                callback_result(q,'ok',None)
        with self.assertRaises(AuthError): callback_result('state=ok&code=c&client_id=oaiapp_B','ok','oaiapp_A')
    def test_wrong_identity_leaves_profile_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'state'
            with Store(root) as st:
                old={'iss':'https://auth.openai.com','sub':'one','client_id':'oaiapp_A','id_token':'id1','access_token':'fixture-secret-a','refresh_token':'r1','scopes':['resource.invoke','chatgpt.tokens.use.direct'],'expires_at':int(time.time())+600}
                st.save('work','oaiapp_A','one',old)
                with patch('agentdesk.account_auth.authorize',return_value=('oaiapp_A','code','v','http://127.0.0.1:1234/auth/callback','nonce')),patch('agentdesk.account_auth.token_exchange',return_value={'id_token':'id2'}),patch('agentdesk.account_auth.verify_id',side_effect=AuthError('wrong account')):
                    with self.assertRaises(AuthError):connect(st,'work')
                self.assertEqual(st.read_usable('work')['access_token'],'fixture-secret-a')
    def test_store_isolation_private_permissions_and_no_secret_in_list(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'state'
            with Store(root) as st:
                for alias,cid,sub,token in [('one','oaiapp_A','a','fixture-secret-a'),('two','oaiapp_B','b','fixture-secret-b')]:
                    st.save(alias,cid,sub,{'iss':'https://auth.openai.com','sub':sub,'client_id':cid,'access_token':token,'scopes':['resource.invoke','chatgpt.tokens.use.direct'],'expires_at':int(time.time())+600})
                self.assertEqual(st.read_usable('one')['access_token'],'fixture-secret-a')
                self.assertEqual(st.read_usable('two')['access_token'],'fixture-secret-b')
                self.assertNotIn('fixture-secret',str(st.profiles()))
                self.assertEqual(stat.S_IMODE(root.stat().st_mode),0o700)
                for f in root.iterdir():
                    self.assertFalse(f.is_symlink())
                    self.assertEqual(stat.S_IMODE(f.stat().st_mode)&0o077,0)
                with self.assertRaises(StoreError):st.registration('../other')
                with self.assertRaises(StoreError):st.save('one','oaiapp_B','b',{'iss':'https://auth.openai.com','client_id':'oaiapp_B','sub':'b'})
    def test_identity_only_profile_cannot_send(self):
        with tempfile.TemporaryDirectory() as d:
            with Store(Path(d)/'state') as st:
                st.save('one','oaiapp_A','a',{'iss':'https://auth.openai.com','sub':'a','client_id':'oaiapp_A','access_token':'fake','scopes':['openid'],'expires_at':int(time.time())+600})
                with self.assertRaises(StoreError):st.read_usable('one')

    def test_signed_id_token_checks_identity_nonce_and_audience(self):
        import jwt
        from cryptography.hazmat.primitives.asymmetric import rsa
        from types import SimpleNamespace
        from unittest.mock import Mock
        from agentdesk.account_auth import verify_id
        signer=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        keys=Mock(); keys.get_signing_key_from_jwt.return_value=SimpleNamespace(key=signer.public_key())
        now=int(time.time()); claims=dict(iss='https://auth.openai.com',aud='oaiapp_A',iat=now,exp=now+120,nonce='n',sub='s')
        def check(changes):return verify_id(jwt.encode(dict(claims,**changes),signer,algorithm='RS256',headers={'kid':'synthetic'}),'oaiapp_A','n','s',keys)
        self.assertEqual(check({}),'s')
        for change in ({'iss':'urn:other'},{'aud':'other'},{'exp':now-2},{'nonce':'wrong'},{'sub':'other'},{'aud':['oaiapp_A','other'],'azp':'other'}):
            with self.subTest(change=change),self.assertRaises(AuthError):check(change)
    def test_rotating_refresh_once_and_unknown_not_retried(self):
        from agentdesk.account_auth import obtain_session
        with tempfile.TemporaryDirectory() as d:
            with Store(Path(d)/'state') as st, st.lock('alpha'):
                old={'iss':'https://auth.openai.com','sub':'a','client_id':'oaiapp_A','access_token':'old-token','refresh_token':'old-refresh','scopes':['resource.invoke','chatgpt.tokens.use.direct'],'expires_at':0}
                st.save('alpha','oaiapp_A','a',old)
                new={'access_token':'new-token','refresh_token':'new-refresh','token_type':'bearer','expires_in':600}
                with patch('agentdesk.account_auth.token_exchange',return_value=new) as req:
                    self.assertEqual(obtain_session(st,'alpha')['access_token'],'new-token')
                    self.assertEqual(obtain_session(st,'alpha')['refresh_token'],'new-refresh');req.assert_called_once()
                st.save('alpha','oaiapp_A','a',old)
                with patch('agentdesk.account_auth.token_exchange',side_effect=AuthError('unknown outcome')) as req:
                    with self.assertRaises(AuthError):obtain_session(st,'alpha')
                    with self.assertRaises(AuthError):obtain_session(st,'alpha')
                    req.assert_called_once()
