import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from agentdesk import providers as p
from agentdesk.queue import Error

PAIR = {'model':'local-demo','effort':'normal'}
T = dict(id=1,title='fix',**PAIR)
CFG = {'executable':'/abs/test-only','capabilities':[PAIR],'files':['src/a.py']}
EDIT = {'path':'src/a.py','before':'old','after':'new'}

class ProviderContract(unittest.TestCase):
    def make(self, **kw):
        with patch.object(p,'executable',return_value='/abs/test-only'):
            return p.ExecProvider(dict(CFG,**kw))

    def test_strict_owner_json(self):
        for raw in ('{"a":{"x":1,"x":2}}','{"a":NaN}'):
            with self.subTest(raw=raw), tempfile.TemporaryDirectory() as d:
                f=Path(d)/'config'; f.write_text(raw,encoding='utf-8'); os.chmod(f,0o600)
                with self.assertRaises(Error): p.privatefile(f)

    def test_strict_response_json(self):
        provider=self.make()
        for raw in (b'{"v":1,"v":1}', b'{"v":1,"extra":Infinity}'):
            with self.subTest(raw=raw), patch.object(p,'executable',return_value='/abs/test-only'), patch.object(p,'command',return_value=(0,raw,b'')), self.assertRaises(Error):
                provider.exchange({'v':1,'op':'capabilities'})

    def test_rejects_malformed_capabilities_before_source_or_propose(self):
        for caps in ([PAIR,3], [PAIR,PAIR], {'model':'local-demo'}, None):
            provider=self.make()
            with self.subTest(caps=caps), patch.object(provider,'exchange',return_value={'v':1,'capabilities':caps}) as ex, patch.object(p,'source') as src:
                with self.assertRaises(Error): provider.propose(T,Path('/unused'))
                src.assert_not_called(); ex.assert_called_once_with({'v':1,'op':'capabilities'})

    def test_config_contract(self):
        for override in ({'files':[{}]}, {'capabilities':[PAIR,PAIR]}, {'executable':None}):
            with self.subTest(override=override), self.assertRaises(Error): self.make(**override)

    def test_edits_bound_to_attested_scope(self):
        for edits in (None, {}, [], [dict(EDIT,path='src/b.py')], [EDIT,EDIT]):
            provider=self.make(); replies=[{'v':1,'capabilities':[PAIR]}, dict(v=1,edits=edits,**PAIR)]
            with self.subTest(edits=edits), patch.object(provider,'exchange',side_effect=replies), patch.object(p,'source',return_value=('old',None)), self.assertRaises(Error):
                provider.propose(T,Path('/unused'))

    def test_positive_exact_contract(self):
        provider=self.make(); replies=[{'v':1,'capabilities':[PAIR]},dict(v=1,edits=[EDIT],**PAIR)]
        with patch.object(provider,'exchange',side_effect=replies) as ex, patch.object(p,'source',return_value=('old',None)):
            self.assertEqual(provider.propose(T,Path('/unused')),[EDIT]); self.assertEqual(ex.call_count,2)

    def test_successful_exit_without_receipt_is_not_success(self):
        provider=self.make()
        with patch.object(p,'executable',return_value='/abs/test-only'), patch.object(p,'command',return_value=(0,b'',b'')), self.assertRaises(Error):
            provider.exchange({'v':1,'op':'propose'})
