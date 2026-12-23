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
def completed(text='hello',model='fixture-only',effort='high',response_id='resp_local',refusal=False):
    part={'type':'refusal','refusal':text} if refusal else {'type':'output_text','text':text}
    return {'type':'response.completed','response':{'id':response_id,'status':'completed','model':model,'reasoning':{'effort':effort},'output':[{'id':'msg_local','type':'message','role':'assistant','status':'completed','content':[part]}]},'sequence_number':9}
CREATED={'type':'response.created','response':{'id':'resp_local'},'sequence_number':0}
def delta(text='hello',seq=1,kind='output_text',item='msg_local'):
    return {'type':'response.'+kind+'.delta','item_id':item,'output_index':0,'content_index':0,'sequence_number':seq,'delta':text}
END=completed()
GOOD=stream(CREATED,delta(),END)
class AccountModelChat(unittest.TestCase):
    def setUp(self):
        self.api=AccountChat(TEST_TOKEN,SCOPES); self.calls=[]; self.catalog=cat(); self.events=GOOD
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
        self.events=stream(CREATED,delta(),delta(' world',2),completed('hello world'))
        receipt=self.ask();self.assertEqual(receipt['text'],'hello world');self.assertIs(receipt['model_match'],True);self.assertIs(receipt['effort_match'],True)
        self.assertEqual(self.calls[-1],('/v1/responses',{'model':'fixture-only','input':HISTORY,'stream':True,'store':False,'reasoning':{'effort':'high'}}))
    def test_missing_or_changed_attestation_is_not_match(self):
        self.events=stream(CREATED,delta(),completed(model='other',effort=None))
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
    def test_completion_must_bind_canonical_nonempty_text(self):
        for events in [stream(END),stream(CREATED,delta(),completed(response_id='resp_other')),
                       stream(CREATED,delta(item='msg_other'),END),stream(CREATED,delta('wrong'),END),
                       stream(CREATED,delta(),delta('again',1),END),
                       stream(CREATED,completed('')),stream(CREATED,delta(' '),completed(' '))]:
            self.events=events
            with self.subTest(events=events),self.assertRaises(ChatError):self.ask()
    def test_refusal_is_distinct_from_answer(self):
        self.events=stream(CREATED,delta('no',kind='refusal'),completed('no',refusal=True))
        self.assertEqual(self.ask()['outcome'],'refused')
    def test_required_hard_budget_fails_before_network(self):
        with self.assertRaises(ChatError):
            self.api.chat('fixture-only','high',HISTORY,approve_usage=True,require_hard_output_budget=True)
        self.assertEqual(self.calls,[])
    def test_premature_terminal_and_conflicting_lifecycle_rejected(self):
        for events in [b'data: [DONE]\n\n'+GOOD,
                       stream(CREATED)+b'data: [DONE]\n\n'+stream(delta(),END),
                       stream(CREATED,{'type':'response.in_progress','response':{'id':'other'},'sequence_number':1},delta(seq=2),END),
                       stream(CREATED,delta(),{'type':'response.output_text.done','item_id':'msg_local','output_index':0,'content_index':0,'sequence_number':2,'text':'wrong'},END)]:
            self.events=events
            with self.subTest(events=events),self.assertRaises(ChatError):self.ask()
    def test_consistent_text_done_passes(self):
        self.events=stream(CREATED,delta(),{'type':'response.output_text.done','item_id':'msg_local','output_index':0,'content_index':0,'sequence_number':2,'text':'hello'},END)
        self.assertIs(self.ask()['sse_coherent'],True)
