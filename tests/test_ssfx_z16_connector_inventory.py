"""Synthetic Z16 contract tests. No network, accounts, credentials or writes.
Authored for isolated CI; not executed during preparation.
"""

import copy
import unittest

from ssfx.connector_inventory import project_inventory


REPO = "https://github.com/nurislamtagirov444-wq/hydrac"
BASE = "1" * 40
OTHER = "2" * 40
NOW = 1000
COMMIT = f"{REPO}/commit/{BASE}"
COMMENT = f"{REPO}/pull/4#issuecomment-1"
BLOB = f"{REPO}/blob/{BASE}/coordination/task-journal.json"


def record(**changes):
    values = {
        "connector": "github",
        "capability": "fetch_file",
        "action": "read",
        "scope": "hydrac",
        "source": "scoped_read",
        "status": "scoped_read_verified",
        "evidence_ref": BLOB,
        "base_sha": BASE,
        "observed_at": 900,
        "expires_at": 1100,
    }
    values.update(changes)
    return values


def inventory(rows, **changes):
    args = {"base_sha": BASE, "trusted_now": NOW}
    args.update(changes)
    return project_inventory(rows, **args)


def write_record(**changes):
    item = record(capability="update_file", action="write", source="prior_write",
                  status="actual_write_observed", evidence_ref=COMMIT)
    item.update(changes)
    return item


class ConnectorInventoryTests(unittest.TestCase):
    def assert_no_authority(self, result):
        self.assertIs(result["dispatch"], False)
        self.assertIs(result["authority_granted"], False)
        self.assertIs(result["runtime_identity_attested"], False)
        self.assertIsNone(result["verified_live_workers"])
        self.assertEqual(result["planned_workers"], 17)
        self.assertEqual(result["route_candidates"], [])

    def assert_rejected(self, rows, **changes):
        with self.assertRaises(ValueError):
            inventory(rows, **changes)

    def test_empty_inventory_has_no_observations_or_grants(self):
        result = inventory([])
        self.assertEqual(result["schema"], "ssfx.connector.inventory.v1")
        self.assertEqual(result["base_sha"], BASE)
        self.assertEqual(result["observed_at"], NOW)
        self.assertEqual(result["rows"], [])
        self.assertIsInstance(result["summary"], dict)
        self.assert_no_authority(result)

    def test_observation_levels_do_not_promote_each_other(self):
        examples = [
            record(source="catalog", status="catalog", evidence_ref="obs.catalog"),
            record(source="official_docs", status="catalog", scope="public_docs",
                   evidence_ref="obs.docs"),
            record(source="connector_metadata", status="connected",
                   scope="capability_metadata", evidence_ref="obs.metadata"),
            record(),
            write_record(),
            write_record(capability="add_comment", action="send", evidence_ref=COMMENT),
            record(source="none", status="unknown", scope="none", evidence_ref=None),
        ]
        for item in examples:
            with self.subTest(status=item["status"], source=item["source"]):
                result = inventory([item])
                self.assertEqual(len(result["rows"]), 1)
                row = result["rows"][0]
                self.assertEqual({key: row[key] for key in item}, item)
                self.assertEqual(row["classification"], item["status"])
                self.assertIs(row["stale"], False)
                self.assert_no_authority(result)

    def test_false_read_write_and_connection_claims_rejected(self):
        invalid = [
            record(source="catalog"),
            record(source="official_docs"),
            record(source="connector_metadata"),
            record(action="send"),
            record(action="write"),
            record(scope="none"),
            record(source="host_report", status="connected"),
            record(source="catalog", status="connected"),
            write_record(source="scoped_read"),
            write_record(action="read"),
            write_record(scope="public_docs"),
            write_record(evidence_ref="obs.reported-write"),
            write_record(evidence_ref=f"{REPO}/pull/4"),
            write_record(evidence_ref=f"{REPO}/tree/main"),
        ]
        for index, item in enumerate(invalid):
            with self.subTest(index=index):
                self.assert_rejected([item])

    def test_evidence_reference_boundary(self):
        invalid = [
            None,
            "",
            "ordinary text",
            "obs.with spaces",
            "https://example.invalid/fixture",
            "https://github.com/example/other/commit/" + BASE,
            f"{BLOB}?mode=preview",
            f"{REPO}/blob/{BASE}/docs/../other",
            f"{REPO}/blob/{BASE}/docs/%2e%2e/other",
            f"{REPO}/blob/{BASE}/.env",
            f"{REPO}/blob/{BASE}/credentials/example.txt",
            "file:///tmp/fixture",
        ]
        for index, ref in enumerate(invalid):
            with self.subTest(index=index):
                self.assert_rejected([record(evidence_ref=ref)])
        self.assert_rejected([record(source="none", status="unknown",
                                     scope="none", evidence_ref="obs.unbound")])

    def test_credential_shaped_labels_and_refs_are_rejected_without_echo(self):
        # Deliberately short, synthetic markers, not usable credentials.
        invalid = [
            record(connector="ghp_fixture"),
            record(capability="github_pat_fixture"),
            record(capability="provider.sk-fixture"),
            record(evidence_ref="obs.sk-fixture"),
            record(evidence_ref="obs.glpat-fixture"),
            record(evidence_ref="obs.xoxb-fixture"),
            record(evidence_ref="obs.AKIAFIXTURE0"),
            record(evidence_ref="obs.eyJfixture.fixture.fixture"),
            record(evidence_ref=f"{REPO}/blob/{BASE}/docs/ghp_fixture.md"),
            record(evidence_ref=f"{REPO}/blob/{BASE}/docs/obs.sk-fixture.md"),
        ]
        for n, item in enumerate(invalid):
            with self.subTest(n=n), self.assertRaisesRegex(ValueError, "^[a-z_]+$"):
                inventory([item])
        # Ordinary labels must not trigger the sk- prefix heuristic.
        ordinary = record(capability="task-fetch", evidence_ref="obs.safe-fixture")
        self.assertEqual(inventory([ordinary])["rows"][0]["capability"], "task-fetch")

    def test_stale_evidence_preserved_but_not_current(self):
        positives = [
            record(source="catalog", status="catalog", evidence_ref="obs.catalog"),
            record(source="connector_metadata", status="connected",
                   evidence_ref="obs.connection"),
            record(),
            write_record(),
        ]
        for item in positives:
            for changes in ({"expires_at": NOW}, {"base_sha": OTHER}):
                historical = dict(item, **changes)
                with self.subTest(status=item["status"], changes=changes):
                    result = inventory([historical])
                    row = result["rows"][0]
                    self.assertIs(row["stale"], True)
                    self.assertEqual(row["classification"], "stale")
                    self.assertEqual(row["status"], historical["status"])
                    self.assertEqual(row["evidence_ref"], historical["evidence_ref"])
                    self.assert_no_authority(result)
        row = inventory([record(expires_at=NOW + 1)])["rows"][0]
        self.assertIs(row["stale"], False)

    def test_negative_states_remain_explicit_when_stale(self):
        for state in ("unknown", "unsupported", "blocked"):
            with self.subTest(state=state):
                item = record(status=state, source="host_report",
                              evidence_ref="obs.fixture", expires_at=NOW)
                result = inventory([item])
                self.assertEqual(result["rows"][0]["classification"], state)
                self.assertIs(result["rows"][0]["stale"], True)
                self.assert_no_authority(result)

    def test_strict_shapes_identifiers_and_clocks(self):
        missing = record()
        del missing["scope"]
        invalid = [
            None, {}, (), [None], [missing],
            [record(unexpected="fixture")],
            [record(connector="")], [record(capability="has spaces")],
            [record(scope="other")], [record(action="execute")],
            [record(source="guess")], [record(status="fully_authorized")],
            [record(base_sha="x" * 40)], [record(observed_at=True)],
            [record(observed_at=-1)], [record(observed_at=NOW + 1)],
            [record(expires_at=900)], [record(expires_at=899)],
            [record(expires_at=253402300800)],
        ]
        for index, rows in enumerate(invalid):
            with self.subTest(index=index):
                self.assert_rejected(rows)
        for args in ({"trusted_now": True}, {"trusted_now": -1},
                     {"trusted_now": 253402300800}, {"base_sha": "short"}):
            with self.subTest(args=args):
                self.assert_rejected([], **args)

    def test_duplicate_keys_reject_even_if_source_or_revision_changes(self):
        original = record()
        for other in (original.copy(), record(base_sha=OTHER),
                      record(source="catalog", status="catalog",
                             evidence_ref="obs.catalog")):
            with self.subTest(other=other):
                self.assert_rejected([original, other])

    def test_order_is_deterministic_without_mutating_inputs(self):
        rows = [record(capability="z_fetch"), record(capability="a_fetch"),
                record(connector="linear", capability="issue", source="catalog",
                       status="catalog", scope="project_metadata",
                       evidence_ref="obs.linear")]
        before = copy.deepcopy(rows)
        result = inventory(rows)
        self.assertEqual(result, inventory(list(reversed(rows))))
        keys = [(r["connector"], r["capability"], r["action"], r["scope"])
                for r in result["rows"]]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(rows, before)
        result["rows"][0]["status"] = "changed"
        self.assertEqual(rows, before)
        self.assert_no_authority(result)

    def test_bounded_input_is_not_silently_truncated(self):
        rows = [record(capability=f"fixture.{n}") for n in range(256)]
        self.assertEqual(len(inventory(rows)["rows"]), 256)
        self.assert_rejected(rows + [record(capability="fixture.256")])


if __name__ == "__main__":
    unittest.main()
