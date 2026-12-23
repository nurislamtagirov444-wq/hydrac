import io
import json
import unittest
from contextlib import contextmanager
from unittest.mock import patch
from agentdesk.account_chat import AccountChat, ChatError

SCOPES = ['resource.invoke','chatgpt.tokens.use.direct']
TEST_TOKEN = 'local-fixture-credential'
HISTORY = [{'role':'user','content':'hello'}]
def cat(slug='fixture-only', levels=('high', 'max', 'ultra')):
    return {'models':[{'slug':slug,'display_name':'Example','visibility':'list','supported_reasoning_levels':[{'effort':v} for v in levels]}, {'slug':'hidden','visibility':'hide'}]}
def stream(*events):
    return b''.join(b'data: '+json.dumps(x).encode()+b'\r\n\r\n' for x in events)
END={'type':'response.completed','response':{'status':'completed','model':'fixture-only','reasoning':{'effort':'high'}}}
class AccountModelChat(unittest.TestCase):
    def setUp(self):
        self.api=AccountChat(TEST_TOKEN,SCOPES); self.calls=[]; self.catalog=cat(); self.events=stream(END)
        @contextmanager
        def fake(path, token, body=None):
            self.assertEqual(token,TEST_TOKEN); self.calls.append((path,body))
            if path=='/v1/models': yield io.BytesIO(json.dumps(self.catalog).encode())
            elif path=='/v1/responses': yield io.BytesIO(self.events)
            else: self.fail('unexpected route')
        self.guard=patch('agentdesk.account_chat._open',fake); self.guard.start();self.addCleanup(self.guard.stop)
    def ask(self,model='fixture-only',effort='high'):
        return self.api.chat(model,effort,HISTORY,approve_usage=True)
    def test_selected_account_catalog_and_transport_intersection(self):
        self.assertEqual(list(self.api.models()),['fixture-only']);self.assertEqual(self.api.models()['fixture-only']['efforts'],['high','max'])
    def test_missing_permission_or_consent_no_network(self):
        with self.assertRaises(ChatError):AccountChat(TEST_TOKEN,['openid'])
        with self.assertRaises(ChatError):self.api.chat('fixture-only','high',HISTORY)
        self.assertEqual(self.calls,[])
    def test_unsupported_selection_never_posts(self):
        for model,e in [('other','high'),('hidden','high'),('fixture-only','ultra')]:
            with self.assertRaises(ChatError): self.ask(model,e)
        self.assertTrue(all(path=='/v1/models' for path,_ in self.calls))
    def test_missing_efforts_requires_omission_not_guess(self):
        self.catalog=cat(levels=[])
        with self.assertRaises(ChatError):self.ask()
        receipt=self.ask(effort=None);self.assertIsNone(receipt['effort_match']);self.assertNotIn('reasoning',self.calls[-1][1])
    def test_stream_and_exact_request(self):
        self.events=stream({'type':'response.output_text.delta','delta':'hello'}, {'type':'response.output_text.delta','delta':' world'}, END)
        receipt=self.ask();self.assertEqual(receipt['text'],'hello world');self.assertIs(receipt['model_match'],True);self.assertIs(receipt['effort_match'],True)
        self.assertEqual(self.calls[-1],('/v1/responses',{'model':'fixture-only','input':HISTORY,'stream':True,'store':False,'reasoning':{'effort':'high'}}))
    def test_missing_or_changed_attestation_is_not_match(self):
        self.events=stream({'type':'response.completed','response':{'status':'completed','model':'other'}})
        r=self.ask();self.assertIs(r['model_match'],False);self.assertIsNone(r['effort_match']);self.assertEqual(sum(p=='/v1/responses' for p,_ in self.calls),1)
    def test_eof_failed_incomplete_and_done_never_mean_success(self):
        for s in [b'',b'data: [DONE]\n\n',stream({'type':'response.failed'}),stream({'type':'response.incomplete'}),stream({'type':'response.output_text.delta','delta':'partial'})]:
            with self.subTest(s=s):
                self.events=s;before=len(self.calls)
                with self.assertRaises(ChatError):self.ask()
                self.assertEqual([p for p,_ in self.calls[before:]],['/v1/models','/v1/responses'])
    def test_refresh_catalog_on_each_send(self):
        self.ask();self.catalog=cat('different')
        with self.assertRaises(ChatError):self.ask()
        self.assertEqual([p for p,_ in self.calls],['/v1/models','/v1/responses','/v1/models'])
    def test_hidden_context_and_malformed_history_rejected(self):
        with self.assertRaises(ChatError):self.api.chat('fixture-only','high',[{'role':'system','content':'instructions'}],approve_usage=True)
        self.assertEqual(self.calls,[])
