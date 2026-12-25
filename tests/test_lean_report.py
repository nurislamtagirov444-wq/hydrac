import unittest
from copy import deepcopy

try:
    from ssfx.lean.report import render
except ModuleNotFoundError as e:
    if e.name != 'ssfx.lean.report':
        raise
    render = None


def records():
    advice = dict(schema='ssfx.lean.advice.v1', source_sha='a'*40, advisory_only=True,
                  dispatch=False, proposals=[dict(id='TASK-01', dot='D2', points=3,
                                                   paths=['project/private-canary/notes.txt'])],
                  holds=[dict(id='TASK-02', reason='CANARY-PRIVATE')], active=1, closed=3,
                  weights=dict(D1=20, D2=40, D3=20, D4=20))
    metrics = dict(accepted=2, events=5, known_bytes=701, unknown_bytes=1,
                   by_dot={'D1': dict(events=5, accepted=2, known_bytes=701, unknown_bytes=1,
                                      total_bytes=None)}, quota_known=False)
    watch = dict(action='wait', reason='CANARY-PRIVATE', dispatch=False, retry=False)
    return advice, metrics, watch


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(callable(render), 'render not implemented')

    def test_owner_gets_exact_counts_and_source_limits(self):
        txt = render(*records())
        for s in ('Предложено поручений: 1', 'D2', 'Отложено: 1', 'Принято результатов: 2',
                  'Записей: 5', '701', 'Размер неизвестен для записей: 1',
                  'Расход лимита не измерен', 'не отправляет'):
            self.assertIn(s, txt)
        for s in ('CANARY', 'private-canary', 'notes.txt', '100%', 'TASK-', 'aaaaa'):
            self.assertNotIn(s, txt)

    def test_watch_has_fixed_owner_messages(self):
        a, m, w = records()
        for action, phrase in [('hold','Не продолжать'), ('inspect_event','Проверить новое сообщение'),
                                ('check_deadline','Проверить задачу'), ('health_check','Проверить связь'),
                                ('wait','Ждать')]:
            with self.subTest(action=action):
                self.assertIn(phrase, render(a, m, dict(w,action=action)))

    def test_zero_receipts_is_not_zero_quota(self):
        a, m, w = records()
        m.update(accepted=0, events=0, known_bytes=0, unknown_bytes=0, by_dot={})
        self.assertIn('Принято результатов: 0', render(a,m,w))
        self.assertIn('Расход лимита не измерен', render(a,m,w))

    def test_invalid_proposal_and_duplicate_rejected(self):
        a,m,w = records()
        for patch in [{'id':'BAD\nTEXT'}, {'dot':'D5'}, {'points':True}, {'points':101},
                      {'paths':'secret'}]:
            aa=deepcopy(a)
            aa['proposals'][0].update(patch)
            with self.assertRaises(ValueError): render(aa,m,w)
        aa=deepcopy(a)
        aa['proposals']*=2
        with self.assertRaises(ValueError): render(aa,m,w)
        aa=deepcopy(a)
        aa['holds'][0]['id']='TASK-01'
        with self.assertRaises(ValueError): render(aa,m,w)

    def test_flags_and_source_rejected_on_falsity_or_integer(self):
        a,m,w = records()
        for p in [dict(schema='v2'),dict(source_sha='Z'*40),dict(dispatch=True),
                  dict(advisory_only=1),dict(active=-1),dict(weights={})]:
            with self.subTest(p=p), self.assertRaises(ValueError): render(dict(a,**p),m,w)
        for p in [dict(retry=0),dict(dispatch=True),dict(action='send'),dict(reason=None)]:
            with self.subTest(p=p), self.assertRaises(ValueError): render(a,m,dict(w,**p))

    def test_invalid_meter_and_impossible_totals(self):
        a,m,w = records()
        for p in [dict(accepted=True),dict(accepted=6), dict(unknown_bytes=6),dict(known_bytes=-1),
                  dict(quota_known=0),dict(by_dot=[]), dict(by_dot={'OTHER':'private'})]:
            with self.subTest(p=p), self.assertRaises(ValueError): render(a,dict(m,**p),w)

    def test_missing_shape_never_invents_zeros(self):
        a,m,w = records()
        for missing in m:
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                render(a,{k:v for k,v in m.items() if k != missing},w)
        with self.assertRaises(ValueError): render(None,m,w)
        with self.assertRaises(ValueError): render(a,m,{})

    def test_inconsistent_by_dot_ledger_fails_closed(self):
        a,m,w = records()
        mm=deepcopy(m)
        mm['by_dot']['D1']['events']=4
        with self.assertRaises(ValueError): render(a,mm,w)

    def test_immutable_reports(self):
        r=records()
        orig=deepcopy(r)
        self.assertEqual(render(*r),render(*r))
        self.assertEqual(r,orig)
