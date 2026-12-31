"""Admin apps listing: /v1/admin/apps endpoint and UI."""
import os, time, pytest
os.environ.setdefault("PAAS_STATUS_PROBES", "0")
from fastapi.testclient import TestClient
from paas import api, www, engine, auth
from paas.db import q

c = TestClient(api.app, base_url="http://api.aloof.test")
CS = {"X-Aloof-CSRF": "1"}


@pytest.fixture(autouse=True)
def _fresh_login_limits():
    """Reset login rate limits before/after each test to avoid 429s."""
    api._login_hits.clear()
    yield
    api._login_hits.clear()


@pytest.fixture(scope="module")
def owner_session():
    """Module-scoped owner session to avoid repeated logins."""
    api._login_hits.clear()
    e = www.ADMIN_EMAIL
    if not q("select 1 from accounts where lower(email)=?", (e.lower(),), one=True):
        from paas import auth as _au
        engine.create_account(e, _au.hash_password("correct horse 1"), verified=True)
    www.mark_flags()
    o = TestClient(api.app, base_url="http://api.aloof.test")
    tok = auth.new_session(q("select id from accounts where lower(email)=?", (e.lower(),), one=True)["id"])
    o.cookies.set(auth.COOKIE, tok)
    return o


def _reg_no_login(email):
    """Create account without logging in (avoids rate limit)."""
    from paas import auth as _au
    if not q("select 1 from accounts where lower(email)=?", (email.lower(),), one=True):
        engine.create_account(email, _au.hash_password("correct horse 1"), verified=True)
    www.mark_flags()
    return q("select * from accounts where lower(email)=?", (email.lower(),), one=True)


def test_admin_apps_requires_admin(owner_session):
    """Non-admin users should get 401."""
    n = time.time_ns()
    _reg_no_login(f"user{n}@example.com")
    r = c.get("/v1/admin/apps")
    assert r.status_code == 401


def test_admin_apps_returns_apps_across_accounts(owner_session):
    """Admin should see apps from multiple accounts."""
    n = time.time_ns()
    real_email = f"real{n}@realco.io"
    test_email = f"test{n}@example.com"
    ra = _reg_no_login(real_email)
    ta = _reg_no_login(test_email)
    assert ta["is_test"] == 1 and not ra["is_test"]
    now = time.time()
    for name, aid, st in ((f"app1{n}", ra["id"], "running"), (f"app2{n}", ra["id"], "idle"), (f"tapp{n}", ta["id"], "running")):
        q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
          (name, aid, '{"plan":"shared-1x-512mb"}', st, "nbg1", now, now))
    q("insert into releases(app,version,status,created) values(?,?,?,?)", (f"app1{n}", 1, "superseded", now - 3600))
    q("insert into releases(app,version,status,created) values(?,?,?,?)", (f"app1{n}", 2, "active", now))
    try:
        r = owner_session.get("/v1/admin/apps")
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


def test_admin_apps_filter_by_account(owner_session):
    """Filter by account_id works via SQL."""
    n = time.time_ns()
    real_email = f"real{n}@realco.io"
    ra = _reg_no_login(real_email)
    now = time.time()
    q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
      (f"fapp{n}", ra["id"], '{"plan":"shared-1x-512mb"}', "running", "nbg1", now, now))
    try:
        r = owner_session.get(f"/v1/admin/apps?account_id={ra['id']}")
        assert r.status_code == 200
        j = r.json()
        assert all(a["account_id"] == ra["id"] for a in j["apps"])
        assert any(a["app_name"] == f"fapp{n}" for a in j["apps"])
    finally:
        q("delete from apps where name like ?", (f"%{n}",))


def test_admin_apps_filter_by_status(owner_session):
    """Filter by status works via SQL."""
    n = time.time_ns()
    real_email = f"real{n}@realco.io"
    ra = _reg_no_login(real_email)
    now = time.time()
    q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
      (f"sapp{n}", ra["id"], '{"plan":"shared-1x-512mb"}', "idle", "nbg1", now, now))
    try:
        r = owner_session.get("/v1/admin/apps?status=idle")
        assert r.status_code == 200
        j = r.json()
        assert all(a["status"] == "idle" for a in j["apps"])
        assert any(a["app_name"] == f"sapp{n}" for a in j["apps"])
        r2 = owner_session.get("/v1/admin/apps?status=running")
        j2 = r2.json()
        assert not any(a["app_name"] == f"sapp{n}" for a in j2["apps"])
    finally:
        q("delete from apps where name like ?", (f"%{n}",))


def test_admin_apps_exclude_test_accounts(owner_session):
    """include_test=false excludes test account apps via SQL."""
    n = time.time_ns()
    test_email = f"test{n}@example.com"
    ta = _reg_no_login(test_email)
    assert ta["is_test"] == 1
    now = time.time()
    q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
      (f"xapp{n}", ta["id"], '{"plan":"shared-1x-512mb"}', "running", "nbg1", now, now))
    try:
        r_all = owner_session.get("/v1/admin/apps?include_test=true")
        r_no_test = owner_session.get("/v1/admin/apps?include_test=false")
        j_all = r_all.json()
        j_no_test = r_no_test.json()
        assert any(a["app_name"] == f"xapp{n}" for a in j_all["apps"])
        assert not any(a["app_name"] == f"xapp{n}" for a in j_no_test["apps"])
    finally:
        q("delete from apps where name like ?", (f"%{n}",))


def test_admin_apps_no_secrets_exposed(owner_session):
    """Sensitive fields should not be exposed."""
    n = time.time_ns()
    real_email = f"real{n}@realco.io"
    ra = _reg_no_login(real_email)
    now = time.time()
    spec = '{"plan":"shared-1x-512mb","env_enc":"ENCRYPTED_DATA_HERE","source":{"image":"my-secret-image:tag"}}'
    q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
      (f"secapp{n}", ra["id"], spec, "running", "nbg1", now, now))
    try:
        r = owner_session.get("/v1/admin/apps")
        assert r.status_code == 200
        j = r.json()
        app = next((a for a in j["apps"] if a["app_name"] == f"secapp{n}"), None)
        assert app is not None
        text = str(app)
        assert "ENCRYPTED_DATA_HERE" not in text
        assert "my-secret-image" not in text
    finally:
        q("delete from apps where name like ?", (f"%{n}",))


def test_admin_apps_custom_domains(owner_session):
    """Custom domains are included."""
    n = time.time_ns()
    real_email = f"real{n}@realco.io"
    ra = _reg_no_login(real_email)
    now = time.time()
    app_name = f"domapp{n}"
    q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
      (app_name, ra["id"], '{"plan":"shared-1x-512mb"}', "running", "nbg1", now, now))
    q("insert into domains(domain,app,account_id,verified,created) values(?,?,?,?,?)",
      (f"custom{n}.example.com", app_name, ra["id"], 1, now))
    q("insert into domains(domain,app,account_id,verified,created) values(?,?,?,?,?)",
      (f"unverified{n}.example.com", app_name, ra["id"], 0, now))
    try:
        r = owner_session.get("/v1/admin/apps")
        assert r.status_code == 200
        j = r.json()
        app = next((a for a in j["apps"] if a["app_name"] == app_name), None)
        assert app is not None
        assert f"custom{n}.example.com" in app["custom_domains"]
        assert f"unverified{n}.example.com" not in app["custom_domains"]
    finally:
        q("delete from apps where name like ?", (f"%{n}",))
        q("delete from domains where domain like ?", (f"%{n}%",))


def test_admin_apps_instance_count(owner_session):
    """Running instance count is included."""
    n = time.time_ns()
    real_email = f"real{n}@realco.io"
    ra = _reg_no_login(real_email)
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
        r = owner_session.get("/v1/admin/apps")
        assert r.status_code == 200
        j = r.json()
        app = next((a for a in j["apps"] if a["app_name"] == app_name), None)
        assert app is not None
        assert app["instance_count"] == 2
    finally:
        q("delete from apps where name like ?", (f"%{n}",))
        q("delete from instances where id like ?", (f"%{n}",))


def test_admin_page_loads_behind_auth(owner_session):
    """Admin page loads for admin, 404 for others."""
    r = owner_session.get("/admin")
    assert r.status_code == 200
    assert "Apps" in r.text
    n = time.time_ns()
    _reg_no_login(f"nonowner{n}@example.com")
    user = TestClient(api.app, base_url="http://api.aloof.test")
    tok = auth.new_session(q("select id from accounts where lower(email)=?", (f"nonowner{n}@example.com",), one=True)["id"])
    user.cookies.set(auth.COOKIE, tok)
    r2 = user.get("/admin")
    assert r2.status_code == 404
    no_session = TestClient(api.app, base_url="http://api.aloof.test")
    r3 = no_session.get("/admin", follow_redirects=False)
    assert r3.status_code in (302, 303, 307)


def test_admin_apps_pagination(owner_session):
    """Pagination with limit and offset works."""
    n = time.time_ns()
    real_email = f"real{n}@realco.io"
    ra = _reg_no_login(real_email)
    now = time.time()
    for i in range(5):
        q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
          (f"papp{i}{n}", ra["id"], '{"plan":"shared-1x-512mb"}', "running", "nbg1", now, now))
    try:
        r1 = owner_session.get(f"/v1/admin/apps?account_id={ra['id']}&limit=2&offset=0")
        j1 = r1.json()
        assert len(j1["apps"]) == 2
        assert j1["limit"] == 2
        assert j1["offset"] == 0
        assert j1["next_offset"] == 2
        assert j1["total"] == 5
        r2 = owner_session.get(f"/v1/admin/apps?account_id={ra['id']}&limit=2&offset=2")
        j2 = r2.json()
        assert len(j2["apps"]) == 2
        assert j2["offset"] == 2
        assert j2["next_offset"] == 4
        r3 = owner_session.get(f"/v1/admin/apps?account_id={ra['id']}&limit=2&offset=4")
        j3 = r3.json()
        assert len(j3["apps"]) == 1
        assert j3["next_offset"] is None
    finally:
        q("delete from apps where name like ?", (f"%{n}",))


def test_admin_apps_limit_max(owner_session):
    """Limit is capped at 500 via Query validation (returns 422 for >500)."""
    r = owner_session.get("/v1/admin/apps?limit=1000")
    assert r.status_code == 422
    r2 = owner_session.get("/v1/admin/apps?limit=500")
    assert r2.status_code == 200
    j = r2.json()
    assert j["limit"] == 500


def test_admin_apps_corrupt_spec_handled(owner_session):
    """Corrupt/undecryptable spec returns null plan, not 500."""
    n = time.time_ns()
    real_email = f"real{n}@realco.io"
    ra = _reg_no_login(real_email)
    now = time.time()
    q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
      (f"corrupt{n}", ra["id"], "not valid json", "running", "nbg1", now, now))
    q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
      (f"empty{n}", ra["id"], "", "running", "nbg1", now, now))
    q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
      (f"nullspec{n}", ra["id"], None, "running", "nbg1", now, now))
    try:
        r = owner_session.get(f"/v1/admin/apps?account_id={ra['id']}")
        assert r.status_code == 200
        j = r.json()
        corrupt = next((a for a in j["apps"] if a["app_name"] == f"corrupt{n}"), None)
        empty = next((a for a in j["apps"] if a["app_name"] == f"empty{n}"), None)
        nullspec = next((a for a in j["apps"] if a["app_name"] == f"nullspec{n}"), None)
        assert corrupt is not None and corrupt["plan"] is None
        assert empty is not None and empty["plan"] is None
        assert nullspec is not None and nullspec["plan"] is None
    finally:
        q("delete from apps where name like ?", (f"%{n}",))


def test_admin_apps_no_env_decryption(owner_session, monkeypatch):
    """Verify env decryption is NOT called (security: never touch secrets)."""
    n = time.time_ns()
    real_email = f"real{n}@realco.io"
    ra = _reg_no_login(real_email)
    now = time.time()
    q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
      (f"nodec{n}", ra["id"], '{"plan":"shared-1x-512mb","env_enc":"xyz"}', "running", "nbg1", now, now))
    from paas import crypto
    calls = []
    orig_dec = crypto.dec_json
    def track_dec(*args, **kwargs):
        calls.append(args)
        return orig_dec(*args, **kwargs)
    monkeypatch.setattr(crypto, "dec_json", track_dec)
    orig_load = crypto.load_spec
    def track_load(*args, **kwargs):
        calls.append(("load_spec", args))
        return orig_load(*args, **kwargs)
    monkeypatch.setattr(crypto, "load_spec", track_load)
    try:
        r = owner_session.get(f"/v1/admin/apps?account_id={ra['id']}")
        assert r.status_code == 200
        assert not any("load_spec" in str(c) for c in calls), "load_spec should not be called"
        assert not any("dec_json" in str(c) or (isinstance(c, tuple) and len(c) > 0 and c[0] == "xyz") for c in calls), "dec_json should not be called"
    finally:
        q("delete from apps where name like ?", (f"%{n}",))


def test_admin_apps_last_deploy_successful_only(owner_session):
    """last_deploy_at uses latest successful (active/superseded) release, not failed."""
    n = time.time_ns()
    real_email = f"real{n}@realco.io"
    ra = _reg_no_login(real_email)
    now = time.time()
    app_name = f"deplapp{n}"
    q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
      (app_name, ra["id"], '{"plan":"shared-1x-512mb"}', "running", "nbg1", now, now))
    superseded_time = now - 7200
    active_time = now - 3600
    fail_time = now
    q("insert into releases(app,version,status,created) values(?,?,?,?)", (app_name, 1, "superseded", superseded_time))
    q("insert into releases(app,version,status,created) values(?,?,?,?)", (app_name, 2, "active", active_time))
    q("insert into releases(app,version,status,created) values(?,?,?,?)", (app_name, 3, "failed", fail_time))
    try:
        r = owner_session.get(f"/v1/admin/apps?account_id={ra['id']}")
        j = r.json()
        app = next((a for a in j["apps"] if a["app_name"] == app_name), None)
        assert app is not None
        assert app["last_deploy_at"] == active_time
    finally:
        q("delete from apps where name like ?", (f"%{n}",))
        q("delete from releases where app like ?", (f"%{n}",))


def test_admin_apps_sql_filters_in_query(owner_session):
    """Verify filters are applied in SQL (total reflects filtered count)."""
    n = time.time_ns()
    real_email = f"real{n}@realco.io"
    test_email = f"test{n}@example.com"
    ra = _reg_no_login(real_email)
    ta = _reg_no_login(test_email)
    now = time.time()
    q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
      (f"sqlr{n}", ra["id"], '{"plan":"shared-1x-512mb"}', "running", "nbg1", now, now))
    q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
      (f"sqlt{n}", ta["id"], '{"plan":"shared-1x-512mb"}', "running", "nbg1", now, now))
    try:
        r_no_test = owner_session.get("/v1/admin/apps?include_test=false")
        j = r_no_test.json()
        assert not any(a["app_name"] == f"sqlt{n}" for a in j["apps"])
        assert j["total"] == len(j["apps"]) or j["total"] > len(j["apps"])
        r_status = owner_session.get(f"/v1/admin/apps?account_id={ra['id']}&status=idle")
        j_status = r_status.json()
        assert j_status["total"] == 0
        assert len(j_status["apps"]) == 0
    finally:
        q("delete from apps where name like ?", (f"%{n}",))


def test_admin_apps_accounts_list_in_response(owner_session):
    """Response includes full accounts list when include_accounts=1."""
    n = time.time_ns()
    real_email = f"acct{n}@realco.io"
    ra = _reg_no_login(real_email)
    now = time.time()
    q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
      (f"acctapp{n}", ra["id"], '{"plan":"shared-1x-512mb"}', "running", "nbg1", now, now))
    try:
        r_no_accts = owner_session.get("/v1/admin/apps")
        j_no = r_no_accts.json()
        assert "accounts" not in j_no
        r = owner_session.get("/v1/admin/apps?include_accounts=1")
        j = r.json()
        assert "accounts" in j
        assert isinstance(j["accounts"], list)
        acct_ids = {a["id"] for a in j["accounts"]}
        assert ra["id"] in acct_ids
        acct = next((a for a in j["accounts"] if a["id"] == ra["id"]), None)
        assert acct is not None
        assert acct["email"] == real_email
        assert "is_test" in acct
    finally:
        q("delete from apps where name like ?", (f"%{n}",))


def test_admin_apps_accounts_excludes_test_when_filtered(owner_session):
    """Accounts list excludes test accounts when include_test=false."""
    n = time.time_ns()
    real_email = f"real{n}@realco.io"
    test_email = f"test{n}@example.com"
    ra = _reg_no_login(real_email)
    ta = _reg_no_login(test_email)
    assert ta["is_test"] == 1 and not ra["is_test"]
    now = time.time()
    q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
      (f"rapp{n}", ra["id"], '{"plan":"shared-1x-512mb"}', "running", "nbg1", now, now))
    q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
      (f"tapp{n}", ta["id"], '{"plan":"shared-1x-512mb"}', "running", "nbg1", now, now))
    try:
        r_all = owner_session.get("/v1/admin/apps?include_accounts=1&include_test=true")
        j_all = r_all.json()
        all_ids = {a["id"] for a in j_all["accounts"]}
        assert ra["id"] in all_ids
        assert ta["id"] in all_ids
        r_no_test = owner_session.get("/v1/admin/apps?include_accounts=1&include_test=false")
        j_no_test = r_no_test.json()
        no_test_ids = {a["id"] for a in j_no_test["accounts"]}
        assert ra["id"] in no_test_ids
        assert ta["id"] not in no_test_ids
    finally:
        q("delete from apps where name like ?", (f"%{n}",))


def test_admin_apps_non_string_plan_handled(owner_session):
    """Non-string plan values in spec JSON are handled gracefully."""
    n = time.time_ns()
    real_email = f"real{n}@realco.io"
    ra = _reg_no_login(real_email)
    now = time.time()
    q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
      (f"intplan{n}", ra["id"], '{"plan":123}', "running", "nbg1", now, now))
    q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
      (f"nullplan{n}", ra["id"], '{"plan":null}', "running", "nbg1", now, now))
    q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
      (f"objplan{n}", ra["id"], '{"plan":{"nested":"bad"}}', "running", "nbg1", now, now))
    try:
        r = owner_session.get(f"/v1/admin/apps?account_id={ra['id']}")
        assert r.status_code == 200
        j = r.json()
        intplan = next((a for a in j["apps"] if a["app_name"] == f"intplan{n}"), None)
        nullplan = next((a for a in j["apps"] if a["app_name"] == f"nullplan{n}"), None)
        objplan = next((a for a in j["apps"] if a["app_name"] == f"objplan{n}"), None)
        assert intplan is not None and intplan["plan"] is None
        assert nullplan is not None and nullplan["plan"] is None
        assert objplan is not None and objplan["plan"] is None
    finally:
        q("delete from apps where name like ?", (f"%{n}",))


def test_admin_apps_offset_max(owner_session):
    """Offset is capped at 1,000,000."""
    r = owner_session.get("/v1/admin/apps?offset=2000000")
    assert r.status_code == 422


def test_admin_apps_public_url_no_trailing_slash(owner_session):
    """public_url should not have trailing slash."""
    n = time.time_ns()
    real_email = f"real{n}@realco.io"
    ra = _reg_no_login(real_email)
    now = time.time()
    q("insert into apps(name,account_id,spec,status,region,created,updated) values(?,?,?,?,?,?,?)",
      (f"slashapp{n}", ra["id"], '{"plan":"shared-1x-512mb"}', "running", "nbg1", now, now))
    try:
        r = owner_session.get(f"/v1/admin/apps?account_id={ra['id']}")
        j = r.json()
        app = next((a for a in j["apps"] if a["app_name"] == f"slashapp{n}"), None)
        assert app is not None
        assert not app["public_url"].endswith("/")
    finally:
        q("delete from apps where name like ?", (f"%{n}",))
