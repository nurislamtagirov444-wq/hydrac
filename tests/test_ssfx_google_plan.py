import unittest
from ssfx.google_plan import MODEL, estimate_micro_usd, plan

class GooglePlanTest(unittest.TestCase):
    def test_exact_official_id_and_modes(self):
        for effort in ("high","xhigh"):
            p=plan("studio_ui",MODEL,effort)
            self.assertEqual(p["effort"],effort)
            self.assertFalse(p["dispatch"])
            self.assertFalse(p["applied_effort_verified"])
        for model,effort in (("Neon High","high"),(MODEL,"ultra"),(MODEL,"HIGH")):
            with self.assertRaises(ValueError): plan("studio_ui",model,effort)
    def test_no_paid_default(self):
        p=plan("api_standard",MODEL,"high")
        self.assertFalse(p["free_tier_available"])
        self.assertIn("paid Neon API requires explicit authorization and adequate budget",p["blockers"])
        self.assertEqual(p["network_calls"],0)
    def test_nominal_tariffs(self):
        self.assertEqual(estimate_micro_usd("standard",1000,2000),33000)
        self.assertEqual(estimate_micro_usd("batch",1000,2000),16500)
        self.assertEqual(estimate_micro_usd("batch",1,2),17)
        with self.assertRaises(ValueError): estimate_micro_usd("standard",1048576,1)
    def test_optin_not_attestation(self):
        p=plan("api_oauth",MODEL,"xhigh",policy="request_config_verified",paid_authorized=True,budget_micro_usd=100000)
        self.assertFalse(p["applied_effort_verified"])
        self.assertFalse(p["runtime_model_verified"])
        self.assertFalse(p["dispatch"])
    def test_legacy_and_unsupported_route(self):
        p=plan("legacy_consumer_cli",MODEL,"high")
        self.assertEqual(p["mode"],"unavailable")
        with self.assertRaises(ValueError): plan("antigravity",MODEL,"high")
    def test_ani_alias_not_inferred(self):
        p=plan("aninexus_ui",MODEL,"high")
        self.assertFalse(p["account_verified"])
        self.assertIn("AniNexus profile/alias is not a verified Google model or thinking setting",p["blockers"])
