"""Generate the self-contained read-only Z5 dashboard."""
from pathlib import Path
import json
from datetime import datetime
from ssfx.task_protocol import compile_task

ROOT = Path(__file__).resolve().parent
def build():
    snapshot = json.loads((ROOT / "coordination/snapshot-z5.json").read_text(encoding="utf-8"))
    datetime.fromisoformat(snapshot["as_of"].replace("Z", "+00:00"))
    if sorted(t["id"] for t in snapshot["teams"]) != ["A", "B", "C"]:
        raise ValueError("expected A/B/C")
    for team in snapshot["teams"]:
        if team["subscription"] not in {"verified", "not_confirmed"}:
            raise ValueError("invalid GitHub event status")
        if team["subscription"] != "verified" and team["observed_workers"] is not None:
            raise ValueError("unverified team count")
    protocol = snapshot["protocol"]
    compiled = compile_task(protocol["example_task"], protocol["example_route"])
    assert compiled["mode"] == "compiled"
    payload = json.dumps(snapshot, ensure_ascii=True, allow_nan=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    template = (ROOT / "coordination/hub_dashboard.html").read_text(encoding="utf-8")
    marker = "__SSFX_SNAPSHOT__"
    if template.count(marker) != 1:
        raise ValueError("invalid snapshot marker")
    dest = ROOT / "dist/ssfx-command-hub.html"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(template.replace(marker, payload), encoding="utf-8")
    print(dest)
    return dest

if __name__ == "__main__":
    build()
