import unittest
from unittest.mock import Mock
from agentdesk.gemini_account import API,BILL,LEVELS,GoogleUserBackend,GeminiError

P='unit-test-123'; M='gemini-4-neon'; U=API+'/'+M; B=BILL+P+'/billingInfo'
META={'name':'models/'+M,'supportedGenerationMethods':['generateContent']}
OFF={'projectId':P,'name':'projects/'+P+'/billingInfo','billingEnabled':False}
DONE={'modelVersion':'server-revision','candidates':[{'finishReason':'STOP','content':{'parts':[{'thought':True,'text':'hidden'},{'text':'answer'}]}}]}

def backend(*res):
    mock=Mock(side_effect=res); return GoogleUserBackend(P,mock),mock
def run(b,model=M,effort='xhigh',confirmed=True): return b.send(model,effort,'hello',confirmed=confirmed)

class GeminiTest(unittest.TestCase):
    def test_exact_send_once(self):
        b,r=backend(META,OFF,DONE); ans=run(b)
        self.assertEqual(ans['text'],'answer'); self.assertEqual(ans['reported_model_version'],'server-revision'); self.assertIs(ans['effort_attested'],False)
        self.assertEqual([x.args for x in r.call_args_list],[('GET',U),('GET',B),('POST',U+':generateContent')]); self.assertEqual(r.call_args.kwargs['json']['generationConfig']['thinkingConfig']['thinkingLevel'],'xhigh')
    def test_invalid_selection_no_requests(self):
        for model,e,confirmed in [(M,'xhigh',False),('unknown','high',True),(M,'ultra',True),('gemini-4-carbon','xhigh',True)]:
            with self.subTest(model=model,e=e):
                b,r=backend(); self.assertRaises(GeminiError,run,b,model,e,confirmed); r.assert_not_called()
    def test_no_billing_confirmation_no_post(self):
        for bad in [{},{**OFF,'projectId':'wrong-proj'},{**OFF,'name':'projects/other/billingInfo'},{**OFF,'billingEnabled':True},{**OFF,'billingEnabled':0},{**OFF,'billingEnabled':'false'},{**OFF,'billingAccountName':'billingAccounts/closed'},GeminiError('403')]:
            b,r=backend(META,bad); self.assertRaises(GeminiError,run,b); self.assertEqual([x.args[0] for x in r.call_args_list],['GET','GET'])
    def test_no_alias_or_wrong_capability(self):
        for meta in [{**META,'name':'models/other'},{**META,'supportedGenerationMethods':['other']},{**META,'supportedGenerationMethods':'generateContent'}]:
            b,r=backend(meta); self.assertRaises(GeminiError,run,b); self.assertEqual(r.call_count,1)
    def test_not_retried_or_substituted(self):
        for bad in [GeminiError('timeout unknown'),GeminiError('429'),{'candidates':[]},{'candidates':[{'finishReason':'MAX_TOKENS'}]}]:
            b,r=backend(META,OFF,bad); self.assertRaises(GeminiError,run,b); self.assertEqual(sum(c.args[0]=='POST' for c in r.call_args_list),1)
    def test_check_billing_again_every_send(self):
        b,r=backend(META,OFF,DONE,META,{**OFF,'billingEnabled':True}); run(b); self.assertRaises(GeminiError,run,b); self.assertEqual(sum(c.args[0]=='POST' for c in r.call_args_list),1)
    def test_paged_catalog_only_approved(self):
        other={'name':'models/new-unverified','supportedGenerationMethods':['generateContent']}
        b,r=backend(OFF,{'models':[other],'nextPageToken':'p2'},{'models':[META]}); self.assertEqual(b.catalog(),{M:LEVELS[M]}); self.assertEqual(r.call_args.kwargs['params']['pageToken'],'p2'); self.assertTrue(all(c.args[0]=='GET' for c in r.call_args_list))
    def test_page_cycle_fails(self):
        pg={'models':[META],'nextPageToken':'loop'}; b,r=backend(OFF,pg,pg); self.assertRaises(GeminiError,b.catalog)

class WireTest(unittest.TestCase):
    def test_explicit_quota_header_and_no_replay(self):
        import json,requests
        from unittest.mock import patch
        from google.oauth2.credentials import Credentials
        from agentdesk import gemini_account as g
        for status in (200,307,401,429,503):
            with self.subTest(status=status):
                sent=[]; responses=[(200,META),(200,OFF),(status,DONE)]
                def wire(session,prepared,**kwargs):
                    sent.append(prepared);code,obj=responses.pop(0)
                    rs=requests.Response();rs.status_code=code;rs.url=prepared.url
                    rs.request=prepared;rs.headers['Content-Type']='application/json'
                    if code==307:rs.headers['Location']='https://example.invalid/blocked'
                    rs._content=json.dumps(obj).encode();rs._content_consumed=True;return rs
                cred=Credentials(token='fixture-not-a-token').with_quota_project(P)
                with patch.object(g,'_user_adc',return_value=cred),patch.object(requests.sessions.Session,'send',new=wire):
                    b=g.open_google_backend(P,'ignored-in-fixture','not-a-client')
                    if status==200:self.assertEqual(run(b)['text'],'answer')
                    else:self.assertRaises(GeminiError,run,b)
                self.assertEqual([(h.method,h.url) for h in sent],[('GET',U),('GET',B),('POST',U+':generateContent')])
                self.assertTrue(all(h.headers.get('x-goog-user-project')==P and 'x-goog-api-key' not in h.headers for h in sent))

    def test_account_profiles_not_inferred_from_alias(self):
        import tempfile
        from pathlib import Path
        from agentdesk.google_profiles import GoogleProfiles
        with tempfile.TemporaryDirectory() as d:
            g=GoogleProfiles(Path(d)/'state')
            self.assertEqual(g.profiles(),[])
            with self.assertRaises(GeminiError):
                with g.lock('../wrong',create=True):pass
