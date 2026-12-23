import json
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path
from agentdesk.mobile_bridge import Bridge, Failure, unique

def body(**changes):
    value=dict(provider='chatgpt',profile='default',model='demo-chatgpt',effort='default',prompt='test',allow_live=False,max_turns=1)
    value.update(changes);return value

class BridgeTests(unittest.TestCase):
    def test_demo_cannot_dispatch(self):
        db=sqlite3.connect(':memory:');self.addCleanup(db.close)
        b=Bridge(db,sender=lambda *a:self.fail('demo dispatched'))
        self.assertEqual([x['id'] for x in b.providers()['providers']],['chatgpt','gemini'])
        self.assertEqual(b.models('chatgpt','default')['models'],[{'id':'demo-chatgpt','efforts':['default']}])
        for allow in (False,True):self.assertEqual(b.send(str(uuid.uuid4()),body(allow_live=allow))['text'],'DEMO: no account contacted.')
    def test_no_repeat_on_restart_or_unknown(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'state.db';calls=[];route=[('chatgpt','default','demo-chatgpt','default')]
            def send(*args):
                calls.append(args)
                if args[-1]=='lost':raise OSError('private details')
                return 'done'
            db=sqlite3.connect(path);b=Bridge(db,route,send)
            success,unknown=str(uuid.uuid4()),str(uuid.uuid4())
            ok,bad=body(allow_live=True),body(allow_live=True,prompt='lost')
            self.assertEqual(b.send(success,ok)['text'],'done')
            with self.assertRaises(Failure) as err:b.send(unknown,bad)
            self.assertEqual(err.exception.code,'outcome_unknown_do_not_resend');db.close()
            db=sqlite3.connect(path);self.addCleanup(db.close);b=Bridge(db,route,send)
            self.assertEqual(b.send(success,ok)['text'],'done')
            with self.assertRaises(Failure) as err:b.send(unknown,bad)
            self.assertEqual(err.exception.status,409)
            with self.assertRaises(Failure) as err:b.send(success,bad)
            self.assertEqual(err.exception.code,'idempotency_conflict');self.assertEqual(len(calls),2)
    def test_reject_before_dispatch(self):
        db=sqlite3.connect(':memory:');self.addCleanup(db.close)
        b=Bridge(db,[('chatgpt','default','demo-chatgpt','default')],lambda *a:self.fail('bad route'))
        for args in [body(),body(max_turns=True,allow_live=True),body(profile='not-mine',allow_live=True),body(prompt='x'*8193,allow_live=True),body(effort='arbitrary',allow_live=True),body(api_key='secret'),body(prompt=' ',allow_live=True)]:
            with self.subTest(args=list(args)):
                with self.assertRaises(Failure):b.send(str(uuid.uuid4()),args)
        self.assertEqual(db.execute('select count(*) from calls').fetchone()[0],0)
        with self.assertRaises(Failure):json.loads('{"model":"1","model":"2"}',object_pairs_hook=unique)

import http.client
import threading
from http.server import HTTPServer
from agentdesk.mobile_bridge import Handler

class Wire(unittest.TestCase):
    def test_wire(self):
        db=sqlite3.connect(':memory:',check_same_thread=False)
        with HTTPServer(('127.0.0.1',0),Handler) as server:
            server.bridge=Bridge(db);server.token='T'*43
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                def request(verb,path,data=None,head=None):
                    c=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=4)
                    try:
                        c.request(verb,path,data,head or {});r=c.getresponse();return r.status,json.loads(r.read())
                    finally:c.close()
                h={'Authorization':'Bearer '+server.token}
                self.assertEqual(request('GET','/v1/providers')[0],401)
                self.assertEqual(request('GET','/v1/profiles'),(401,{'error':'unauthorized'}))
                code,inventory=request('GET','/v1/profiles',head=h)
                self.assertEqual((code,inventory['mode']),(200,'demo'))
                self.assertEqual([(x['provider'],x['profile'],x['display_name'],x['status'],x['connected'],x['verified_live']) for x in inventory['profiles']],[('chatgpt','default','default','demo',False,False),('gemini','default','default','demo',False,False)])
                self.assertEqual(inventory['profiles'][0]['models'],[{'id':'demo-chatgpt','efforts':['default']}])
                self.assertEqual(request('GET','/v1/providers',head={**h,'Origin':'https://example.com'})[0],403)
                self.assertEqual(request('GET','/v1/providers',head=h)[1]['mode'],'demo')
                self.assertEqual(request('GET','/v1/models?provider=chatgpt&profile=default',head=h)[1]['models'][0]['id'],'demo-chatgpt')
                post={**h,'Content-Type':'application/json','Idempotency-Key':str(uuid.uuid4())}
                data=json.dumps(dict(provider='chatgpt',profile='default',model='demo-chatgpt',effort='default',prompt='hi',allow_live=False,max_turns=1))
                first=request('POST','/v1/send',data,post);self.assertEqual(first[0],200)
                self.assertEqual(first,request('POST','/v1/send',data,post))
            finally:server.shutdown();thread.join(3);db.close()

class ReceiptTruth(unittest.TestCase):
    def test_gemini_mismatch_and_unverified_are_not_done_and_receipts_preserved(self):
        route=[('gemini','default','gemini-4-neon','high')]
        for comparison,status in [('different','completed_mismatch'),('exact','completed_unverified')]:
            db=sqlite3.connect(':memory:');self.addCleanup(db.close)
            reply={'text':'sample','requested_model':'gemini-4-neon','reported_model_version':'gemini-4-neon' if comparison=='exact' else 'other','model_version_comparison':comparison,'verification_policy':'configuration_only','requested_effort':'high','effort_attested':False}
            b=Bridge(db,route,lambda *a:reply)
            key=str(uuid.uuid4());request=body(provider='gemini',model='gemini-4-neon',effort='high',allow_live=True)
            out=b.send(key,request);self.assertEqual(out['status'],status)
            self.assertEqual(out['receipt']['model_version_comparison'],comparison)
            self.assertEqual(out['receipt']['verification_policy'],'configuration_only')
            self.assertEqual(b.send(key,request),out)
    def test_empty_live_answer_is_unknown_not_done(self):
        db=sqlite3.connect(':memory:');self.addCleanup(db.close)
        b=Bridge(db,[('chatgpt','default','demo-chatgpt','default')],lambda *a:{'text':'  '})
        with self.assertRaises(Failure):b.send(str(uuid.uuid4()),body(allow_live=True))
    def test_deadline_is_absolute_across_reads(self):
        from agentdesk.mobile_bridge import DeadlineReader
        import io
        now=[0.0]
        class Sock:
            def settimeout(self,t):self.timeout=t
        sock=Sock()
        reader=DeadlineReader(io.BytesIO(b'abc'),sock,8,clock=lambda:now[0])
        b=bytearray(1)
        self.assertEqual(reader.readinto(b),1);self.assertEqual(sock.timeout,8)
        now[0]=7
        self.assertEqual(reader.readinto(b),1);self.assertEqual(sock.timeout,1)
        now[0]=8
        with self.assertRaises(TimeoutError):reader.readinto(b)
        reader.close()
    def test_legacy_replay_default_effort_is_unverified(self):
        db=sqlite3.connect(':memory:');self.addCleanup(db.close)
        route=[('chatgpt','default','demo-chatgpt','default')]
        # A receipt written by the old bridge had only these fields.
        legacy={'text':'old','requested_model':'demo-chatgpt','reported_model':'demo-chatgpt','model_match':True,'requested_effort':None}
        b=Bridge(db,route,lambda *a:legacy)
        key=str(uuid.uuid4());request=body(allow_live=True)
        b.send(key,request)
        old={'mode':'live','status':'done','text':'old','receipt':{k:v for k,v in legacy.items() if k!='text'}}
        with db:db.execute('UPDATE calls SET answer=? WHERE id=?',(json.dumps(old),key))
        self.assertEqual(b.send(key,request)['status'],'completed_unverified')
    def test_explicit_noncompleted_receipt_is_unknown(self):
        db=sqlite3.connect(':memory:');self.addCleanup(db.close)
        route=[('chatgpt','default','demo-chatgpt','default')]
        reply={'text':'partial','requested_model':'demo-chatgpt','reported_model':'demo-chatgpt','model_match':True,'outcome':'incomplete','sse_coherent':True}
        b=Bridge(db,route,lambda *a:reply)
        self.assertEqual(b.send(str(uuid.uuid4()),body(allow_live=True))['status'],'outcome_unknown')
