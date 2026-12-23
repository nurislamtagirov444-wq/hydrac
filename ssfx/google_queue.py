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
ui_observed: separate explicitly authorized operator-only reservation. The queue
does not click, submit, authenticate, attest cost or validate an operator's UI
assertions. Bind a freshly observed selection and exact submitted-text digest.

A lease is returned to one caller only, after SQLite commits. Lost lease/result:
recover the individual attempt as unknown after workers stop; never replay it.
Unknown attempts consume budget and retain their concurrency slot until settled.
The request ID must be the caller's stable external operation ID; choosing a new
ID does not make an unresolved attempt safe to repeat. Equal payloads may be
independent operations, so payload equality alone is not a replay detector.
Bound UI operations use the same external intent as the relay; the host must
coordinate their separate DBs. Neither grants dispatch or attests real identity.
"""
from contextlib import contextmanager, closing
from .google_ui_receipt import UIConfigObservation, validate_ui_preflight, inspect_ui_observation, validate_bound_ui
from .delivery_contract import DeliveryIntent, validate_intent, validate_receipt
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
# Reserve explicit UI transport names, including established shorthand and
# case/separator variants. Bare "gemini" is a product/model family, not a
# transport; resolve it to a documented route before any adapter is used.
# This guard is not an authoritative catalog or proof of a caller's transport.
UI_ROUTE_ALIASES = frozenset({
    "studio_ui", "studio_web", "aistudio", "ai_studio", "aistudio_ui",
    "ai_studio_ui", "aistudio_web", "ai_studio_web", "google_ai_studio",
    "aninexus", "aninexus_ui",
    "gemini_ui", "gemini_apps", "gemini_web",
})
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


def _is_ui_route(provider):
    return provider.lower().replace("-", "_").replace(".", "_") in UI_ROUTE_ALIASES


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
              BEGIN IMMEDIATE;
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
              CREATE TABLE IF NOT EXISTS gq_ui_auth(
                account TEXT PRIMARY KEY REFERENCES gq_account(account));
              CREATE TABLE IF NOT EXISTS gq_ui_plan(
                id TEXT PRIMARY KEY REFERENCES gq_job(id),
                nonce_digest TEXT NOT NULL UNIQUE,
                observed_model TEXT NOT NULL, observed_effort_label TEXT NOT NULL,
                no_key INTEGER NOT NULL CHECK(no_key=1),
                receipt_reason TEXT, response_present INTEGER CHECK(response_present IN (0,1)),
                nonce_match INTEGER CHECK(nonce_match IN (0,1)));
              CREATE TABLE IF NOT EXISTS gq_bound_account(
                account TEXT PRIMARY KEY REFERENCES gq_account(account));
              CREATE TABLE IF NOT EXISTS gq_ui_bound(
                id TEXT PRIMARY KEY REFERENCES gq_ui_plan(id),
                intent_sha256 TEXT NOT NULL UNIQUE,
                consumed INTEGER NOT NULL DEFAULT 0 CHECK(consumed IN (0,1)),
                evidence_sha256 TEXT);
              COMMIT;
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

    def authorize_ui(self, account, *, owner_authorized=False):
        """Trust an explicit operator authorization for this opaque account alias.
        No provider login, payment authorization or shared config-only opt-in is implied.
        """
        _ident(account)
        _need(owner_authorized is True, "operator_confirmation_required")
        with self._tx() as db:
            _need(db.execute("SELECT 1 FROM gq_account WHERE account=?", (account,)).fetchone() is not None,
                  "unconfigured_account")
            db.execute("INSERT OR IGNORE INTO gq_ui_auth(account) VALUES(?)", (account,))

    def authorize_bound_ui(self, account, *, owner_authorized=False):
        """Explicit opt-in is durable: this account cannot claim unbound UI jobs.
        Revoke_ui removes authorization; the bound-only policy is retained.
        """
        _ident(account)
        _need(owner_authorized is True, "operator_confirmation_required")
        with self._tx() as db:
            _need(db.execute("SELECT 1 FROM gq_account WHERE account=?", (account,)).fetchone() is not None,
                  "unconfigured_account")
            db.execute("INSERT OR IGNORE INTO gq_ui_auth VALUES(?)", (account,))
            db.execute("INSERT OR IGNORE INTO gq_bound_account VALUES(?)", (account,))

    @staticmethod
    def _bound_account(db, account):
        return db.execute("SELECT 1 FROM gq_bound_account WHERE account=?", (account,)).fetchone() is not None

    @staticmethod
    def _bound_job(row, intent):
        _need(type(intent) is DeliveryIntent and row["intent_sha256"] == intent.sha256,
              "ui_intent_mismatch")

    @staticmethod
    def _bound_observation(config, intent, observed_binding, observed_context, journal=None):
        try:
            _need(type(intent) is DeliveryIntent, "validated_ui_intent_required")
            if journal is not None:
                _need(validate_intent(intent.as_dict(), journal) == intent, "ui_intent_mismatch")
            validate_bound_ui(config, intent, observed_binding=observed_binding,
                              observed_context=observed_context)
        except ValueError as exc:
            raise QueueError(getattr(exc, "code", str(exc))) from exc

    def revoke_ui(self, account):
        """Revoke future UI reservations. Existing in-flight receipts may still settle."""
        _ident(account)
        with self._tx() as db:
            _need(db.execute("SELECT 1 FROM gq_account WHERE account=?", (account,)).fetchone() is not None,
                  "unconfigured_account")
            db.execute("DELETE FROM gq_ui_auth WHERE account=?", (account,))

    @staticmethod
    def _ui_authorized(db, account):
        _need(db.execute("SELECT 1 FROM gq_ui_auth WHERE account=?", (account,)).fetchone() is not None,
              "ui_observation_not_authorized")

    @staticmethod
    def _job(db, request_id):
        row = db.execute("SELECT j.*,u.nonce_digest,u.observed_model,u.observed_effort_label,u.no_key,"
                         "u.receipt_reason,u.response_present,u.nonce_match,b.intent_sha256,b.consumed,b.evidence_sha256 FROM gq_job j "
                         "LEFT JOIN gq_ui_plan u ON j.id=u.id LEFT JOIN gq_ui_bound b ON j.id=b.id WHERE j.id=?",
                         (_ident(request_id),)).fetchone()
        _need(row is not None, "unknown_request")
        return row

    @staticmethod
    def _summary(row):
        # Older ledgers may contain metadata written for non-received outcomes.
        # Keep historical bytes intact but never present them as provider reports.
        # Only non-UI modes with a response-derived state may expose those fields.
        report_visible = (
            (row["mode"] == "fixture" and row["state"] in {"fixture_received", "report_mismatch"})
            or (row["mode"] == "request_config_verified"
                and row["state"] in {"received_unattested", "report_mismatch"})
        )
        result = {"request_id": row["id"], "route": {k: row[k] for k in sorted(ROUTE_KEYS)},
                "catalog_revision": row["revision"], "mode": row["mode"], "state": row["state"],
                "reserve_units": row["reserve_units"], "claimed_at": row["claimed_at"],
                "reported_model": row["reported_model"] if report_visible else None,
                "reported_effort": row["reported_effort"] if report_visible else None,
                "applied_effort_verified": False, "model_identity_attested": False,
                "fixture": row["mode"] == "fixture"}
        if row["mode"] == "ui_observed":
            result.update(operator_ui_only=True, evidence_kind="ui_observed",
                          observed_model=row["observed_model"], observed_effort_label=row["observed_effort_label"],
                          no_api_key_selected=row["no_key"] == 1, receipt_reason=row["receipt_reason"],
                          response_present=None if row["response_present"] is None else bool(row["response_present"]),
                          nonce_match=None if row["nonce_match"] is None else bool(row["nonce_match"]),
                          runtime_model=None, runtime_effort=None, additional_cost_verified=False,
                          payload_binding_verified=False, verified_live=False, retry_allowed=False)
            if row["intent_sha256"] is not None:
                result.update(intent_sha256=row["intent_sha256"], pre_send_consumed=bool(row["consumed"]),
                              readback_evidence_sha256=row["evidence_sha256"], dispatch_authorized=False)
        return result

    @staticmethod
    def _ui_config(row):
        return validate_ui_preflight(
            request_id=row["id"], source="studio_ui", requested_model=row["model"],
            requested_effort=row["effort"], observed_model=row["observed_model"],
            observed_effort_label=row["observed_effort_label"], no_api_key_selected=row["no_key"] == 1,
            expected_nonce_sha256=row["nonce_digest"], payload_sha256=row["payload_sha256"],
            policy="ui_observed", ui_observation_authorized=True)

    def get(self, request_id):
        with closing(self._connect()) as db:
            return self._summary(self._job(db, request_id))

    def enqueue(self, request_id, route, payload_sha256, *, reserve_units, catalog_revision,
                mode="strict_attested"):
        _need(type(mode) is str and mode in MODES, "invalid_mode")
        _need(not _is_ui_route(_route(route)[0]), "ui_mode_required")
        return self._enqueue(request_id, route, payload_sha256, reserve_units=reserve_units,
                             catalog_revision=catalog_revision, mode=mode)

    def enqueue_ui(self, config, route, *, reserve_units, catalog_revision):
        """Bind immutable UI configuration and nonce digest; never store the raw nonce."""
        _need(type(config) is UIConfigObservation, "validated_ui_config_required")
        r = _route(route)
        _need(r[0] == "studio_ui" and r[2] == config.requested_model
              and r[3] == config.requested_effort, "ui_plan_mismatch")
        return self._enqueue(config.request_id, route, config.payload_sha256,
                             reserve_units=reserve_units, catalog_revision=catalog_revision,
                             mode="ui_observed", ui_config=config)

    def enqueue_bound_ui(self, intent, config, route, *, journal, observed_binding,
                         observed_context, reserve_units, catalog_revision):
        _need(journal is not None, "current_journal_required")
        self._bound_observation(config, intent, observed_binding, observed_context, journal)
        r = _route(route)
        _need(r == (intent.provider, intent.account_alias, intent.model, intent.effort)
              and catalog_revision == intent.catalog_rev, "ui_intent_mismatch")
        return self._enqueue(intent.operation_id, route, intent.payload_sha256,
                             reserve_units=reserve_units, catalog_revision=catalog_revision,
                             mode="ui_observed", ui_config=config, intent=intent)

    def _enqueue(self, request_id, route, payload_sha256, *, reserve_units, catalog_revision,
                 mode, ui_config=None, intent=None):
        rid = _ident(request_id); r = _route(route); _ident(catalog_revision)
        _need(type(payload_sha256) is str and SHA256.fullmatch(payload_sha256), "invalid_payload_digest")
        _integer(reserve_units, 1, 1000000000)
        values = (*r, catalog_revision, payload_sha256, reserve_units, mode)
        with self._tx() as db:
            cfg = db.execute("SELECT bucket,config_only FROM gq_account WHERE account=?", (r[1],)).fetchone()
            _need(cfg is not None, "unconfigured_account")
            _need(mode != "request_config_verified" or cfg["config_only"], "config_only_not_authorized")
            if ui_config is not None:
                self._ui_authorized(db, r[1])
                _need(self._bound_account(db, r[1]) == (intent is not None), "ui_bound_mode_required")
            elif self._bound_account(db, r[1]):
                raise QueueError("ui_bound_mode_required")
            old = db.execute("SELECT provider,account,model,effort,revision,payload_sha256,reserve_units,mode "
                             "FROM gq_job WHERE id=?", (rid,)).fetchone()
            if old:
                _need(tuple(old) == values, "idempotency_conflict")
                if ui_config is not None:
                    old_row = self._job(db, rid)
                    _need(self._ui_config(old_row) == ui_config and
                          old_row["intent_sha256"] == (intent.sha256 if intent else None), "idempotency_conflict")
            else:
                if ui_config is not None:
                    _need(db.execute("SELECT 1 FROM gq_ui_plan WHERE nonce_digest=?",
                                     (ui_config.expected_nonce_sha256,)).fetchone() is None, "nonce_reused")
                _need(db.execute("SELECT COUNT(*) FROM gq_job").fetchone()[0] < MAX_ROWS, "queue_capacity")
                db.execute("INSERT INTO gq_job(id,provider,account,model,effort,revision,payload_sha256,"
                           "reserve_units,mode,bucket,state) VALUES(?,?,?,?,?,?,?,?,?,?,'queued')",
                           (rid, *values, cfg["bucket"]))
                if ui_config is not None:
                    db.execute("INSERT INTO gq_ui_plan(id,nonce_digest,observed_model,observed_effort_label,no_key)"
                               " VALUES(?,?,?,?,1)", (rid, ui_config.expected_nonce_sha256,
                               ui_config.observed_model, ui_config.observed_effort_label))
                    if intent is not None:
                        db.execute("INSERT INTO gq_ui_bound(id,intent_sha256) VALUES(?,?)", (rid, intent.sha256))
            return self._summary(self._job(db, rid))

    def claim(self, request_id, capabilities):
        """Return {lease, ...summary}. Never returns previous lease or sends anything.
        capabilities: ONE current trusted-adapter row with exact route and catalog_revision.
        Refusals leave queued jobs untouched and consume no budget. No fallback or implicit retry.
        """
        return self._claim(request_id, capabilities)

    def claim_ui(self, request_id, capabilities, config, *, confirmed_payload_sha256):
        """Reserve one operator UI attempt after a fresh selection observation.
        Caller hashes the exact nonce-bearing submission in memory immediately before action;
        this compares a supplied digest, not a provider-attested payload binding.
        A reservation is not automatic send permission.
        """
        _need(type(config) is UIConfigObservation, "validated_ui_config_required")
        _need(type(confirmed_payload_sha256) is str and SHA256.fullmatch(confirmed_payload_sha256),
              "invalid_payload_digest")
        return self._claim(request_id, capabilities, ui_config=config,
                           confirmed_payload_sha256=confirmed_payload_sha256)

    def claim_bound_ui(self, request_id, capabilities, config, *, intent, journal,
                       observed_binding, observed_context, confirmed_payload_sha256):
        _need(journal is not None, "current_journal_required")
        self._bound_observation(config, intent, observed_binding, observed_context, journal)
        _need(type(confirmed_payload_sha256) is str and SHA256.fullmatch(confirmed_payload_sha256),
              "invalid_payload_digest")
        return self._claim(request_id, capabilities, ui_config=config,
                           confirmed_payload_sha256=confirmed_payload_sha256, intent=intent)

    def _claim(self, request_id, capabilities, *, ui_config=None, confirmed_payload_sha256=None, intent=None):
        _need(type(capabilities) is dict and set(capabilities) == ROUTE_KEYS | {"catalog_revision"},
              "invalid_capability")
        cap = _route({k: capabilities[k] for k in ROUTE_KEYS})
        revision = _ident(capabilities["catalog_revision"])
        with self._tx() as db:
            row = self._job(db, request_id)
            _need(row["state"] == "queued", "not_queued")
            _need(self._bound_account(db, row["account"]) == (intent is not None), "ui_bound_mode_required")
            if row["intent_sha256"] is not None or intent is not None:
                self._bound_job(row, intent)
            _need(cap == tuple(row[k] for k in ("provider","account","model","effort"))
                  and revision == row["revision"], "capability_mismatch")
            # No Google interface integrated here independently attests executed model AND effort.
            _need(row["mode"] != "strict_attested", "independent_attestation_unavailable")
            if ui_config is None:
                _need(row["mode"] != "ui_observed" and not _is_ui_route(row["provider"]), "ui_mode_required")
            else:
                _need(row["mode"] == "ui_observed" and row["provider"] == "studio_ui", "ui_mode_required")
                self._ui_authorized(db, row["account"])
                _need(self._ui_config(row) == ui_config, "ui_plan_mismatch")
                _need(hmac.compare_digest(row["payload_sha256"], confirmed_payload_sha256),
                      "payload_digest_mismatch")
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

    def recheck_ui_reservation(self, request_id, lease, *, capabilities, config,
                               observed_account, confirmed_payload_sha256):
        """Read-only local reservation/opt-in recheck before a host UI action.

        observed_account is an opaque account alias independently observed by the
        trusted host, not authenticated here. This checks supplied metadata and
        current SQLite state, not the actual UI profile or provider permission.
        It is not send authorization: the host must honor current user consent,
        stop/revocation and mandatory confirmations immediately before acting.
        A change after return is still possible. No dispatch occurs here.
        """
        _need(type(lease) is str and SHA256.fullmatch(lease), "invalid_lease")
        _need(type(config) is UIConfigObservation, "validated_ui_config_required")
        _need(type(capabilities) is dict and set(capabilities) == ROUTE_KEYS | {"catalog_revision"},
              "invalid_capability")
        cap = _route({k: capabilities[k] for k in ROUTE_KEYS})
        revision = _ident(capabilities["catalog_revision"])
        observed_account = _ident(observed_account)
        _need(type(confirmed_payload_sha256) is str and SHA256.fullmatch(confirmed_payload_sha256),
              "invalid_payload_digest")
        # Serialize the current read with revocation; no state is mutated.
        with self._tx() as db:
            row = self._job(db, request_id)
            _need(row["state"] == "dispatching", "not_dispatching")
            _need(row["mode"] == "ui_observed" and row["provider"] == "studio_ui", "ui_mode_required")
            _need(row["intent_sha256"] is None and not self._bound_account(db, row["account"]), "ui_bound_mode_required")
            _need(hmac.compare_digest(_digest(lease), row["lease_digest"]), "invalid_lease")
            self._ui_authorized(db, row["account"])
            _need(observed_account == row["account"], "ui_account_mismatch")
            _need(cap == tuple(row[k] for k in ("provider", "account", "model", "effort"))
                  and revision == row["revision"], "capability_mismatch")
            _need(self._ui_config(row) == config, "ui_plan_mismatch")
            _need(hmac.compare_digest(row["payload_sha256"], confirmed_payload_sha256),
                  "payload_digest_mismatch")
            return {**self._summary(row), "local_recheck_passed": True,
                    "dispatch_authorized": False}

    def recheck_bound_ui(self, request_id, lease, *, capabilities, config, intent,
                         journal, observed_binding, observed_context,
                         confirmed_payload_sha256):
        """Durable one-shot pre-send marker, not actual send authorization.

        Host must freshly observe the exact route, tab, chat, current context
        and owner consent, and coordinate the relay's same logical operation.
        A lost return or side effect is UNKNOWN; never consume a second time.
        """
        _need(journal is not None, "current_journal_required")
        self._bound_observation(config, intent, observed_binding, observed_context, journal)
        _need(type(lease) is str and SHA256.fullmatch(lease), "invalid_lease")
        _need(type(capabilities) is dict and set(capabilities) == ROUTE_KEYS | {"catalog_revision"},
              "invalid_capability")
        cap = _route({k: capabilities[k] for k in ROUTE_KEYS})
        revision = _ident(capabilities["catalog_revision"])
        _need(type(confirmed_payload_sha256) is str and SHA256.fullmatch(confirmed_payload_sha256),
              "invalid_payload_digest")
        with self._tx() as db:
            row = self._job(db, request_id)
            _need(row["state"] == "dispatching", "not_dispatching")
            self._bound_job(row, intent)
            self._ui_authorized(db, row["account"])
            _need(self._bound_account(db, row["account"]), "ui_bound_mode_required")
            _need(hmac.compare_digest(_digest(lease), row["lease_digest"]), "invalid_lease")
            _need(not row["consumed"], "pre_send_already_consumed")
            _need(cap == tuple(row[k] for k in ("provider","account","model","effort"))
                  and revision == row["revision"], "capability_mismatch")
            _need(self._ui_config(row) == config, "ui_plan_mismatch")
            _need(hmac.compare_digest(row["payload_sha256"], confirmed_payload_sha256),
                  "payload_digest_mismatch")
            db.execute("UPDATE gq_ui_bound SET consumed=1 WHERE id=?", (request_id,))
            return {**self._summary(self._job(db, request_id)), "local_recheck_passed": True,
                    "dispatch_authorized": False}

    def finish(self, request_id, lease, *, outcome, reported_model=None, reported_effort=None):
        """Finalize one reservation; provider reports are literal observations, not proof.
        Only pass known_failure if failure is certain. Ambiguous timeout/disconnection => unknown.
        """
        _need(type(lease) is str and SHA256.fullmatch(lease), "invalid_lease")
        _need(type(outcome) is str and outcome in {"received","known_failure","unknown"}, "invalid_outcome")
        _need(outcome == "received" or (reported_model is None and reported_effort is None),
              "metadata_without_response")
        if reported_model is not None: _model(reported_model)
        if reported_effort is not None: _ident(reported_effort)
        with self._tx() as db:
            row = self._job(db, request_id)
            _need(row["state"] == "dispatching", "not_dispatching")
            _need(row["mode"] != "ui_observed" and not _is_ui_route(row["provider"]), "ui_mode_required")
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

    def finish_ui(self, request_id, lease, *, outcome, response_present, observed_nonce=None):
        """Inspect the response nonce in memory for the reserved plan. No raw text
        or nonce is persisted, and no UI receipt is promoted to runtime evidence.
        """
        _need(type(lease) is str and SHA256.fullmatch(lease), "invalid_lease")
        with self._tx() as db:
            row = self._job(db, request_id)
            _need(row["state"] == "dispatching", "not_dispatching")
            _need(row["mode"] == "ui_observed" and row["provider"] == "studio_ui", "ui_mode_required")
            _need(row["intent_sha256"] is None, "ui_bound_mode_required")
            _need(hmac.compare_digest(_digest(lease), row["lease_digest"]), "invalid_lease")
            receipt = inspect_ui_observation(self._ui_config(row), outcome=outcome,
                                             response_present=response_present, observed_nonce=observed_nonce)
            db.execute("UPDATE gq_ui_plan SET receipt_reason=?,response_present=?,nonce_match=? WHERE id=?",
                       (receipt.reason, receipt.response_present, receipt.nonce_match, request_id))
            db.execute("UPDATE gq_job SET state=?,lease_digest=NULL WHERE id=?", (receipt.state, request_id))
            return self._summary(self._job(db, request_id))

    def finish_bound_ui(self, request_id, lease, *, intent, receipt, trusted_source,
                        observed_binding=None, observed_context=None,
                        response_present=None, observed_nonce=None):
        _need(type(lease) is str and SHA256.fullmatch(lease), "invalid_lease")
        return self._settle_bound(request_id, intent=intent, receipt=receipt,
                                  trusted_source=trusted_source, observed_binding=observed_binding,
                                  observed_context=observed_context, response_present=response_present,
                                  observed_nonce=observed_nonce, lease=lease)

    def settle_bound_unknown(self, request_id, *, intent, receipt, trusted_source,
                             observed_binding=None, observed_context=None,
                             response_present=None, observed_nonce=None):
        """Reconcile original UNKNOWN only with matching host receipt, no new lease."""
        return self._settle_bound(request_id, intent=intent, receipt=receipt,
                                  trusted_source=trusted_source, observed_binding=observed_binding,
                                  observed_context=observed_context, response_present=response_present,
                                  observed_nonce=observed_nonce)

    def _settle_bound(self, request_id, *, intent, receipt, trusted_source,
                      observed_binding, observed_context, response_present, observed_nonce,
                      lease=None):
        with self._tx() as db:
            row = self._job(db, request_id)
            _need(row["state"] == ("dispatching" if lease is not None else "unknown"),
                  "not_dispatching" if lease is not None else "not_unknown")
            self._bound_job(row, intent)
            if lease is not None:
                _need(hmac.compare_digest(_digest(lease), row["lease_digest"]), "invalid_lease")
            try:
                result = validate_receipt(intent, receipt, trusted_source=trusted_source,
                                          observed_binding=observed_binding,
                                          observed_context=observed_context)
            except ValueError as exc:
                raise QueueError(getattr(exc, "code", str(exc))) from exc
            outcome = result["status"]
            config = self._ui_config(row)
            if outcome != "unknown":
                self._bound_observation(config, intent, observed_binding, observed_context)
            if outcome in {"observed", "delivered"}:
                _need(bool(row["consumed"]), "pre_send_not_consumed")
            if outcome == "observed":
                observation = inspect_ui_observation(config, outcome="received",
                                                     response_present=response_present,
                                                     observed_nonce=observed_nonce)
                state, reason, present, matched = (observation.state, observation.reason,
                                                   observation.response_present, observation.nonce_match)
            else:
                _need(response_present is None and observed_nonce is None, "metadata_without_response")
                state = "known_failure" if outcome == "definitive_non_execution" else "unknown"
                reason = "definitive_non_execution" if state == "known_failure" else "submission_outcome_unknown"
                present = matched = None
            db.execute("UPDATE gq_ui_plan SET receipt_reason=?,response_present=?,nonce_match=? WHERE id=?",
                       (reason, present, matched, request_id))
            db.execute("UPDATE gq_ui_bound SET evidence_sha256=? WHERE id=?",
                       (result["evidence_sha256"], request_id))
            db.execute("UPDATE gq_job SET state=?,lease_digest=NULL WHERE id=?", (state, request_id))
            return self._summary(self._job(db, request_id))

    def recover(self, request_id, *, worker_stopped=False):
        """Operator only: confirm local worker stopped, mark its attempt unknown, never requeue."""
        _need(worker_stopped is True, "operator_confirmation_required")
        with self._tx() as db:
            row = self._job(db, request_id)
            _need(row["state"] == "dispatching", "not_dispatching")
            db.execute("UPDATE gq_job SET state='unknown',lease_digest=NULL WHERE id=?", (request_id,))
            if row["mode"] == "ui_observed":
                db.execute("UPDATE gq_ui_plan SET receipt_reason='submission_outcome_unknown',"
                           "response_present=NULL,nonce_match=NULL WHERE id=?", (request_id,))
            return self._summary(self._job(db, request_id))

    def settle_unknown(self, request_id, *, provider_settled=False):
        """Operator only, after separate reconciliation. Frees slot, not budget or request ID.
        This acknowledgment is not provider proof; reported model/effort remain unverified.
        """
        _need(provider_settled is True, "operator_confirmation_required")
        with self._tx() as db:
            row = self._job(db, request_id)
            _need(row["state"] == "unknown", "not_unknown")
            _need(row["intent_sha256"] is None, "ui_bound_mode_required")
            db.execute("UPDATE gq_job SET state='unknown_closed' WHERE id=?", (request_id,))
            return self._summary(self._job(db, request_id))
