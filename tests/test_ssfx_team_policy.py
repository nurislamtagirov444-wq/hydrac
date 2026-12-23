import unittest
from ssfx.team_policy import plan_assignment,roster_status,PolicyError

BASE='1'*40
def journal():
    return {'schema':1,'tasks':[{'number':1,'reported':False,'implementation':'in_progress','evidence':['fixture']},
                                  {'number':2,'reported':False,'implementation':'queued','evidence':['fixture']}]}
def row(role,principal,**kw):
    d=dict(role=role,principal=principal,local_confirmed=True,acknowledged=True,available=True,
           capabilities=['read_refs'],budget_remaining=10);d.update(kw);return d
def auth():
    return {'D1-01':row('worker','local-worker'),'D1-05':row('reviewer','local-reviewer'),
            'D2-01':row('worker','remote-worker',local_confirmed=False)}
def request(**kw):
    d=dict(owner_task=1,task_id='Z1-probe',base_sha=BASE,paths=['ssfx/example.py'],dependencies=[],budget=2,
           required_capabilities=['read_refs']);d.update(kw);return d
def plan(req=None,**kw):
    arg=dict(authority=auth(),active_assignments=[],completed_dependencies=[],expected_base=BASE,approved_paths=['ssfx'])
    arg.update(kw);return plan_assignment(req or request(),journal(),**arg)
class PolicyTests(unittest.TestCase):
    def test_planned_deterministically_without_authority(self):
        p=plan();self.assertEqual(p['status'],'planned');self.assertEqual(p['worker'],'D1-01')
        self.assertEqual(p['reviewer'],'D1-05');self.assertFalse(p['dispatch']);self.assertFalse(p['authority_granted'])
        self.assertEqual(p,plan(authority=dict(reversed(list(auth().items())))))
    def test_plan_binds_budget_and_capabilities(self):
        req=request(budget=4,required_capabilities=['read_refs','inspect_artifacts'])
        a=auth();a['D1-01']['capabilities'].append('inspect_artifacts')
        p=plan(req,authority=a)
        self.assertEqual(p['status'],'planned')
        self.assertEqual(p['budget'],4)
        self.assertEqual(p['required_capabilities'],['inspect_artifacts','read_refs'])
        req['required_capabilities'].clear();req['budget']=999
        self.assertEqual(p['required_capabilities'],['inspect_artifacts','read_refs'])
        self.assertEqual(p['budget'],4)
    def test_roster_actual_state_not_invented(self):
        r=roster_status(auth());self.assertEqual(len(r),18)
        by={x['slot']:x for x in r}
        self.assertEqual(by['D2-01']['confirmation'],'reported_unconfirmed')
        self.assertEqual(by['D4']['confirmation'],'candidate');self.assertFalse(by['D4']['available'])
        self.assertEqual(by['D1-07']['role'],'reserve')
    def test_invalid_future_scope_and_authority(self):
        for req in [request(owner_task=2,task_id='Z2-x'),request(base_sha='2'*40),request(paths=['other/x.py']),
                    request(paths=['ssfx/../x.py']),request(paths=['ssfx/A.py','ssfx/a.py']),request(budget=True),
                    request(required_capabilities=['invalid capability']),request(token='private')]:
            with self.subTest(req=list(req)),self.assertRaises(PolicyError):plan(req)
        a=auth();a['D4']=row('worker','candidate')
        with self.assertRaises(PolicyError):plan(authority=a)
    def test_reported_reserve_and_inadequate_budget_not_capacity(self):
        a=auth();a['D1-01']['available']=False;a['D1-07']=row('reserve','reserve')
        self.assertEqual(plan(authority=a)['reason'],'no_eligible_worker')
        a=auth();a['D1-01']['budget_remaining']=1
        self.assertEqual(plan(authority=a)['reason'],'no_eligible_worker')
    def test_independent_reviewer_principal_not_slot(self):
        a=auth();a['D1-05']['principal']='local-worker'
        self.assertEqual(plan(authority=a)['reason'],'no_independent_reviewer')
    def test_casefold_overlap_and_dependency_gate(self):
        active=[dict(task_id='Z1-other',worker='D2-01',reviewer='D3-01',worker_principal='remote-worker',reviewer_principal='remote-reviewer',paths=['SSFX'])]
        self.assertEqual(plan(active_assignments=active)['reason'],'path_conflict')
        self.assertEqual(plan(request(dependencies=['Z1-parent']))['reason'],'dependency_pending')
        self.assertEqual(plan(request(dependencies=['Z1-parent']),completed_dependencies=['Z1-parent'])['status'],'planned')
    def test_shared_principal_busy_and_alias_review_blocked(self):
        a=auth();a['D2-01']=row('worker','local-worker')
        active=[dict(task_id='Z1-other',worker='D2-01',reviewer='D3-01',worker_principal='local-worker',reviewer_principal='remote-reviewer',paths=['docs'])]
        self.assertEqual(plan(authority=a,active_assignments=active)['reason'],'no_eligible_worker')
    def test_scope_approval_exact_case(self):
        with self.assertRaises(PolicyError):
            plan(request(paths=['SSFX/example.py']),approved_paths=['ssfx'])
    def test_inconsistent_active_assignments_rejected_before_planning(self):
        a=dict(task_id='Z1-a',worker='D2-01',reviewer='D3-01',worker_principal='wA',reviewer_principal='rA',paths=['docs'])
        b=dict(task_id='Z1-b',worker='D2-02',reviewer='D3-02',worker_principal='wB',reviewer_principal='rB',paths=['Docs/nested'])
        with self.assertRaises(PolicyError):plan(active_assignments=[a,b])
        b['paths']=['different'];b['worker_principal']='rA'
        with self.assertRaises(PolicyError):plan(active_assignments=[a,b])
        b['worker_principal']='wB';b['worker']='D2-01'
        with self.assertRaises(PolicyError):plan(active_assignments=[a,b])
    def test_original_busy_principal_held_after_rotation_removal(self):
        active=[dict(task_id='Z1-a',worker='D2-01',reviewer='D3-01',worker_principal='local-worker',reviewer_principal='rA',paths=['docs'])]
        a=auth();a['D2-01']['principal']='new-principal';a['D2-01']['local_confirmed']=True
        self.assertEqual(plan(authority=a,active_assignments=active)['reason'],'no_eligible_worker')
        del a['D2-01']
        self.assertEqual(plan(authority=a,active_assignments=active)['reason'],'no_eligible_worker')
