"""Bounded, durable Linux fixture batch runner. No network or provider dependency.

Use a local filesystem for the database and its advisory lock. This module never
starts a server, opens an account, reads provider credentials or calls a model.
A fixture result is a reproducible work receipt, not AI-generated text.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import os
import re
import sqlite3
import time

TARGETS = ("fixture/analyst", "fixture/builder", "fixture/reviewer")
GROUP = "fixture-3"
GROUP_TARGETS = {GROUP: TARGETS, **{"fixture-" + t.split("/")[1]: (t,) for t in TARGETS}}
TARGET_LABELS = dict(zip(TARGETS, ("Аналитик", "Разработчик", "Рецензент")))
STATES = ("queued", "running", "completed", "failed", "cancelled", "unknown")
MAX_RUNS, MAX_ROWS = 64, 32000
JOB_DELAY = .02


def _groups():
    return [{"id": group, "label": ("Три тестовых исполнителя" if group == GROUP
                                    else TARGET_LABELS[targets[0]]),
             "targets": [{"id": t, "label": TARGET_LABELS[t]} for t in targets]}
            for group, targets in GROUP_TARGETS.items()]


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", value):
        raise ValueError("invalid request_id")
    return value


def _bounded_int(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} must be an integer in {low}..{high}")


@contextmanager
def _runner_lock(path, wait):
    # One runner for this database, across threads AND processes. OS releases
    # the descriptor after a crash. Never remove the lockfile while using DB.
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        if os.name == "nt":
            import msvcrt
            if os.fstat(fd).st_size == 0:
                os.write(fd, b"\0")
            while True:
                os.lseek(fd, 0, os.SEEK_SET)
                try:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    import errno
                    if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                        raise
                    if not wait:
                        yield False
                        return
                    time.sleep(.025)
            try:
                yield True
            finally:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
            except BlockingIOError:
                yield False
                return
            try:
                yield True
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


class Store:
    def __init__(self, path):
        if not path or str(path) == ":memory:":
            raise ValueError("use a local database file")
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.close(os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600))
        self._lockpath = str(self.path) + ".runner.lock"
        with self._connection() as db:
            if db.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower() != "wal":
                raise ValueError("a local WAL-capable filesystem is required")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS ssfx_runs(
                    run_no INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE,
                    fingerprint TEXT NOT NULL, group_id TEXT NOT NULL, prompt TEXT NOT NULL,
                    total INTEGER NOT NULL, concurrency INTEGER NOT NULL,
                    peak INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS ssfx_jobs(
                    run_id TEXT NOT NULL REFERENCES ssfx_runs(id), ordinal INTEGER NOT NULL,
                    target TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued'
                    CHECK(status IN ('queued','running','completed','failed','cancelled','unknown')),
                    result TEXT, PRIMARY KEY(run_id,ordinal));
                CREATE INDEX IF NOT EXISTS ssfx_claim ON ssfx_jobs(run_id,status,ordinal);
            """)
        with _runner_lock(self._lockpath, False) as acquired:
            if acquired:
                self._recover()

    @contextmanager
    def _connection(self):
        db = sqlite3.connect(str(self.path), timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
            yield db
        finally:
            db.close()

    @contextmanager
    def _tx(self, write=False):
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def _recover(self):
        # Only called with the OS runner lock held. Never replay a claim whose
        # outcome was not recorded. Queued rows (never claimed) may still run.
        with self._tx(True) as db:
            db.execute("UPDATE ssfx_jobs SET status='unknown' WHERE status='running'")

    @staticmethod
    def _record(db, run_id):
        row = db.execute("SELECT * FROM ssfx_runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise ValueError("unknown request_id")
        return row

    @staticmethod
    def _summary(db, row):
        rid = row["id"]
        counts = dict.fromkeys(STATES, 0)
        counts.update(dict(db.execute("SELECT status,count(*) FROM ssfx_jobs WHERE run_id=? GROUP BY status", (rid,))))
        targets = dict(db.execute("SELECT target,count(*) FROM ssfx_jobs WHERE run_id=? GROUP BY target", (rid,)))
        state = next((s for s in ("running", "queued", "unknown", "failed", "cancelled")
                      if counts[s]), "completed")
        return {"id": rid, "group": row["group_id"], "prompt": row["prompt"],
                "total": row["total"], "concurrency": row["concurrency"], "state": state,
                "counts": counts, "peak_inflight": row["peak"], "provider_calls": 0,
                "targets": [{"id": t, "count": targets.get(t, 0)} for t in GROUP_TARGETS[row["group_id"]]],
                "created_at": row["created_at"]}

    def create(self, request_id, group, prompt, jobs, concurrency=4):
        rid = _id(request_id)
        if not isinstance(group, str) or group not in GROUP_TARGETS:
            raise ValueError("unknown fixture group")
        targets = GROUP_TARGETS[group]
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 8192 or len(prompt.encode("utf-8")) > 8192:
            raise ValueError("prompt must contain 1..8192 UTF-8 bytes")
        _bounded_int(jobs, 1, 1000, "jobs")
        _bounded_int(concurrency, 1, 16, "concurrency")
        fp = hashlib.sha256(json.dumps([group, prompt, jobs, concurrency], ensure_ascii=False,
                                      separators=(",", ":")).encode("utf-8")).hexdigest()
        with self._tx(True) as db:
            row = db.execute("SELECT * FROM ssfx_runs WHERE id=?", (rid,)).fetchone()
            if row:
                if row["fingerprint"] != fp:
                    raise ValueError("idempotency conflict: request_id already has different inputs")
                return self._summary(db, row)
            n, njobs = db.execute("SELECT count(*),coalesce(sum(total),0) FROM ssfx_runs").fetchone()
            if n >= MAX_RUNS or njobs + jobs > MAX_ROWS:
                raise ValueError("database fixture capacity reached; use a new local database")
            ts = datetime.now(timezone.utc).isoformat(timespec="microseconds")
            db.execute("INSERT INTO ssfx_runs(id,fingerprint,group_id,prompt,total,concurrency,created_at) VALUES(?,?,?,?,?,?,?)",
                       (rid, fp, group, prompt, jobs, concurrency, ts))
            db.executemany("INSERT INTO ssfx_jobs(run_id,ordinal,target) VALUES(?,?,?)",
                           ((rid, i + 1, targets[i % len(targets)]) for i in range(jobs)))
            return self._summary(db, self._record(db, rid))

    def _claim(self, db, rid):
        row = db.execute("SELECT ordinal,target FROM ssfx_jobs WHERE run_id=? AND status='queued' ORDER BY ordinal LIMIT 1", (rid,)).fetchone()
        if row is None:
            return None
        db.execute("UPDATE ssfx_jobs SET status='running' WHERE run_id=? AND ordinal=? AND status='queued'",
                   (rid, row["ordinal"]))
        db.execute("""UPDATE ssfx_runs SET peak=max(peak,
                   (SELECT count(*) FROM ssfx_jobs WHERE run_id=? AND status='running')) WHERE id=?""", (rid, rid))
        return row["ordinal"], row["target"]

    def _fixture(self, rid, ordinal, target, prompt):
        time.sleep(JOB_DELAY)
        payload = json.dumps([rid, ordinal, target, prompt], ensure_ascii=False, separators=(",", ":"))
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
        return f"FIXTURE {ordinal:04d} | {target} | receipt {digest}"

    def _work(self, rid, prompt):
        while True:
            with self._tx(True) as db:
                job = self._claim(db, rid)
            if job is None:
                return
            ordinal, target = job
            try:
                result, status = self._fixture(rid, ordinal, target, prompt), "completed"
            except Exception:
                result, status = None, "failed"
            with self._tx(True) as db:
                db.execute("UPDATE ssfx_jobs SET status=?,result=? WHERE run_id=? AND ordinal=? AND status='running'",
                           (status, result, rid, ordinal))

    def run(self, request_id):
        rid = _id(request_id)
        with self._tx() as db:
            self._record(db, rid)
        with _runner_lock(self._lockpath, True):
            self._recover()
            with self._tx() as db:
                row = self._record(db, rid)
                before = self._summary(db, row)
            n = min(before["concurrency"], before["counts"]["queued"])
            if n:
                with ThreadPoolExecutor(max_workers=n, thread_name_prefix="ssfx-fixture") as pool:
                    futures = [pool.submit(self._work, rid, before["prompt"]) for _ in range(n)]
                    for future in futures:
                        future.result()
            with self._tx() as db:
                return self._summary(db, self._record(db, rid))

    def cancel(self, request_id):
        rid = _id(request_id)
        with self._tx(True) as db:
            self._record(db, rid)
            db.execute("UPDATE ssfx_jobs SET status='cancelled' WHERE run_id=? AND status='queued'", (rid,))
            return self._summary(db, self._record(db, rid))

    @staticmethod
    def _results(db, rid):
        rows = db.execute("SELECT ordinal,target,status,result FROM ssfx_jobs WHERE run_id=? ORDER BY ordinal LIMIT 1000", (rid,))
        return [{"id": f"{rid}:{ordinal}", "target": target, "status": state, "result": value}
                for ordinal, target, state, value in rows]

    def results(self, request_id):
        rid = _id(request_id)
        with self._tx() as db:
            self._record(db, rid)
            return self._results(db, rid)

    def snapshot(self, request_id=None):
        if request_id is not None:
            _id(request_id)
        with self._tx() as db:
            if request_id is not None:
                self._record(db, request_id)
            runs = [self._summary(db, row) for row in
                    db.execute("SELECT * FROM ssfx_runs ORDER BY run_no DESC LIMIT ?", (MAX_RUNS,))]
            chosen = (next((r for r in runs if r["id"] == request_id), None)
                      if request_id is not None else (runs[0] if runs else None))
            return {"mode": "fixture", "runs": runs, "selected": chosen,
                    "jobs": self._results(db, chosen["id"]) if chosen else [], "groups": _groups()}
