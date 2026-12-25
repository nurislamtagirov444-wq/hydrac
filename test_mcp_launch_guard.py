"""Offline fixture checks: no provider, native authentication or MCP grant source."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from concurrent.futures import ThreadPoolExecutor
import unittest

from agent_cli import Plan
from mcp_launch_guard import GrantRegistry, launch_capability

class Clock:
    def __init__(self):
        self.now=100.0
    def __call__(self):
        return self.now

class LocalLaunchGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work=Path(self.tmp.name).resolve()
        self.clock=Clock()
        self.registry=GrantRegistry(clock=self.clock)
        self.plan=Plan("safe-job","codex","current",str(self.work),"1"*64,
            "gpt-6.2-astra","ultra","read-only",("exe","exec","-"),
            "fixture prompt",str(self.work/"out"),120,str(self.work/"exe"),"2"*64,"0.174.0")
        self.ctx=dict(workspace_alias="demo",enrolled_workspace=str(self.work),
            catalog_sha256="3"*64,account_fingerprint="4"*64,trusted_client_session="trusted-local-channel")

    def issue(self,plan=None,**change):
        return self.registry.issue_for_verified_owner(plan or self.plan,**(self.ctx|change))

    def use(self,token,plan=None,**change):
        return self.registry.consume(token,plan or self.plan,**(self.ctx|change))

    def test_default_public_capability_is_not_live(self):
        c=launch_capability()
        self.assertIs(c["tools_can_dispatch"],False)
        self.assertIs(c["owner_approval_source_verified"],False)

    def test_exact_intent_once(self):
        t=self.issue()
        self.assertTrue(self.use(t))
        self.assertFalse(self.use(t))

    def test_approval_is_not_transferred_to_changed_intent(self):
        t=self.issue()
        changes=dict(job_id="other",prompt_sha256="5"*64,model="different",effort="high",
            sha256="5"*64,version="0.177.1",timeout_s=121,argv=("exe","other"),
            stdin_text="other prompt",result_dir=str(self.work/"other"),executable=str(self.work/"other-exe"))
        for key,val in changes.items():
            with self.subTest(key=key):
                self.assertFalse(self.use(t,replace(self.plan,**{key:val})))
        self.assertTrue(self.use(t))

    def test_account_catalog_client_and_alias_bound(self):
        t=self.issue()
        for change in (dict(account_fingerprint="5"*64),dict(catalog_sha256="5"*64),
            dict(trusted_client_session="other-channel"),dict(workspace_alias="other")):
            with self.subTest(change=change):
                self.assertFalse(self.use(t,**change))
        self.assertTrue(self.use(t))

    def test_ineligible_owner_approval_is_refused(self):
        for plan in (replace(self.plan,mode="workspace-write"),replace(self.plan,provider="agy"),
                     replace(self.plan,profile_label="other"),replace(self.plan,workspace=str(self.work/"child"))):
            with self.subTest(plan=plan.mode):
                with self.assertRaises(ValueError):
                    self.issue(plan)
        with self.assertRaises(ValueError):
            self.issue(account_fingerprint="unknown")
        with self.assertRaises(ValueError):
            self.issue(trusted_client_session="")
        with self.assertRaises(ValueError):
            self.issue(enrolled_workspace=str(self.work/"wrong"))

    def test_no_same_job_reissue_after_consumption_or_expiration(self):
        t=self.issue()
        self.assertTrue(self.use(t))
        with self.assertRaises(ValueError):
            self.issue(replace(self.plan,prompt_sha256="6"*64))
        p=replace(self.plan,job_id="expired")
        token=self.issue(p)
        self.clock.now+=120
        self.assertFalse(self.use(token,p))
        with self.assertRaises(ValueError):
            self.issue(p)

    def test_expired_at_exact_deadline(self):
        t=self.issue()
        self.clock.now+=120
        self.assertFalse(self.use(t))

    def test_clock_rollback_invalidates_grants_permanently(self):
        t=self.issue()
        self.clock.now-=1
        self.assertFalse(self.use(t))
        self.clock.now+=1
        self.assertFalse(self.use(t))

    def test_invalid_token_does_not_consume_valid_token(self):
        t=self.issue()
        for invalid in ("fake","",None,0,{"token":t}):
            self.assertFalse(self.use(invalid))
        self.assertTrue(self.use(t))

    def test_two_concurrent_consumers_only_one_wins(self):
        token=self.issue()
        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes=list(pool.map(lambda _:self.use(token),range(16)))
        self.assertEqual(outcomes.count(True),1)

    def test_restart_does_not_accept_pre_restart_grant(self):
        old=self.issue()
        self.registry=GrantRegistry(clock=self.clock)
        self.assertFalse(self.use(old))

    def test_revocation_is_final(self):
        token=self.issue()
        self.registry.revoke_all()
        self.assertFalse(self.use(token))
        with self.assertRaises(ValueError):
            self.issue()

if __name__=="__main__":
    unittest.main()
