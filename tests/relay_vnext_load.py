"""Opt-in large SQLite fixture gate: 10,000 tasks across 100 logical lanes.

This deliberately is NOT a test_*.py test discovery module. Run in a separate
job. No real account, command, provider, connector, network call, or remote
receipt is exercised. Up to eight OS threads execute 100 synthetic lanes;
they are NOT 100 concurrent model agents or 100 simultaneous SQLite writers.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
import math
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ssfx.relay_vnext.store import RelayError, Store

TASKS = 10_000
LANES = 100
PER_LANE = 100
OUTCOMES = Counter({"RELEASED": 9990, "UNKNOWN": 5, "CONFLICT": 5})
FACT_COUNTS = Counter({"C": 5010, "E": 5000, "N": 4995, "L": 4990})
OUTCOME_COUNTS = Counter({"C+E": 5000, "N+L": 4990, "C-only": 5, "C+N": 5})


def require(condition, message):
    # Not a bare assert; checks stay active under python -O.
    if not condition:
        raise AssertionError(message)


def digest(s):
    return sha256(s.encode("ascii")).hexdigest()


def recipient(lane):
    return f"load-fixture-{lane + 1:03}"


def binding(lane, seq, *, probe=False):
    key = f"{lane + 1:03}-{seq + 1:03}"
    kind = "load-probe" if probe else "load"
    task = f"{kind}-task-{key}"
    return (f"{kind}-grant-{key}", task, recipient(lane),
            digest(f"relay-vnext-fixture-action:{task}"))


def planned(lane, seq):
    # Last job of 10 lanes remains held. All earlier tasks are released.
    if seq == 99 and 90 <= lane < 95:
        return "UNKNOWN", "C", "C-only"
    if seq == 99 and 95 <= lane < 100:
        return "CONFLICT", "CN", "C+N"
    if seq % 2 == 0:
        return "RELEASED", "CE", "C+E"
    return "RELEASED", "NL", "N+L"


def evidence(task, labels):
    return {f: digest(f"relay-vnext-fixture-evidence:{task}:{f}") for f in labels}


def validate(view, b, state, *, held, spent, facts, epoch=None):
    task = b[1]
    actual = (view["approval_id"], view["task_id"], view["recipient"], view["digest"])
    require(actual == b, f"{task}: immutable binding mismatch")
    require(view["state"] == state, f"{task}: expected {state}, got {view['state']}")
    require(view["held"] is held and view["spent"] is spent, f"{task}: wrong held or spent")
    require(view["facts"] == facts, f"{task}: evidence map mismatch")
    require(type(view["epoch"]) is int and view["epoch"] >= 0, f"{task}: bad epoch")
    require(type(view["revision"]) is int and view["revision"] > 0, f"{task}: bad revision")
    if epoch is not None:
        require(view["epoch"] == epoch, f"{task}: epoch changed")


def quantile95(values):
    require(bool(values), "empty latency sample")
    return round(sorted(values)[math.ceil(len(values) * 0.95) - 1], 6)


def measure(db, parallelism):
    Store(db)  # Create schema before starting the bounded pool.
    # Prove overlap of the first batch of lane threads without starting 100
    # simultaneous SQLite writers. Each thread owns its own Store handle.
    opening = threading.Barrier(parallelism, timeout=60)
    meter_lock = threading.Lock()
    active = peak_active = 0
    used_threads = set()

    def run_lane(lane):
        nonlocal active, peak_active
        with meter_lock:
            active += 1
            peak_active = max(peak_active, active)
            used_threads.add(threading.get_ident())
        try:
            if lane < parallelism:
                opening.wait()
            store = Store(db)
            counts = Counter()
            fact_counts = Counter()
            classifications = Counter()
            snapshots = []
            durations = []
            for seq in range(PER_LANE):
                t0 = time.perf_counter()
                b = binding(lane, seq)
                _, task, r, _ = b
                state, labels, category = planned(lane, seq)
                ev = evidence(task, labels)

                store.seed_fixture_approval(*b)
                counts["seeded"] += 1
                queued = store.submit(*b)
                validate(queued, b, "QUEUED", held=False, spent=False,
                         facts={}, epoch=0)
                counts["submitted"] += 1

                claimed = store.claim(task, r)
                validate(claimed, b, "CLAIMED", held=True, spent=False, facts={})
                epoch = claimed["epoch"]
                require(epoch > 0, f"{task}: no claim epoch")
                counts["claimed"] += 1

                require(store.arm(task, epoch) is True, f"{task}: first arm not accepted")
                counts["arm_winners"] += 1
                for f, h in ev.items():
                    store.record_fact(task, f, h)
                    fact_counts[f] += 1
                require(store.arm(task, epoch) is False, f"{task}: repeated arm accepted")
                counts["arm_replays_denied"] += 1

                final = store.snapshot(task)
                validate(final, b, state, held=(state != "RELEASED"),
                         spent=True, facts=ev, epoch=epoch)
                require(final["revision"] > claimed["revision"], f"{task}: revision did not advance")
                counts[state] += 1
                classifications[category] += 1
                snapshots.append(final)
                durations.append(time.perf_counter() - t0)
            return lane, counts, fact_counts, classifications, snapshots, durations
        finally:
            with meter_lock:
                active -= 1

    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=parallelism) as pool:
        results = list(pool.map(run_lane, range(LANES)))
    elapsed = time.perf_counter() - t0
    require(active == 0, "lane accounting did not return to zero")
    require(peak_active == parallelism, "lane overlap not observed")
    require(len(used_threads) == parallelism, "executor thread count mismatch")

    counts = Counter()
    facts = Counter()
    classifications = Counter()
    snapshots = {}
    durations = []
    per_recipient = Counter()
    require({x[0] for x in results} == set(range(LANES)), "missing or duplicate logical lane")
    for lane, cc, ff, kk, views, latencies in results:
        require(len(views) == len(latencies) == PER_LANE, f"lane {lane}: incompletely measured")
        counts.update(cc)
        facts.update(ff)
        classifications.update(kk)
        durations.extend(latencies)
        for view in views:
            task = view["task_id"]
            require(task not in snapshots, f"{task}: duplicate local result")
            snapshots[task] = view
            per_recipient[view["recipient"]] += 1

    expected_counts = dict(OUTCOMES)
    expected_counts.update({k: TASKS for k in ("seeded", "submitted", "claimed",
                                                "arm_winners", "arm_replays_denied")})
    require(counts == Counter(expected_counts), f"operation/state counters: {dict(counts)}")
    require(facts == FACT_COUNTS, f"fact counters: {dict(facts)}")
    require(classifications == OUTCOME_COUNTS, f"outcome classes: {dict(classifications)}")
    require(per_recipient == Counter({recipient(i): PER_LANE for i in range(LANES)}),
            f"incorrect per-recipient counts: {dict(per_recipient)}")
    require(len(snapshots) == len(durations) == TASKS, "lost result or latency sample")
    require(len({v["approval_id"] for v in snapshots.values()}) == TASKS, "duplicate grant")
    require(len({v["digest"] for v in snapshots.values()}) == TASKS, "duplicate action")
    require(sum(v["held"] is True for v in snapshots.values()) == 10, "held count mismatch")
    require(sum(v["spent"] is True for v in snapshots.values()) == TASKS, "spent count mismatch")

    return (snapshots, {"primary_counts": dict(counts), "facts": dict(facts),
                         "outcome_classes": dict(classifications),
                         "per_recipient": dict(per_recipient), "lane_threads_used": len(used_threads),
                         "peak_concurrent_lane_threads": peak_active,
                         "round_seconds": round(elapsed, 6),
                         "p95_task_round_seconds": quantile95(durations)})


def verify_reopen(db, snapshots):
    # Read a completely new store handle and compare all expected bindings
    # and fact hashes, not a random sample. Also verify the actual fixture
    # ledger cardinalities: one durable task, grant and outbox row per action.
    t0 = time.perf_counter()
    s = Store(db)
    for lane in range(LANES):
        for seq in range(PER_LANE):
            b = binding(lane, seq)
            task = b[1]
            state, labels, _ = planned(lane, seq)
            view = s.snapshot(task)
            validate(view, b, state, held=(state != "RELEASED"), spent=True,
                     facts=evidence(task, labels))
            require(view == snapshots.get(task), f"{task}: lost/changed durable snapshot after reopen")

    with closing(sqlite3.connect(Path(db).absolute().as_uri() + "?mode=ro", uri=True)) as conn:
        counts = conn.execute("""SELECT count(*), count(DISTINCT task_id),
                                 count(DISTINCT approval_id), count(DISTINCT digest)
                                 FROM approvals""").fetchone()
        require(counts == (TASKS, TASKS, TASKS, TASKS), "actual approval ledger cardinality")
        states = dict(conn.execute("SELECT state, count(*) FROM tasks GROUP BY state"))
        require(Counter(states) == OUTCOMES, f"actual task ledger states: {states}")
        outbox = conn.execute("""SELECT count(*), count(DISTINCT event_id),
                                count(DISTINCT task_id) FROM outbox""").fetchone()
        require(outbox == (TASKS, TASKS, TASKS), "actual outbox cardinality")
        require(conn.execute("""SELECT count(*) FROM tasks t LEFT JOIN outbox o
                               ON t.task_id=o.task_id WHERE o.task_id IS NULL""").fetchone()[0] == 0,
                "task without outbox event")
        stored_facts = Counter(dict(conn.execute("SELECT fact, count(*) FROM facts GROUP BY fact")))
        require(stored_facts == FACT_COUNTS, "actual fact ledger cardinality")
        require(conn.execute("PRAGMA quick_check").fetchall() == [("ok",)], "SQLite quick_check")
        require(conn.execute("PRAGMA foreign_key_check").fetchone() is None, "foreign key failure")

    return s, {"verified_primary_snapshots": len(snapshots),
               "verified_primary_ledger_counts": {
                   "grants": counts[0], "tasks": sum(states.values()),
                   "outbox": outbox[0], "facts": sum(stored_facts.values())},
               "reopen_audit_seconds": round(time.perf_counter() - t0, 6)}


def verify_capacity(db, s, snapshots):
    # Separate 100 probe tasks: range begins only AFTER the measured 10,000
    # primary tasks have been accounted for. The probes NEVER arm.
    t0 = time.perf_counter()
    probes = Counter()
    for lane in range(LANES):
        b = binding(lane, 0, probe=True)
        s.seed_fixture_approval(*b)
        view = s.submit(*b)
        validate(view, b, "QUEUED", held=False, spent=False, facts={}, epoch=0)
        probes["submitted"] += 1
        if lane >= 90:
            try:
                s.claim(b[1], b[2])
            except RelayError:
                probes["held_recipients_denied"] += 1
            else:
                raise AssertionError(f"{b[2]}: held recipient accepted extra claim")
            validate(s.snapshot(b[1]), b, "QUEUED", held=False, spent=False, facts={}, epoch=0)
            last_task = binding(lane, 99)[1]
            require(s.snapshot(last_task) == snapshots[last_task], "held original changed during probe")
        else:
            claimed = s.claim(b[1], b[2])
            validate(claimed, b, "CLAIMED", held=True, spent=False, facts={})
            probes["released_recipients_claimed"] += 1
            closed = s.close_claim(b[1], claimed["epoch"])
            validate(closed, b, "QUEUED", held=False, spent=False, facts={},
                     epoch=claimed["epoch"])
            probes["prearm_closed"] += 1

    require(probes == Counter({"submitted": 100, "held_recipients_denied": 10,
                               "released_recipients_claimed": 90, "prearm_closed": 90}),
            f"capacity probe counts: {dict(probes)}")
    with closing(sqlite3.connect(Path(db).absolute().as_uri() + "?mode=ro", uri=True)) as conn:
        final_states = Counter(dict(conn.execute("SELECT state, count(*) FROM tasks GROUP BY state")))
        require(final_states == OUTCOMES + Counter({"QUEUED": LANES}), "probe changed primary ledger totals")
        final_grants = conn.execute("SELECT count(*) FROM approvals").fetchone()[0]
        final_outbox = conn.execute("SELECT count(*) FROM outbox").fetchone()[0]
        require(final_grants == final_outbox == TASKS + LANES, "probe grants/outbox total mismatch")
    return {"separate_unarmed_probes": dict(probes),
            "total_primary_plus_probe_tasks": sum(final_states.values()),
            "final_ledger_states_including_probes": dict(final_states),
            "capacity_probe_seconds": round(time.perf_counter() - t0, 6)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tasks", type=int, required=True)
    parser.add_argument("--lanes", type=int, required=True)
    parser.add_argument("--parallelism", type=int, required=True)
    args = parser.parse_args()
    if args.tasks != TASKS or args.lanes != LANES:
        parser.error("this fixed acceptance gate requires --tasks 10000 --lanes 100")
    if not 1 <= args.parallelism <= 8:
        parser.error("--parallelism must be between 1 and 8")

    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="relay-vnext-load-") as root:
        db = str(Path(root) / "fixture.db")
        snapshots, report = measure(db, args.parallelism)
        s, reopened = verify_reopen(db, snapshots)
        report.update(reopened)
        report.update(verify_capacity(db, s, snapshots))
    report.update({
        "passed": True, "fixture_only": True, "primary_tasks": TASKS,
        "synthetic_recipient_lanes": LANES, "configured_max_threads": args.parallelism,
        "unexpected_errors": 0, "duplicate_primary_arm_winners": 0,
        "providers_called_by_harness": 0, "external_provider_execution_verified": False,
        "held_primary_tasks": 10, "spent_primary_tasks": TASKS,
        "total_seconds": round(time.perf_counter() - t0, 6),
    })
    print("RELAY_VNEXT_LOAD " + json.dumps(report, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
