"""Offline context budget contract: synthetic data only, no token/model calls."""
import json
import unittest

from ssfx.context_budget import ContextError, ContextRecord, pack_context


def rec(rid, content, *, revision="v1", kind="context", authority="data",
        scope=("reader",), provenance=None, depends_on=()):
    return ContextRecord(record_id=rid, revision=revision, kind=kind, authority=authority,
                         scope=scope, content=content, provenance=provenance or ("source-" + rid,),
                         depends_on=depends_on)


def pack(records, **changes):
    args = dict(recipient="reader", query="queue test", required_ids=(),
                current_revisions={r.record_id: "v1" for r in records}, max_bytes=20000)
    args.update(changes)
    return pack_context(records, **args)


class ContextBudgetTests(unittest.TestCase):
    def rejected(self, code, fn, *args, **kwargs):
        with self.assertRaises(ContextError) as cx:
            fn(*args, **kwargs)
        self.assertEqual(cx.exception.code, code)
        self.assertEqual(str(cx.exception), code)

    def test_exact_pins_and_required_evidence_closure(self):
        rows = [rec("goal", "Audit queue", kind="goal", authority="owner"),
                rec("constraint", "НЕ отправлять и не повторять; XHigh ≠ attested",
                    kind="constraint", authority="policy"),
                rec("blocker", "Outcome UNKNOWN; cancel remains in force", kind="uncertainty",
                    authority="verified", depends_on=(("proof", "v1"),)),
                rec("proof", "Exact run SHA, no live confirmation", kind="evidence",
                    authority="verified", depends_on=(("source", "v1"),)),
                rec("source", "Model selection observed; runtime mode not confirmed",
                    kind="evidence", authority="verified"),
                rec("noise", "Unrelated garden")]
        out = pack(rows)
        self.assertEqual(out["selected_ids"], ["blocker", "constraint", "goal", "proof", "source"])
        prompt = json.loads(out["prompt"])
        texts = {o["id"]: g["content"] for g in prompt["records"] for o in g["origins"]}
        for row in rows[:-1]:
            self.assertEqual(texts[row.record_id], row.content)
        self.assertEqual(out["omitted"], [{"id": "noise", "revision": "v1", "reason": "irrelevant"}])

    def test_required_overflow_fails_closed_instead_of_truncating(self):
        rows = [rec("pin", "Never authorize payment. " * 40, kind="constraint", authority="owner")]
        out = pack(rows)
        self.rejected("required_overflow", pack, rows, max_bytes=out["packed_bytes"] - 1)
        self.assertEqual(pack(rows, max_bytes=out["packed_bytes"])["prompt"], out["prompt"])

    def test_missing_or_inaccessible_required_evidence_fails_without_leak(self):
        private = rec("hidden-id", "PRIVATE PAYLOAD", scope=("other",))
        public = rec("goal", "Exact result needed", kind="goal", authority="owner",
                     depends_on=(("hidden-id", "v1"),))
        self.rejected("required_unavailable", pack, [public, private])
        self.rejected("required_unavailable", pack, [private], required_ids=("hidden-id",))
        self.rejected("required_unavailable", pack, [public])
        stale = rec("proof", "Old proof", revision="v0", kind="evidence")
        self.rejected("required_unavailable", pack, [stale], required_ids=("proof",))

    def test_scope_and_dependency_filter_before_ranking_or_metadata(self):
        visible = rec("visible", "queue test current", kind="evidence")
        blocked = rec("partial", "queue test", depends_on=(("hidden-id", "v1"),))
        hidden = rec("hidden-id", "queue test PRIVATE PAYLOAD", scope=("other",))
        rows = [visible, blocked, hidden]
        out = pack(rows)
        self.assertEqual(out["selected_ids"], ["visible"])
        self.assertEqual(out["omitted"], [{"id": "partial", "revision": "v1",
                                           "reason": "dependency_unavailable"}])
        self.assertEqual(out["baseline_bytes"], pack([visible])["baseline_bytes"])
        self.assertNotIn("hidden-id", repr(out))
        self.assertNotIn("PRIVATE", repr(out))
        self.assertEqual(out, pack([visible, blocked, rec("hidden-id", "longer secret",
                                                         scope=("other",))]))
        # An inaccessible colliding ID cannot disturb an authorized current record.
        other_same_id = rec("visible", "private alternate", scope=("other",))
        self.assertEqual(pack([visible]), pack([visible, other_same_id]))

    def test_recipient_binding_without_disclosing_other_scope_members(self):
        pin = rec("pin", "Never authorize payment", kind="constraint", authority="owner",
                  scope=("reader", "private-peer"))
        own = rec("own", "queue test", scope=("reader",))
        out = pack([pin, own], required_ids=("pin",))
        self.assertEqual(json.loads(out["prompt"])["recipient"], "reader")
        self.assertNotIn("private-peer", repr(out))
        peer = pack([pin, own], recipient="private-peer", required_ids=("pin",))
        self.assertEqual(json.loads(peer["prompt"])["recipient"], "private-peer")
        self.assertEqual(peer["selected_ids"], ["pin"])
        self.assertNotIn("own", [x["id"] for x in peer["omitted"]])
        self.rejected("required_unavailable", pack, [pin], recipient="other",
                      required_ids=("pin",))
        stale = rec("must-current", "NO SEND", revision="v0", kind="constraint",
                    authority="owner")
        self.rejected("required_unavailable", pack, [stale],
                      required_ids=("must-current",),
                      current_revisions={"must-current": "v1"})

    def test_exact_dedup_preserves_per_record_provenance_no_semantic_merge(self):
        rows = [rec("a", "queue test exact", provenance=("one",)),
                rec("b", "queue test exact", provenance=("two",)),
                rec("c", "queue test exact", authority="verified"),
                rec("d", "queue test exact", scope=("reader", "peer")),
                rec("e", "queue test not exact"),
                rec("f", "queue test exact", revision="v2")]
        revs = {r.record_id: r.revision for r in rows}
        out = pack(rows, current_revisions=revs)
        groups = json.loads(out["prompt"])["records"]
        self.assertEqual(len(groups), 5)
        merged = [g for g in groups if len(g["origins"]) == 2][0]
        self.assertEqual(merged["origins"], [{"id": "a", "provenance": ["one"]},
                                               {"id": "b", "provenance": ["two"]}])
        self.assertEqual(out["selected_ids"], list("abcdef"))
        self.assertTrue(out["reduced"])
        self.rejected("record_collision", pack, [rows[0], rec("a", "queue test conflicting")])
        self.assertNotIn("OLD", pack([rows[0], rec("a", "OLD", revision="v0")])["prompt"])

    def test_deterministic_ranking_whole_chunks_and_dependency_budget(self):
        rows = [rec("pin", "required", kind="constraint", authority="owner"),
                rec("a", "queue test " + "A" * 150),
                rec("b", "queue test " + "B" * 150),
                rec("c", "queue " + "C" * 150)]
        target = pack(rows[:2])["packed_bytes"]
        out = pack(rows, max_bytes=target)
        self.assertEqual(out["selected_ids"], ["a", "pin"])
        self.assertEqual(out, pack(list(reversed(rows)), max_bytes=target))
        self.assertLessEqual(out["packed_bytes"], target)
        self.assertIn(rows[1].content, out["prompt"])
        self.assertNotIn(rows[2].content, out["prompt"])
        dep = rec("dep", "D" * 300, kind="evidence")
        child = rec("child", "queue test", depends_on=(("dep", "v1"),))
        enough = pack([child, dep])
        self.assertEqual(enough["selected_ids"], ["child", "dep"])
        too_small = pack([child, dep], max_bytes=enough["packed_bytes"] - 1)
        self.assertEqual(too_small["selected_ids"], [])
        self.assertNotIn("D" * 300, too_small["prompt"])

    def test_unicode_bytes_are_exact_proxy_not_tokens_or_quality(self):
        rows = [rec("pin", "Запрет 🚫 中文", kind="constraint", authority="owner")]
        out = pack(rows, query="Café")
        self.assertEqual(out["packed_bytes"], len(out["prompt"].encode("utf-8")))
        self.assertGreater(out["packed_bytes"], len(out["prompt"]))
        self.assertEqual(out["metric"], "utf8_bytes")
        self.assertFalse(out["tokens_measured"])
        self.assertFalse(out["model_quality_measured"])
        self.assertEqual(out["baseline_bytes"], out["packed_bytes"])
        self.assertEqual(out["bytes_saved"], 0)
        self.assertFalse(out["reduced"])
        self.rejected("required_overflow", pack, rows, query="Café",
                      max_bytes=out["packed_bytes"] - 1)

    def test_repeated_delivery_same_record_id_is_idempotent(self):
        row = rec("replayed", "queue test " + "A" * (65536 - 11))
        single = pack([row], max_bytes=100000)
        # 65 duplicate deliveries previously exceeded 4 MiB despite one logical record.
        self.assertEqual(pack([row] * 65, max_bytes=100000), single)
        self.assertEqual(single["bytes_saved"], 0)

    def test_baseline_counts_serialized_provenance_and_exact_current_revision(self):
        rows = [rec("a", "queue test", provenance=("one", "two")),
                rec("b", "queue test", provenance=("source-three",)),
                rec("a", "stale", revision="v0")]
        out = pack(rows)
        single = [{"kind": r.kind, "authority": r.authority, "revision": r.revision,
                   "content": r.content, "origins": [{"id": r.record_id,
                                                        "provenance": list(r.provenance)}],
                   "depends_on": list(r.depends_on)} for r in rows[:2]]
        expected = len(json.dumps({"recipient": "reader", "query": "queue test", "records": single},
                                  ensure_ascii=False, sort_keys=True,
                                  separators=(",", ":"), allow_nan=False).encode("utf-8"))
        self.assertEqual(out["baseline_bytes"], expected)
        self.assertEqual(out["bytes_saved"], out["baseline_bytes"] - out["packed_bytes"])
        self.assertEqual(out["reduced"], out["bytes_saved"] > 0)


if __name__ == "__main__":
    unittest.main()
