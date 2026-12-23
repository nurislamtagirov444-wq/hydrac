"""Z16 cross-layer truth and read-only boundaries; fixed synthetic inputs only."""
import json
import unittest

from ssfx import docker_mcp_doctor as doctor
from ssfx.connector_inventory import project_inventory
from ssfx.continuity_audit import project_audit
from ssfx.mcp_continuity import (ContinuityMCP, PROTOCOL_VERSION,
                                 ModernContinuityMCP, MODERN_PROTOCOL_VERSION)
from ssfx.tool_router import route_tool
from test_ssfx_tool_router import fixture as route_fixture

REV = "a" * 40
OTHER = "b" * 40
NOW = 1000
STAMP = "2026-12-23T12:00:00Z"
REF = "https://github.com/nurislamtagirov444-wq/hydrac/blob/" + REV + "/research/z16-synthetic.md"
OP = "z16-private-operation"
TITLE = "z16-private-title"
REMAINING = "z16-private-remaining"
TOOL = "continuity_status"
FAMILIES = ("doctor_boundary","inventory_route","audit_parity","freshness",
            "authorization","source_integrity","replay","input_bounds")
COUNTS = dict.fromkeys(FAMILIES, 0)
FAILURES = 0


def wire(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def doctor_snapshot(**changes):
    return dict(schema=1, host_os="linux", engine_os="linux",
                context="local_owner_approved", cli="present", engine="present",
                plugin="present", cli_version="28.1.0", engine_version="28.1.0",
                plugin_version="0.44.3") | changes


def observation(**changes):
    return dict(connector="mcp-local", capability="read_repo", action="read",
                scope="hydrac", source="scoped_read", status="scoped_read_verified",
                evidence_ref=REF, base_sha=REV, observed_at=900, expires_at=1100) | changes


def inventory(*rows):
    return project_inventory(list(rows), base_sha=REV, trusted_now=NOW)


def snapshot(**changes):
    return dict(journal={"schema":1,"scope":"SS-FX numbered task sequence","tasks":[
        {"number":1,"title":TITLE,"reported":False,"implementation":"in_progress",
         "acceptance":"pending","evidence":[REF],"remaining":REMAINING}]},
        revision=REV, observed_at=STAMP, as_of=STAMP, max_age_s=60) | changes


def audit(s):
    return project_audit(s["journal"], revision=s["revision"], observed_at=s["observed_at"],
                         evidence_checks=s.get("evidence_checks"), recoveries=s.get("recoveries"),
                         max_age_s=s.get("max_age_s",86400))


class Session:
    def __init__(self, value=None, *, authorized=False):
        self.value = snapshot() if value is None else value
        self.loads = 0
        self.seq = 0
        self.adapter = ContinuityMCP(self.load, authorized=authorized)

    def load(self):
        self.loads += 1
        return self.value

    def request(self, method, params=None, *, ident=None):
        self.seq += 1
        msg = dict(jsonrpc="2.0", method=method, id=self.seq if ident is None else ident)
        if params is not None:
            msg["params"] = params
        return json.loads(self.adapter.handle(wire(msg)))

    def ready(self):
        result = self.request("initialize", {"protocolVersion":PROTOCOL_VERSION, "capabilities":{},
                    "clientInfo":{"name":"z16-fixture","version":"1"}})
        if result.get("result",{}).get("protocolVersion") != PROTOCOL_VERSION:
            raise AssertionError("handshake did not negotiate declared protocol")
        if self.adapter.handle(wire({"jsonrpc":"2.0","method":"notifications/initialized"})) is not None:
            raise AssertionError("notification unexpectedly returned a response")

    def call(self, *, ident=None, params=None):
        return self.request("tools/call", {"name":TOOL,"arguments":{}}
                            if params is None else params, ident=ident)


class ModernSession(Session):
    """Stateless read requests and per-invocation permission; never reuse legacy state."""
    def __init__(self,value=None,*,authorized=False):
        self.value=snapshot() if value is None else value
        self.loads=0
        self.seq=0
        self.adapter=ModernContinuityMCP()
        self.authorized=authorized

    def request(self,method,params=None,*,ident=None):
        self.seq+=1
        params=dict(params or {})
        meta={"io.modelcontextprotocol/protocolVersion":MODERN_PROTOCOL_VERSION,
              "io.modelcontextprotocol/clientCapabilities":{}}
        meta.update(params.pop("_meta",{}))
        params["_meta"]=meta
        msg=dict(jsonrpc="2.0",method=method,id=self.seq if ident is None else ident,params=params)
        return json.loads(self.adapter.handle(wire(msg),snapshot_loader=self.load,authorized=self.authorized))

    def ready(self):
        result=self.request("server/discover")["result"]
        if result["supportedVersions"]!=[MODERN_PROTOCOL_VERSION] or result["ttlMs"]!=0 or result["cacheScope"]!="private":
            raise AssertionError("stateless discovery contract drift")
        if self.loads!=0:
            raise AssertionError("discovery loaded snapshot")


class CrossLayer(unittest.TestCase):
    def cases(self, family, items, run):
        global FAILURES
        self.assertEqual(len(items), 8)
        for i, item in enumerate(items):
            with self.subTest(family=family, case=i):
                try:
                    run(item)
                except BaseException:
                    FAILURES += 1
                    raise
                finally:
                    COUNTS[family] += 1

    def gated_doctor(self, report):
        self.assertEqual(report["gateway_status"],"blocked")
        self.assertIs(report["dispatch_allowed"],False)
        self.assertIs(report["live_verified"],False)
        self.assertIs(report["compatibility_verified"],False)

    def gated_inventory(self, inv):
        self.assertEqual(inv["route_candidates"],[])
        self.assertIsNone(inv["verified_live_workers"])
        for flag in ("dispatch","authority_granted","runtime_identity_attested"):
            self.assertIs(inv[flag],False)

    def no_route(self, inv):
        req, _, plan = route_fixture()
        out = route_tool(req, inv["route_candidates"], trusted_now=NOW, assignment=plan)
        self.assertEqual(out["reason"],"no_verified_route")
        self.assertIs(out["dispatch"],False)
        self.assertIs(out["authority_granted"],False)

    def projection(self, session):
        response = session.call()
        self.assertIn("result",response)
        result = response["result"]
        self.assertIs(result["isError"],False)
        out = result["structuredContent"]
        self.assertEqual(out["live_status"],"UNKNOWN")
        for flag in ("dispatch","authority_granted","retry_allowed"):
            self.assertIs(out[flag],False)
        for block in (TITLE, REMAINING, REF, OP):
            self.assertNotIn(block,json.dumps(response))
        return out

    def denied(self, out):
        self.assertTrue("error" in out or out.get("result",{}).get("isError") is True)
        self.assertNotIn("structuredContent",out.get("result",{}))

    def test_doctor_metadata_never_confers_mcp_or_router_authority(self):
        changes = [{},{"plugin_version":"999.0.0"},{"host_os":"windows_server"},
                   {"context":"other"},{"engine_os":"windows"},
                   {"plugin":"missing","plugin_version":None},
                   {"engine":"timeout","engine_version":None,"engine_os":"unknown"},
                   {"cli_version":None}]
        def run(change):
            raw=doctor_snapshot(**change)
            report=doctor.parse_snapshot(wire(raw))
            self.assertEqual(report,doctor.assess(raw))
            self.gated_doctor(report)
            inv=inventory(observation())
            self.gated_inventory(inv)
            self.no_route(inv)
            session=Session(authorized=False); session.ready()
            self.denied(session.call())
            self.assertEqual(session.loads,0)
            modern=ModernSession(authorized=False);modern.ready()
            self.assertEqual(modern.request("tools/list")["result"]["tools"],[])
            self.denied(modern.call(params={"name":TOOL,"arguments":{},"_meta":{"authorized":True}}))
            self.assertEqual(modern.loads,0)
        self.cases("doctor_boundary",changes,run)

    def test_inventory_evidence_levels_never_create_executable_route(self):
        examples=[
            ("catalog",{"source":"catalog","status":"catalog","evidence_ref":"obs.catalog"}),
            ("connected",{"source":"connector_metadata","status":"connected","evidence_ref":"obs.connected"}),
            ("scoped_read_verified",{}),
            ("actual_write_observed",{"action":"write","source":"prior_write","status":"actual_write_observed",
                  "evidence_ref":"https://github.com/nurislamtagirov444-wq/hydrac/commit/"+REV}),
            ("stale",{"base_sha":OTHER}),("stale",{"expires_at":NOW}),
            ("blocked",{"source":"host_report","status":"blocked","evidence_ref":"obs.blocked"}),
            ("unknown",{"source":"none","status":"unknown","scope":"none","evidence_ref":None})]
        def run(item):
            expected,changes=item
            inv=inventory(observation(**changes))
            self.assertEqual(inv["rows"][0]["classification"],expected)
            self.gated_inventory(inv); self.no_route(inv)
            self.gated_doctor(doctor.assess(doctor_snapshot()))
        self.cases("inventory_route",examples,run)

    def test_mcp_aggregate_exact_audit_counts_no_detail(self):
        # Expected outcome classification remains independent from the MCP projection.
        variants=[
            ("unknown",None,REV,"hold_unknown","verified","host_verified"),
            ("claimed",None,REV,"hold_unknown","unverified","reported_unverified"),
            ("delivered","reported",REV,"hold_unknown","blocked","blocked"),
            (None,None,REV,"hold_unknown","unknown","unknown"),
            ("observed","observed",REV,"review_only","verified","host_verified"),
            ("definitive_non_execution","observed",REV,"hold_unknown","verified","host_verified"),
            ("observed",None,OTHER,"hold_stale","verified","stale"),
            ("observed","blocked",REV,"hold_blocked","unverified","reported_unverified")]
        def run(item):
            relay,watchdog,rev,recovery_class,check_status,check_class=item
            s=snapshot(evidence_checks=[dict(task=1,ref=REF,revision=rev,checked_at=STAMP,status=check_status)],
                       recoveries=[dict(task=1,operation_id=OP,revision=rev,checked_at=STAMP,
                                        relay_state=relay,watchdog_state=watchdog)])
            expected=audit(s)
            session=Session(s,authorized=True); session.ready()
            data=self.projection(session)
            self.assertEqual(session.loads,1)
            self.assertEqual(data["summary"]["evidence_by_class"][check_class],1)
            self.assertEqual(data["summary"]["recoveries_by_recommendation"][recovery_class],1)
            self.assertEqual(data["summary"],{key:expected["summary"][key] for key in data["summary"]})
            self.assertIs(expected["retry_allowed"],False)
            modern=ModernSession(s,authorized=True);modern.ready()
            self.assertEqual(modern.request("tools/list")["result"]["tools"][0]["name"],TOOL)
            self.assertEqual(modern.loads,0)
            self.assertEqual(self.projection(modern),data)
            self.assertEqual(modern.loads,1)
        self.cases("audit_parity",variants,run)

    def test_snapshot_freshness_independent_of_inventory_and_live_status(self):
        examples=[(STAMP,60,"FRESH",1100,"scoped_read_verified"),
                  ("2026-12-23T12:00:59Z",60,"FRESH",NOW,"stale"),
                  ("2026-12-23T12:01:00Z",60,"FRESH",1100,"scoped_read_verified"),
                  ("2026-12-23T12:01:01Z",60,"STALE",1100,"scoped_read_verified"),
                  ("2026-12-23T11:59:59Z",60,"UNKNOWN",NOW,"stale"),
                  (None,60,"UNKNOWN",1100,"scoped_read_verified"),
                  (STAMP,0,"FRESH",NOW,"stale"),
                  ("2026-12-23T12:00:01Z",0,"STALE",1100,"scoped_read_verified")]
        def run(item):
            as_of,max_age,fresh,expires,classification=item
            s=snapshot(max_age_s=max_age)
            if as_of is None: del s["as_of"]
            else: s["as_of"]=as_of
            check=inventory(observation(expires_at=expires))
            self.assertEqual(check["rows"][0]["classification"],classification)
            self.gated_inventory(check)
            session=Session(s,authorized=True); session.ready()
            self.assertEqual(self.projection(session)["snapshot_freshness"],fresh)
            self.assertEqual(session.loads,1)
            modern=ModernSession(s,authorized=True);modern.ready()
            self.assertEqual(self.projection(modern)["snapshot_freshness"],fresh)
            self.assertEqual(modern.loads,1)
        self.cases("freshness",examples,run)

    def test_client_metadata_and_tool_params_are_not_owner_authority(self):
        fields=[{"authorized":True},{"dispatch":True},{"path":"z16-private-path"},
                {"url":"https://example.invalid/z16-private-path"},{"revision":REV},
                {"account_alias":"fixture"},{"retry_allowed":True},{"route_id":"fixture"}]
        def run(args):
            # Doctor and inventory are positive metadata, but neither grants authorization.
            self.gated_doctor(doctor.assess(doctor_snapshot()))
            self.gated_inventory(inventory(observation()))
            session=Session(authorized=False); session.ready()
            self.denied(session.call(params={"name":TOOL,"arguments":{},"_meta":args}))
            self.assertEqual(session.loads,0)
            authorized=Session(authorized=True); authorized.ready()
            denied=authorized.call(params={"name":TOOL,"arguments":args})
            self.denied(denied)
            self.assertNotIn("z16-private-path",json.dumps(denied))
            self.assertEqual(authorized.loads,0)
            self.projection(authorized)
            self.assertEqual(authorized.loads,1)
            modern=ModernSession(authorized=False)
            self.denied(modern.call(params={"name":TOOL,"arguments":{},"_meta":args}))
            self.assertEqual(modern.loads,0)
            modern.authorized=True
            self.denied(modern.call(params={"name":TOOL,"arguments":args}))
            self.assertEqual(modern.loads,0)
            self.projection(modern)
            modern.authorized=False
            self.denied(modern.call())
            self.assertEqual(modern.loads,1)
        self.cases("authorization",fields,run)

    def test_invalid_host_snapshot_rejected_atomically_by_mcp(self):
        mutations=[
            lambda s:s.update(revision="z16-private-invalid"),
            lambda s:s.update(observed_at="2026-12-99T12:00:00Z"),
            lambda s:s["journal"]["tasks"][0].update(reported=True),
            lambda s:s["journal"]["tasks"][0].update(evidence=["https://example.invalid/z16-private-ref"]),
            lambda s:s.update(recoveries=[dict(task=1,operation_id=OP,revision=REV,checked_at=STAMP,
                                               relay_state="made-up",watchdog_state=None)]),
            lambda s:s.update(evidence_checks=[dict(task=1,ref=REF,revision=REV,
                           checked_at="2026-12-23T12:00:01Z",status="verified")]),
            lambda s:s.update(max_age_s=-1),
            lambda s:s.update(recoveries=[dict(task=99,operation_id=OP,revision=REV,
                           checked_at=STAMP,relay_state="unknown",watchdog_state=None)])]
        def run(mutate):
            s=snapshot();mutate(s)
            with self.assertRaises((ValueError,TypeError)):
                audit(s)
            session=Session(s,authorized=True);session.ready()
            out=session.call();self.denied(out)
            self.assertNotIn("z16-private-",json.dumps(out))
            self.assertEqual(session.loads,1)
            session.value=snapshot()
            self.projection(session)
            self.assertEqual(session.loads,2)
            modern=ModernSession(s,authorized=True)
            out=modern.call();self.denied(out)
            self.assertNotIn("z16-private-",json.dumps(out))
            modern.value=snapshot()
            self.projection(modern)
            self.assertEqual(modern.loads,2)
        self.cases("source_integrity",mutations,run)

    def test_legacy_replay_and_modern_permission_remain_scoped(self):
        def run(i):
            session=Session(authorized=True);session.ready()
            ident="z16-repeat-%d"%i
            out=session.call(ident=ident)
            self.assertFalse(out["result"]["isError"])
            for _ in range(2):
                self.denied(session.call(ident=ident))
            self.assertEqual(session.loads,1)
            # Modern IDs correlate one exchange only; permission and loader must be supplied again.
            modern=ModernSession(authorized=True)
            first=modern.call(ident=ident)["result"]["structuredContent"]
            modern.authorized=False
            self.denied(modern.call(ident=ident))
            self.assertEqual(modern.loads,1)
            modern.authorized=True
            modern.value=snapshot(revision=OTHER)
            other=modern.call(ident=ident)["result"]["structuredContent"]
            self.assertEqual(first["source_revision"],REV)
            self.assertEqual(other["source_revision"],OTHER)
            self.assertIs(other["retry_allowed"],False)
            self.assertEqual(modern.loads,2)
            inv=inventory(observation(capability="read-%d"%i))
            self.no_route(inv)
            self.gated_inventory(inv)
        self.cases("replay",list(range(8)),run)

    def test_invalid_doctor_and_inventory_inputs_never_poison_valid_mcp(self):
        variants=[
            (b"{", {"source":"catalog"}),
            (b"\xff", {"evidence_ref":"https://example.invalid/fixture"}),
            (b" " * 4097, {"observed_at":NOW+1}),
            (wire(doctor_snapshot(schema=True)), {"expires_at":900}),
            (wire(doctor_snapshot(plugin_version="private-invalid")), {"action":"execute"}),
            (wire(doctor_snapshot(context="remote")), {"scope":"none"}),
            (wire(doctor_snapshot(engine="missing")), {"capability":""}),
            (b'{"schema":1,"schema":1}', {"base_sha":"not-sha"})]
        def run(item):
            raw,changes=item
            report=doctor.parse_snapshot(raw)
            self.assertEqual(report["status"],"unknown")
            self.gated_doctor(report)
            with self.assertRaises(ValueError):
                inventory(observation(**changes))
            session=Session(authorized=True);session.ready()
            self.projection(session)
            self.assertEqual(session.loads,1)
            modern=ModernSession(authorized=True)
            self.projection(modern)
            self.assertEqual(modern.loads,1)
        self.cases("input_bounds",variants,run)


def tearDownModule():
    print("Z16_INTEGRATION "+json.dumps(dict(cases_per_family=COUNTS,total=sum(COUNTS.values()),
        failures=FAILURES,provider_calls=0,synthetic_only=True,dispatch_authorized=False,
        identity_attested=False,gateway_started=False),sort_keys=True),flush=True)


if __name__=="__main__":
    unittest.main()
