"""Admin apps listing: /v1/admin/apps endpoint and UI."""
import os, time
os.environ.setdefault("PAAS_STATUS_PROBES", "0")
from fastapi.testclient import TestClient
from paas import api, www, engine
from paas.db import q

c = TestClient(api.app, base_url="http://api.aloof.test")
CS = {"X-Aloof-CSRF": "1"}


def _reg(email):
    cl = TestClient(api.app, base_url="http://api.aloof.test")
    from paas import engine as _en, auth as _au
    if _en.reserved_staff_email(email):
        if not q("select 1 from accounts where lower(email)=?", (email.lower(),), one=True):
            _en.create_account(email, _au.hash_password("correct horse 1"), verified=True)
        assert cl.post("/v1/auth/login", json={"email": email, "password": "correct horse 1"}).status_code == 200
        return cl
    assert cl.post("/v1/auth/register", json={"email": email, "password": "correct horse 1"}).status_code == 200
    return cl


def owner():
    e = www.ADMIN_EMAIL
    if not q("select 1 from accounts where lower(email)=?", (e,), one=True):
        o = _reg(e)
    else:
        o = TestClient(api.app, base_url="http://api.aloof.test")
        assert o.post("/v1/auth/login", json={"email": e, "password": "correct horse 1"}).status_code == 200
    www.mark_flags()
    return o


def acct(email):
    return q("select * from accounts where email=?", (email,), one=True)


def test_admin_apps_requires_admin():
    """Non-admin users should get 401."""
    n = time.time_ns()
    user = _reg(f"user{n}@example.com")
    r = c.get("/v1/admin/apps")
    assert r.status_code == 401
    r = user.get("/v1/admin/apps")
    assert r.status_code == 401


def test_admin_apps_returns_apps_across_accounts():
    """Admin should see apps from multiple accounts."""
    o = owner()
    n = time.time_ns()
    real_email = f"real{n}@realco.io"
    test_email = f"test{n}@example.com"
    _reg(real_email)
    _reg(test_email)
    www.mark_flags()
    ra = acct(real_email)
    ta = acct(test_email)
    assert ta["is_test"] == 1 and not ra["is_test"]
    now = time.time()
    for name, aid, st in ((f"app1{n}", ra["id"], "running"), (f"app2{n}", ra["id"], "idle"), (f"tapp{n}", ta["id"], "running")):
        q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
          (name, aid, '{"plan":"shared-1x-512mb"}', st, "nbg1", now, now))
    q("insert into releases(app,version,status,created) values(?,?,?,?)", (f"app1{n}", 1, "deployed", now - 3600))
    q("insert into releases(app,version,status,created) values(?,?,?,?)", (f"app1{n}", 2, "deployed", now))
    try:
        r = o.get("/v1/admin/apps")
        assert r.status_code == 200
        j = r.json()
        assert "apps" in j and "total" in j and "running" in j and "by_status" in j
        names = {a["app_name"] for a in j["apps"]}
        assert f"app1{n}" in names and f"app2{n}" in names and f"tapp{n}" in names
        app1 = next(a for a in j["apps"] if a["app_name"] == f"app1{n}")
        assert app1["account_id"] == ra["id"]
        assert app1["account_email"] == real_email
        assert app1["account_tier"] == "free"
        assert app1["is_test"] is False
        assert app1["status"] == "running"
        assert "plan" in app1
        assert "public_url" in app1 and f"app1{n}" in app1["public_url"]
        assert app1["last_deploy_at"] == now
        tapp = next(a for a in j["apps"] if a["app_name"] == f"tapp{n}")
        assert tapp["is_test"] is True
    finally:
        q("delete from apps where name like ?", (f"%{n}",))
        q("delete from releases where app like ?", (f"%{n}",))


def test_admin_apps_filter_by_account():
    """Filter by account_id works."""
    o = owner()
    n = time.time_ns()
    real_email = f"real{n}@realco.io"
    _reg(real_email)
    www.mark_flags()
    ra = acct(real_email)
    now = time.time()
    q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
      (f"fapp{n}", ra["id"], '{"plan":"shared-1x-512mb"}', "running", "nbg1", now, now))
    try:
        r = o.get(f"/v1/admin/apps?account_id={ra['id']}")
        assert r.status_code == 200
        j = r.json()
        assert all(a["account_id"] == ra["id"] for a in j["apps"])
        assert any(a["app_name"] == f"fapp{n}" for a in j["apps"])
    finally:
        q("delete from apps where name like ?", (f"%{n}",))


def test_admin_apps_filter_by_status():
    """Filter by status works."""
    o = owner()
    n = time.time_ns()
    real_email = f"real{n}@realco.io"
    _reg(real_email)
    www.mark_flags()
    ra = acct(real_email)
    now = time.time()
    q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
      (f"sapp{n}", ra["id"], '{"plan":"shared-1x-512mb"}', "idle", "nbg1", now, now))
    try:
        r = o.get("/v1/admin/apps?status=idle")
        assert r.status_code == 200
        j = r.json()
        assert all(a["status"] == "idle" for a in j["apps"])
        assert any(a["app_name"] == f"sapp{n}" for a in j["apps"])
        r2 = o.get("/v1/admin/apps?status=running")
        j2 = r2.json()
        assert not any(a["app_name"] == f"sapp{n}" for a in j2["apps"])
    finally:
        q("delete from apps where name like ?", (f"%{n}",))


def test_admin_apps_exclude_test_accounts():
    """include_test=false excludes test account apps."""
    o = owner()
    n = time.time_ns()
    test_email = f"test{n}@example.com"
    _reg(test_email)
    www.mark_flags()
    ta = acct(test_email)
    assert ta["is_test"] == 1
    now = time.time()
    q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
      (f"xapp{n}", ta["id"], '{"plan":"shared-1x-512mb"}', "running", "nbg1", now, now))
    try:
        r_all = o.get("/v1/admin/apps?include_test=true")
        r_no_test = o.get("/v1/admin/apps?include_test=false")
        j_all = r_all.json()
        j_no_test = r_no_test.json()
        assert any(a["app_name"] == f"xapp{n}" for a in j_all["apps"])
        assert not any(a["app_name"] == f"xapp{n}" for a in j_no_test["apps"])
    finally:
        q("delete from apps where name like ?", (f"%{n}",))


def test_admin_apps_no_secrets_exposed():
    """Sensitive fields should not be exposed."""
    o = owner()
    n = time.time_ns()
    real_email = f"real{n}@realco.io"
    _reg(real_email)
    www.mark_flags()
    ra = acct(real_email)
    now = time.time()
    spec = '{"plan":"shared-1x-512mb","env":{"SECRET_KEY":"supersecret123"},"source":{"image":"my-secret-image:tag"}}'
    q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
      (f"secapp{n}", ra["id"], spec, "running", "nbg1", now, now))
    try:
        r = o.get("/v1/admin/apps")
        assert r.status_code == 200
        j = r.json()
        app = next((a for a in j["apps"] if a["app_name"] == f"secapp{n}"), None)
        assert app is not None
        text = str(app)
        assert "supersecret123" not in text
        assert "SECRET_KEY" not in text
        assert "my-secret-image" not in text
    finally:
        q("delete from apps where name like ?", (f"%{n}",))


def test_admin_apps_custom_domains():
    """Custom domains are included."""
    o = owner()
    n = time.time_ns()
    real_email = f"real{n}@realco.io"
    _reg(real_email)
    www.mark_flags()
    ra = acct(real_email)
    now = time.time()
    app_name = f"domapp{n}"
    q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
      (app_name, ra["id"], '{"plan":"shared-1x-512mb"}', "running", "nbg1", now, now))
    q("insert into domains(domain,app,account_id,verified,created) values(?,?,?,?,?)",
      (f"custom{n}.example.com", app_name, ra["id"], 1, now))
    q("insert into domains(domain,app,account_id,verified,created) values(?,?,?,?,?)",
      (f"unverified{n}.example.com", app_name, ra["id"], 0, now))
    try:
        r = o.get("/v1/admin/apps")
        assert r.status_code == 200
        j = r.json()
        app = next((a for a in j["apps"] if a["app_name"] == app_name), None)
        assert app is not None
        assert f"custom{n}.example.com" in app["custom_domains"]
        assert f"unverified{n}.example.com" not in app["custom_domains"]
    finally:
        q("delete from apps where name like ?", (f"%{n}",))
        q("delete from domains where domain like ?", (f"%{n}%",))


def test_admin_apps_instance_count():
    """Running instance count is included."""
    o = owner()
    n = time.time_ns()
    real_email = f"real{n}@realco.io"
    _reg(real_email)
    www.mark_flags()
    ra = acct(real_email)
    now = time.time()
    app_name = f"instapp{n}"
    q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
      (app_name, ra["id"], '{"plan":"shared-1x-512mb"}', "running", "nbg1", now, now))
    q("insert into instances(id,app,provider,host,port,status,started) values(?,?,?,?,?,?,?)",
      (f"inst1{n}", app_name, "local-docker", "127.0.0.1", 8080, "running", now))
    q("insert into instances(id,app,provider,host,port,status,started) values(?,?,?,?,?,?,?)",
      (f"inst2{n}", app_name, "local-docker", "127.0.0.1", 8081, "running", now))
    q("insert into instances(id,app,provider,host,port,status,started) values(?,?,?,?,?,?,?)",
      (f"inst3{n}", app_name, "local-docker", "127.0.0.1", 8082, "stopped", now))
    try:
        r = o.get("/v1/admin/apps")
        assert r.status_code == 200
        j = r.json()
        app = next((a for a in j["apps"] if a["app_name"] == app_name), None)
        assert app is not None
        assert app["instance_count"] == 2
    finally:
        q("delete from apps where name like ?", (f"%{n}",))
        q("delete from instances where id like ?", (f"%{n}",))


def test_admin_page_loads_behind_auth():
    """Admin page loads for admin, 404 for others."""
    o = owner()
    n = time.time_ns()
    user = _reg(f"nonowner{n}@example.com")
    r = o.get("/admin")
    assert r.status_code == 200
    assert "Apps" in r.text
    r2 = user.get("/admin")
    assert r2.status_code == 404
    no_session = TestClient(api.app, base_url="http://api.aloof.test")
    r3 = no_session.get("/admin", follow_redirects=False)
    assert r3.status_code in (302, 303, 307)
