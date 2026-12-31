# Runbooks that HomeHoard does not need

HomeHoard does not have these parts, so there is no runbook for them:

| Runbook | Why it does not apply |
|---|---|
| Message queue: no consumers, or a backlog | HomeHoard has no message broker. AI jobs use a database table (`jobs`). For a job that stays `pending`, see T-20 in `docs/ai-troubleshooting.md`. |
| Periodic job missed | HomeHoard has no scheduler. `/ha/summary` calculates the "attention" data on each request. |
| Redis outage | HomeHoard has no Redis. Short-term rate limits are in memory. |
| Neo4j outage | HomeHoard has no Neo4j. The database is SQLite or Postgres. For SQLite, see `restore-failure.md` and `disk-full.md`. |

If the AI provider fails, only the AI features stop. See `docs/ai-troubleshooting.md`.

The runbooks that apply are `container-wont-start.md`, `restore-failure.md`, `disk-full.md`,
`failed-deployment.md` and `mcp-exposure.md`.
