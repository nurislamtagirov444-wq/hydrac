"""Trusted synthetic intent/resource registry, local Store only.

These cases test the helper contract, not integration into the service or
identity, remote effects, real resource capacity, or provider authorization.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from ssfx.relay_vnext.intent_registry import IntentRegistry
from ssfx.relay_vnext.store import Store, RelayError


class IntentRegistryTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "fixture.sqlite"
        self.store = Store(self.path)
        self.registry = IntentRegistry(self.store)
        for resource in ("unit", "other"):
            self.registry.register_resource(resource)
        for subject, resource in (("w1","unit"), ("w2","unit"), ("w3","other")):
            self.registry.register_alias(subject, resource)
        self.intent("i1", "action1")
        self.intent("i2", "action2")
        self.intent("i3", "action3", resource="other")

    def intent(self, intent_id, action_key, *, owner="owner", project="p",
               queue="q", resource="unit", spec="a"*64):
        return self.registry.register_intent(
            intent_id=intent_id, owner_subject=owner, action_key=action_key,
            project=project, queue=queue, resource_id=resource, spec_sha256=spec)

    def args(self, n=1, **overrides):
        args = dict(intent_id=f"i{n}", owner_subject="owner", action_key=f"action{n}",
                    project="p", queue="q", spec_sha256="a"*64,
                    approval_id=f"g{n}", task_id=f"t{n}", recipient=f"w{n}",
                    digest=f"{n}"*64)
        args.update(overrides)
        return args

    def rows(self):
        names = ("fixture_resources", "fixture_resource_aliases", "fixture_intents",
                 "fixture_task_bindings", "approvals", "tasks", "outbox", "facts")
        with closing(sqlite3.connect(self.path)) as db:
            return {name: sorted(db.execute("SELECT * FROM "+name).fetchall(), key=repr)
                    for name in names}

    def submit(self, n):
        args = self.args(n)
        self.registry.bind_task(**args)
        return self.store.submit(args["approval_id"], args["task_id"],
                                 args["recipient"], args["digest"])

    def guarded_claim(self, n):
        with self.store._tx() as db:
            self.registry.must_have_free_resource_in(db, f"t{n}")
            return self.store._claim_in(db, f"t{n}", f"w{n}")

    def guarded_arm(self, n, epoch):
        with self.store._tx() as db:
            self.registry.must_have_free_resource_in(db, f"t{n}")
            return self.store._arm_in(db, f"t{n}", epoch)

    def test_seed_exact_replay_and_resource_aliases_immutable(self):
        before = self.rows()
        self.registry.register_resource("unit")
        self.registry.register_alias("w1","unit")
        self.intent("i1","action1")
        self.assertEqual(self.rows(),before)
        with self.assertRaises(RelayError):
            self.registry.register_alias("w1","other")
        with self.assertRaises(RelayError):
            self.registry.register_alias("w4","missing")
        self.assertEqual(self.rows(),before)

    def test_canonical_owner_action_unique_even_different_id_scope_and_spec(self):
        before = self.rows()
        for overrides in ({}, {"queue":"q2"}, {"project":"p2"}, {"spec":"b"*64},
                          {"resource":"other"}):
            with self.subTest(overrides=overrides), self.assertRaises(RelayError):
                self.intent("new-id","action1",**overrides)
        with self.assertRaises(RelayError):
            self.intent("i1","new-action")
        self.assertEqual(self.rows(),before)

    def test_scope_and_spec_and_alias_must_match_before_core_seed(self):
        before = self.rows()
        for overrides in ({"owner_subject":"other-owner"}, {"action_key":"other-action"},
                          {"project":"x"}, {"queue":"y"}, {"spec_sha256":"b"*64},
                          {"recipient":"w3"}, {"recipient":"unregistered"},
                          {"intent_id":"missing"}):
            with self.subTest(overrides=overrides), self.assertRaises(RelayError):
                self.registry.bind_task(**self.args(**overrides))
        self.assertEqual(self.rows(),before)

    def test_bind_uses_core_approval_once_no_task_or_outbox_and_reopen(self):
        result = self.registry.bind_task(**self.args())
        self.assertEqual((result["intent_id"],result["resource_id"],result["task_id"]),
                         ("i1","unit","t1"))
        self.assertEqual(result["spec_sha256"],"a"*64)
        before = self.rows()
        self.assertEqual(len(before["approvals"]),1)
        self.assertEqual(len(before["fixture_task_bindings"]),1)
        self.assertEqual(before["tasks"],[])
        self.assertEqual(before["outbox"],[])
        peer_store = Store(self.path)
        peer = IntentRegistry(peer_store)
        self.assertEqual(peer.bind_task(**self.args()),result)
        with peer_store._tx(write=False) as db:
            self.assertEqual(peer.binding_in(db,"t1"),result)
        self.assertEqual(self.rows(),before)

    def test_new_task_approval_digest_and_worker_alias_never_rebind_intent(self):
        self.submit(1)
        epoch = self.guarded_claim(1)["epoch"]
        self.assertTrue(self.guarded_arm(1,epoch))
        before = self.rows()
        alias = self.args(approval_id="new-g",task_id="new-t",recipient="w2",digest="f"*64)
        with self.assertRaises(RelayError):
            self.registry.bind_task(**alias)
        self.assertEqual(self.rows(),before)
        self.store.record_fact("t1","N","d"*64)
        self.store.record_fact("t1","L","e"*64)
        self.assertEqual(self.store.snapshot("t1")["state"],"RELEASED")
        after = self.rows()
        with self.assertRaises(RelayError):
            self.registry.bind_task(**alias)
        self.registry.bind_task(**self.args())
        self.assertEqual(self.rows(),after)

    def test_existing_core_approval_is_not_adopted(self):
        self.store.seed_fixture_approval("g1","t1","w1","1"*64)
        before = self.rows()
        with self.assertRaises(RelayError):
            self.registry.bind_task(**self.args())
        self.assertEqual(self.rows(),before)

    def test_duplicate_task_approval_or_digest_across_intents_rejected(self):
        self.registry.bind_task(**self.args())
        before = self.rows()
        for override in ({"task_id":"t1"},{"approval_id":"g1"},{"digest":"1"*64}):
            with self.subTest(override=override), self.assertRaises(RelayError):
                self.registry.bind_task(**self.args(2,**override))
        self.assertEqual(self.rows(),before)

    def test_helper_rollback_is_atomic_with_core_approval(self):
        before = self.rows()
        with self.assertRaises(RuntimeError):
            with self.store._tx() as db:
                self.registry.bind_task_in(db,**self.args())
                self.store._submit_in(db,"g1","t1","w1","1"*64)
                raise RuntimeError("injected fixture rollback")
        self.assertEqual(self.rows(),before)
        self.registry.bind_task(**self.args())
        self.assertEqual(len(self.rows()["approvals"]),1)

    def test_binding_insert_failure_rolls_back_seed(self):
        with self.store._tx() as db:
            db.execute("CREATE TRIGGER fixture_bind_fail BEFORE INSERT ON fixture_task_bindings "
                       "BEGIN SELECT RAISE(ABORT,'fixture bind fault'); END")
        before = self.rows()
        with self.assertRaises(sqlite3.DatabaseError):
            self.registry.bind_task(**self.args())
        self.assertEqual(self.rows(),before)
        with self.store._tx() as db:
            db.execute("DROP TRIGGER fixture_bind_fail")
        self.registry.bind_task(**self.args())
        self.assertEqual(len(self.rows()["fixture_task_bindings"]),1)

    def test_resource_guard_blocks_cross_alias_and_late_conflict_but_not_other(self):
        self.submit(1)
        self.submit(2)
        self.submit(3)
        first = self.guarded_claim(1)
        with self.assertRaises(RelayError):
            self.guarded_claim(2)
        self.assertTrue(self.guarded_arm(1,first["epoch"]))
        with self.assertRaises(RelayError):
            self.guarded_claim(2)
        self.assertEqual(self.guarded_claim(3)["state"],"CLAIMED")
        self.store.record_fact("t1","N","d"*64)
        self.store.record_fact("t1","L","e"*64)
        next_claim = self.guarded_claim(2)
        self.store.record_fact("t1","C","f"*64)
        with self.assertRaises(RelayError):
            self.guarded_arm(2,next_claim["epoch"])
        self.assertFalse(self.store.snapshot("t2")["spent"])

    def test_two_connections_resource_guard_one_claim_winner(self):
        self.submit(1)
        self.submit(2)
        def attempt(n):
            try:
                return self.guarded_claim(n)["state"]
            except RelayError:
                return "denied"
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(attempt,(1,2)),("CLAIMED","denied"))

    def test_unbound_held_core_task_blocks_guard_fail_closed(self):
        self.submit(1)
        self.store.seed_fixture_approval("bare-g","bare-t","bare-w","b"*64)
        self.store.submit("bare-g","bare-t","bare-w","b"*64)
        self.store.claim("bare-t","bare-w")
        with self.assertRaises(RelayError):
            self.guarded_claim(1)
        self.assertEqual(self.store.snapshot("t1")["state"],"QUEUED")

    def test_transaction_helper_requires_correct_store_and_active_tx(self):
        other = Store(self.path.parent / "other.sqlite")
        IntentRegistry(other)
        with other._tx() as db, self.assertRaises(RelayError):
            self.registry.bind_task_in(db,**self.args())
        with closing(self.store._connect()) as db, self.assertRaises(RelayError):
            self.registry.bind_task_in(db,**self.args())
        self.assertEqual(self.rows()["approvals"],[])

    def test_fresh_registry_refuses_preexisting_unbound_ledger(self):
        path = self.path.parent / "legacy.sqlite"
        bare = Store(path)
        bare.seed_fixture_approval("g","t","w","a"*64)
        with self.assertRaises(RelayError):
            IntentRegistry(bare)
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM approvals").fetchone()[0],1)
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE "
                                         "name='fixture_intents'").fetchone())

    def test_strict_ids_and_digests_rejected_without_writes(self):
        before = self.rows()
        for override in ({"task_id":True},{"task_id":"a:b"},{"digest":"A"*64},
                         {"spec_sha256":"a"*63},{"recipient":[]},{"owner_subject":"bad id"}):
            with self.subTest(override=override), self.assertRaises(RelayError):
                self.registry.bind_task(**self.args(**override))
        self.assertEqual(self.rows(),before)


if __name__ == "__main__":
    unittest.main()
