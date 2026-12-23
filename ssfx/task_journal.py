"""Numbered owner tasks; independent of execution/batch/relay state.
This read-only journal never initiates tasks or asserts acceptance.
"""
import json
from pathlib import Path
import sys

# Keep both the documented module entry point and the previous direct-script
# entry point. The shared decoder imports only standard-library modules.
if __package__:
    from .coordination_round import parse_document
else:
    from coordination_round import parse_document

REPORT_STATES = {"delivered", "documented", "tested", "blocked", "cancelled"}
PENDING_STATES = {"queued", "in_progress"}

def validate(journal):
    if (type(journal) is not dict or type(journal.get("schema")) is not int
            or journal["schema"] != 1 or type(journal.get("tasks")) is not list):
        raise ValueError("invalid journal")
    next_number = None
    for i, t in enumerate(journal["tasks"], 1):
        if type(t) is not dict or type(t.get("number")) is not int or t["number"] != i:
            raise ValueError("non-consecutive or duplicate task")
        if type(t.get("reported")) is not bool:
            raise ValueError("reported must be boolean")
        evidence = t.get("evidence")
        if (type(evidence) is not list or not 1 <= len(evidence) <= 64
                or any(type(ref) is not str or not ref.strip() or len(ref) > 2048
                       or any(ord(char) < 32 or ord(char) == 127 for char in ref)
                       for ref in evidence)):
            raise ValueError("invalid evidence references")
        # References are syntactic opaque strings, not proof of authenticity.
        if type(t.get("implementation")) is not str:
            raise ValueError("invalid implementation state")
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
    journal = parse_document(Path(args[0]).read_text(encoding="utf-8"))
    print(json.dumps({"next_unreported": validate(journal), "launches_agents": False}, ensure_ascii=False))
if __name__ == "__main__":
    main()
