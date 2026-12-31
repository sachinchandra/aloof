"""Per-account lifetime billing exemption: no debit/suspend/cap, past-due no-op, admin toggle. Test fixtures only."""
import time
from fastapi.testclient import TestClient
from paas import api, billing, engine, promo_policy as P, crypto, www
from paas.db import q
from test_unit import _acct_client, _stripe_ev
from test_admin_stages import owner2fa, _real, CS
from test_lowbal import _mails, _burn

w = TestClient(api.app)
def _post(evid, typ, o): raw, h = _stripe_ev(evid, typ, o); return w.post("/v1/billing/stripe/webhook", content=raw, headers=h).json()

def test_migration_only_marks_id_2_with_that_email():
    from paas import db
    sqls = [s for _, s in db.MIGRATIONS if "billing_exempt" in s]
    assert len(sqls) == 1
    assert "alter table accounts add column if not exists billing_exempt INTEGER default 0;" in sqls[0]
    assert "update accounts set billing_exempt=1 where id=2 and lower(email)='sachinchandra.999@gmail.com'" in sqls[0]
    a = engine.create_account(f"be-mig-{time.time_ns()}@example.com")
    assert a["id"] != 2 and not q("select billing_exempt from accounts where id=?", (a["id"],), one=True)["billing_exempt"]
    q("update accounts set email='sachinchandra.999@gmail.com' where id=?", (a["id"],))
    q("update accounts set billing_exempt=1 where id=2 and lower(email)='sachinchandra.999@gmail.com'")
    assert not q("select billing_exempt from accounts where id=?", (a["id"],), one=True)["billing_exempt"]
    row2 = q("select email, billing_exempt from accounts where id=2", one=True)
    if row2 and (row2["email"] or "").lower() != "sachinchandra.999@gmail.com":
        q("update accounts set billing_exempt=1 where id=2 and lower(email)='sachinchandra.999@gmail.com'")
        assert not q("select billing_exempt from accounts where id=2", one=True)["billing_exempt"]

def test_exempt_zero_balance_not_debited_or_suspended(monkeypatch):
    a = engine.create_account("be-zero@example.in")
    q("update accounts set credit_cents=0, tier='hobby', billing_exempt=1 where id=?", (a["id"],))
    q("insert into apps(name,account_id,spec,status,provider,created,updated) values(?,?,?,?,?,?,?)",
      ("be-zero-app", a["id"], crypto.dump_spec({"plan": "cpu-small", "instances": 1}), "running", "local-docker", 0, 0))
    q("insert into instances(id,app,status,started,host,port) values(?,?,?,?,?,?)", ("i-be-zero", "be-zero-app", "running", time.time() - 3600 * 1000, "127.0.0.1", 1))
    calls = []; monkeypatch.setattr(engine, "scale", lambda n, k, reason="": calls.append((n, k)))
    try:
        billing.meter_tick()
        assert q("select credit_cents from accounts where id=?", (a["id"],), one=True)["credit_cents"] == 0
        assert not calls and q("select status from apps where name='be-zero-app'", one=True)["status"] == "running"
        u = billing.month_summary(a["id"])["usage"]
        assert u.get("compute", {}).get("qty", 0) > 0 and u["compute"]["cost_cents"] > 0
    finally:
        q("delete from instances where app='be-zero-app'"); q("delete from apps where name='be-zero-app'")

def test_non_exempt_zero_balance_still_suspended(monkeypatch):
    a = engine.create_account("be-susp@example.in")
    q("update accounts set credit_cents=0.001, tier='hobby', billing_exempt=0 where id=?", (a["id"],))
    q("insert into apps(name,account_id,spec,status,provider,created,updated) values(?,?,?,?,?,?,?)",
      ("be-susp-app", a["id"], crypto.dump_spec({"plan": "cpu-small", "instances": 1}), "running", "local-docker", 0, 0))
    q("insert into instances(id,app,status,started,host,port) values(?,?,?,?,?,?)", ("i-be-susp", "be-susp-app", "running", time.time() - 3600 * 1000, "127.0.0.1", 1))
    calls = []; monkeypatch.setattr(engine, "scale", lambda n, k, reason="": calls.append((n, k)))
    try:
        billing.meter_tick()
        assert q("select credit_cents from accounts where id=?", (a["id"],), one=True)["credit_cents"] < 0
        assert calls == [("be-susp-app", 0)] and q("select status from apps where name='be-susp-app'", one=True)["status"] == "suspended"
    finally:
        q("delete from instances where app='be-susp-app'"); q("delete from apps where name='be-susp-app'")

def test_exempt_skips_plan_fee_and_hard_cap(monkeypatch):
    a = engine.create_account("be-fee@example.in"); aid, now = a["id"], time.time()
    q("update accounts set credit_cents=500000, tier='pro', month_key='1999-01', billing_exempt=1, stripe_subscription=null where id=?", (aid,))
    billing.meter_tick(now); billing.meter_tick(now)
    assert q("select credit_cents from accounts where id=?", (aid,), one=True)["credit_cents"] == 500000
    b = engine.create_account("be-cap@example.in"); bid = b["id"]
    billing.meter_tick(now)
    q("update accounts set billing_exempt=1, tier='free' where id=?", (bid,))
    q("insert into apps(name,account_id,spec,status,provider,created,updated) values(?,?,?,?,?,?,?)",
      ("be-cap-app", bid, crypto.dump_spec({"plan": "shared-1x-256mb", "instances": 1}), "running", "local-docker", now, now))
    q("insert into instances(id,app,provider,host,port,status,started) values(?,?,?,?,?,?,?)", ("be-cap-i", "be-cap-app", "local-docker", "x", 1, "running", now - 3600 * 24 * 30 * 2))
    credit0 = q("select credit_cents from accounts where id=?", (bid,), one=True)["credit_cents"]
    monkeypatch.setattr(engine, "scale", lambda *a, **k: q("update instances set status='stopped' where app=?", (a[0],)))
    try:
        billing.meter_tick(now)
        assert q("select status from apps where name='be-cap-app'", one=True)["status"] == "running"
        assert q("select credit_cents from accounts where id=?", (bid,), one=True)["credit_cents"] == credit0
        assert billing.month_summary(bid)["usage"].get("compute", {}).get("cost_cents", 0) > 0
    finally:
        q("delete from instances where app='be-cap-app'"); q("delete from apps where name='be-cap-app'")

def test_mark_past_due_noop_for_exempt(monkeypatch):
    monkeypatch.setenv("PAAS_PAST_DUE_ACTION", "limit")
    a = engine.create_account("be-pd@example.in")
    q("update accounts set tier='hobby', stripe_subscription='sub_bepd', billing_exempt=1 where id=?", (a["id"],))
    paused = []; monkeypatch.setattr(billing, "pause_past_due", lambda acct: paused.append(acct))
    assert P.mark_past_due(a["id"], "test") == "exempt"
    r = q("select tier, past_due_since, billing_exempt from accounts where id=?", (a["id"],), one=True)
    assert r["tier"] == "hobby" and not r["past_due_since"] and r["billing_exempt"] and paused == []
    assert q("select 1 from audit where action='billing.past_due_ignored_exempt' and account_id=?", (a["id"],), one=True)
    # payment_failed and subscription deleted/unpaid must not downgrade or pause
    c = _acct_client("be-wh@example.com"); aid = c.get("/v1/auth/me").json()["id"]
    q("update accounts set stripe_customer=?, stripe_subscription=?, tier='hobby', billing_exempt=1 where id=?", ("cus_bewh", "sub_bewh", aid))
    assert _post("evt_befail", "invoice.payment_failed", {"id": "in_bewh", "customer": "cus_bewh", "subscription": "sub_bewh", "attempt_count": 1, "metadata": {}})["past_due"] == "exempt"
    assert q("select tier, past_due_since from accounts where id=?", (aid,), one=True)["tier"] == "hobby"
    r = _post("evt_bedel", "customer.subscription.deleted", {"id": "sub_bewh", "status": "canceled"})
    assert r.get("exempt") and r.get("tier") == "hobby"
    assert q("select tier, stripe_subscription from accounts where id=?", (aid,), one=True)["tier"] == "hobby"
    q("update accounts set stripe_subscription='sub_bewh2' where id=?", (aid,))
    r = _post("evt_beunp", "customer.subscription.updated", {"id": "sub_bewh2", "status": "unpaid", "items": {"data": [{"price": {"id": "price_hobby"}}]}})
    assert r.get("exempt") and r.get("tier") == "hobby" and q("select tier from accounts where id=?", (aid,), one=True)["tier"] == "hobby"

def test_check_low_balance_skips_exempt(monkeypatch):
    sent = _mails(monkeypatch)
    a = engine.create_account("be-low@realmail.dev")
    q("update accounts set credit_cents=0, tier='hobby', billing_exempt=1, created=? where id=?", (time.time() - 7 * 3600, a["id"]))
    _burn(a["id"], 10)
    billing.check_low_balance()
    assert not [x for x in sent if x[0] == "be-low@realmail.dev"]
    b = engine.create_account("be-low-on@realmail.dev")
    q("update accounts set credit_cents=0, tier='hobby', billing_exempt=0, created=? where id=?", (time.time() - 7 * 3600, b["id"]))
    _burn(b["id"], 10)
    billing.check_low_balance()
    assert [x for x in sent if x[0] == "be-low-on@realmail.dev"]

def test_admin_billing_exempt_toggle():
    o = owner2fa(); _, u = _real(); path = f"/v1/admin/accounts/{u['id']}"
    q("update accounts set past_due_since=? where id=?", (time.time(), u["id"]))
    now = time.time()
    q("insert into apps(name,account_id,spec,status,provider,created,updated) values(?,?,?,?,?,?,?)",
      ("be-tog-app", u["id"], crypto.dump_spec({"plan": "shared-1x-256mb", "instances": 1}), "suspended", "local-docker", now, now))
    try:
        d = o.get(path).json(); assert "billing_exempt" in d["profile"] and not d["profile"]["billing_exempt"]
        assert o.post(path + "/billing-exempt", json={"exempt": True, "confirm": "nope", "reason": "comp"}, headers=CS).status_code == 400
        assert o.post(path + "/billing-exempt", json={"exempt": True, "confirm": u["email"], "reason": ""}, headers=CS).status_code == 400
        r = o.post(path + "/billing-exempt", json={"exempt": True, "confirm": u["email"], "reason": "lifetime comp"}, headers=CS)
        assert r.status_code == 200 and r.json()["billing_exempt"] is True
        row = q("select billing_exempt, past_due_since from accounts where id=?", (u["id"],), one=True)
        assert row["billing_exempt"] == 1 and not row["past_due_since"]
        assert q("select status from apps where name='be-tog-app'", one=True)["status"] == "running"
        assert o.get(path).json()["profile"]["billing_exempt"] == 1
        r = o.post(path + "/billing-exempt", json={"exempt": False, "confirm": u["email"], "reason": "ended"}, headers=CS)
        assert r.status_code == 200 and r.json()["billing_exempt"] is False
        assert not q("select billing_exempt from accounts where id=?", (u["id"],), one=True)["billing_exempt"]
        assert q("select 1 from audit where action='admin.billing_exempt' and detail like ?", (f"%account={u['id']}%",), one=True)
    finally:
        q("delete from instances where app='be-tog-app'"); q("delete from apps where name='be-tog-app'")

def test_past_due_does_not_block_exempt_but_suspended_still_does(monkeypatch):
    monkeypatch.setenv("PAAS_PAST_DUE_ACTION", "limit")
    a = engine.create_account("be-gate@example.in")
    q("update accounts set past_due_since=?, billing_exempt=1, suspended=0 where id=?", (time.time(), a["id"]))
    assert not engine.past_due_limited(a["id"]) and engine.account_active(a["id"])
    q("update accounts set billing_exempt=0 where id=?", (a["id"],))
    assert engine.past_due_limited(a["id"])
    q("update accounts set billing_exempt=1, suspended=1 where id=?", (a["id"],))
    assert not engine.past_due_limited(a["id"]) and not engine.account_active(a["id"])
    with __import__("pytest").raises(PermissionError, match="suspended"):
        engine.deploy(a["id"], {"name": "be-gate-app", "plan": "shared-1x-256mb", "source": {"image": "x"}})


def test_runway_returns_exempt_level_for_billing_exempt():
    """runway() returns level 'exempt' for billing_exempt accounts, never 'warn'/'critical'/'suspended'."""
    a = engine.create_account(f"be-rw-{time.time_ns()}@example.in")
    q("update accounts set credit_cents=0, tier='hobby', billing_exempt=1 where id=?", (a["id"],))
    rw = billing.runway(a["id"])
    assert rw["level"] == "exempt"
    assert rw["suspended_apps"] == 0
    assert rw["alerts"] is False
    assert rw["below_threshold"] is False
    b = engine.create_account(f"be-rw-on-{time.time_ns()}@example.in")
    q("update accounts set credit_cents=0, tier='hobby', billing_exempt=0 where id=?", (b["id"],))
    rw2 = billing.runway(b["id"])
    assert rw2["level"] in ("ok", "warn", "critical", "suspended", "free")
    assert rw2["level"] != "exempt"


def test_paid_customers_excludes_billing_exempt_and_admin():
    """paid_customers counter excludes billing_exempt and is_admin accounts (www.metrics is used by admin dashboard)."""
    a = engine.create_account(f"be-paid-{time.time_ns()}@payer.dev")
    q("insert into stripe_sessions(id,account_id,kind,status,created,updated) values(?,?,?,?,?,?)",
      (f"cs_be_paid_{a['id']}", a["id"], "topup", "paid", time.time(), time.time()))
    base = www.metrics()["paid_customers"]
    q("update accounts set billing_exempt=1 where id=?", (a["id"],))
    assert www.metrics()["paid_customers"] == base - 1
    q("update accounts set billing_exempt=0, is_admin=1 where id=?", (a["id"],))
    assert www.metrics()["paid_customers"] == base - 1
    q("update accounts set is_admin=0 where id=?", (a["id"],))
    assert www.metrics()["paid_customers"] == base


def test_put_billing_tier_no_charge_for_exempt():
    """PUT /v1/billing/tier skips wallet debit for billing_exempt accounts."""
    c = _acct_client(f"be-tier-{time.time_ns()}@example.com")
    aid = c.get("/v1/auth/me").json()["id"]
    q("update accounts set credit_cents=10000, tier='free', billing_exempt=1 where id=?", (aid,))
    credit0 = q("select credit_cents from accounts where id=?", (aid,), one=True)["credit_cents"]
    r = c.put("/v1/billing/tier", json={"tier": "hobby"})
    assert r.status_code == 200 and r.json()["tier"] == "hobby"
    credit1 = q("select credit_cents from accounts where id=?", (aid,), one=True)["credit_cents"]
    assert credit1 == credit0
    tier = q("select tier from accounts where id=?", (aid,), one=True)["tier"]
    assert tier == "hobby"
    q("update accounts set billing_exempt=0 where id=?", (aid,))
    q("update accounts set tier='free' where id=?", (aid,))
    r2 = c.put("/v1/billing/tier", json={"tier": "hobby"})
    assert r2.status_code == 200
    credit2 = q("select credit_cents from accounts where id=?", (aid,), one=True)["credit_cents"]
    assert credit2 < credit0
