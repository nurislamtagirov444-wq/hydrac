"""Durable SS-FX dispatch reservations for exact Google routes. No network or SDK.

Run on a trusted local filesystem. The coordinator stores only request/route metadata
and a digest of the prompt. It does not authenticate accounts, discover capabilities,
make API calls, attest model identity, or verify hidden reasoning. The caller must
bind a freshly read, authorized adapter capability to the requested account; passing
back the request itself is not a capability check. A local DB owner is trusted.

strict_attested: no supported Google route supplies an independent applied-effort
verifier here. Always fail closed BEFORE reserving, even if all strings match.
request_config_verified: an explicitly configured alternative; match an exact
capability row, record provider-reported model/effort without upgrading to proof.
fixture: local simulation only. Never hand a fixture lease to a live provider.

A lease is returned to one caller only, after SQLite commits. Lost lease/result:
recover the individual attempt as unknown after workers stop; never replay it.
Unknown attempts consume budget and retain their concurrency slot until settled.
"""
from contextlib import contextmanager, closing
import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time

ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}\Z", re.ASCII)
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,190}\Z", re.ASCII)
SHA256 = re.compile(r"[a-f0-9]{64}\Z", re.ASCII)
MODES = {"strict_attested", "request_config_verified", "fixture"}
ROUTE_KEYS = {"provider", "account", "model", "effort"}
MAX_ROWS = 100000


class QueueError(ValueError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _need(condition, code):
    if not condition:
        raise QueueError(code)


def _ident(value):
    _need(type(value) is str and ID.fullmatch(value), "invalid_identifier")
    return value


def _model(value):
    _need(type(value) is str and MODEL.fullmatch(value)
          and all(p not in ("", ".", "..") for p in value.split("/")), "invalid_model")
    return value


def _integer(value, low, high):
    _need(type(value) is int and low <= value <= high, "invalid_limit")
    return value


def _route(v):
    _need(type(v) is dict and set(v) == ROUTE_KEYS, "invalid_route")
    return (_ident(v["provider"]), _ident(v["account"]), _model(v["model"]), _ident(v["effort"]))


def _digest(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


class GoogleQueue:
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
            _need(db.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower() == "wal", "wal_required")
            db.executescript("""
              CREATE TABLE IF NOT EXISTS gq_budget(
                bucket TEXT PRIMARY KEY, rpm INTEGER NOT NULL, inflight INTEGER NOT NULL,
                max_calls INTEGER NOT NULL, max_units INTEGER NOT NULL,
                calls INTEGER NOT NULL DEFAULT 0, units INTEGER NOT NULL DEFAULT 0,
                last_claim INTEGER NOT NULL DEFAULT 0);
              CREATE TABLE IF NOT EXISTS gq_account(
                account TEXT PRIMARY KEY, bucket TEXT NOT NULL REFERENCES gq_budget(bucket),
                config_only INTEGER NOT NULL CHECK(config_only IN (0,1)));
              CREATE TABLE IF NOT EXISTS gq_job(
                id TEXT PRIMARY KEY, provider TEXT NOT NULL, account TEXT NOT NULL REFERENCES gq_account(account),
                model TEXT NOT NULL, effort TEXT NOT NULL, revision TEXT NOT NULL,
                payload_sha256 TEXT NOT NULL, reserve_units INTEGER NOT NULL, mode TEXT NOT NULL,
                bucket TEXT NOT NULL REFERENCES gq_budget(bucket), state TEXT NOT NULL,
                claimed_at INTEGER, lease_digest TEXT, reported_model TEXT, reported_effort TEXT);
              CREATE INDEX IF NOT EXISTS gq_rate ON gq_job(bucket, claimed_at);
              CREATE INDEX IF NOT EXISTS gq_inflight ON gq_job(bucket, state);
            """)

    def _connect(self):
        db = sqlite3.connect(str(self.path), timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        return db

    @contextmanager
    def _tx(self):
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def configure(self, account, *, requests_per_minute, max_inflight, max_calls, max_units,
                  quota_group="shared", allow_config_only=False):
        """Bind an opaque, owner-chosen account alias. Budgets cannot be reset via configure.
        Use one quota_group for all aliases that share a provider quota or billing project.
        The local units cap is cumulative RESERVATIONS, not verified provider cost.
        """
        _ident(account); _ident(quota_group)
        _need(type(allow_config_only) is bool, "invalid_opt_in")
        limits = (_integer(requests_per_minute, 1, 100000), _integer(max_inflight, 1, 10000),
                  _integer(max_calls, 0, 1000000000), _integer(max_units, 0, 1000000000000))
        with self._tx() as db:
            db.execute("INSERT OR IGNORE INTO gq_budget(bucket,rpm,inflight,max_calls,max_units) VALUES(?,?,?,?,?)",
                       (quota_group, *limits))
            cfg = db.execute("SELECT rpm,inflight,max_calls,max_units FROM gq_budget WHERE bucket=?",
                             (quota_group,)).fetchone()
            _need(tuple(cfg) == limits, "budget_policy_conflict")
            db.execute("INSERT OR IGNORE INTO gq_account VALUES(?,?,?)",
                       (account, quota_group, int(allow_config_only)))
            entry = db.execute("SELECT bucket,config_only FROM gq_account WHERE account=?", (account,)).fetchone()
            _need(tuple(entry) == (quota_group, int(allow_config_only)), "account_policy_conflict")

    @staticmethod
    def _job(db, request_id):
        row = db.execute("SELECT * FROM gq_job WHERE id=?", (_ident(request_id),)).fetchone()
        _need(row is not None, "unknown_request")
        return row

    @staticmethod
    def _summary(row):
        return {"request_id": row["id"], "route": {k: row[k] for k in sorted(ROUTE_KEYS)},
                "catalog_revision": row["revision"], "mode": row["mode"], "state": row["state"],
                "reserve_units": row["reserve_units"], "claimed_at": row["claimed_at"],
                "reported_model": row["reported_model"], "reported_effort": row["reported_effort"],
                "applied_effort_verified": False, "model_identity_attested": False,
                "fixture": row["mode"] == "fixture"}

    def get(self, request_id):
        with closing(self._connect()) as db:
            return self._summary(self._job(db, request_id))

    def enqueue(self, request_id, route, payload_sha256, *, reserve_units, catalog_revision,
                mode="strict_attested"):
        rid = _ident(request_id); r = _route(route); _ident(catalog_revision)
        _need(type(payload_sha256) is str and SHA256.fullmatch(payload_sha256), "invalid_payload_digest")
        _need(type(mode) is str and mode in MODES, "invalid_mode")
        _integer(reserve_units, 1, 1000000000)
        values = (*r, catalog_revision, payload_sha256, reserve_units, mode)
        with self._tx() as db:
            cfg = db.execute("SELECT bucket,config_only FROM gq_account WHERE account=?", (r[1],)).fetchone()
            _need(cfg is not None, "unconfigured_account")
            _need(mode != "request_config_verified" or cfg["config_only"], "config_only_not_authorized")
            old = db.execute("SELECT provider,account,model,effort,revision,payload_sha256,reserve_units,mode "
                             "FROM gq_job WHERE id=?", (rid,)).fetchone()
            if old:
                _need(tuple(old) == values, "idempotency_conflict")
            else:
                _need(db.execute("SELECT COUNT(*) FROM gq_job").fetchone()[0] < MAX_ROWS, "queue_capacity")
                db.execute("INSERT INTO gq_job(id,provider,account,model,effort,revision,payload_sha256,"
                           "reserve_units,mode,bucket,state) VALUES(?,?,?,?,?,?,?,?,?,?,'queued')",
                           (rid, *values, cfg["bucket"]))
            return self._summary(self._job(db, rid))

    def claim(self, request_id, capabilities):
        """Return {lease, ...summary}. Never returns previous lease or sends anything.
        capabilities: ONE current trusted-adapter row with exact route and catalog_revision.
        Refusals leave queued jobs untouched and consume no budget. No fallback or implicit retry.
        """
        _need(type(capabilities) is dict and set(capabilities) == ROUTE_KEYS | {"catalog_revision"},
              "invalid_capability")
        cap = _route({k: capabilities[k] for k in ROUTE_KEYS})
        revision = _ident(capabilities["catalog_revision"])
        with self._tx() as db:
            row = self._job(db, request_id)
            _need(row["state"] == "queued", "not_queued")
            _need(cap == tuple(row[k] for k in ("provider","account","model","effort"))
                  and revision == row["revision"], "capability_mismatch")
            # No Google interface integrated here independently attests executed model AND effort.
            _need(row["mode"] != "strict_attested", "independent_attestation_unavailable")
            bucket = row["bucket"]
            policy = db.execute("SELECT * FROM gq_budget WHERE bucket=?", (bucket,)).fetchone()
            _need(policy["calls"] < policy["max_calls"], "call_cap")
            _need(policy["units"] + row["reserve_units"] <= policy["max_units"], "unit_cap")
            n = db.execute("SELECT COUNT(*) FROM gq_job WHERE bucket=? AND state IN ('dispatching','unknown')",
                           (bucket,)).fetchone()[0]
            _need(n < policy["inflight"], "inflight_cap")
            now = max(int(time.time()), policy["last_claim"])
            recent = db.execute("SELECT COUNT(*) FROM gq_job WHERE bucket=? AND claimed_at>?",
                                (bucket, now-60)).fetchone()[0]
            _need(recent < policy["rpm"], "rate_cap")
            lease = secrets.token_hex(32)
            db.execute("UPDATE gq_job SET state='dispatching',claimed_at=?,lease_digest=? WHERE id=?",
                       (now, _digest(lease), request_id))
            db.execute("UPDATE gq_budget SET calls=calls+1,units=units+?,last_claim=? WHERE bucket=?",
                       (row["reserve_units"], now, bucket))
            return {**self._summary(self._job(db, request_id)), "lease": lease}

    def finish(self, request_id, lease, *, outcome, reported_model=None, reported_effort=None):
        """Finalize one reservation; provider reports are literal observations, not proof.
        Only pass known_failure if failure is certain. Ambiguous timeout/disconnection => unknown.
        """
        _need(type(lease) is str and SHA256.fullmatch(lease), "invalid_lease")
        _need(type(outcome) is str and outcome in {"received","known_failure","unknown"}, "invalid_outcome")
        if reported_model is not None: _model(reported_model)
        if reported_effort is not None: _ident(reported_effort)
        with self._tx() as db:
            row = self._job(db, request_id)
            _need(row["state"] == "dispatching", "not_dispatching")
            _need(hmac.compare_digest(_digest(lease), row["lease_digest"]), "invalid_lease")
            if outcome == "received":
                mismatch = ((reported_model is not None and row["model"] != reported_model)
                            or (reported_effort is not None and row["effort"] != reported_effort))
                state = ("report_mismatch" if mismatch else "fixture_received" if row["mode"] == "fixture"
                         else "received_unattested")
            else:
                state = outcome
            db.execute("UPDATE gq_job SET state=?,reported_model=?,reported_effort=?,lease_digest=NULL WHERE id=?",
                       (state, reported_model, reported_effort, request_id))
            return self._summary(self._job(db, request_id))

    def recover(self, request_id, *, worker_stopped=False):
        """Operator only: confirm local worker stopped, mark its attempt unknown, never requeue."""
        _need(worker_stopped is True, "operator_confirmation_required")
        with self._tx() as db:
            row = self._job(db, request_id)
            _need(row["state"] == "dispatching", "not_dispatching")
            db.execute("UPDATE gq_job SET state='unknown',lease_digest=NULL WHERE id=?", (request_id,))
            return self._summary(self._job(db, request_id))

    def settle_unknown(self, request_id, *, provider_settled=False):
        """Operator only, after separate reconciliation. Frees slot, not budget or request ID.
        This acknowledgment is not provider proof; reported model/effort remain unverified.
        """
        _need(provider_settled is True, "operator_confirmation_required")
        with self._tx() as db:
            row = self._job(db, request_id)
            _need(row["state"] == "unknown", "not_unknown")
            db.execute("UPDATE gq_job SET state='unknown_closed' WHERE id=?", (request_id,))
            return self._summary(self._job(db, request_id))
