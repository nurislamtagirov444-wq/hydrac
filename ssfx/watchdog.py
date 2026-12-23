"""Local evidence-bound SS-FX watchdog: no polling, dispatch, or authority grants.

The caller supplies the current numbered owner journal, opaque operation keys,
a single increasing sequence per attempt from its validated event adapter, and
trusted local check time. If an event's actual occurrence time is independently
known, pass it separately; reading old evidence now never makes it current.
Source names and digests correlate observations, not authenticated identities.
The host must authenticate the authority, check the exact task/version, intended
participant, operation challenge, repository/channel/role when applicable, and
independently verify any artifact or definite blocker before choosing its evidence
kind. These checks are outside the monitor, not invented from labels or hashes. CI is not runtime proof.

Only metadata, fixed reason codes, and digests are retained. The monitor never
mutates the relay or task journal. Alert claims are durable at-most-once local
reservations for an external notifier; they do not prove delivery or authorize
another call if its result is unknown. A new operation must not be used to
retry an unresolved previous operation.
"""
from contextlib import closing, contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3

from .task_journal import validate

ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}\Z", re.ASCII)
REV = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})\Z", re.ASCII)
DIGEST = re.compile(r"[a-f0-9]{64}\Z", re.ASCII)
MAX_TIME = 253402300799
MAX_ATTEMPTS = 10000
MAX_EVENTS = 100000

REPORTED = {"self_report", "shared_login_ack"}
OBSERVED = {"ci_artifact", "independent_readback"}
KINDS = REPORTED | OBSERVED | {
    "coordinator_assignment", "confirmed_local_error", "ambiguous_outcome",
    "transport_receipt",
}
BLOCKERS = {
    "permission_denied", "tool_unavailable", "quota_limited", "known_failure",
    "capability_missing", "definitive_non_execution",
}


class WatchdogError(ValueError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _need(condition, code):
    if not condition:
        raise WatchdogError(code)


def _ident(value):
    _need(type(value) is str and ID.fullmatch(value) is not None, "invalid_identifier")
    return value


def _time(value):
    _need(type(value) is int and 0 <= value <= MAX_TIME, "invalid_time")
    return value


def _active_owner(journal):
    try:
        active = validate(journal)
    except ValueError as exc:
        raise WatchdogError("invalid_journal") from exc
    if active is not None and journal["tasks"][active - 1]["implementation"] == "in_progress":
        return active
    return None


@dataclass(frozen=True)
class WatchKey:
    task_id: str
    revision: str
    participant: str
    operation_id: str

    def __post_init__(self):
        _ident(self.task_id); _ident(self.participant); _ident(self.operation_id)
        _need(type(self.revision) is str and REV.fullmatch(self.revision) is not None,
              "invalid_revision")

    def tuple(self):
        # Operation IDs are immutable across revisions for the same task and participant.
        return (self.task_id, self.participant, self.operation_id)


class Watchdog:
    def __init__(self, path):
        _need(bool(path) and str(path) != ":memory:", "local_file_required")
        self.path = Path(path).expanduser().absolute()
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            if os.name == "posix":
                _need(not (os.fstat(fd).st_mode & 0o077), "private_file_required")
        finally:
            os.close(fd)
        with closing(self._connect()) as db:
            if db.execute("PRAGMA journal_mode").fetchone()[0].lower() != "wal":
                _need(db.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower() == "wal",
                      "wal_required")
        with self._tx(write=True) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS wd_attempt(
                task_id TEXT NOT NULL,participant TEXT NOT NULL,operation_id TEXT NOT NULL,
                revision TEXT NOT NULL,owner_number INTEGER NOT NULL,
                registered_at INTEGER NOT NULL,deadline_at INTEGER NOT NULL,
                event_driven INTEGER NOT NULL CHECK(event_driven IN (0,1)),
                state TEXT NOT NULL DEFAULT 'pending',reason TEXT,
                clock_high_water INTEGER NOT NULL,last_sequence INTEGER NOT NULL DEFAULT 0,
                max_occurrence_at INTEGER,last_checked_at INTEGER,
                last_evidence_id TEXT,last_evidence_kind TEXT,last_evidence_at INTEGER,
                PRIMARY KEY(task_id,participant,operation_id))""")
            db.execute("""CREATE TABLE IF NOT EXISTS wd_event(
                event_id TEXT PRIMARY KEY,task_id TEXT NOT NULL,participant TEXT NOT NULL,
                operation_id TEXT NOT NULL,revision TEXT NOT NULL,source TEXT NOT NULL,
                evidence_kind TEXT NOT NULL,evidence_digest TEXT NOT NULL,reason TEXT,
                sequence INTEGER NOT NULL,occurred_at INTEGER,checked_at INTEGER NOT NULL,
                UNIQUE(task_id,participant,operation_id,sequence))""")
            db.execute("""CREATE TABLE IF NOT EXISTS wd_alert(
                alert_id TEXT PRIMARY KEY,task_id TEXT NOT NULL,participant TEXT NOT NULL,
                operation_id TEXT NOT NULL,revision TEXT NOT NULL,
                deadline_at INTEGER NOT NULL,reason TEXT NOT NULL,claimed_at INTEGER NOT NULL,
                UNIQUE(task_id,participant,operation_id,revision,deadline_at,reason))""")

    def _connect(self):
        db = sqlite3.connect(str(self.path), timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA synchronous=FULL")
        return db

    @contextmanager
    def _tx(self, write=False):
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    @staticmethod
    def _lookup(db, key, required=True):
        _need(type(key) is WatchKey, "invalid_key")
        row = db.execute("SELECT * FROM wd_attempt WHERE task_id=? AND participant=? AND operation_id=?",
                         key.tuple()).fetchone()
        if row is not None:
            _need(row["revision"] == key.revision, "revision_conflict")
        elif required:
            raise WatchdogError("unknown_attempt")
        return row

    def register(self, key, *, journal, owner_number, deadline_at, now, event_driven=True):
        """Create an immutable pending watch for the currently active owner task."""
        _need(type(owner_number) is int and owner_number > 0
              and _active_owner(journal) == owner_number, "inactive_owner_task")
        _time(now); _time(deadline_at)
        _need(type(event_driven) is bool, "invalid_event_mode")
        with self._tx(write=True) as db:
            row = self._lookup(db, key, required=False)
            if row is not None:
                _need((row["owner_number"], row["deadline_at"], row["event_driven"]) ==
                      (owner_number, deadline_at, int(event_driven)), "registration_conflict")
                return False
            _need(deadline_at > now, "invalid_deadline")
            _need(db.execute("SELECT count(*) FROM wd_attempt").fetchone()[0] < MAX_ATTEMPTS,
                  "watchdog_capacity")
            db.execute("""INSERT INTO wd_attempt(
                task_id,participant,operation_id,revision,owner_number,registered_at,
                deadline_at,event_driven,clock_high_water) VALUES(?,?,?,?,?,?,?,?,?)""",
                       (*key.tuple(), key.revision, owner_number, now, deadline_at, int(event_driven), now))
            return True

    @staticmethod
    def _transition(current, kind, reason):
        # False/None means durable supplemental evidence only; never erase a stronger outcome.
        if kind == "transport_receipt":
            return None
        if kind in REPORTED and current in {"blocked", "unknown", "observed"}:
            return None
        if kind == "coordinator_assignment" and current == "pending":
            return "authorized"
        if kind in REPORTED and current in {"authorized", "reported"}:
            return "reported"
        if ((kind in OBSERVED and current in {"authorized", "reported", "blocked"})
                or (current == "unknown" and kind == "independent_readback")):
            return "observed"
        if kind == "confirmed_local_error" and (
                current in {"pending", "authorized", "reported"}
                or (current == "unknown" and reason == "definitive_non_execution")):
            return "blocked"
        if kind == "ambiguous_outcome" and current in {"authorized", "reported"}:
            return "unknown"
        raise WatchdogError("invalid_transition")

    @staticmethod
    def _state_at(row, now):
        """Expiry is an unresolved outcome, not a confirmed failure or permission grant."""
        state, reason = row["state"], row["reason"]
        if state in {"pending", "authorized", "reported"} and now >= row["deadline_at"]:
            return "unknown", "deadline_missed"
        return state, reason

    def record(self, key, event_id, *, source, evidence_kind, evidence_digest,
               observed_at, sequence, occurred_at, reason=None):
        """Record one trusted-adapter observation or isolated transport receipt.
        observed_at is local check time; occurred_at is independently known event
        time or None. Replays compare immutable event facts, not reception time.
        """
        _ident(event_id); _ident(source)
        _need(type(evidence_kind) is str and evidence_kind in KINDS, "invalid_evidence_kind")
        _need(type(evidence_digest) is str and DIGEST.fullmatch(evidence_digest) is not None,
              "invalid_digest")
        _time(observed_at)
        _need(type(sequence) is int and 0 < sequence <= 2**63 - 1, "invalid_sequence")
        if occurred_at is not None:
            _time(occurred_at)
            _need(occurred_at <= observed_at, "invalid_occurrence")
        _need((type(reason) is str and reason in BLOCKERS) if evidence_kind == "confirmed_local_error"
              else reason is None, "invalid_reason")
        with self._tx(write=True) as db:
            row = self._lookup(db, key)
            if evidence_kind in OBSERVED or evidence_kind == "confirmed_local_error":
                _need(source != key.participant, "independent_source_required")
            if evidence_kind in REPORTED:
                _need(source == key.participant, "participant_mismatch")
            identity = (*key.tuple(), key.revision, source, evidence_kind, evidence_digest, reason,
                        sequence, occurred_at)
            prior = db.execute("""SELECT task_id,participant,operation_id,revision,source,
                evidence_kind,evidence_digest,reason,sequence,occurred_at FROM wd_event WHERE event_id=?""",
                               (event_id,)).fetchone()
            if prior is not None:
                _need(tuple(prior) == identity, "event_id_collision")
                return False
            _need(observed_at >= row["clock_high_water"], "clock_rollback")
            _need(sequence > row["last_sequence"], "stale_sequence")
            current, current_reason = self._state_at(row, observed_at)
            if occurred_at is not None and evidence_kind != "transport_receipt":
                # A trusted definitive readback of this exact UNKNOWN operation
                # can establish a result that occurred before the timeout.
                # This is not permission for general out-of-order transitions.
                exact_reconciliation = (current == "unknown"
                                        and evidence_kind == "independent_readback")
                _need(occurred_at >= row["registered_at"] and
                      (exact_reconciliation or row["max_occurrence_at"] is None
                       or occurred_at >= row["max_occurrence_at"]), "stale_occurrence")
            state = self._transition(current, evidence_kind, reason)
            _need(db.execute("SELECT count(*) FROM wd_event").fetchone()[0] < MAX_EVENTS,
                  "watchdog_capacity")
            db.execute("""INSERT INTO wd_event(
                event_id,task_id,participant,operation_id,revision,source,evidence_kind,
                evidence_digest,reason,sequence,occurred_at,checked_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (event_id, *identity, observed_at))
            selector = key.tuple()
            db.execute("""UPDATE wd_attempt SET clock_high_water=?,last_checked_at=?,last_sequence=?
                WHERE task_id=? AND participant=? AND operation_id=?""",
                       (observed_at, observed_at, sequence, *selector))
            # Only state-changing evidence advances the authoritative occurrence
            # watermark. Supplemental reports cannot invalidate exact readback.
            if state is not None and occurred_at is not None:
                db.execute("""UPDATE wd_attempt SET max_occurrence_at=?
                    WHERE task_id=? AND participant=? AND operation_id=?""",
                           (max(occurred_at, row["max_occurrence_at"] if
                                row["max_occurrence_at"] is not None else occurred_at),
                            *selector))
            if state is None and current != row["state"]:
                # An accepted supplemental event persists expiry without inventing evidence.
                db.execute("""UPDATE wd_attempt SET state=?,reason=?
                    WHERE task_id=? AND participant=? AND operation_id=?""",
                           (current, current_reason, *selector))
            if state is not None:
                next_reason = reason if state == "blocked" else (
                    "ambiguous_outcome" if state == "unknown" else None)
                db.execute("""UPDATE wd_attempt SET state=?,reason=?,last_evidence_id=?,
                    last_evidence_kind=?,last_evidence_at=? WHERE task_id=? AND participant=? AND operation_id=?""",
                           (state, next_reason, event_id, evidence_kind, occurred_at, *selector))
            return True

    @staticmethod
    def _project(db, key, row, active, now):
        _time(now)
        _need(now >= row["clock_high_water"], "clock_rollback")
        state, reason = Watchdog._state_at(row, now)
        active_owner_task = active == row["owner_number"]
        wake = None
        if not active_owner_task:
            recommendation = "stop_inactive_task"
        elif state == "observed":
            recommendation = "stop_monitoring"
        elif state == "blocked":
            recommendation = "evaluate_authorized_alternative"
        elif state == "unknown":
            recommendation = "reconcile_only"
        else:
            recommendation = "wait_event" if row["event_driven"] else "check_at_deadline"
            wake = row["deadline_at"]
        claimed = reason is not None and db.execute("""SELECT 1 FROM wd_alert WHERE
            task_id=? AND participant=? AND operation_id=? AND revision=? AND deadline_at=? AND reason=?""",
                       (*key.tuple(), key.revision, row["deadline_at"], reason)).fetchone() is not None
        return {"task_id": key.task_id, "revision": key.revision, "participant": key.participant,
                "operation_id": key.operation_id, "owner_number": row["owner_number"],
                "active_owner_task": active_owner_task, "recorded_state": row["state"],
                "state": state, "reason": reason, "deadline_at": row["deadline_at"],
                "next_wake_at": wake, "recommendation": recommendation,
                "last_evidence_id": row["last_evidence_id"],
                "last_evidence_kind": row["last_evidence_kind"],
                "last_evidence_at": row["last_evidence_at"], "last_checked_at": row["last_checked_at"],
                "artifact_observed": row["state"] == "observed", "alert_claimed": claimed,
                "runtime_identity_attested": False, "worker_hung_confirmed": False,
                "retry_allowed": False}

    def project(self, key, *, journal, now):
        """Project redacted state; durably guard a deadline hold, never fake heartbeat.

        Ordinary pre-deadline reads remain non-authoritative snapshots. Once a
        deadline is observed as missed, persist the trusted clock high-water
        without altering the recorded evidence/state or claiming an alert.
        """
        active = _active_owner(journal)
        with self._tx(write=True) as db:
            row = self._lookup(db, key)
            result = self._project(db, key, row, active, now)
            if (result["state"] == "unknown" and result["reason"] == "deadline_missed"
                    and now > row["clock_high_water"]):
                db.execute("""UPDATE wd_attempt SET clock_high_water=?
                    WHERE task_id=? AND participant=? AND operation_id=?""",
                           (now, *key.tuple()))
            return result

    def claim_alert(self, key, *, journal, now):
        """Claim a local alert once, before external notification. No send or replay."""
        active = _active_owner(journal)
        with self._tx(write=True) as db:
            row = self._lookup(db, key)
            result = self._project(db, key, row, active, now)
            if (not result["active_owner_task"] or result["state"] not in {"blocked", "unknown"}
                    or result["reason"] is None or result["alert_claimed"]):
                return None
            unique = (*key.tuple(), key.revision, row["deadline_at"], result["reason"])
            aid = hashlib.sha256(json.dumps(unique, separators=(",", ":")).encode("ascii")).hexdigest()
            db.execute("""INSERT INTO wd_alert(alert_id,task_id,participant,operation_id,revision,
                deadline_at,reason,claimed_at) VALUES(?,?,?,?,?,?,?,?)""", (aid, *unique, now))
            # Persist an expired hold with the alert claim, without touching evidence times.
            db.execute("""UPDATE wd_attempt SET clock_high_water=?,state=?,reason=?
                WHERE task_id=? AND participant=? AND operation_id=?""",
                       (now, result["state"], result["reason"], *key.tuple()))
            return {"alert_id": aid, **self._project(db, key, self._lookup(db, key), active, now)}
