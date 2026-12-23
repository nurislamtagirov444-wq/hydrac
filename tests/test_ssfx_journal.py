import copy
import json
from pathlib import Path
import unittest
from ssfx.task_journal import validate

class JournalTest(unittest.TestCase):
    def setUp(self):
        self.journal = json.loads((Path(__file__).resolve().parents[1] / "coordination/task-journal.json").read_text(encoding="utf-8"))
    def test_current_journal(self):
        self.assertEqual(validate(self.journal), next((t["number"] for t in self.journal["tasks"] if not t["reported"]), None))
    def unfinished(self):
        j=copy.deepcopy(self.journal)
        j["tasks"]=j["tasks"][:6]
        j["tasks"][-1].update(reported=False,implementation="in_progress")
        return j
    def test_skip_is_rejected(self):
        j=self.unfinished()
        j["tasks"].append({"number":7,"reported":True,"implementation":"tested","evidence":["fixture"]})
        with self.assertRaises(ValueError): validate(j)
    def test_later_task_cannot_launch(self):
        j=self.unfinished()
        j["tasks"].append({"number":7,"reported":False,"implementation":"in_progress","evidence":["fixture"]})
        with self.assertRaises(ValueError): validate(j)
    def test_queue_is_permitted(self):
        j=self.unfinished()
        j["tasks"].append({"number":7,"reported":False,"implementation":"queued","evidence":["fixture"]})
        self.assertEqual(validate(j),6)
    def test_example_number_not_task(self):
        j=self.unfinished()
        j["tasks"].append({"number":100,"reported":False,"implementation":"queued","evidence":["fixture"]})
        with self.assertRaises(ValueError): validate(j)
    def test_all_reported(self):
        j=self.unfinished()
        j["tasks"][-1].update(reported=True,implementation="tested")
        self.assertIsNone(validate(j))
