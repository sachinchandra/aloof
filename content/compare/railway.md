# Aloof vs Railway

> Railway facts checked 2027-01-01 against docs.railway.com, linked in each row. This page compares features only; see each provider's site for their prices.

Railway is the better pick if you want several regions or usage-based billing by actual CPU and RAM. Aloof is built for small backends billed per second by instance size, which an AI assistant can deploy and run with limited, server-enforced permissions.

| | **Aloof** | **Railway** |
|---|---|---|
| Regions | 1 (Nuremberg, Germany) | 4 (California, Virginia, Amsterdam, Singapore) ([source](https://docs.railway.com/reference/regions)) |
| Billing | Per second while running, by instance size | Plan fee plus the CPU, memory, storage and egress actually used ([source](https://docs.railway.com/pricing)) |
| Scale to zero | Yes (on by default on Free), sleeps after 5 minutes idle | Opt-in "Serverless", which sleeps based on outbound traffic ([source](https://docs.railway.com/reference/app-sleeping)) |
| Remote MCP server | Yes, __MCP_TOOL_COUNT__ tools, OAuth with read/write/admin scopes | Yes, remote at mcp.railway.com with OAuth, or through the Railway CLI ([source](https://docs.railway.com/ai/mcp-server)) |
| Rollback | Automatic on errors or latency spikes, or one command | Manual, from the dashboard ([source](https://docs.railway.com/guides/roll-back-bad-deploy)) |
| Cron jobs | Yes, from aloof.toml | Yes ([source](https://docs.railway.com/reference/cron-jobs)) |
| Docker | Yes, Dockerfile or image | Yes, Dockerfile or image ([source](https://docs.railway.com/guides/dockerfiles)) |

## Where Railway is stronger
- Four regions across the US, Europe and Asia.
- Usage billing that charges only for the CPU and RAM an app actually uses.

## Where Aloof is stronger
- Predictable per-second billing by instance size.
- Bad releases roll back on their own, traffic routes around failing instances, and apps can scale to zero (on by default on Free).
- The MCP server has read, write and admin scopes, checked on the server. Deploy tokens can't delete anything by default.
- Managed Postgres with daily backups, kept for 7 days.

## Aloof pricing
Free costs $0 and is hard-capped at $1 of usage a month. Hobby is $5/mo and Pro $20/mo (single seat), and the plan fee comes back as included usage. Apps start at $1.99/mo always-on and Postgres at $2.99/mo. Full list on the [pricing page](https://www.aloof.si/pricing).
