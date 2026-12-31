# Monitoring

HomeHoard gives health signals, but it has no monitoring system of its own. Use an external
monitor. This page tells you what to watch and how.

## Signals

| Signal | Endpoint / source | Meaning |
|---|---|---|
| Liveness | `GET /api/v1/status` → 200 | the process runs |
| Readiness | `GET /api/v1/ready` → 200/503 | the database answers **and** the data directory is writable; `checks` has `dbLatencyMs` and `mcp` |
| Container health | Docker `HEALTHCHECK` (probes `/ready`) | `healthy`/`unhealthy` |
| Auth events | app log `homehoard.auth` | sign-ins that worked or failed, refused requests |
| MCP liveness | `checks.mcp` in `/ready` (`ok`/`down`/`disabled`) | the MCP server listens; `down` does not make `/ready` fail |
| Backup freshness | `manifest.json.createdAt` | age of last backup |
| Restore success | `restore_verify.py` exit code | you can restore the backup |

HomeHoard has no message broker or scheduler to monitor. AI jobs use a table in the
database. If a job stays `pending`, see T-20 in `docs/ai-troubleshooting.md`.

## Minimal external monitoring (recommended)

Set an uptime monitor (Uptime Kuma, Blackbox exporter, healthchecks.io) to check
readiness, not only that the process exists:

```yaml
# Blackbox-style HTTP probe
target: https://<host>/api/v1/ready
expect_status: 200
interval: 60s
# Alert if 2 consecutive probes fail OR status != 200 (a 503 = a dependency down).
```

To get an alert when backups stop, send a ping after each one:

```bash
# healthchecks.io sends an alert if it gets no ping for more than 24h
python3 scripts/backup.py --data-dir /data --out /backups/hh-$(date +%s) \
  && curl -fsS https://hc-ping.com/<uuid>
```

## Alerts

These limits are first assumptions. Change them when you have real data.

| Alert | Condition | Sev | Runbook |
|---|---|---|---|
| Not ready | `/ready` != 200 for ≥2 probes (≥2m) | critical | `runbooks/container-wont-start.md` (+ DB/disk) |
| DB slow | `dbLatencyMs` > 500 sustained | warning | `runbooks/disk-full.md` (often I/O/disk) |
| Disk full | `/ready` storage=error | critical | `runbooks/disk-full.md` |
| Backup stale | now − `createdAt` > 24h | warning | `runbooks/restore-failure.md` |
| Restore failing | `restore_verify` exit != 0 | critical | `runbooks/restore-failure.md` |
| MCP exposed | an untrusted network can reach `:7766` without a key | warning | `runbooks/mcp-exposure.md` |
| Auth brute force | spike in `login failed` logs / 429s | warning | check `HBOX_PROXY_HOPS`; see `deployment.md` |

In each alert, include what failed, the environment, the `/ready` body, the first check to do
and a link to the runbook. Wait for 2 failed probes before an alert. Send a second message when
`/ready` returns 200 again.

## Dashboards (suggested panels)

Availability (readiness success ratio) · p95 API latency (proxy) · 5xx rate ·
`dbLatencyMs` trend · backup age · last restore-verify result · MCP reachability.
Get this data from the reverse proxy logs, the external probe and the backup manifest.
