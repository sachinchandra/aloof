# Deploy PocketBase on Aloof

PocketBase is an open-source backend in one file: a SQLite database, auth, file storage and an admin UI. Upstream: https://pocketbase.io

This walkthrough uses Aloof's one-click PocketBase template. The commands below were tested on the live platform on 1 January 2027.

## What the template creates

- An app from `ghcr.io/muchobien/pocketbase:latest`, listening on port 8090
- Plan `shared-1x-256mb` (this template fits the Free tier)
- Region `nbg1` (Nuremberg, Germany), Aloof's live compute region
- A 1 GB volume mounted at `/pb_data`, so the database and uploads survive redeploys

The volume is named `<your-app-name>-data`. See the [PocketBase template page](/templates/pocketbase) for the cost if the app runs all month. Billing is per second.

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
aloof templates
aloof deploy --template pocketbase <your-app-name>
```

`aloof templates` lists `pocketbase` as: "Open-source backend in one file: SQLite database, auth, file storage and admin UI."

The deploy queued at plan `shared-1x-256mb` with 1 instance, pulled `ghcr.io/muchobien/pocketbase:latest`, and printed:

```
live: https://<your-app-name>.aloof.si/
```

The image was pulled and the release was live about four seconds after it was queued. Yours may take longer if the image isn't cached. CLI timestamps are UTC.

## 3. Check that it's serving

```
aloof status <your-app-name>
```

Status showed the app running at `https://<your-app-name>.aloof.si/`, plan `shared-1x-256mb`, release v1 active on `ghcr.io/muchobien/pocketbase:latest`, one web instance running, and a private hostname `<your-app-name>.internal`. The API reported region `nbg1`. `aloof volumes list` showed the 1 GB volume attached at `/pb_data`.

Then check the HTTP endpoints. A 404 on `/` is PocketBase's own behaviour when there are no public files, not a failed deploy:

```
curl -sS https://<your-app-name>.aloof.si/
# HTTP 404, JSON: {"data":{},"message":"File not found.","status":404}

curl -sS -o /dev/null -w '%{http_code}\n' https://<your-app-name>.aloof.si/_/
# HTTP 200, HTML admin UI (title PocketBase)

curl -sS https://<your-app-name>.aloof.si/api/health
# HTTP 200, JSON: {"message":"API is healthy.","code":200,"data":{}}
```

Open `https://<your-app-name>.aloof.si/_/` in a browser to create the first superuser and use the admin UI.

## API / MCP

```
curl -X POST https://api.aloof.si/v1/templates/pocketbase/deploy \
  -H "Authorization: Bearer $ALOOF_API_KEY" \
  -d '{"name":"<your-app-name>"}'
```

AI assistant (MCP): connect https://mcp.aloof.si/mcp and ask it to deploy the pocketbase template.

## Notes

- The Free tier allows 1 GB of volumes in total, and this template uses 1 GB. Delete it before deploying another template that needs a volume.
- Create the PocketBase admin account at `/_/` right after deploying.

## Afterwards

- Logs (timestamps in UTC): `aloof logs <your-app-name>`
- Custom domain: [Custom domains](/docs/domains)
- One-click and API options: [PocketBase template](/templates/pocketbase) · docs: [One-click templates](/docs/templates)
- To delete the app and its template volume: `aloof destroy <your-app-name>` (template-created volumes are removed with the app)
