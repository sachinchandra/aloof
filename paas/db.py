"""DB layer: Postgres (default when PAAS_DB_URL or data/database_url is set) or SQLite fallback.
SQL is written with '?' placeholders and portable `on conflict` upserts; versioned migrations below."""
import os, time, threading, sqlite3
ROOT = os.path.join(os.path.dirname(__file__), "..")
_url_file = os.path.join(ROOT, "data", "database_url")
DB_URL = os.environ.get("PAAS_DB_URL") or (open(_url_file).read().strip() if os.path.exists(_url_file) else "")
if os.environ.get("PAAS_DB"): DB_URL = ""          # explicit sqlite path (tests/preview)
PG = DB_URL.startswith("postgres")
MIGRATIONS = [
 (1, """
create table if not exists accounts(id AUTOPK, email text unique, api_key_hash text unique, api_key_prefix text, password_hash text,
  email_verified int default 0, created REAL, credit_inr REAL default 500, billing_name text, billing_state text, gstin text);
create table if not exists apps(name text primary key, account_id int, spec text, status text, provider text, created REAL, updated REAL, error text);
create table if not exists instances(id text primary key, app text, provider text, host text, port int, status text, started REAL, stopped REAL, node_id text);
create table if not exists events(id AUTOPK, app text, ts REAL, msg text);
create index if not exists events_app on events(app, id);
create table if not exists volumes(name text primary key, account_id int, size_gb int, app text, mount_path text, created REAL, node_id text);
create table if not exists domains(domain text primary key, app text, account_id int, verified int default 0, created REAL, txt_token text, routed int default 0, owned int default 0);
create table if not exists nodes(id text primary key, provider text, provider_ref text, status text, public_ip text, wg_ip text, wg_pubkey text,
  agent_url text, agent_token_enc text, vcpu REAL, mem_mb int, gpus int, gpu_model text, plan text, created REAL, last_seen REAL, error text, dedicated_app text);
create table if not exists sessions(token_hash text primary key, account_id int, expires REAL, created REAL);
create table if not exists magic_links(token_hash text primary key, email text, expires REAL, used int default 0);
create table if not exists payments(order_id text primary key, account_id int, amount_paise int, credit_inr REAL, status text, payment_id text unique, created REAL, updated REAL);
create table if not exists webhook_events(id text primary key, received REAL);
create table if not exists invoices(id AUTOPK, number text unique, account_id int, order_id text unique, payment_id text, taxable_inr REAL, cgst REAL, sgst REAL, igst REAL,
  total_inr REAL, place_of_supply text, gstin text, billing_name text, created REAL);
create table if not exists ledger(id AUTOPK, account_id int, ts REAL, amount_inr REAL, kind text, ref text);
create table if not exists meter(instance_id text primary key, last_billed REAL);
create table if not exists kv(kind text, k text, v text, exp REAL, primary key(kind, k));
"""),
    (2, """
create table if not exists api_keys(id TEXT primary key, account_id bigint not null, key_hash TEXT unique not null, prefix TEXT, label TEXT, created REAL, last_used REAL);
create index if not exists api_keys_acct on api_keys(account_id);
"""),
    (3, """
alter table accounts add column tier TEXT default 'free';
alter table accounts add column month_key TEXT;
create table if not exists usage_month(account_id bigint, month TEXT, kind TEXT, qty REAL default 0, cost_inr REAL default 0, primary key(account_id, month, kind));
"""),
    # v4: sell in USD. Wallet/ledger/usage in US cents (REAL, so per-second metering keeps sub-cent precision); Stripe.
    # Existing INR balances are converted once at ₹88/$ (the old display rate); *_inr columns are kept but unused.
    (4, """
alter table accounts add column credit_cents REAL default 500;
alter table accounts add column stripe_customer TEXT;
alter table accounts add column stripe_subscription TEXT;
alter table accounts add column country TEXT;
alter table accounts add column tax_id TEXT;
update accounts set credit_cents = round(cast(credit_inr * 100.0 / 88.0 as numeric), 4);
alter table ledger add column amount_cents REAL;
update ledger set amount_cents = amount_inr * 100.0 / 88.0;
alter table usage_month add column cost_cents REAL default 0;
update usage_month set cost_cents = cost_inr * 100.0 / 88.0;
create table if not exists stripe_sessions(id TEXT primary key, account_id bigint, kind TEXT, credit_cents REAL, amount_cents bigint, tier TEXT,
  status TEXT, payment_intent TEXT, invoice_id TEXT, invoice_url TEXT, created REAL, updated REAL);
create table if not exists stripe_events(id TEXT primary key, type TEXT, received REAL);
"""),
    # v5: Fly-parity: releases/rollback, managed Postgres, archives (pg backups + volume snapshots), audit log, log drains
    (5, """
create table if not exists releases(id AUTOPK, app TEXT, version int, image TEXT, spec TEXT, status TEXT, reason TEXT, created REAL);
create index if not exists releases_app on releases(app, version);
create table if not exists pg_dbs(name TEXT primary key, account_id bigint, app TEXT, password_enc TEXT, plan TEXT, disk_gb int, created REAL, attached TEXT);
create table if not exists archives(id TEXT primary key, kind TEXT, owner TEXT, account_id bigint, path TEXT, size_bytes bigint, created REAL, note TEXT);
create index if not exists archives_owner on archives(kind, owner);
create table if not exists audit(id AUTOPK, ts REAL, account_id bigint, app TEXT, action TEXT, detail TEXT, ip TEXT);
create index if not exists audit_acct on audit(account_id, id);
create table if not exists drains(id TEXT primary key, app TEXT, account_id bigint, kind TEXT, url TEXT, created REAL, last_ok REAL, last_error TEXT, sent bigint default 0);
"""),
    # v6: private registries/git, source uploads, deploy tokens, GitHub App, cron
    (6, """
create table if not exists registry_creds(id TEXT primary key, account_id bigint, app TEXT, server TEXT, kind TEXT, username TEXT, secret_enc TEXT, created REAL);
create index if not exists registry_creds_acct on registry_creds(account_id);
create table if not exists git_creds(id TEXT primary key, account_id bigint, app TEXT, host TEXT, kind TEXT, username TEXT, secret_enc TEXT, public_key TEXT, created REAL);
create index if not exists git_creds_acct on git_creds(account_id);
create table if not exists deploy_tokens(id TEXT primary key, account_id bigint, app TEXT, label TEXT, token_hash TEXT unique, prefix TEXT, expires REAL, created REAL, last_used REAL);
create table if not exists github_installs(installation_id bigint primary key, account_id bigint, login TEXT, created REAL);
create table if not exists github_links(app TEXT primary key, account_id bigint, installation_id bigint, repo TEXT, branch TEXT, previews int default 1, created REAL);
create table if not exists uploads(id TEXT primary key, account_id bigint, app TEXT, path TEXT, size_bytes bigint, created REAL);
create table if not exists cron_runs(id AUTOPK, app TEXT, job TEXT, ts REAL, exit_code int, output TEXT);
create index if not exists cron_runs_app on cron_runs(app, id);
""")
    ,(7, """
alter table accounts add column is_admin int default 0;
alter table accounts add column is_test int default 0;
alter table sessions add column mfa_verified int default 0;
create table if not exists status_checks(id AUTOPK, ts REAL, component TEXT, ok int, ms REAL, code int, error TEXT);
create index if not exists status_checks_c on status_checks(component, ts);
""")
    ,(8, """
create table if not exists waitlist(id AUTOPK, kind TEXT, email TEXT, item TEXT default '', gpu TEXT, region TEXT, company TEXT, note TEXT, source TEXT,
  consent_ts REAL, created REAL, updated REAL, ip TEXT, is_test int default 0, mail_user TEXT, mail_admin TEXT, unique(kind, email, item));
create index if not exists waitlist_kind on waitlist(kind, created);
""")
    ,(9, """
create table if not exists analytics_once(account_id INTEGER, event TEXT, primary key(account_id, event));
""")
    # v10: multi-region. Every placed thing carries a canonical region id (see paas/regions.py); today's data is all in Nuremberg.
    ,(10, """
alter table apps add column region TEXT default 'nbg1';
alter table volumes add column region TEXT default 'nbg1';
alter table pg_dbs add column region TEXT default 'nbg1';
alter table nodes add column region TEXT default 'nbg1';
update apps set region='nbg1' where region is null or region in ('eu-de','eu-central','local');
update volumes set region='nbg1' where region is null;
update pg_dbs set region='nbg1' where region is null;
update nodes set region='nbg1' where region is null;
create unique index if not exists nodes_wg_pubkey_live on nodes(wg_pubkey) where wg_pubkey is not null and status!='destroyed';
""")
    # v11: signup attribution (first-touch UTM/referrer) and low-balance alert state/settings
    ,(11, """
alter table accounts add column signup_attribution TEXT;
alter table accounts add column lowbal_alerts int default 1;
alter table accounts add column lowbal_threshold_usd REAL;
alter table accounts add column lowbal_sent TEXT default '';
""")

    # v12: custom-domain lifecycle: status (pending|verified|dns_error), background re-check schedule, last check time/detail
    ,(12, """
alter table domains add column status TEXT default 'pending';
alter table domains add column last_checked_at REAL;
alter table domains add column next_check_at REAL default 0;
alter table domains add column check_count int default 0;
alter table domains add column fail_count int default 0;
alter table domains add column verified_at REAL;
alter table domains add column last_detail TEXT;
update domains set status='verified', verified_at=created where verified=1;
update domains set status='pending' where verified is null or verified=0;
create index if not exists domains_account on domains(account_id);
create index if not exists domains_next on domains(next_check_at);
""")
    # v13: OAuth token rows carry the SHA-256 of the API key they're bound to (= accounts.api_key_hash / api_keys.key_hash),
    # so connected-app listing/revoking filters by account in SQL. Existing rows are backfilled by oauth_apps.backfill().
    ,(13, """
alter table kv add column if not exists acct TEXT;
create index if not exists kv_kind_acct on kv(kind, acct);
""")
    # v14: resources a template created for an app (volumes, Postgres) record that app, so destroying the app removes them.
    ,(14, """
alter table volumes add column if not exists template_app TEXT;
alter table pg_dbs add column if not exists template_app TEXT;
""")

    ,(15, """
alter table releases add column if not exists error TEXT;
""")
    ,(16, """
alter table deploy_tokens add column if not exists can_destroy INTEGER default 0;
update deploy_tokens set can_destroy=1;
""")
    ,(17, """
alter table deploy_tokens add column if not exists oauth_client TEXT;
""")
    # v18: owner dashboard: account suspension, read-only impersonation sessions, admin refunds, daily snapshots, TOTP 2FA
    ,(18, """
alter table accounts add column if not exists suspended INTEGER default 0;
alter table accounts add column if not exists totp_secret_enc TEXT;
alter table accounts add column if not exists totp_enabled INTEGER default 0;
alter table accounts add column if not exists totp_recovery TEXT;
alter table sessions add column if not exists impersonated_by bigint;
create table if not exists admin_refunds(id TEXT primary key, session_id TEXT, account_id bigint, amount_cents bigint, reason TEXT, created REAL);
create table if not exists admin_snapshots(day TEXT primary key, data TEXT, created REAL);
""")
    ,(19, """
create table if not exists provider_identities(id AUTOPK, account_id bigint not null, provider TEXT not null,
  subject TEXT not null, email TEXT, email_verified INTEGER default 0, name TEXT, created REAL, last_login REAL);
create unique index if not exists provider_identities_ps on provider_identities(provider, subject);
create unique index if not exists provider_identities_ap on provider_identities(account_id, provider);
""")
    # v20: admin 2FA hardening: TOTP replay guard (last accepted step), salted single-use recovery codes, failed-attempt lockout
    ,(20, """
alter table accounts add column if not exists totp_last_step bigint default 0;
create table if not exists mfa_recovery(id AUTOPK, account_id bigint not null, salt TEXT not null, hash TEXT not null, used REAL);
create index if not exists mfa_recovery_acct on mfa_recovery(account_id);
create table if not exists mfa_failures(id AUTOPK, account_id bigint not null, ts REAL not null);
create index if not exists mfa_failures_acct on mfa_failures(account_id, ts);
""")
    # v21: lifecycle (onboarding) emails: per-account opt-out and one row per (account, kind) claimed before sending
    ,(21, """
alter table accounts add column if not exists email_optout INTEGER default 0;
alter table accounts add column if not exists email_optout_at REAL;
create table if not exists lifecycle_mail(account_id bigint not null, kind TEXT not null, sent_at REAL, status TEXT, primary key(account_id, kind));
create index if not exists lifecycle_mail_sent on lifecycle_mail(account_id, sent_at);
""")
    # v22: account delete in progress (D1): set first and committed, so deploys/top-ups refuse while infra is torn down
    ,(22, """
alter table accounts add column if not exists deleting INTEGER default 0;
""")
    # v23: promo redemptions per person (finance, behind PAAS_PROMO_ONE_PER_PERSON) and past-due state (PAAS_PAST_DUE_ACTION)
    ,(23, """
create table if not exists promo_redemptions(id AUTOPK, account_id bigint, promo TEXT, email_norm TEXT, card_fingerprint TEXT,
  session_id TEXT, subscription TEXT, verdict TEXT, created REAL);
create index if not exists promo_redemptions_email on promo_redemptions(email_norm);
create index if not exists promo_redemptions_card on promo_redemptions(card_fingerprint);
create index if not exists promo_redemptions_acct on promo_redemptions(account_id);
alter table accounts add column if not exists past_due_since REAL;
""")
    ,(24, """
alter table releases add column if not exists owner TEXT;
alter table apps add column if not exists build_owner TEXT;
create table if not exists login_hits(k TEXT not null, ts REAL not null);
create index if not exists login_hits_k on login_hits(k, ts);
""")
    ,(25, """
create table if not exists site_salt(day TEXT primary key, salt TEXT not null);
create table if not exists site_visitors(day TEXT not null, vh TEXT not null, primary key(day, vh));
create table if not exists site_counts(day TEXT not null, kind TEXT not null, key TEXT not null, n bigint not null default 0, primary key(day, kind, key));
""")
    ,(26, """
alter table releases add column if not exists actor_account_id bigint;
alter table releases add column if not exists actor_method TEXT;
""")
    ,(27, """
alter table accounts add column if not exists billing_exempt INTEGER default 0;
update accounts set billing_exempt=1 where id=2 and lower(email)='sachinchandra.999@gmail.com';
""")
]
def _dialect(sql):
    if PG: return sql.replace("AUTOPK", "bigserial primary key").replace("REAL", "double precision")
    return sql.replace("AUTOPK", "integer primary key autoincrement").replace("add column if not exists", "add column")   # sqlite has no IF NOT EXISTS here
_lock = threading.RLock()
import contextvars, contextlib
_tx = contextvars.ContextVar("paas_db_tx", default=None)   # connection pinned by tx(); q()/executescript() use it when set
import psycopg, logging, time as _t
_log = logging.getLogger("paas.db")
def wait_for_db(url=DB_URL, timeout=None, connect=None, sleep=_t.sleep, now=_t.monotonic):
    """Block until Postgres accepts connections (it runs in Docker and may still be starting after a reboot or a dockerd
    restart). Exponential backoff 0.5 s -> 5 s, up to PAAS_DB_WAIT_SECONDS (default 120); then raise so supervisord retries."""
    timeout = float(os.environ.get("PAAS_DB_WAIT_SECONDS", "120")) if timeout is None else timeout
    connect = connect or (lambda: psycopg.connect(url, connect_timeout=5).close())
    end, delay, n = now() + timeout, 0.5, 0
    while True:
        n += 1
        try: connect(); (n > 1 and _log.warning("database ready after %d attempts", n)); return n
        except psycopg.OperationalError as e:
            if now() >= end: raise RuntimeError(f"database not reachable after {timeout:.0f}s ({n} attempts): {e}") from e
            if n == 1 or n % 5 == 0: _log.warning("waiting for database (attempt %d): %s", n, str(e).splitlines()[0])
            sleep(min(delay, max(0.0, end - now()))); delay = min(delay * 2, 5.0)
if PG:
    from psycopg_pool import ConnectionPool
    from psycopg.rows import dict_row
    wait_for_db()
    _pool = ConnectionPool(DB_URL, min_size=2, max_size=20, kwargs={"autocommit": True, "row_factory": dict_row}, open=True, check=ConnectionPool.check_connection)
    import atexit; atexit.register(_pool.close)
    def q(sql, args=(), one=False, _retries=3):
        """Connection-level failures (DB restarting, connection killed) are retried with backoff; the statement is autocommit,
        so a statement cut off by a disconnect was rolled back and is safe to re-run."""
        c = _tx.get()
        if c is not None:    # inside tx(): same connection, no retry (the whole transaction rolls back on error)
            cur = c.execute(sql.replace("?", "%s"), args); rows = cur.fetchall() if cur.description else []
            return (rows[0] if rows else None) if one else rows
        for attempt in range(_retries + 1):
            try:
                with _pool.connection() as c:
                    cur = c.execute(sql.replace("?", "%s"), args)
                    rows = cur.fetchall() if cur.description else []
                return (rows[0] if rows else None) if one else rows
            except (psycopg.OperationalError, psycopg.errors.AdminShutdown) as e:
                if attempt == _retries: raise
                _log.warning("db connection error, retrying (%d/%d): %s", attempt + 1, _retries, str(e).splitlines()[0]); _t.sleep(0.5 * 2 ** attempt)
    def executescript(sql):
        c = _tx.get()
        if c is not None:
            for stmt in [s for s in sql.split(";") if s.strip()]: c.execute(stmt)
            return
        with _pool.connection() as c:
            for stmt in [s for s in sql.split(";") if s.strip()]: c.execute(stmt)
    @contextlib.contextmanager
    def tx():
        """One DB transaction: every q() inside commits together or rolls back together. Re-entrant."""
        if _tx.get() is not None: yield; return
        with _pool.connection() as c, c.transaction():
            tok = _tx.set(c)
            try: yield
            finally: _tx.reset(tok)
else:
    DB = os.environ.get("PAAS_DB", os.path.join(ROOT, "data", "paas.sqlite"))
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    _c = sqlite3.connect(DB, check_same_thread=False); _c.row_factory = sqlite3.Row
    def q(sql, args=(), one=False):
        with _lock:
            cur = _c.execute(sql, args); rows = [dict(r) for r in cur.fetchall()] if cur.description else []
            if _tx.get() is None: _c.commit()
        return (rows[0] if rows else None) if one else rows
    def executescript(sql):
        with _lock: _c.executescript(sql); _c.commit()
    @contextlib.contextmanager
    def tx():
        if _tx.get() is not None: yield; return
        with _lock:
            _c.commit(); tok = _tx.set(_c)
            try: yield; _c.commit()
            except BaseException: _c.rollback(); raise
            finally: _tx.reset(tok)
MIGRATE_LOCK = 0x616C6F6F66   # pg advisory lock key ("aloof"): API and MCP both migrate at boot; serialise them
def migrate():
    if PG:
        with tx():
            q("select pg_advisory_xact_lock(?)", (MIGRATE_LOCK,)); _migrate()
    else: _migrate()
def _migrate():
    q("create table if not exists schema_migrations(version int primary key, applied double precision)" if PG else "create table if not exists schema_migrations(version int primary key, applied REAL)")
    done = {r["version"] for r in q("select version from schema_migrations")}
    for v, sql in MIGRATIONS:
        if v in done: continue
        executescript(_dialect(sql)); q("insert into schema_migrations values(?,?)", (v, time.time()))
migrate()
def audit(account_id, app, action, detail="", ip=None): q("insert into audit(ts,account_id,app,action,detail,ip) values(?,?,?,?,?,?)", (time.time(), account_id, app, action, (detail or "")[:2000], ip))
def event(app, msg): q("insert into events(app,ts,msg) values(?,?,?)", (app, time.time(), msg))
def kv_put(kind, k, v, ttl=None, acct=None):
    q("insert into kv(kind,k,v,exp,acct) values(?,?,?,?,?) on conflict(kind,k) do update set v=excluded.v, exp=excluded.exp, acct=excluded.acct",
      (kind, k, v, time.time()+ttl if ttl else None, acct))
def kv_get(kind, k):
    r = q("select v, exp from kv where kind=? and k=?", (kind, k), one=True)
    return None if not r or (r["exp"] and r["exp"] < time.time()) else r["v"]
def kv_del(kind, k): q("delete from kv where kind=? and k=?", (kind, k))
