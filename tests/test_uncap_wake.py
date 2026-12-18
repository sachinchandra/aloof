"""Free-tier uncap wake bug (QA HIGH, 1 Dec 2026, /workspace/qa-aloof/uncap-offline-dec1.md).

cap_account must remember each app's instance count before scaling to 0, and uncap_account must actively restore
apps the current tier allows (fixed web, workers, Postgres, autoscale min>=1) instead of leaving them 'idle' with
"wakes on next request". Apps on a plan the tier doesn't allow stay paused with an upgrade message and are never
cold-started. Offline: temp sqlite, fake runtime, no Docker.
"""
import json, time, uuid
import pytest
from fastapi.testclient import TestClient
from paas import api, billing, engine, controller, stripe_billing as S
from paas.db import q
from paas.crypto import load_spec
from test_unit import _acct_client


@pytest.fixture
def fake_engine(monkeypatch):
    import http.server, socket, threading

    class _H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200); self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"ok")
        def log_message(self, *a): pass

    sock = socket.socket(); sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]; sock.close()
    srv = http.server.HTTPServer(("127.0.0.1", port), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def start(name, drv, image, spec):
        q("insert into instances(id,app,provider,host,port,status,started) values(?,?,?,?,?,?,?)",
          ("i-" + uuid.uuid4().hex[:8], name, "local-docker", "127.0.0.1", port, "running", time.time()))

    class _Drv:
        def inspect(self, iid): return "running"
        def cpu_percent(self, iid): return 0
        def endpoint(self, iid): return ("127.0.0.1", port)

    drv = _Drv()
    monkeypatch.setattr(engine, "_start", start)
    monkeypatch.setattr(engine, "_stop", lambda o: q("update instances set status='stopped' where id=?", (o["id"],)))
    monkeypatch.setattr(engine, "get_drivers", lambda: {"local-docker": drv})
    monkeypatch.setattr(controller, "get_drivers", lambda: {"local-docker": drv})
    try: yield {"port": port}
    finally:   # leave nothing running for later tests' meter_tick (shared test DB)
        srv.shutdown()
        q("update instances set status='stopped' where app like 'uw%' or app like 'pg-uw%'")
        q("update apps set status='destroyed' where name like 'uw%' or name like 'pg-uw%'")


@pytest.fixture
def cold_calls(monkeypatch):
    calls = []; real = controller.cold_start
    def wrap(app): calls.append(app); return real(app)
    monkeypatch.setattr(controller, "cold_start", wrap)
    return calls


def _acct(tag, tier="free"):
    c = _acct_client(f"{tag}@example.com"); aid = c.get("/v1/auth/me").json()["id"]
    q("update accounts set tier=?, credit_cents=1000 where id=?", (tier, aid))
    return c, aid


def _app(aid, name, *, plan="shared-1x-256mb", instances=1, status="running", autoscale=None, kind=None, parent=None, pg_plan=None):
    now = time.time(); sp = {"name": name, "plan": plan, "instances": instances, "_image": "img", "source": {"image": "img"}}
    if autoscale is not None: sp["autoscale"] = autoscale
    if kind: sp["kind"] = kind
    if parent: sp["_parent"] = parent
    if pg_plan: sp["pg_plan"] = pg_plan
    q("insert into apps(name,account_id,spec,status,provider,created,updated) values(?,?,?,?,?,?,?)",
      (name, aid, json.dumps(sp), status, "local-docker", now, now))
    if status == "running":
        for i in range(instances):
            q("insert into instances(id,app,provider,host,port,status,started) values(?,?,?,?,?,?,?)",
              (f"{name}-{i}", name, "local-docker", "127.0.0.1", 9, "running", now))
    return name


def st(n): return q("select status from apps where name=?", (n,), one=True)["status"]
def running(n): return len(q("select id from instances where app=? and status='running'", (n,)))
def spec_of(n): return load_spec(q("select spec from apps where name=?", (n,), one=True)["spec"])
def events(n): return [e["msg"] for e in q("select msg from events where app=? order by ts, rowid", (n,))]
def proxy_get(n, host=None):
    r = TestClient(api.proxy).get("/", headers={"host": host or f"{n}.aloof.test"}); return r.status_code, r.text
AUTO0 = {"min": 0, "max": 1, "target_concurrency": 10, "idle_seconds": 300}


def test_cap_saves_resume_instances_before_scaling_to_zero(fake_engine):
    _, aid = _acct("uw1")
    _app(aid, "uw1-web"); _app(aid, "uw1-worker", instances=2, parent="uw1-web")
    billing.cap_account(aid)
    for n, k in (("uw1-web", 1), ("uw1-worker", 2)):
        assert st(n) == "capped" and running(n) == 0
        assert spec_of(n)["_resume_instances"] == k and spec_of(n)["instances"] == 0


def test_fixed_web_worker_postgres_restored_on_new_month(fake_engine):
    _, aid = _acct("uw2")
    _app(aid, "uw2-web"); _app(aid, "uw2-worker", instances=2, parent="uw2-web")
    _app(aid, "pg-uw2db", kind="postgres", pg_plan="pg-dev")
    billing.cap_account(aid)
    q("update accounts set month_key='1999-01' where id=?", (aid,)); billing.meter_tick(time.time())
    assert q("select month_key from accounts where id=?", (aid,), one=True)["month_key"] == billing.month_key()
    for n, k in (("uw2-web", 1), ("uw2-worker", 2), ("pg-uw2db", 1)):
        assert st(n) == "running" and running(n) == k, n
        sp = spec_of(n); assert "_resume_instances" not in sp and sp["instances"] == k
        assert not any("wakes on next request" in m for m in events(n)[-3:]), events(n)
        assert any(f"unpaused (new month); restarted with {k} instance" in m for m in events(n))
    assert proxy_get("uw2-web")[0] == 200


def test_legacy_capped_app_without_saved_count_restores_one(fake_engine):
    """Apps capped by the old code (spec.instances already 0, no _resume_instances), e.g. what is in prod today."""
    _, aid = _acct("uw3")
    _app(aid, "uw3-web", instances=0, status="capped"); _app(aid, "uw3-wk", instances=0, status="capped", parent="uw3-web")
    billing.uncap_account(aid, "new month")
    assert st("uw3-web") == "running" and running("uw3-web") == 1
    assert st("uw3-wk") == "running" and running("uw3-wk") == 1


def test_put_tier_upgrade_restores(fake_engine):
    c, aid = _acct("uw4")
    _app(aid, "uw4-web"); _app(aid, "uw4-worker", instances=2, parent="uw4-web"); _app(aid, "uw4-auto", autoscale=dict(AUTO0))
    billing.cap_account(aid)
    r = c.put("/v1/billing/tier", json={"tier": "hobby"}); assert r.status_code == 200, r.text
    assert st("uw4-web") == "running" and running("uw4-web") == 1
    assert st("uw4-worker") == "running" and running("uw4-worker") == 2
    assert st("uw4-auto") == "idle" and running("uw4-auto") == 0   # min=0: scale-to-zero, wakes on request
    assert any("upgraded to hobby" in m and "wakes on next request" in m for m in events("uw4-auto"))


def test_stripe_set_tier_restores(fake_engine):
    _, aid = _acct("uw5")
    _app(aid, "uw5-web"); _app(aid, "uw5-worker", instances=2, parent="uw5-web")
    _app(aid, "uw5-min1", autoscale={"min": 1, "max": 3, "target_concurrency": 10}, instances=2)
    billing.cap_account(aid)
    S.set_tier(aid, "hobby", "sub_uw5", why="test")
    assert running("uw5-web") == 1 and running("uw5-worker") == 2 and st("uw5-worker") == "running"
    assert st("uw5-min1") == "running" and running("uw5-min1") == 1   # autoscale min>=1: back to min, the autoscaler takes it from there
    assert any("unpaused (hobby plan); restarted with 2 instance" in m for m in events("uw5-worker"))


def test_autoscale_min0_control_wakes_on_request(fake_engine, cold_calls):
    _, aid = _acct("uw6")
    _app(aid, "uw6-auto", autoscale=dict(AUTO0))
    billing.cap_account(aid); assert proxy_get("uw6-auto")[0] == 402
    billing.uncap_account(aid, "new month")
    assert st("uw6-auto") == "idle" and running("uw6-auto") == 0
    code, _ = proxy_get("uw6-auto")
    assert code == 200 and cold_calls == ["uw6-auto"] and running("uw6-auto") == 1 and st("uw6-auto") == "running"


def test_disallowed_plan_no_autoscale_stays_paused_with_upgrade_message(fake_engine, cold_calls):
    _, aid = _acct("uw7")
    _app(aid, "uw7-big", plan="shared-1x-1gb"); _app(aid, "uw7-small")
    billing.cap_account(aid); billing.uncap_account(aid, "new month")
    assert st("uw7-big") == "capped" and running("uw7-big") == 0
    assert spec_of("uw7-big")["_resume_instances"] == 1   # kept for the restore after an upgrade
    assert any("shared-1x-1gb isn't available on the free tier" in m for m in events("uw7-big"))
    assert st("uw7-small") == "running" and running("uw7-small") == 1   # allowed sibling restored now
    code, body = proxy_get("uw7-big")
    assert code == 402 and "upgrade" in body.lower() and "shared-1x-1gb" in body and cold_calls == []
    # upgrade -> restored
    S.set_tier(aid, "hobby", "sub_uw7", why="test")
    assert st("uw7-big") == "running" and running("uw7-big") == 1 and "_resume_instances" not in spec_of("uw7-big")


def test_disallowed_plan_with_autoscale_is_never_cold_started(fake_engine, cold_calls):
    """QA 4b: a leftover shared-1x-1gb autoscale app on Free must not be woken by a request."""
    _, aid = _acct("uw8")
    _app(aid, "uw8-big", plan="shared-1x-1gb", autoscale=dict(AUTO0))
    billing.cap_account(aid); billing.uncap_account(aid, "new month")
    assert st("uw8-big") == "capped" and running("uw8-big") == 0
    code, body = proxy_get("uw8-big")
    assert code == 402 and "upgrade" in body.lower() and running("uw8-big") == 0
    # even if it is somehow idle (not capped) on Free, the proxy refuses to cold-start it
    q("update apps set status='idle' where name='uw8-big'")
    code, body = proxy_get("uw8-big")
    assert code == 402 and "shared-1x-1gb" in body and running("uw8-big") == 0
    assert controller.cold_start("uw8-big") is False and running("uw8-big") == 0


def test_scaled_to_zero_while_capped_stays_stopped(fake_engine):
    _, aid = _acct("uw9")
    _app(aid, "uw9-wk", instances=2, parent="x")
    billing.cap_account(aid)
    engine.scale("uw9-wk", 0)   # the customer turns it off while paused
    billing.uncap_account(aid, "new month")
    assert st("uw9-wk") == "stopped" and running("uw9-wk") == 0 and spec_of("uw9-wk")["instances"] == 0


def test_restart_failure_does_not_break_uncap(fake_engine, monkeypatch):
    _, aid = _acct("uw10")
    _app(aid, "uw10-a"); _app(aid, "uw10-b")
    billing.cap_account(aid)
    real = engine.scale
    def boom(name, n, reason="manual"):
        if name == "uw10-a" and n: raise RuntimeError("no capacity")
        return real(name, n, reason=reason)
    monkeypatch.setattr(engine, "scale", boom)
    billing.uncap_account(aid, "new month")
    assert running("uw10-b") == 1 and st("uw10-b") == "running"
    assert st("uw10-a") == "capped" and spec_of("uw10-a")["_resume_instances"] == 1   # retried on the next uncap
    assert any("restart failed" in m for m in events("uw10-a"))


def test_resume_past_due_control_unchanged(fake_engine):
    _, aid = _acct("uw11", tier="hobby")
    _app(aid, "uw11-web"); _app(aid, "uw11-auto", autoscale={"min": 1, "max": 3, "target_concurrency": 10}, instances=2)
    _app(aid, "uw11-wk", instances=2, parent="uw11-web")
    billing.pause_past_due(aid)
    assert all(st(n) == "past_due" for n in ("uw11-web", "uw11-auto", "uw11-wk"))
    billing.uncap_account(aid, "new month")   # uncap never touches past_due apps
    assert all(st(n) == "past_due" and running(n) == 0 for n in ("uw11-web", "uw11-auto", "uw11-wk"))
    billing.resume_past_due(aid)
    assert running("uw11-web") == 1 and running("uw11-auto") == 2 and running("uw11-wk") == 2
    assert all(st(n) == "running" for n in ("uw11-web", "uw11-auto", "uw11-wk"))


# ---- QA follow-up (1 Dec, b198c68): past_due keeps the capped size; blocked plans can't be started by hand; private spec keys ----
def test_capped_then_past_due_keeps_saved_size(fake_engine):
    _, aid = _acct("uw12")
    _app(aid, "uw12-wk", instances=2, parent="x")
    billing.cap_account(aid); assert spec_of("uw12-wk")["_resume_instances"] == 2
    billing.pause_past_due(aid)
    assert st("uw12-wk") == "past_due" and spec_of("uw12-wk")["_resume_instances"] == 2
    billing.resume_past_due(aid)
    assert st("uw12-wk") == "running" and running("uw12-wk") == 2


def test_blocked_plan_scale_up_refused_scale_down_allowed_sibling_scales(fake_engine):
    c, aid = _acct("uw13")
    _app(aid, "uw13-big", plan="shared-1x-1gb"); _app(aid, "uw13-small")
    billing.cap_account(aid); billing.uncap_account(aid, "new month")
    assert st("uw13-big") == "capped"
    r = c.post("/v1/apps/uw13-big/scale", json={"instances": 1})
    assert r.status_code == 402 and r.json()["code"] == "plan_upgrade_required" and "shared-1x-1gb" in r.json()["detail"]
    assert st("uw13-big") == "capped" and running("uw13-big") == 0
    with pytest.raises(engine.PlanBlocked): engine.scale("uw13-big", 2)
    assert c.post("/v1/apps/uw13-big/scale", json={"instances": 0}).status_code == 200   # scale to 0 always allowed
    r = c.post("/v1/apps/uw13-small/scale", json={"instances": 1})   # allowed sibling (already running at 1 after uncap)
    assert r.status_code == 200 and running("uw13-small") == 1
    engine.scale("uw13-small", 0); assert running("uw13-small") == 0
    assert c.post("/v1/apps/uw13-small/scale", json={"instances": 1}).status_code == 200 and running("uw13-small") == 1
    # after an upgrade the plan is allowed again: the customer's scale-to-0 is honoured, then a manual scale-up works
    S.set_tier(aid, "hobby", "sub_uw13", why="test")
    assert st("uw13-big") == "stopped" and running("uw13-big") == 0
    assert c.post("/v1/apps/uw13-big/scale", json={"instances": 1}).status_code == 200 and running("uw13-big") == 1


def test_blocked_plan_redeploy_and_rollback_refused(fake_engine, monkeypatch):
    c, aid = _acct("uw14")
    _app(aid, "uw14-big", plan="shared-1x-1gb")
    billing.cap_account(aid); billing.uncap_account(aid, "new month")
    started = []
    monkeypatch.setattr(engine, "_run_deploy", lambda *a, **k: started.append(a))
    r = c.post("/v1/apps", json={"name": "uw14-big", "source": {"image": "nginx:alpine"}})
    assert r.status_code == 402 and r.json()["code"] == "plan_upgrade_required" and "upgrade" in r.json()["detail"].lower()
    with pytest.raises(engine.PlanBlocked): engine.set_env("uw14-big", {"A": "1"})
    q("insert into releases(app,version,image,spec,status,reason,created) values(?,?,?,?,?,?,?)",
      ("uw14-big", 1, "img0", json.dumps({"name": "uw14-big", "plan": "shared-1x-1gb", "instances": 1, "source": {"image": "img0"}}), "superseded", "t", time.time()))
    r = c.post("/v1/apps/uw14-big/rollback", json={"version": 1})
    assert r.status_code == 402 and r.json()["code"] == "plan_upgrade_required"
    assert st("uw14-big") == "capped" and running("uw14-big") == 0 and started == []


def test_get_app_hides_resume_keys(fake_engine):
    c, aid = _acct("uw15")
    _app(aid, "uw15-wk", instances=2, parent="x")
    billing.cap_account(aid); engine.scale("uw15-wk", 0)
    sp = spec_of("uw15-wk"); assert "_resume_instances" in sp and "_resume_set" in sp
    for j in (c.get("/v1/apps/uw15-wk").json(), next(x for x in c.get("/v1/apps").json() if x["name"] == "uw15-wk"), engine.get_app("uw15-wk")):
        assert "_resume_instances" not in j["spec"] and "_resume_set" not in j["spec"] and "env" not in j["spec"]
