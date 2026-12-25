import json
import unittest

from ssfx.lean.cards import build_card

SHA = "ad8a3f61df0867e60f8e027f6f6910aa35f50b12"
BASE = "https://github.com/nurislamtagirov444-wq/hydrac"


class CardsTests(unittest.TestCase):
    def setUp(self):
        self.t = dict(id="T-01", goal="Проверить сборку", acceptance="Тесты прошли",
                      constraints=["Без сети"], paths=["docs/intro.md"],
                      evidence=[BASE + "/pull/12"], privacy="public")
        self.p = dict(id="T-01", dot="D3", paths=["docs/intro.md"], points=5)

    def card(self):
        return build_card(self.t, self.p, SHA, True)

    def test_roundtrip(self):
        r = self.card()
        self.assertEqual(set(r), {"draft", "compact", "compact_bytes", "pretty_bytes", "byte_delta"})
        expect = {k:v for k,v in self.t.items() if k != "privacy"}
        expect.update(schema="ssfx.lean.card.v1", draft_only=True, dispatch=False,
                      source_sha=SHA, dot="D3", points=5)
        self.assertEqual(expect, json.loads(r["compact"]))
        self.assertEqual(expect, r["draft"])
        self.assertIn("Проверить", r["compact"])
        self.assertEqual(r["compact_bytes"], len(r["compact"].encode()))
        self.assertEqual(r["pretty_bytes"], len(json.dumps(expect, ensure_ascii=False, indent=2).encode()))
        self.assertEqual(r["byte_delta"], r["pretty_bytes"] - r["compact_bytes"])

    def test_canonical_and_owned(self):
        r = self.card()
        self.t["paths"].append("different")
        self.assertEqual(r["draft"]["paths"], ["docs/intro.md"])
        self.t["paths"].pop()
        self.assertEqual(build_card(dict(reversed(list(self.t.items()))), self.p, SHA, True), r)

    def test_no_implicit_approval(self):
        for v in (1, "true", [], None, False):
            with self.subTest(v=v), self.assertRaises(ValueError):
                build_card(self.t, self.p, SHA, v)
        self.t["privacy"] = "private"
        with self.assertRaises(ValueError):
            self.card()

    def test_exact_fields(self):
        for obj in (self.t, self.p):
            obj["permission"] = True
            with self.assertRaises(ValueError):
                self.card()
            del obj["permission"]
            before = obj.pop("id")
            with self.assertRaises(ValueError):
                self.card()
            obj["id"] = before

    def test_refs(self):
        for ref in (BASE+"/issues/2", BASE+"/commit/"+SHA, BASE+"/actions/runs/528", BASE+"/blob/"+SHA+"/docs/a.md"):
            self.t["evidence"] = [ref]
            self.card()
        for ref in (BASE+".evil/issues/2", BASE+"/issues/2?t=abc", BASE+"/issues/2#secret", BASE+"/issues/2/../2", BASE+"/pull/%32", BASE+"/raw/HEAD/a", "file:///etc", "https://github.com@elsewhere.test/anything"):
            self.t["evidence"] = [ref]
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                self.card()

    def test_paths(self):
        for p in ("/tmp/a", "../x", "a//b", "C:/a", "foo\\bar", "a/./b", "AUX.txt", "a./b", ".git/config"):
            self.t["paths"] = self.p["paths"] = [p]
            with self.subTest(path=p), self.assertRaises(ValueError):
                self.card()
        self.t["paths"] = self.p["paths"] = ["src/ab", "src/AB"]
        with self.assertRaises(ValueError):
            self.card()

    def test_proposal_bindings(self):
        for key,value in (("id","T-02"), ("paths",["docs/else.md"]), ("points",True), ("points",101), ("points",0), ("dot","external")):
            before = self.p[key]
            self.p[key] = value
            with self.subTest(key=key,value=value), self.assertRaises(ValueError):
                self.card()
            self.p[key] = before

    def test_bounded_text(self):
        for goal in ("", " ", "a"*10000, "a\x00b", "x\u202eb", "\ud800", "token=examplevalue", "Authorization: Bearer synthetic"):
            self.t["goal"] = goal
            with self.subTest(goal=goal[:16]), self.assertRaises(ValueError):
                self.card()

    def test_ref_in_prose_rejected(self):
        for field in ("goal","acceptance","constraints"):
            old = self.t[field]
            self.t[field] = ["see https://elsewhere.test"] if field=="constraints" else "see https://elsewhere.test"
            with self.assertRaises(ValueError):
                self.card()
            self.t[field]=old

    def test_sha_and_id(self):
        for sha in (SHA.upper(), SHA[:-1], 40, None, "a"*40+"\n"):
            with self.subTest(sha=sha), self.assertRaises(ValueError):
                build_card(self.t, self.p, sha, True)
        for id_ in ("Д1", "", "a"*200, "a/b"):
            self.t["id"] = self.p["id"] = id_
            with self.subTest(id=id_), self.assertRaises(ValueError):
                self.card()

    def test_list_types(self):
        for k,v in (("constraints", "none"), ("constraints", [None]), ("evidence", {}), ("paths", [])):
            self.t[k] = v
            if k=="paths":
                self.p[k] = v
            with self.subTest(field=k), self.assertRaises(ValueError):
                self.card()
            self.setUp()

    def test_planner_path_boundaries(self):
        for path in ("a" * 200, "a/" + "b" * 238):
            self.t["paths"] = self.p["paths"] = [path]
            self.assertEqual(self.card()["draft"]["paths"], [path])
        self.t["paths"] = self.p["paths"] = ["a/" + "b" * 239]
        with self.assertRaises(ValueError):
            self.card()
