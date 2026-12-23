"""Local, durable journal for the ssfx/1 reducer used by the SSFX/2 prototype.

This module does NOT authenticate GitHub, Dot or a provider. The caller must pass
a previously authenticated principal, not the identity asserted by a JSON author.
An accepted start is a worker report; it is not proof of a provider model, task or
runtime. Incoming transport metadata uses an isolated table with no execution path.
Trusted local filesystem only. Portable preflight checks an ordinary private file
and non-writable immediate parent on POSIX. Windows ACLs and ancestor/race
protection remain the host's responsibility. See Ledger for report-only semantics.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
from types import MappingProxyType
from contextlib import contextmanager, closing

from .coordination import InvalidEvent, Ledger, SHA, TASK, parse_event
from .delivery_contract import DeliveryIntent, validate_intent, validate_receipt

LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}\Z")
DELIVERY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
MAX_UNVERIFIED = 10000
MAX_ACCEPTED = 10000


def _check(ok, msg):
    if not ok:
        raise InvalidEvent(msg)


def _json(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


class RelayStore:
    """append and record_untrusted return True for new, False for exact duplicate."""

    def __init__(self, path, roster, repository):
        if not isinstance(path, (str, os.PathLike)) or not path or str(path) == ":memory:":
            raise ValueError("use a local SQLite file")
        _check(isinstance(roster, dict) and 1 <= len(roster) <= 256, "invalid roster")
        _check(all(isinstance(k, str) and 1 <= len(k) <= 256 for k in roster), "invalid source")
        _check(isinstance(repository, str) and all(type(v) in (tuple, list) and len(v) == 3
               and all(type(field) is str for field in v) for v in roster.values()), "invalid configuration")
        self._roster = MappingProxyType({k: tuple(v) for k, v in roster.items()})
        self._repository = repository
        self._ledger()  # validate all roles and repository before creating a DB
        self._manifest = hashlib.sha256(_json([repository, dict(self.roster)]).encode("utf-8")).hexdigest()
        # Do not resolve a final symlink into an existing trusted journal.
        self.path = Path(os.path.abspath(os.path.expanduser(str(path))))
        _check(not self.path.is_symlink() and not self.path.parent.is_symlink(), "unsafe relay path")
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        if os.name == "posix":
            _check(not (self.path.parent.stat().st_mode & 0o022), "private relay directory required")
        try:
            if self.path.exists():
                _check(stat.S_ISREG(self.path.lstat().st_mode), "ordinary relay file required")
            fd = os.open(self.path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
        except OSError as err:
            raise InvalidEvent("unsafe relay file") from err
        try:
            mode = os.fstat(fd).st_mode
            _check(stat.S_ISREG(mode) and not self.path.is_symlink(), "ordinary relay file required")
            if os.name == "posix":
                _check(not (mode & 0o077), "private relay file required")
        finally:
            os.close(fd)
        with closing(self._connect()) as db:
            if db.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower() != "wal":
                raise ValueError("local WAL-capable storage required")
        with self._tx(write=True) as db:
            db.execute("CREATE TABLE IF NOT EXISTS ssfx_relay_config (id INTEGER PRIMARY KEY CHECK(id=1), manifest TEXT NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS ssfx_relay_events (
                seq INTEGER PRIMARY KEY, event_id TEXT NOT NULL UNIQUE,
                source TEXT NOT NULL, payload TEXT NOT NULL, checked_ci TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS ssfx_relay_unverified (
                source TEXT NOT NULL, delivery TEXT NOT NULL, digest TEXT NOT NULL,
                PRIMARY KEY(source, delivery))""")
            # Strict delivery metadata is separate from report-only reducer events,
            # but uses this same manifest-bound database and transaction.
            db.execute("""CREATE TABLE IF NOT EXISTS ssfx_relay_deliveries (
                operation TEXT PRIMARY KEY, intent_digest TEXT NOT NULL,
                nonce_digest TEXT NOT NULL UNIQUE, owner_task INTEGER NOT NULL,
                task_id TEXT NOT NULL, claim_source TEXT NOT NULL, receipt_source TEXT NOT NULL,
                state TEXT NOT NULL CHECK(state IN ('claimed','delivered','observed','unknown','definitive_non_execution')),
                UNIQUE(owner_task, task_id))""")
            db.execute("""CREATE TABLE IF NOT EXISTS ssfx_relay_delivery_receipts (
                operation TEXT NOT NULL, outcome TEXT NOT NULL, receipt_digest TEXT NOT NULL,
                PRIMARY KEY(operation,outcome))""")
            db.execute("INSERT OR IGNORE INTO ssfx_relay_config(id,manifest) VALUES(1,?)", (self._manifest,))
            self._check_manifest(db)
            self._continuity_schema(db)

    @property
    def roster(self):
        """Immutable copy; mutating an existing journal’s local identity map is not supported."""
        return self._roster

    @property
    def repository(self):
        return self._repository

    def _ledger(self):
        return Ledger(self.roster, self.repository, max_events=MAX_ACCEPTED)

    def _connect(self):
        db = sqlite3.connect(str(self.path), timeout=30, isolation_level=None)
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

    def _check_manifest(self, db):
        row = db.execute("SELECT manifest FROM ssfx_relay_config WHERE id=1").fetchone()
        _check(row == (self._manifest,), "journal bound to a different roster/repository")

    def _replay(self, db):
        self._check_manifest(db)
        ledger = self._ledger()
        rows = db.execute("SELECT event_id,source,payload,checked_ci FROM ssfx_relay_events ORDER BY seq")
        for eid, source, payload, receipts in rows:
            e = parse_event(payload)
            _check(isinstance(e, dict) and e.get("event_id") == eid, "journal event ID mismatch")
            # Existing durable unbound rejection reports remain replayable; no new
            # public append can create them. Legacy state is still report-only.
            _check(ledger._apply(source, e, checked_ci=tuple(map(tuple, json.loads(receipts))),
                                 replay_legacy=True), "invalid duplicate in durable journal")
        return ledger

    @staticmethod
    def _receipts(ledger, event, checked_ci):
        # Grant is supplied by a separate verifier adapter. Do not retain any
        # unrelated receipts, secrets or URLs. The adapter verifies the recorded
        # candidate_pr and actual changed paths; legacy four-tuples bind task/base/
        # head/run but don't independently encode PR identity. A source's self-
        # asserted check is NOT eligible just because it has the right shape.
        _check(isinstance(checked_ci, (list, tuple, set, frozenset)) and len(checked_ci) <= 32,
               "invalid checked_ci receipts")
        if not isinstance(event, dict) or event.get("kind") != "verify":
            return ()
        task = event.get("task")
        if not isinstance(task, str):
            return ()
        t = ledger.tasks.get(task, {})
        out = set()
        for rec in checked_ci:
            _check(isinstance(rec, (tuple, list)) and len(rec) == 4, "bad CI receipt")
            taskid, base, candidate, url = rec
            _check(all(type(v) is str for v in rec) and TASK.fullmatch(taskid) and
                   SHA.fullmatch(base) and SHA.fullmatch(candidate) and len(url) <= 300 and
                   ledger.ref.fullmatch(url) and "/actions/runs/" in url, "bad CI receipt")
            if (taskid == task and base == event.get("base_sha") and candidate == t.get("candidate_sha")
                    and isinstance(event.get("evidence"), list) and url in event["evidence"]):
                out.add((taskid, base, candidate, url))
        return sorted(out)

    def append(self, trusted_source, raw_json, checked_ci=()):
        """Atomic reducer validation and commit. Source is out-of-band authority."""
        _check(isinstance(trusted_source, str) and trusted_source in self.roster, "untrusted source")
        event = parse_event(raw_json)
        with self._tx(write=True) as db:
            ledger = self._replay(db)
            receipts = self._receipts(ledger, event, checked_ci)
            if not ledger.apply(trusted_source, event, checked_ci=receipts):
                return False
            db.execute("INSERT INTO ssfx_relay_events(event_id,source,payload,checked_ci) VALUES(?,?,?,?)",
                       (event["event_id"], trusted_source, _json(event), _json(receipts)))
            return True

    def record_untrusted(self, delivery_id, payload_digest, source_label):
        """Transport-only receipt. Source is a caller-supplied opaque nonpersonal label;
        addresses/URLs are rejected. No raw body or execution claims."""

        _check(isinstance(delivery_id, str) and DELIVERY.fullmatch(delivery_id), "invalid delivery_id")
        _check(isinstance(payload_digest, str) and DIGEST.fullmatch(payload_digest), "invalid payload digest")
        _check(isinstance(source_label, str) and LABEL.fullmatch(source_label), "invalid source label")
        with self._tx(write=True) as db:
            self._check_manifest(db)
            prior = db.execute("SELECT digest FROM ssfx_relay_unverified WHERE source=? AND delivery=?",
                               (source_label, delivery_id)).fetchone()
            if prior is not None:
                _check(prior == (payload_digest,), "delivery ID collision")
                return False
            n = db.execute("SELECT count(*) FROM ssfx_relay_unverified").fetchone()[0]
            _check(n < MAX_UNVERIFIED, "transport receipt capacity")
            db.execute("INSERT INTO ssfx_relay_unverified(source,delivery,digest) VALUES(?,?,?)",
                       (source_label, delivery_id, payload_digest))
            return True

    def _delivery_source(self, intent):
        """Only explicit manifest-bound source mapping; not a shared account assertion."""
        _check(type(intent) is DeliveryIntent, "validated delivery intent required")
        p = self.roster.get(intent.host_id)
        _check(p is not None and p[0] == intent.recipient and p[2] in {"lead", "worker"},
               "unconfigured delivery recipient/host")
        return intent.host_id

    def claim_delivery(self, raw_intent, journal, *, trusted_source):
        """Reserve one logical subtask before any possible external attempt.

        The caller supplies the authorized current journal and authenticated
        coordinator principal. A claim is local metadata, not permission to
        perform an external action. A repeated claim NEVER requests a resend.
        Even known non-execution does not automatically reopen the logical slot.
        """
        p = self.roster.get(trusted_source) if type(trusted_source) is str else None
        _check(p is not None and p[2] == "coordinator", "coordinator delivery claim required")
        intent = validate_intent(raw_intent, journal)
        host = self._delivery_source(intent)
        record = (intent.sha256, intent.nonce_sha256, intent.owner_task, intent.task_id,
                  trusted_source, host)
        with self._tx(write=True) as db:
            self._check_manifest(db)
            prior = db.execute("""SELECT intent_digest,nonce_digest,owner_task,task_id,claim_source,receipt_source
                               FROM ssfx_relay_deliveries WHERE operation=?""",
                               (intent.operation_id,)).fetchone()
            if prior is not None:
                _check(prior == record, "delivery operation collision")
                return False
            reused = db.execute("""SELECT 1 FROM ssfx_relay_deliveries
                                  WHERE nonce_digest=? OR (owner_task=? AND task_id=?)""",
                                (intent.nonce_sha256, intent.owner_task, intent.task_id)).fetchone()
            _check(reused is None, "delivery nonce or logical task already reserved")
            count = db.execute("SELECT count(*) FROM ssfx_relay_deliveries").fetchone()[0]
            _check(count < MAX_ACCEPTED, "strict delivery capacity")
            db.execute("""INSERT INTO ssfx_relay_deliveries
                         (operation,intent_digest,nonce_digest,owner_task,task_id,claim_source,receipt_source,state)
                         VALUES(?,?,?,?,?,?,?,'claimed')""", (intent.operation_id, *record))
            return True

    def record_delivery_receipt(self, intent, raw_receipt, *, trusted_source, observed_binding, observed_context):
        """Record a host-bound receipt; does not establish worker runtime or send anything.

        Late exact observations may settle unknown; claimed/unknown operations
        cannot be reassigned by this API. Host authenticates principal and
        independently obtains observed route and payload/context bindings; a caller
        must not substitute request fields or echoes for those observations.
        """
        host = self._delivery_source(intent)
        _check(type(trusted_source) is str and trusted_source == host, "delivery source mismatch")
        rec = validate_receipt(intent, raw_receipt, trusted_source=trusted_source,
                               observed_binding=observed_binding, observed_context=observed_context)
        outcome = rec["status"]
        digest = hashlib.sha256(_json(rec).encode("utf-8")).hexdigest()
        with self._tx(write=True) as db:
            self._check_manifest(db)
            row = db.execute("""SELECT intent_digest,receipt_source,state
                               FROM ssfx_relay_deliveries WHERE operation=?""",
                             (intent.operation_id,)).fetchone()
            _check(row is not None and row[:2] == (intent.sha256, host), "delivery claim mismatch")
            prior = db.execute("""SELECT receipt_digest FROM ssfx_relay_delivery_receipts
                                 WHERE operation=? AND outcome=?""",
                               (intent.operation_id, outcome)).fetchone()
            if prior is not None:
                _check(prior == (digest,), "delivery receipt collision")
                return False
            managed = db.execute("SELECT armed FROM cx_hold WHERE op=?",
                                 (intent.operation_id,)).fetchone()
            if managed is not None:
                _check(managed[0] == 1, "continuity_not_armed")
                # The pre-send checkpoint has already conservatively set UNKNOWN.
                # A mere delivery or timeout receipt may be retained, not used to
                # release the hold or authorize a repeat.
                if row[2] == "unknown" and outcome in {"delivered", "unknown"}:
                    db.execute("INSERT INTO ssfx_relay_delivery_receipts(operation,outcome,receipt_digest) VALUES(?,?,?)",
                               (intent.operation_id, outcome, digest))
                    return True
            allowed = {
                "claimed": {"delivered", "observed", "unknown", "definitive_non_execution"},
                "delivered": {"observed", "unknown"},
                "unknown": {"observed", "definitive_non_execution"},
                "observed": set(),
                "definitive_non_execution": set(),
            }
            _check(outcome in allowed[row[2]], "invalid delivery state transition")
            db.execute("INSERT INTO ssfx_relay_delivery_receipts(operation,outcome,receipt_digest) VALUES(?,?,?)",
                       (intent.operation_id, outcome, digest))
            db.execute("UPDATE ssfx_relay_deliveries SET state=? WHERE operation=?",
                       (outcome, intent.operation_id))
            return True

    def delivery_state(self, operation_id):
        """Local journal projection only; None means no matching reservation."""
        _check(type(operation_id) is str and DELIVERY.fullmatch(operation_id), "invalid operation")
        with self._tx() as db:
            self._check_manifest(db)
            row = db.execute("SELECT state FROM ssfx_relay_deliveries WHERE operation=?",
                             (operation_id,)).fetchone()
            return row[0] if row is not None else None

    def snapshot(self):
        """Redacted, consistent snapshot, never returns task bodies or identities."""
        with self._tx() as db:
            ledger = self._replay(db)
            return {**ledger.summary(), "unverified_deliveries":
                    db.execute("SELECT count(*) FROM ssfx_relay_unverified").fetchone()[0],
                    "runtime_verified_workers": 0, "runtime_verified_tasks": 0,
                    "runtime_verification": "not_connected"}

    # A continuity row refines exactly one existing strict logical delivery.
    # Trusted host inputs: authenticated principal keys, active journal, fresh
    # authority/plan and the host's fixed, authoritative shared budget group
    # (never an agent-selected or invented pool), and a nondecreasing clock.
    # Local pool accounting is not provider quota or execution authorization.
    # No method authenticates or dispatches remotely.
    # Legacy-only claims have no path/principal/pool metadata. A trusted host
    # must fence unmanaged execution sharing these resources before enabling
    # continuity; this is not cross-API resource accounting or dispatch authority.
    @staticmethod
    def _continuity_schema(db):
        db.execute("""CREATE TABLE IF NOT EXISTS cx_pool(
            id TEXT PRIMARY KEY, budget INTEGER NOT NULL, capacity INTEGER NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS cx_hold(
            op TEXT PRIMARY KEY, source_sha TEXT NOT NULL, spec_rev TEXT NOT NULL,
            pool TEXT NOT NULL, units INTEGER NOT NULL,
            plan_sha TEXT NOT NULL, authority TEXT NOT NULL, wp TEXT NOT NULL,
            rp TEXT NOT NULL, worker TEXT NOT NULL, reviewer TEXT NOT NULL,
            paths TEXT NOT NULL, lease TEXT NOT NULL, reserved INTEGER NOT NULL,
            expires INTEGER NOT NULL, updated INTEGER NOT NULL,
            armed INTEGER NOT NULL, released TEXT)""")
        db.execute("""CREATE TABLE IF NOT EXISTS cx_lease(
            digest TEXT PRIMARY KEY, op TEXT NOT NULL, plan_sha TEXT NOT NULL,
            authority TEXT NOT NULL, wp TEXT NOT NULL, rp TEXT NOT NULL,
            reserved INTEGER NOT NULL, expires INTEGER NOT NULL,
            armed_at INTEGER, released_at INTEGER, release_reason TEXT)""")

    @staticmethod
    def _cx_time(value):
        _check(type(value) is int and 0 <= value <= 2**53-1, "continuity_invalid_clock")

    @staticmethod
    def _cx_lease_digest(lease_id):
        _check(type(lease_id) is str and DIGEST.fullmatch(lease_id), "continuity_invalid_lease")
        return hashlib.sha256(lease_id.encode("ascii")).hexdigest()

    def _cx_coordinator(self, trusted_source):
        p = self.roster.get(trusted_source) if type(trusted_source) is str else None
        _check(p is not None and p[2] == "coordinator", "continuity_not_authorized")

    def _cx_binding(self, raw_intent, journal, compiled, payload_bytes, plan,
                    authority_revision, worker_principal, reviewer_principal):
        from .delivery_contract import validate_compiled_intent
        from .coordination import path_ok, within
        from .team_policy import PLANNED_SLOTS
        intent = validate_intent(raw_intent, journal)
        validate_compiled_intent(intent, compiled, payload_bytes)
        _check(type(authority_revision) is str and DIGEST.fullmatch(authority_revision),
               "continuity_invalid_authority")
        keys = {"status", "reason", "worker", "reviewer", "task_id", "base_sha",
                "paths", "required_capabilities", "budget", "dispatch", "authority_granted"}
        _check(type(plan) is dict and set(plan) == keys and plan["status"] == "planned"
               and plan["reason"] == "eligible_pair" and plan["dispatch"] is False
               and plan["authority_granted"] is False and plan["task_id"] == intent.task_id
               and plan["base_sha"] == intent.source_sha and plan["worker"] == intent.recipient
               and plan["worker"] in PLANNED_SLOTS and plan["reviewer"] in PLANNED_SLOTS
               and "D1-07" not in (plan["worker"], plan["reviewer"])
               and plan["worker"] != plan["reviewer"], "continuity_plan_mismatch")
        _check(type(worker_principal) is str and type(reviewer_principal) is str
               and worker_principal == self._delivery_source(intent)
               and worker_principal != reviewer_principal, "continuity_principal_mismatch")
        reviewer = self.roster.get(reviewer_principal)
        _check(reviewer is not None and reviewer[0] == plan["reviewer"]
               and reviewer[2] == "verifier", "continuity_principal_mismatch")
        paths, caps, units = plan["paths"], plan["required_capabilities"], plan["budget"]
        _check(type(units) is int and 1 <= units <= 100000 and type(paths) is list
               and 1 <= len(paths) <= 32 and all(path_ok(p) for p in paths)
               and type(caps) is list and len(caps) <= 32
               and all(type(c) is str and LABEL.fullmatch(c) for c in caps)
               and caps == sorted(set(caps)), "continuity_plan_mismatch")
        folded = sorted(p.casefold() for p in paths)
        _check(not any(within(p, q) or within(q, p) for i, p in enumerate(folded)
                       for q in folded[i+1:]), "continuity_plan_mismatch")
        return intent, hashlib.sha256(_json(plan).encode("utf-8")).hexdigest(), folded

    def reserve_continuity(self, raw_intent, journal, *, trusted_source, compiled,
                           payload_bytes, plan, authority_revision, worker_principal,
                           reviewer_principal, pool, budget_limit, capacity_limit,
                           lease_id, now, expires_at):
        """Return True only for a new unarmed reservation, never a dispatch permit.

        The trusted coordinator supplies a fresh single-use 64-hex fencing ID.
        Cancellation or pre-arm expiry can release the local lease explicitly.
        A new lease may rebind the plan only on the same never-armed intent/pool.
        It cannot change the strict recipient, host, operation, nonce, task or
        any other immutable intent field. No reroute or retry is authorized.
        At arm its budget is charged once, conservatively even on nonexecution.
        The strict tombstone is permanent after arm, including nonexecution.
        Capacity is the pool's count of unresolved operations, not a head count.
        Strict observation proves delivery, not completion; observed work retains
        its holds until an independently verified completion integration exists.
        This version has no completion-based release API.
        """
        from .coordination import within
        self._cx_coordinator(trusted_source)
        intent, plan_sha, paths = self._cx_binding(raw_intent, journal, compiled,
            payload_bytes, plan, authority_revision, worker_principal, reviewer_principal)
        self._cx_time(now); self._cx_time(expires_at)
        _check(type(pool) is str and LABEL.fullmatch(pool)
               and type(budget_limit) is int and 1 <= budget_limit <= 10**12
               and type(capacity_limit) is int and 1 <= capacity_limit <= MAX_ACCEPTED,
               "continuity_invalid_pool")
        op, lease = intent.operation_id, self._cx_lease_digest(lease_id)
        strict = (intent.sha256, intent.nonce_sha256, intent.owner_task,
                  intent.task_id, trusted_source, intent.host_id)
        units = plan["budget"]
        values = (pool, units, plan_sha, authority_revision, worker_principal,
                  reviewer_principal, plan["worker"], plan["reviewer"], _json(paths), lease)
        with self._tx(write=True) as db:
            self._check_manifest(db)
            db.row_factory = sqlite3.Row
            delivery = db.execute("""SELECT intent_digest,nonce_digest,owner_task,task_id,
                claim_source,receipt_source,state FROM ssfx_relay_deliveries WHERE operation=?""",
                (op,)).fetchone()
            old = db.execute("SELECT * FROM cx_hold WHERE op=?", (op,)).fetchone()
            if delivery is not None:
                _check(tuple(delivery)[:6] == strict, "continuity_operation_collision")
                _check(old is not None, "continuity_legacy_claim_unknown")
            cfg = db.execute("SELECT budget,capacity FROM cx_pool WHERE id=?", (pool,)).fetchone()
            _check(cfg is None or tuple(cfg) == (budget_limit, capacity_limit),
                   "continuity_pool_mismatch")
            if old is not None:
                _check(now >= old["updated"], "continuity_clock_rollback")
                _check(old["pool"] == pool, "continuity_operation_collision")
                if old["lease"] == lease:
                    old_values = tuple(old[k] for k in ("pool","units","plan_sha","authority",
                        "wp","rp","worker","reviewer","paths","lease"))
                    _check(old_values == values and expires_at == old["expires"],
                           "continuity_operation_collision")
                    return False
                _check(not old["armed"] and old["released"] is not None
                       and delivery["state"] == "claimed", "continuity_operation_collision")
            else:
                _check(delivery is None, "continuity_legacy_claim_unknown")
                _check(not db.execute("""SELECT 1 FROM ssfx_relay_deliveries
                    WHERE nonce_digest=? OR (owner_task=? AND task_id=?)""",
                    (intent.nonce_sha256, intent.owner_task, intent.task_id)).fetchone(),
                    "continuity_operation_collision")
            _check(0 < expires_at - now <= 86400, "continuity_invalid_expiry")
            _check(not db.execute("SELECT 1 FROM cx_lease WHERE digest=?", (lease,)).fetchone(),
                   "continuity_lease_reused")
            _check(db.execute("SELECT count(*) FROM cx_lease").fetchone()[0] < MAX_ACCEPTED,
                   "continuity_history_capacity")
            # All checks and updates run under the same BEGIN IMMEDIATE. Never
            # consult an externally reconstructed 'active rows' list for exclusion.
            active = list(db.execute("SELECT * FROM cx_hold WHERE released IS NULL"))
            for h in active:
                _check(not any(within(p,q) or within(q,p) for p in paths
                               for q in json.loads(h["paths"])), "continuity_path_conflict")
                _check(not ({worker_principal, reviewer_principal} & {h["wp"],h["rp"]})
                       and not ({plan["worker"],plan["reviewer"]} & {h["worker"],h["reviewer"]}),
                       "continuity_principal_busy")
            _check(sum(h["pool"] == pool for h in active) < capacity_limit, "continuity_capacity_exceeded")
            spent = db.execute("SELECT COALESCE(SUM(units),0) FROM cx_hold WHERE pool=? AND armed=1",
                               (pool,)).fetchone()[0]
            reserved = sum(h["units"] for h in active if h["pool"] == pool and not h["armed"])
            _check(spent + reserved + units <= budget_limit, "continuity_budget_exceeded")
            if old is None:
                _check(db.execute("SELECT count(*) FROM ssfx_relay_deliveries").fetchone()[0]
                       < MAX_ACCEPTED, "strict delivery capacity")
                db.execute("""INSERT INTO ssfx_relay_deliveries
                    (operation,intent_digest,nonce_digest,owner_task,task_id,claim_source,receipt_source,state)
                    VALUES(?,?,?,?,?,?,?,'claimed')""", (op,*strict))
            if cfg is None:
                db.execute("INSERT INTO cx_pool VALUES(?,?,?)", (pool,budget_limit,capacity_limit))
            db.execute("""INSERT INTO cx_lease
                (digest,op,plan_sha,authority,wp,rp,reserved,expires)
                VALUES(?,?,?,?,?,?,?,?)""",
                (lease,op,plan_sha,authority_revision,worker_principal,reviewer_principal,now,expires_at))
            db.execute("""INSERT OR REPLACE INTO cx_hold
                (op,source_sha,spec_rev,pool,units,plan_sha,authority,wp,rp,worker,reviewer,paths,lease,
                 reserved,expires,updated,armed,released) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,NULL)""",
                (op,intent.source_sha,intent.spec_rev,*values,now,expires_at,now))
            return True

    def arm_continuity(self, raw_intent, journal, *, trusted_source, compiled, payload_bytes,
                       plan, authority_revision, worker_principal, reviewer_principal,
                       lease_id, now, authorized):
        """Checkpoint uncertainty before any possible side effect. Only the single
        successful caller gets True, after commit. This does not send anything.
        Loss of this return value is indistinguishable from an attempted send.
        """
        self._cx_coordinator(trusted_source)
        _check(authorized is True, "continuity_not_authorized")
        self._cx_time(now)
        lease = self._cx_lease_digest(lease_id)
        intent, plan_sha, _ = self._cx_binding(raw_intent, journal, compiled, payload_bytes,
            plan, authority_revision, worker_principal, reviewer_principal)
        op = intent.operation_id
        with self._tx(write=True) as db:
            self._check_manifest(db)
            db.row_factory = sqlite3.Row
            row = self._cx_row(db, op)
            _check(row is not None, "continuity_not_reserved")
            _check(row["lease"] == lease, "continuity_lease_mismatch")
            _check(not row["armed"] and row["released"] is None and row["strict_state"] == "claimed",
                   "continuity_not_reserved")
            _check(now >= row["updated"], "continuity_clock_rollback")
            _check(now < row["expires"], "continuity_lease_expired")
            _check((row["intent_digest"], row["claim_source"], row["plan_sha"], row["authority"],
                    row["wp"], row["rp"]) ==
                   (intent.sha256, trusted_source, plan_sha, authority_revision,
                    worker_principal, reviewer_principal), "continuity_plan_mismatch")
            db.execute("UPDATE cx_lease SET armed_at=? WHERE digest=?", (now,lease))
            db.execute("UPDATE cx_hold SET armed=1,updated=? WHERE op=?", (now, op))
            db.execute("UPDATE ssfx_relay_deliveries SET state='unknown' WHERE operation=?", (op,))
            return True

    @staticmethod
    def _cx_row(db, op):
        return db.execute("""SELECT h.*, d.state AS strict_state, d.intent_digest,
            d.claim_source, d.owner_task, d.task_id FROM cx_hold h
            JOIN ssfx_relay_deliveries d ON d.operation=h.op WHERE h.op=?""", (op,)).fetchone()

    def release_continuity(self, operation_id, *, trusted_source, lease_id, reason, now):
        """Explicit coordinator release, never automatic retry. A post-arm
        nonexecution needs original independently recorded strict receipt. Its
        strict op/nonce/logical tombstone stays closed; no automatic reissue."""
        self._cx_coordinator(trusted_source)
        _check(type(operation_id) is str and DELIVERY.fullmatch(operation_id),
               "continuity_invalid_operation")
        _check(type(reason) is str and reason in {"cancelled","revoked","expired","definitive_non_execution"},
               "continuity_invalid_release")
        self._cx_time(now)
        lease = self._cx_lease_digest(lease_id)
        with self._tx(write=True) as db:
            self._check_manifest(db)
            db.row_factory = sqlite3.Row
            row = self._cx_row(db, operation_id)
            _check(row is not None, "continuity_not_reserved")
            _check(row["claim_source"] == trusted_source, "continuity_not_authorized")
            _check(row["lease"] == lease, "continuity_lease_mismatch")
            _check(now >= row["updated"], "continuity_clock_rollback")
            if row["released"] is not None:
                _check(row["released"] == reason, "continuity_release_collision")
                return False
            if row["armed"]:
                _check(reason == "definitive_non_execution"
                       and row["strict_state"] == reason and db.execute(
                           "SELECT 1 FROM ssfx_relay_delivery_receipts WHERE operation=? AND outcome=?",
                           (operation_id,reason)).fetchone() is not None, "continuity_hold_unknown")
            else:
                _check(row["strict_state"] == "claimed" and reason != "definitive_non_execution",
                       "continuity_invalid_release")
                _check(reason != "expired" or now >= row["expires"], "continuity_lease_active")
            db.execute("UPDATE cx_lease SET released_at=?,release_reason=? WHERE digest=?", (now,reason,lease))
            db.execute("UPDATE cx_hold SET released=?,updated=? WHERE op=?", (reason,now,operation_id))
            return True

    def checkpoint_continuity(self, operation_id, *, trusted_source, lease_id, now):
        """Persist the coordinator's current lease clock high-water, not a permit.

        The trusted host must serialize time observations with checkpointing
        before relying on an expiry as authoritative, and supply a monotonic
        clock across recovery. A projected future time is not a durable fence.
        Checkpointing does not renew, release, or arm the lease.
        """
        self._cx_coordinator(trusted_source)
        _check(type(operation_id) is str and DELIVERY.fullmatch(operation_id),
               "continuity_invalid_operation")
        self._cx_time(now)
        lease = self._cx_lease_digest(lease_id)
        with self._tx(write=True) as db:
            self._check_manifest(db)
            db.row_factory = sqlite3.Row
            row = self._cx_row(db, operation_id)
            _check(row is not None, "continuity_not_reserved")
            _check(row["claim_source"] == trusted_source, "continuity_not_authorized")
            _check(row["lease"] == lease, "continuity_lease_mismatch")
            _check(row["released"] is None, "continuity_not_reserved")
            _check(now >= row["updated"], "continuity_clock_rollback")
            if now == row["updated"]:
                return False
            db.execute("UPDATE cx_hold SET updated=? WHERE op=?", (now, operation_id))
            return True

    def continuity_state(self, operation_id, *, now):
        """Read-only recovery projection; expiry never clears a hold.

        Only the coordinator's explicit durable checkpoint or another
        committed transition advances the clock high-water. A read at a
        supplied time is neither a fence nor evidence that a lease was unused.
        """
        self._cx_time(now)
        _check(type(operation_id) is str and DELIVERY.fullmatch(operation_id),
               "continuity_invalid_operation")
        with self._tx() as db:
            self._check_manifest(db)
            db.row_factory = sqlite3.Row
            row = self._cx_row(db, operation_id)
            if row is None:
                return None
            _check(now >= row["updated"], "continuity_clock_rollback")
            if row["released"] is not None:
                state, reason = "released", row["released"]
            elif row["armed"] and row["strict_state"] == "observed":
                state, reason = "observed", "strict_observation"
            elif row["armed"] and row["strict_state"] == "definitive_non_execution":
                state, reason = "definitive_non_execution", "coordinator_release_required"
            elif row["armed"]:
                state, reason = "unknown", "armed_outcome_unknown"
            else:
                state, reason = "reserved", ("lease_expired_unarmed" if now >= row["expires"] else "lease_active")
            return {"operation_id": operation_id, "owner_task": row["owner_task"],
                    "task_id": row["task_id"], "intent_digest": row["intent_digest"],
                    "source_sha": row["source_sha"], "spec_rev": row["spec_rev"],
                    "plan_digest": row["plan_sha"], "authority_revision": row["authority"],
                    "state": state, "reason": reason, "reserved_at": row["reserved"],
                    "expires_at": row["expires"], "checkpoint_at": row["updated"],
                    "holds_resources": state != "released",
                    "attempt_consumed": bool(row["armed"]), "retry_allowed": False,
                    "dispatch_authorized": False, "verified_live": False}
