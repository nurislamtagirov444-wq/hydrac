"""Offline strict numbered journal regression tests."""
import unittest

from ssfx.task_journal import validate


def journal():
    return {"schema": 1, "tasks": [
        {"number": 1, "reported": True, "implementation": "tested",
         "evidence": ["fixture-1"]},
        {"number": 2, "reported": False, "implementation": "in_progress",
         "evidence": ["fixture-2"]},
    ]}


class StrictJournalTests(unittest.TestCase):
    def test_exact_schema_type(self):
        for schema in (True, 1.0, "1", [], None):
            with self.subTest(schema=schema), self.assertRaises(ValueError):
                validate(dict(journal(), schema=schema))

    def test_malformed_implementation_evidence(self):
        for field, values in (
            ("implementation", ([], {}, 1, True, None)),
            ("evidence", ([None], [{}], [1], [True], [""], ["  "],
                          ["reference\nsecond"], ["x" * 2049], ["fixture"] * 65)),
        ):
            for value in values:
                data = journal()
                data["tasks"][0][field] = value
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    validate(data)

    def test_valid_next_task(self):
        self.assertEqual(validate(journal()), 2)


if __name__ == "__main__":
    unittest.main()
