"""Black-box acceptance checks for the advisory planner; no IO."""
import copy
import unittest
from ssfx.lean.planner import plan

DOTS = ["D1", "D2", "D3", "D4"]
SHA = "a" * 40


def work(id, **changes):
    return dict(dict(id=id, status="queued", owner=None, allowed_dots=DOTS[:],
                     privacy="public", paths=["src/" + id], depends=[], points=1),
                **changes)


def data(*tasks):
    return dict(schema="ssfx.lean.plan.v1", source_sha=SHA, max_parallel=4,
                workers=[dict(dot=d, status="available", observed=True,
                              assigned_points=0, capacity_points=20) for d in DOTS],
                tasks=list(tasks))


class Planner(unittest.TestCase):
    def test_pure_exact_response_and_normal_tie(self):
        s=data(work("A")); baseline=copy.deepcopy(s); a=plan(s)
        self.assertEqual(s,baseline); self.assertEqual(a, {
            "schema":"ssfx.lean.advice.v1","source_sha":SHA,"advisory_only":True,
            "dispatch":False,"proposals":[{"id":"A","dot":"D1","paths":["src/A"],"points":1}],
            "holds":[],"active":0,"closed":0,"weights":{"D1":20,"D2":40,"D3":20,"D4":20}})
        a["proposals"][0]["paths"].append("else"); self.assertEqual(s,baseline)

    def test_weighted_selection(self):
        s=data(work("A")); 
        for w in s["workers"]: w["assigned_points"]=5
        self.assertEqual(plan(s)["proposals"][0]["dot"],"D2")

    def test_one_slot_each_and_order_independent(self):
        s=data(*(work(c) for c in "edcba")); p=plan(s)
        s["tasks"].reverse(); s["workers"].reverse(); self.assertEqual(p,plan(s))
        self.assertEqual(len(set(x["dot"] for x in p["proposals"])),4)
        self.assertEqual(len(p["holds"]),1)

    def test_pinned_no_fallback(self):
        for status in ("busy","limited","blocked","unknown"):
            s=data(work("A",owner="D2")); s["workers"][1]["status"]=status
            self.assertEqual(plan(s)["proposals"],[])

    def test_capacity_observation_denial(self):
        s=data(work("A",allowed_dots=["D2"],points=4))
        s["workers"][1]["observed"]=False; self.assertFalse(plan(s)["proposals"])
        s["workers"][1].update(observed=True,capacity_points=3);self.assertFalse(plan(s)["proposals"])

    def test_private_local_only(self):
        for kw in [dict(owner="D4"),dict(allowed_dots=["D4"])]:
            s=data(work("A",privacy="private",**kw)); self.assertFalse(plan(s)["proposals"])
        self.assertEqual(plan(data(work("A",privacy="private")))["proposals"][0]["dot"],"D1")

    def test_known_sticky_locks(self):
        for status in ("unknown","claimed","delivered","blocked"):
            s=data(work("a",status=status,owner="D1",paths=["dir"]),
                   work("b",paths=["DIR/sub"]),work("c",owner="D1"))
            p=plan(s); self.assertEqual(p["active"],1); self.assertFalse(p["proposals"])

    def test_ownerless_sticky_consumes_slot(self):
        s=data(work("a",status="unknown"),work("b")); s["max_parallel"]=1
        self.assertFalse(plan(s)["proposals"])

    def test_depends_on_actual_completion_not_proposal(self):
        s=data(work("a"),work("b",depends=["a"]))
        self.assertEqual([x["id"] for x in plan(s)["proposals"]],["a"])
        for state in ("closed","verified"):
            s["tasks"][0]["status"]=state
            self.assertEqual([x["id"] for x in plan(s)["proposals"]],["b"])

    def test_conflicting_pending_paths_and_segment_prefix(self):
        p=plan(data(work("a",paths=["src/Game"]),work("b",paths=["Src/game/sound"]),
                    work("c",paths=["src/gameplay"])))
        self.assertEqual([x["id"] for x in p["proposals"]],["a","c"])

    def test_cyclic_unknown_duplicate_dependencies(self):
        for dependencies in (["b"],["ghost"],["b","b"]):
            s=data(work("a",depends=dependencies),work("b",depends=["a"]))
            with self.assertRaises(ValueError): plan(s)

    def test_bad_field_types_and_unrecognized_fields(self):
        for key,v in [("schema",None),("source_sha","F"*40),("source_sha","a"*39),
                      ("max_parallel",True),("max_parallel",5),("extra","ignored")]:
            s=data(work("a")); s[key]=v
            with self.assertRaises(ValueError): plan(s)
        for key,v in [("points",True),("points",0),("points",101),("id","../bad"),
                      ("status",[]),("owner",{}),("allowed_dots",["D1","D1"]),("extra",1)]:
            s=data(work("a")); s["tasks"][0][key]=v
            with self.assertRaises(ValueError): plan(s)
        for key,v in [("dot","D2"),("observed",1),("assigned_points",True),
                      ("capacity_points",1000001),("status",[])]:
            s=data(); s["workers"][0][key]=v
            with self.assertRaises(ValueError): plan(s)

    def test_bad_paths(self):
        for paths in [["/absolute"],["A\\B"],["a//b"],["."],["a/../b"],
                      ["C:evil"],["a/"],["A","a/b"],["A","a"],["a/\u0000"]]:
            s=data(work("x",paths=paths))
            with self.assertRaises(ValueError): plan(s)

    def test_missing_workers_and_duplicate_tasks(self):
        with self.assertRaises(ValueError): plan(data(work("x"),work("x")))
        s=data(); s["workers"].pop()
        with self.assertRaises(ValueError): plan(s)


if __name__=="__main__":
    unittest.main()
