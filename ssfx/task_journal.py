"""Numbered owner tasks; independent of execution/batch/relay state.
This read-only journal never initiates tasks or asserts acceptance.
"""
import json
from pathlib import Path
import sys

REPORT_STATES = {"delivered", "documented", "tested", "blocked", "cancelled"}
PENDING_STATES = {"queued", "in_progress"}

def validate(journal):
    if type(journal) is not dict or journal.get("schema") != 1 or type(journal.get("tasks")) is not list:
        raise ValueError("invalid journal")
    next_number = None
    for i, t in enumerate(journal["tasks"], 1):
        if type(t) is not dict or type(t.get("number")) is not int or t["number"] != i:
            raise ValueError("non-consecutive or duplicate task")
        if type(t.get("reported")) is not bool:
            raise ValueError("reported must be boolean")
        if not isinstance(t.get("evidence"), list) or not t["evidence"]:
            raise ValueError("missing evidence references")
        if t["reported"]:
            if next_number is not None or t.get("implementation") not in REPORT_STATES:
                raise ValueError("report cannot skip prior tasks or precede outcome")
        else:
            if t.get("implementation") not in PENDING_STATES:
                raise ValueError("unreported task must be queued or in progress")
            if next_number is None:
                next_number = i
            elif t["implementation"] != "queued":
                raise ValueError("later task cannot start before prior report")
    return next_number

def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        raise SystemExit("usage: python -m ssfx.task_journal coordination/task-journal.json")
    journal = json.loads(Path(args[0]).read_text(encoding="utf-8"))
    print(json.dumps({"next_unreported": validate(journal), "launches_agents": False}, ensure_ascii=False))
if __name__ == "__main__":
    main()
