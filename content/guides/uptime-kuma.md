# Deploy Uptime Kuma on Aloof

Uptime Kuma is self-hosted uptime monitoring with status pages and alerts. Upstream: https://github.com/louislam/uptime-kuma

This walkthrough uses Aloof's one-click Uptime Kuma template. The commands below were tested on the live platform on 1 January 2027.

## What the template creates

- An app from `louislam/uptime-kuma:2`, listening on port 3001
- Plan `shared-1x-512mb`
- Region `nbg1` (Nuremberg, Germany), Aloof's live compute region
- A 1 GB volume mounted at `/app/data`, so monitors and settings survive redeploys

The volume is named `<your-app-name>-data`. See the [Uptime Kuma template page](/templates/uptime-kuma) for the cost if the app runs all month. Billing is per second.

## 1. Install the CLI and log in

```
mkdir -p ~/.local/bin && curl -fsSL https://api.aloof.si/cli/aloof -o ~/.local/bin/aloof && chmod +x ~/.local/bin/aloof

# new here: create a free account (no card) and save the key
aloof signup you@example.com
# already have an account: paste an API key from Dashboard → API keys
aloof login
```

Prefer a system-wide install? See the [Quickstart](/docs/quickstart). For scripts, set `ALOOF_API_URL=https://api.aloof.si` and `ALOOF_API_KEY` instead of running `aloof login`.

## 2. Deploy the template

App names are global (they become `https://<your-app-name>.aloof.si/`). Pick something unique; if you see `app name taken`, choose another.

```
aloof deploy --template uptime-kuma <your-app-name>
```

The deploy queued at plan `shared-1x-512mb` with 1 instance, pulled `louislam/uptime-kuma:2`, and printed:

```
live: https://<your-app-name>.aloof.si/
```

Deploy to live took about 20 seconds, mostly the image pull. Yours may be faster if the image is cached. CLI timestamps are UTC.

## 3. Check that it's serving

```
aloof status <your-app-name>
```

Status showed the app running at `https://<your-app-name>.aloof.si/`, plan `shared-1x-512mb`, release v1 active on `louislam/uptime-kuma:2`, one web instance running. The API reported region `nbg1`.

Then check the HTTP endpoint:

```
curl -sL https://<your-app-name>.aloof.si/ | grep -o '<title>.*</title>'
# <title>Uptime Kuma</title>
```

The first request may redirect to `/setup-database`; follow it to finish the setup.

## API / MCP

```
curl -X POST https://api.aloof.si/v1/templates/uptime-kuma/deploy \
  -H "Authorization: Bearer $ALOOF_API_KEY" \
  -d '{"name":"<your-app-name>"}'
```

AI assistant (MCP): connect https://mcp.aloof.si/mcp and ask it to deploy the uptime-kuma template.

## Notes

- Open the URL and finish the setup: choose the database and create the admin login.
- The Free tier allows 1 GB of volumes in total, and this template uses 1 GB.
- This template needs `shared-1x-512mb`, which is available on Free but leaves no room for a second app.

## Afterwards

- Logs (timestamps in UTC): `aloof logs <your-app-name>`
- Custom domain: [Custom domains](/docs/domains)
- One-click and API options: [Uptime Kuma template](/templates/uptime-kuma) · docs: [One-click templates](/docs/templates)
- To delete the app and its template volume: `aloof destroy <your-app-name>` (template-created volumes are removed with the app)
