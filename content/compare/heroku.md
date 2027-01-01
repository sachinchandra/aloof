# Aloof vs Heroku

> Heroku facts checked 2027-01-01 against devcenter.heroku.com, linked in each row. This page compares features only; see each provider's site for their prices.

Heroku is the better pick if you need Private Spaces regions or its add-on marketplace. Aloof is built for small backends billed per second, which an AI assistant can deploy and run with limited, server-enforced permissions.

| | **Aloof** | **Heroku** |
|---|---|---|
| Regions | 1 (Nuremberg, Germany) | Common Runtime: US and Europe. Private Spaces: 10 regions ([source](https://devcenter.heroku.com/articles/regions)) |
| Billing | Per second while running | By dyno usage; Eco dynos are a monthly plan ([source](https://devcenter.heroku.com/articles/dynos)) |
| Scale to zero | Yes (on by default on Free) | Eco dynos sleep after inactivity ([source](https://devcenter.heroku.com/articles/eco-dyno-hours)) |
| Deploy from | Git repo, Dockerfile or image; push-to-deploy with the GitHub App | Git push, GitHub, or Docker images ([source](https://devcenter.heroku.com/articles/container-registry-and-runtime)) |
| Remote MCP server | Yes, __MCP_TOOL_COUNT__ tools, OAuth with read/write/admin scopes | Yes, remote at mcp.heroku.com, OAuth 2.0 ([source](https://devcenter.heroku.com/articles/heroku-remote-mcp-server)) |
| Rollback | Automatic on errors or latency spikes, or one command | Manual, with `heroku rollback` ([source](https://devcenter.heroku.com/articles/releases)) |
| Managed Postgres | Yes, Postgres 16 | Yes, Heroku Postgres ([source](https://devcenter.heroku.com/articles/provisioning-heroku-postgres)) |

## Where Heroku is stronger
- More regions through Private Spaces.
- An add-on marketplace (Heroku Elements) and a long track record.

## Where Aloof is stronger
- Per-second billing, with small instance sizes and small Postgres plans.
- Bad releases roll back on their own, traffic routes around failing instances, and apps can scale to zero (on by default on Free).
- The MCP server has read, write and admin scopes, checked on the server. Deploy tokens can't delete anything by default.
- Release status shows what you asked for next to what is actually serving.

## Aloof pricing
Free costs $0 and is hard-capped at $1 of usage a month. Hobby is $5/mo and Pro $20/mo (single seat), and the plan fee comes back as included usage. Apps start at $1.99/mo always-on and Postgres at $2.99/mo. Full list on the [pricing page](https://www.aloof.si/pricing).
