import os, time, re, xml.dom.minidom as md
os.environ["PAAS_STATUS_PROBES"] = "0"
from fastapi.testclient import TestClient
from paas import api, www, site
from paas.db import q
from paas.plans import PLANS
c = TestClient(api.app, base_url="http://api.aloof.test")
PAGES = ["/blog", "/guides", "/examples", "/regions", "/about", "/security", "/status", "/", "/pricing", "/docs"]
def test_pages_render_with_seo():
    for p in PAGES + [f"/blog/{x['slug']}" for x in www.POSTS] + [f"/guides/{k}" for k in www.GUIDES]:
        r = c.get(p); assert r.status_code == 200, p
        h = r.text; assert '<link rel=canonical href="https://www.aloof.si' + (p if p != "/" else "/") in h, p
        assert 'property="og:image"' in h and "twitter:card" in h and "<meta name=description" in h, p
    assert len(www.POSTS) == 8 and len(set(p["slug"] for p in www.POSTS)) == 8
def test_og_images_exist():
    for x in ["default", "blog", "status"] + ["blog-" + p["slug"] for p in www.POSTS]:
        r = c.get(f"/static/og/{x}.png"); assert r.status_code == 200 and r.content[:4] == b"\x89PNG"
def test_no_fabricated_claims():
    allh = " ".join(c.get(p).text for p in PAGES)
    for bad in ("SOC 2 certified", "SOC 2 compliant", "ISO 27001 certified", "trusted by", "Trusted by", "99.99%"):
        assert bad not in allh
    reg = c.get("/regions").text
    assert "Nuremberg" in reg and reg.count("Coming soon · not live") == 5
    for l in ("Falkenstein", "Vint Hill", "Singapore"): assert l in reg
    assert "Reference build" in c.get("/examples").text and "Become a design partner" in c.get("/examples").text
    assert "Germany and Finland" not in allh
def test_prices_in_posts_match_plans():
    t = c.get("/blog/aloof-vs-fly-render-railway").text
    assert f"${PLANS['shared-1x-256mb']['price_usd_month']:,.2f}" in t
    t = c.get("/blog/scale-to-zero-economics").text
    assert f"${PLANS['shared-1x-1gb']['price_usd_month']:,.2f}" in t
def test_staged_secrets_wording_in_blog():
    t = c.get("/blog/deploy-nextjs-and-rails").text
    assert "go out with your next code deploy" in t
    assert "right now without a new build" in t
    assert "aloof secrets deploy</code>" in t
def test_rss_sitemap_robots():
    r = c.get("/rss.xml"); md.parseString(r.content); assert r.text.count("<item>") == 8
    s = c.get("/sitemap.xml"); md.parseString(s.content); assert "/blog/postgres-offsite-backups" in s.text and "/regions" in s.text
    assert "Sitemap: https://www.aloof.si/sitemap.xml" in c.get("/robots.txt").text and "Disallow: /admin" in c.get("/robots.txt").text
def test_waitlists():
    e = f"r{time.time_ns()}@x.com"
    assert c.post("/v1/waitlist", json={"email": e, "kind": "region", "region": "ap-sin"}).status_code == 200
    assert c.post("/v1/waitlist", json={"email": e, "kind": "region", "region": "mars"}).status_code == 400
    assert c.post("/v1/waitlist", json={"email": e, "kind": "design_partner", "company": "Acme", "note": "api"}).status_code == 200
    assert c.post("/v1/waitlist", json={"email": e, "gpu": "gpu-h100"}).status_code in (200, 400)
def test_status_probe_and_page(monkeypatch):
    monkeypatch.setattr(www, "probe", lambda u, timeout=8: (("mcp" not in u), 12.0, 200 if "mcp" not in u else None, None if "mcp" not in u else "timeout"))
    www.status_tick(); d = c.get("/v1/status").json()
    assert d["components"]["api"]["ok"] and not d["components"]["mcp"]["ok"] and d["components"]["www"]["uptime_24h"] == 100.0
    h = c.get("/status").text; assert "Some systems are not operational" in h and "90-day history" in h
def _login(email):
    cl = TestClient(api.app, base_url="http://api.aloof.test")
    from paas import engine as _en, auth as _au
    if _en.reserved_staff_email(email):   # staff addresses can't password-register (oct29 F2): seed as a verified account, then log in
        if not q("select 1 from accounts where lower(email)=?", (email.lower(),), one=True): _en.create_account(email, _au.hash_password("correct horse 1"), verified=True)
        assert cl.post("/v1/auth/login", json={"email": email, "password": "correct horse 1"}).status_code == 200; return cl
    assert cl.post("/v1/auth/register", json={"email": email, "password": "correct horse 1"}).status_code == 200; return cl
def test_admin_access_control_and_metrics():
    owner = www.ADMIN_EMAIL
    if not q("select 1 from accounts where lower(email)=?", (owner,), one=True): o = _login(owner)
    else:
        o = TestClient(api.app, base_url="http://api.aloof.test"); assert o.post("/v1/auth/login", json={"email": owner, "password": "correct horse 1"}).status_code == 200
    other = _login(f"z{time.time_ns()}@x.com"); www.mark_flags()
    tester = _login(f"t{time.time_ns()}@example.com"); www.mark_flags()
    assert q("select is_test from accounts where email like 't%@example.com' order by id desc limit 1", one=True)["is_test"] == 1
    r = c.get("/admin", follow_redirects=False); assert r.status_code == 303 and r.headers["location"] == "/login?next=/admin"
    assert other.get("/admin").status_code == 404
    assert o.get("/admin").status_code == 200
    assert c.get("/v1/admin/dashboard").status_code == 401
    assert other.get("/v1/admin/dashboard", headers={"X-Admin-Token": api.ADMIN}).status_code == 401   # token + wrong user
    m = o.get("/v1/admin/dashboard").json()
    for k in ("users", "paid_customers", "gpu_unlock", "revenue", "deployments", "data", "waitlist", "server", "backups", "certs_hosts", "errors", "audit", "top_users", "design_partners"): assert k in m
    assert m["excluded_test_accounts"] >= 1 and all("example.com" not in a["email"] for a in m["accounts"])
    assert len(m["users"]["signups_per_day"]) == 30 and m["waitlist"]["design_partners"] >= 1
    j = c.get("/v1/admin/metrics", headers={"Authorization": f"Bearer {api.ADMIN}"}).json(); assert "dashboard" in j and "paid_customers" in j
    assert c.get("/v1/admin/metrics").status_code == 401
    assert c.get("/v1/admin/export.csv?table=users", headers={"Authorization": f"Bearer {api.ADMIN}"}).status_code == 401   # token is infra-only
    r = o.get("/v1/admin/export.csv?table=users"); assert r.status_code == 200 and r.text.startswith("id,email")
    assert o.get("/v1/admin/export.csv?table=summary").text.startswith("metric,value")
    os.environ["PAAS_ADMIN_REQUIRE_2FA"] = "1"
    try: assert o.get("/admin").status_code == 200   # flag on but the owner has not enrolled: never locked out (enrolled case: test_admin_stages)
    finally: os.environ.pop("PAAS_ADMIN_REQUIRE_2FA")
    aid = q("select id from accounts where email like 'z%@x.com' order by id desc limit 1", one=True)["id"]
    assert o.post(f"/v1/admin/accounts/{aid}/test", json={"is_test": True}, headers={"X-Aloof-CSRF": "1"}).status_code == 200
def test_login_next_redirect_js_has_no_backslash_regex():
    h = c.get("/login?next=/admin").text; assert "get('next')" in h and "u.origin===location.origin" in h and "/^\\/" not in h
def test_qa_head_404_docs():
    from fastapi.testclient import TestClient
    from paas import api
    c = TestClient(api.app)
    r = c.head("/"); assert r.status_code == 200 and r.content == b""
    assert c.head("/pricing").status_code == 200
    r = c.get("/nonexistent", headers={"sec-fetch-mode": "navigate"}); assert r.status_code == 404 and "text/html" in r.headers["content-type"]
    assert c.get("/v1/nonexistent").headers["content-type"].startswith("application/json")
    d = c.get("/api/docs").text; assert "integrity=" in d and "5.17.14" in d and "meta name=description" in d
    assert c.get("/static/swagger/swagger-ui.css").status_code == 200

def test_changelog_removed():
    from fastapi.testclient import TestClient
    from paas import api
    c = TestClient(api.app); r = c.get("/changelog", follow_redirects=False); assert r.status_code == 301 and r.headers["location"] == "/"
    assert "changelog" not in c.get("/").text.lower() and "/changelog" not in c.get("/sitemap.xml").text
def test_support_doc_fixes():
    qs = c.get("/docs/quickstart").text; assert "sudo curl" in qs and "WSL" in qs and "aloof login" in qs and "~/.local/bin" in qs
    d = c.get("/docs/domains").text; assert "Cloudflare" in d and "DNS only" in d and "id=root" in d and "id=verify-failed" in d and "Propagation" in d
    t = c.get("/docs/troubleshooting"); assert t.status_code == 200 and "HTTP 402" in t.text and "id=failed-releases" in t.text and "build logs" in t.text.lower() and "release_command" in t.text
    b = c.get("/docs/billing").text; assert b.index("The short version") < b.index("/v1/billing/subscribe") and "id=cancel" in b and "id=refunds" in b and "id=delete" in b and "pending" not in b.lower() and "Railway" not in b and "Fly" not in b and "Render" not in b
    p = c.get("/docs/postgres").text; assert "aloof proxy 5432 -a pg-" in p and "max_connections" in p and "id=resize" in p and "Support will resize" in p
    sp = c.get("/docs/support").text; assert "no public support email yet" in sp and "pending" not in sp.lower() and "@" not in sp.split("<article")[1] and "Remix" in c.get("/guides").text
def test_terms_billing_section():
    t = c.get("/terms").text; assert "Fees and billing" in t and "Draft" not in t and "/docs/billing#cancel" in t
    assert "$5 of prepaid credit" in c.get("/docs/quickstart").text
def test_seo_examples_sitemap_title():
    r = c.get("/customers", follow_redirects=False); assert r.status_code == 301 and r.headers["location"] == "/examples"
    sm = c.get("/sitemap.xml").text; assert "/login<" not in sm and "/examples<" in sm and "/customers" not in sm
    import re as _r; assert _r.findall(r"<lastmod>(\d{4}-\d\d-\d\d)</lastmod>", sm)
    h = c.get("/").text; assert "<title>Aloof: the self-driving cloud for your backends</title>" in h and "superintelligence" in h
    d = c.get("/docs").text; assert 'content="Aloof documentation: quickstart' in d
def test_analytics_off_without_key(monkeypatch):
    monkeypatch.delenv("POSTHOG_KEY", raising=False)
    from paas import site
    monkeypatch.setattr(site, "posthog_key", lambda: "")
    assert "analytics.js" not in c.get("/").text and c.get("/v1/config").json()["posthog"] is None
def test_analytics_on_with_key(monkeypatch):
    from paas import site
    monkeypatch.setattr(site, "posthog_key", lambda: "phc_testkey1234567890")
    h = c.get("/").text; assert "/static/analytics.js" in h and "us.i.posthog.com" in h and 'data-cta=deploy_free' in h and "data-cta=connect_mcp" in h
    assert c.get("/v1/config").json()["posthog"]["key"] == "phc_testkey1234567890"
    p = c.get("/privacy").text; assert "PostHog Cloud US" in p and "Draft" not in p
def test_client_events_no_server_duplicates():
    import os
    r = os.path.join(os.path.dirname(__file__), "..")
    js = "".join(open(os.path.join(r, f)).read() for f in ("paas/static/analytics.js", "paas/site.py", "dashboard/index.html"))
    for e in ("signup_completed", "first_deploy_succeeded", "deploy_succeeded", "mcp_connected", "plan_upgraded", "gpu_waitlist_joined"): assert f"'{e}'" not in js, e
    assert "aloofIdentify(String(me.id),null,!!me.is_test)" in js and "post('/v1/auth/magic'" in js and js.count("attribution:window.aloofAttribution") == 2
def test_hero_and_footer_copy():
    h = c.get("/").text
    assert "The self-driving cloud" in h and "They run in the EU" not in h
    for pth in ("/", "/pricing", "/docs", "/examples", "/terms"): assert "The cloud for apps your AI ships." in c.get(pth).text, pth

def test_homepage_hero_copy():
    h = c.get("/").text
    assert "Infrastructure for <span class=grad>Super Intelligent Apps</span>" in h
    assert '<p class=lead>Deploy your backend. It rolls itself back when a&nbsp;release breaks.</p>' in h
def test_llms_txt_tools_and_copy():
    import re, os
    t = c.get("/llms.txt").text
    from paas import site
    src = open(os.path.join(os.path.dirname(__file__), "..", "mcp_server", "server.py")).read(); live = None
    assert len(site.mcp_tool_names()) == src.count("@mcp.tool(")
    names = site.mcp_tool_names(); assert "inspect" in names and "list" in names and "diagnose_app" not in names and "deploy_template" in names
    if live is not None: assert names == live
    assert f"Tools ({len(names)}" in t and ", ".join(names) in t and ", ".join(names) in c.get("/docs/mcp").text
    for bad in ("per workspace", "/workspace", "Unlimited seats", "for teams"): assert bad not in t, bad
    assert "$20/mo for 1 user" in t and "/v1/templates" in t and "/v1/billing/runway" in t and "/v1/regions" in t and "coming_soon" in t
def test_selfdriving_doc_numbers_from_code():
    from paas import selfheal, lb, engine, site
    h = c.get("/docs/self-driving").text; sh, l = selfheal.cfg(), lb.cfg()
    assert f"For {int(sh['window_s']//60)} minutes after every deploy" in h and f"at least {sh['min_requests']} requests" in h and f"from at least {sh['min_ips']} IPs" in h
    assert f"backing off up to {int(l['cooldown_max_s']//60)} minutes" in h and f"take an instance out for {int(l['cooldown_s'])} seconds" in h
    assert f"last {engine.RELEASE_KEEP} releases" in h and f"{len(site.mcp_tool_names())} MCP tools" in h
    assert "Coming soon" in h and "PLACEHOLDER" not in h and "/pricing#gpus" in h and "TLS everywhere" in h and h.count("<details class=faq>") == 9
    for comp in ("Fly", "Render", "Railway", "Heroku"): assert comp not in h
def test_home_v5():
    import re
    h = c.get("/").text; b = re.sub(r"<script.*?</script>|<style.*?</style>", "", h, flags=re.S)
    assert "Give your superintelligence a stronger engine." in h and "babysit" not in h.lower() and "Coming soon" in h and "/pricing#gpus" in h and "/docs/self-driving" in h and 'href="/templates"' in h
    for t in ("uptime-kuma", "n8n", "umami", "vaultwarden", "ntfy", "pocketbase", "linkding"): assert f"/templates/{t}" in h, t
    assert h.count("<details class=faq>") <= 4 and "inspect" in h and 'role=img aria-label="Animation' in h and "prefers-reduced-motion" in h
    for comp in ("Fly", "Render", "Railway", "Heroku", "testimonial"): assert comp not in b
    assert len(h.encode()) < 40000
    from paas import site
    for pth in ["/", "/pricing", "/templates", "/security", "/llms.txt", "/sitemap.xml"] + [f"/docs/{k}" for k in site.DOCS]: assert "babysit" not in c.get(pth).text.lower(), pth

def test_templates_and_selfheal_docs():
    for u in ("/docs/templates", "/docs/self-healing"):
        r = c.get(u); assert r.status_code == 200 and "babysit" not in r.text.lower() and f'href="{u}"' in r.text
    assert "on by default" in c.get("/docs/self-healing").text.lower()
    cli = c.get("/docs/cli").text; assert "aloof self-heal" in cli and "aloof templates" in cli
    assert "Paid plans opening soon" in c.get("/docs/billing").text
    t = c.get("/templates/n8n").text; assert "/month</b> if it runs all month" in t

def test_no_prices_note_anywhere():
    for u in ("/", "/pricing", "/about", "/docs/billing", "/terms"):
        assert "Prices in USD, excluding tax" not in c.get(u).text
    assert "taxes may apply where required" in c.get("/docs/billing").text and "taxes may apply where required" in c.get("/terms").text

def test_conversion_path_ctas_and_signup_js():
    from fastapi.testclient import TestClient; from paas.api import app; c = TestClient(app)
    h = c.get("/").text
    assert "data-cta=login data-cta-loc=nav" in h and "data-cta-loc=footer_links" in h and "data-cta=pricing_free" in h
    l = c.get("/login").text
    assert "hashchange" in l and "errText" in l and "Could not reach Aloof" in l and "Enter your email address first" in l and "lb.disabled=true" in l
    js = c.get("/static/analytics.js").text; assert "sessionStorage.setItem('aloof_anon'" in js

def test_deployments_split_customers_vs_all():
    """Apps of test/owner accounts are excluded from the customer numbers but shown under deployments.all."""
    from paas import engine
    k = str(time.time_ns()); t = engine.create_account(f"dep{k}@x-test.io"); r = engine.create_account(f"dep{k}@realco.io")
    q("update accounts set is_test=1 where id=?", (t["id"],)); q("update accounts set is_test=0 where id=?", (r["id"],))
    now = time.time()
    try:
        for n, a in (("dt" + k[-8:], t["id"]), ("dr" + k[-8:], r["id"])):
            q("insert into apps(name,account_id,spec,status,created,updated) values(?,?,?,?,?,?)", (n, a, "{}", "running", now, now))
            q("insert into instances(id,app,status) values(?,?,?)", ("i" + n, n, "running"))
            q("insert into releases(app,version,status,created) values(?,?,?,?)", (n, 1, "live", now))
        d = www.metrics()["deployments"]; base = d["all"]
        assert base["apps_total"] >= d["apps_total"] + 1 and base["apps_active"] >= d["apps_active"] + 1 and base["deploys_30d"] >= d["deploys_30d"] + 1
        q("update accounts set is_test=1 where id=?", (r["id"],)); d2 = www.metrics()["deployments"]
        assert d2["apps_total"] == d["apps_total"] - 1 and d2["all"]["apps_total"] == base["apps_total"]
    finally:
        for n in ("dt" + k[-8:], "dr" + k[-8:]):
            q("delete from apps where name=?", (n,)); q("delete from instances where app=?", (n,)); q("delete from releases where app=?", (n,))

def test_internal_domains_are_test_and_flags_sync_to_posthog(monkeypatch):
    from paas import engine, analytics
    for e in ("sachin+qa1@aloof.si", "X@Aloof.si", "a@enigmaticitsolutions.com"): assert engine.is_test_email(e, verified=True) and not engine.is_test_email(e), e
    for e in ("a@aloof.si.evil.com", "a@notaloof.sii", "a@realco.io"): assert not engine.is_test_email(e), e
    sent = []; monkeypatch.setattr(analytics, "identify", lambda i: sent.append(i) or True)
    k = time.time_ns(); a = engine.create_account(f"u{k}@realco.io")
    q("update accounts set email=?, email_verified=1 where id=?", (f"sachin+t{k}@aloof.si", a["id"])); q("update accounts set is_test=0 where id=?", (a["id"],))
    assert a["id"] in www.mark_flags() and a["id"] in sent
    assert q("select is_test from accounts where id=?", (a["id"],), one=True)["is_test"] == 1
    from test_admin_cockpit import owner
    b = engine.create_account(f"v{k}@realco.io"); sent.clear()
    assert owner().post(f"/v1/admin/accounts/{b['id']}/test", json={"is_test": True}, headers={"X-Aloof-CSRF": "1"}).status_code == 200
    assert sent[-1] == b["id"]
    assert owner().post(f"/v1/admin/accounts/{b['id']}/test", json={"is_test": False}, headers={"X-Aloof-CSRF": "1"}).status_code == 200
    assert sent[-1] == b["id"] and q("select is_test from accounts where id=?", (b["id"],), one=True)["is_test"] == 0

def test_new_compare_pages():
    for k in ("vercel", "railway", "heroku"):
        r = c.get(f"/compare/{k}")
        assert r.status_code == 200, f"/compare/{k} failed"
        h = r.text
        assert 'class="tbl cmp"' in h and "$1.99/mo" in h, k
        assert "FIRST1" not in h and "EARLY3" not in h, k
        for bad in ("sources.md", "test-deploys/", ".log"):
            assert bad not in h, f"{bad} in /compare/{k}"
        md = c.get(f"/compare/{k}.md")
        assert md.status_code == 200 and md.text.startswith("# Aloof vs") and "text/markdown" in md.headers.get("content-type", "")
        assert "__MCP" not in md.text
    sm = c.get("/sitemap.xml").text
    for k in ("vercel", "railway", "heroku"):
        assert f"/compare/{k}" in sm, f"/compare/{k} not in sitemap"

def test_template_guides():
    for slug in ("pocketbase", "uptime-kuma"):
        r = c.get(f"/guides/{slug}")
        assert r.status_code == 200, f"/guides/{slug} failed"
        h = r.text
        assert f"/guides/{slug}.md" in h
        for bad in ("sources.md", "test-deploys/", ".log", "FIRST1", "EARLY3"):
            assert bad not in h, f"{bad} in /guides/{slug}"
        md = c.get(f"/guides/{slug}.md")
        assert md.status_code == 200 and "text/markdown" in md.headers.get("content-type", "")
    idx = c.get("/guides").text
    assert "/guides/pocketbase" in idx and "/guides/uptime-kuma" in idx
    assert "One-click templates" in idx
    sm = c.get("/sitemap.xml").text
    for slug in ("pocketbase", "uptime-kuma"):
        assert f"/guides/{slug}" in sm, f"/guides/{slug} not in sitemap"

def test_pocketbase_guide_details():
    r = c.get("/guides/pocketbase")
    assert r.status_code == 200
    h = r.text
    assert "Deploy PocketBase" in h and "aloof deploy --template pocketbase" in h
    assert "nbg1" in h and "Nuremberg" in h
    assert "/_/" in h and "/api/health" in h
    assert "/templates/pocketbase" in h and "/docs/templates" in h
    for bad in ("SOC 2", "trusted by", "Fly.io", "Render", "Railway", "FIRST1", "Sign in with"):
        assert bad not in h, bad

def test_uptime_kuma_guide_details():
    r = c.get("/guides/uptime-kuma")
    assert r.status_code == 200
    h = r.text
    assert "Deploy Uptime Kuma" in h and "aloof deploy --template uptime-kuma" in h
    assert "louislam/uptime-kuma:2" in h
    assert "/templates/uptime-kuma" in h

def test_llms_txt_comparisons_and_guides():
    t = c.get("/llms.txt").text
    assert "/compare/fly" in t and "/compare/render" in t
    assert "/compare/vercel" in t and "/compare/railway" in t and "/compare/heroku" in t
    assert "/blog/aloof-vs-fly-render-railway" in t
    assert "/guides/pocketbase" in t and "/guides/uptime-kuma" in t
    assert "/templates/<id>" in t and "PocketBase" in t
