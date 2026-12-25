"""Read-only local entrypoint for Multibrain Lean. Never a dispatch or auth grant."""
import json
import sys
from pathlib import Path
from .planner import plan
from .cards import build_card
from .meter import summarize
from .watch import decide
from .report import render

_MAX = 1_048_576

def _unique(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key")
        out[key] = value
    return out

def _bad_constant(value):
    raise ValueError("nonfinite JSON value")

def load_request(path):
    try:
        p = Path(path)
        if not p.is_file() or p.stat().st_size > _MAX:
            raise ValueError("request unavailable")
        with p.open("rb") as f:
            raw = f.read(_MAX + 1)
        if len(raw) > _MAX:
            raise ValueError("request too large")
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique,
                          parse_constant=_bad_constant)
    except (OSError, UnicodeError, RecursionError, json.JSONDecodeError) as err:
        raise ValueError("invalid input") from err

def evaluate(request):
    if type(request) is not dict or set(request) != {"schema","snapshot","records","watch","card_inputs"} or request["schema"] != "ssfx.lean.request.v1":
        raise ValueError("invalid request")
    advice = plan(request["snapshot"])
    metrics = summarize(request["records"])
    watch = decide(request["watch"])
    if watch["action"] == "hold":
        # A global stop takes precedence over every new proposal and card.
        advice = dict(advice, proposals=[], holds=advice["holds"] + [
            {"id": p["id"], "reason": "global_hold"} for p in advice["proposals"]])
    proposed = {p["id"]: p for p in advice["proposals"]}
    tasks = {t["id"]: t for t in request["snapshot"]["tasks"]}
    inputs = request["card_inputs"]
    if type(inputs) is not list or len(inputs) > len(proposed):
        raise ValueError("invalid card input")
    cards, seen = [], set()
    for entry in inputs:
        if type(entry) is not dict or set(entry) != {"public_ok","task"} or type(entry["task"]) is not dict:
            raise ValueError("invalid card input")
        task = entry["task"]
        tid = task.get("id")
        if type(tid) is not str or tid not in proposed or tid in seen:
            raise ValueError("card task is not a unique proposal")
        if task.get("privacy") != tasks[tid]["privacy"]:
            raise ValueError("scope mismatch")
        seen.add(tid)
        cards.append(build_card(task, proposed[tid], advice["source_sha"], entry["public_ok"]))
    return {"schema":"ssfx.lean.output.v1","advisory_only":True,"dispatch":False,
            "advice":advice,"metrics":metrics,"watch":watch,"cards":cards,
            "owner_report":render(advice,metrics,watch)}

def main(argv=None):
    # The owner report and machine output are UTF-8 even on Windows CI pipes.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="strict")
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) not in (1,2) or (len(args)==2 and args[1]!="--json"):
        print("Использование: python -m ssfx.lean INPUT.json [--json]",file=sys.stderr)
        return 2
    try:
        output = evaluate(load_request(args[0]))
    except (ValueError,TypeError,KeyError,OverflowError,RecursionError):
        print("Вход не прошёл проверку. Ничего не отправлено. Проверьте снимок данных.",file=sys.stderr)
        return 2
    if len(args)==2:
        print(json.dumps(output,ensure_ascii=False,allow_nan=False,indent=2))
    else:
        print(output["owner_report"])
    return 0
