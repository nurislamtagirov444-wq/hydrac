"""Pure projection fixtures; no GitHub, scheduler, provider, or worker is contacted."""
import copy
import unittest

from ssfx.coordination_view import project_coordination


BASE = "f1af3cd587b5f124a3b012029c7eca3a2ed49e14"
STAMP = "2026-12-23T20:29:00Z"


def fixture():
    # A host-validated snapshot is simulated; these labels are not live receipts.
    participants = [
        ("D1", "dot", 4, "coordinator, integration and CI", 20, "local", "event"),
        ("D2", "dot", 3, "business, receipt validation and test gates", 40,
         "historical_roundtrip", "reported_event"),
        ("D3", "dot", 2, "HQ read-only status projection", 20,
         "historical_roundtrip", "reported_event"),
        ("D4", "dot", 9, "independent KR and evidence/monitor audit", 20,
         "historical_roundtrip", "reported_event"),
        ("G1", "gemini_agent", 10, "owner-authorized visual QA only", None,
         "awaiting_ack", "unknown"),
        ("G2", "gemini_agent", 11, "public CI QA", None, "awaiting_ack", "unknown"),
        ("G3", "gemini_agent", 14, "public evidence QA", None, "awaiting_ack", "unknown"),
        ("G4", "gemini_agent", 13, "public architecture KR", None,
         "correlated_ack", "reported_created"),
        ("G5", "gemini_agent", 12, "public official docs QA", None,
         "correlated_ack", "reported_available"),
    ]
    keys = ("id", "kind", "mailbox", "role", "weight", "transport", "schedule")
    assignments = (
        ("D2", "ssfx/coordination_round.py", "tests/test_ssfx_coordination_round.py"),
        ("D3", "ssfx/coordination_view.py", "tests/test_ssfx_coordination_view.py"),
        ("D4", "research/COORD_01_ACCEPTANCE.md"),
    )
    return {
        "schema": 1, "round": "COORD-01",
        "project": "nurislamtagirov444-wq/hydrac", "base": BASE,
        "policy": {
            "purpose": "transport-only evidence; no executable authority",
            "coordinator": "D1", "ss": "Dots, native subagents and G1–G5",
            "sk": "AI Studio only; separate authorization and quotas",
            "gemini_ordinary": "excluded", "g6": "reserved_not_active",
            "ack_is_identity": False, "unknown": "hold_no_retry", "dispatch": False,
        },
        "participants": [dict(zip(keys, row)) for row in participants],
        "assignments": [
            {"id": actor + "-COORD01", "assignee": actor,
             "event": "a-" + actor + "-COORD01-20261223-2029",
             "owned_paths": list(paths)} for actor, *paths in assignments
        ],
        "gate": ("all 8 external logical channels correlated or explicitly blocked; "
                 "observed wake or manual-only reported; no overlapping paths; exact "
                 "event/base evidence; no claim unavailable participants active"),
    }


def render(manifest, **overrides):
    options = dict(host_validated=True, observed_at=STAMP, as_of=STAMP, max_age_s=60)
    options.update(overrides)
    return project_coordination(manifest, **options)


def by_id(view):
    return {row["id"]: row for row in view["rows"]}


class CoordinationViewTests(unittest.TestCase):
    def test_requires_explicit_host_validation(self):
        manifest = fixture()
        with self.assertRaises(ValueError):
            project_coordination(manifest)
        for tag in (False, 1, "true", None):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                render(manifest, host_validated=tag)

    def test_exact_roster_mailboxes_and_reserve(self):
        result = render(fixture())
        rows = by_id(result)
        self.assertEqual(len(result["rows"]), 9)
        self.assertEqual({name: row["mailbox"] for name, row in rows.items()}, {
            "D1": 4, "D2": 3, "D3": 2, "D4": 9,
            "G1": 10, "G2": 11, "G3": 14, "G4": 13, "G5": 12,
        })
        self.assertEqual(rows["D3"]["role"], "HQ read-only status projection")
        self.assertNotIn("G6", rows)
        self.assertEqual(result["g6"], "reserved_not_active")
        self.assertEqual(result["source_base"], BASE)

    def test_weight_is_planned_only_no_gemini_percentage(self):
        result = render(fixture())
        rows = by_id(result)
        self.assertEqual([rows[x]["planned_weight"] for x in ("D1", "D2", "D3", "D4")],
                         [20, 40, 20, 20])
        for name in ("G1", "G2", "G3", "G4", "G5"):
            self.assertIsNone(rows[name]["planned_weight"])
        s = result["summary"]
        self.assertEqual((s["participant_count"], s["dot_count"], s["gemini_count"]),
                         (9, 4, 5))
        self.assertEqual(s["dot_planned_weight_total"], 100)
        self.assertIsNone(s["verified_worker_count"])

    def test_fresh_ack_historical_ack_and_waiting_are_distinct(self):
        view = render(fixture())
        self.assertEqual(view["freshness"], "fresh")
        rows = by_id(view)
        self.assertEqual(rows["D3"]["ack_status"], "historical_roundtrip")
        self.assertEqual(rows["G4"]["ack_status"], "reported_current_ack")
        self.assertEqual(rows["G1"]["ack_status"], "pending")
        self.assertEqual(rows["G1"]["disposition"], "pending")
        self.assertEqual(rows["G4"]["schedule"], "reported_created")
        self.assertEqual(rows["G5"]["schedule"], "reported_available")
        for r in rows.values():
            self.assertEqual(r["wake_status"], "unknown")

    def test_stale_ack_does_not_confirm_current_live_work(self):
        manifest = fixture()
        at_boundary = render(manifest, as_of="2026-12-23T20:30:00Z")
        after_boundary = render(manifest, as_of="2026-12-23T20:30:01Z")
        self.assertEqual(at_boundary["freshness"], "fresh")
        self.assertEqual(after_boundary["freshness"], "stale")
        stale = by_id(after_boundary)["G4"]
        self.assertEqual(stale["transport"], "correlated_ack")
        self.assertEqual(stale["ack_status"], "unknown")
        self.assertEqual(stale["wake_status"], "unknown")
        self.assertIsNone(after_boundary["actual_spawned_workers"])

    def test_missing_time_or_future_observation_is_not_fresh(self):
        for args in ({"as_of": None}, {"observed_at": None},
                     {"as_of": "2026-12-23T20:28:59Z"}):
            with self.subTest(args=args):
                view = render(fixture(), **args)
                self.assertEqual(view["freshness"], "unknown")
                self.assertNotEqual(by_id(view)["G4"]["ack_status"], "reported_current_ack")

    def test_no_inferred_identity_model_worker_or_execution(self):
        result = render(fixture())
        for key in ("dispatch", "authority_granted", "retry_allowed", "identity_verified"):
            self.assertIs(result[key], False)
        for key in ("actual_spawned_workers", "runtime_model", "runtime_effort"):
            self.assertIsNone(result[key])

    def test_bad_rows_do_not_create_channels_or_reassign_percentages(self):
        for idx, field, value in ((4, "weight", 1), (0, "weight", True),
                                  (1, "id", "D1"), (8, "id", "G6"),
                                  (6, "transport", "not_in_schema")):
            with self.subTest(field=field, value=value):
                manifest = fixture()
                manifest["participants"][idx][field] = value
                with self.assertRaises(ValueError):
                    render(manifest)
        manifest = fixture()
        manifest["participants"].append(copy.deepcopy(manifest["participants"][-1]))
        with self.assertRaises(ValueError):
            render(manifest)

    def test_pending_blocked_manual_only_are_not_active(self):
        manifest = fixture()
        manifest["participants"][4]["transport"] = "blocked"
        manifest["participants"][5]["schedule"] = "reported_manual_only"
        rows = by_id(render(manifest))
        self.assertEqual(rows["G1"]["disposition"], "blocked")
        self.assertEqual(rows["G2"]["disposition"], "manual_only")
        self.assertEqual(rows["G3"]["disposition"], "pending")
        for row in rows.values():
            self.assertEqual(row["wake_status"], "unknown")
        summary = render(manifest)["summary"]
        self.assertEqual(summary["blocked_count"], 1)
        self.assertEqual(summary["manual_only_count"], 1)
        self.assertEqual(summary["pending_count"], 1)
        self.assertIsNone(summary["observed_wake_count"])

    def test_cross_module_contract_with_actual_d2_validator(self):
        # Integration dependency: D2's exact coordination_round.py must be
        # integrated before running this test; no copied validator or mock.
        from ssfx.coordination_round import validate_manifest
        original = fixture()
        validated = validate_manifest(original, expected_base=BASE)
        self.assertEqual(validated["participant_count"], 9)
        self.assertEqual(len(render(original)["rows"]), 9)
        for transport in ("historical_roundtrip", "awaiting_ack", "correlated_ack", "blocked"):
            for schedule in ("reported_event", "reported_created", "reported_available",
                             "unknown", "reported_manual_only", "observed_wake"):
                with self.subTest(transport=transport, schedule=schedule):
                    manifest = fixture()
                    manifest["participants"][4].update(transport=transport, schedule=schedule)
                    validate_manifest(manifest, expected_base=BASE)
                    view = render(manifest)
                    row = by_id(view)["G1"]
                    self.assertEqual(row["transport"], transport)
                    self.assertEqual(row["schedule"], schedule)
                    self.assertEqual(row["wake_status"], "unknown")
                    self.assertIsNone(view["summary"]["observed_wake_count"])
                    self.assertIs(view["dispatch"], False)
                    if transport == "blocked":
                        self.assertEqual(row["disposition"], "blocked")
                    elif schedule == "reported_manual_only":
                        self.assertEqual(row["disposition"], "manual_only")

    def test_obsolete_vocabulary_rejected(self):
        for field, value in (("schedule", "manual_only"), ("schedule", "blocked"),
                             ("transport", "manual_only"), ("transport", "local")):
            with self.subTest(field=field, value=value):
                manifest = fixture()
                manifest["participants"][4][field] = value
                with self.assertRaises(ValueError):
                    render(manifest)
        manifest = fixture()
        manifest["participants"][0]["schedule"] = "observed_wake"
        with self.assertRaises(ValueError):
            render(manifest)

    def test_projection_does_not_mutate_or_retain_result_rows(self):
        manifest = fixture()
        original = copy.deepcopy(manifest)
        result = render(manifest)
        by_id(result)["D3"]["role"] = "changed output only"
        self.assertEqual(manifest, original)
        self.assertEqual(by_id(render(manifest))["D3"]["role"],
                         "HQ read-only status projection")


if __name__ == "__main__":
    unittest.main()
