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

## Digest freshness — dead-man's-switch heartbeat

The daily digest is the household's morning report; when it silently stops,
nothing else notices. A dead-man's-switch does: an external check pages you when
the daily ping stops arriving.

1. **Create the check.** Any healthchecks.io-style service: one that fires when
   it is *not* pinged. Set its timeout/grace to **~26 hours** — the digest runs
   once a day, and 26h gives the next run a couple of hours of slack before the
   check fires.
2. **Paste the ping URL once, as the owner.** It is stored per group and never
   leaves the backend (the API answers with the URL scheme only):

   ```bash
   curl -fsS -X PUT https://<host>/api/v1/notifiers/heartbeat \
     -H "Authorization: Bearer <owner-token>" \
     -H "Content-Type: application/json" \
     -d '{"url": "https://hc-ping.com/<uuid>"}'
   ```

   `GET` on the same path shows what is stored, redacted to the scheme.
3. **If you use the bundled HA blueprint,** also enable its **Heartbeat-report**
   input on the automation: after the digest goes out it reports to HomeHoard,
   and HomeHoard pings your check. The check pages when the daily ping stops.

Caveats:

- The URL passes the same SSRF guard as notifier URLs, so the monitor endpoint
  must be publicly reachable — internal/LAN hosts are refused (422).
- A quiet day produces no blueprint report (the digest sends nothing when there
  is nothing to report), so if multi-day quiet is normal for your household,
  lengthen the check's timeout to match.
- The feature is inert until the URL is set. Clearing it — `PUT` with
  `{"url": ""}` — is the complete rollback: no ping, no report, nothing sent.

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
`dbLatencyMs` trend · backup age · last restore-verify result · MCP reachability ·
digest-heartbeat age.
Get this data from the reverse proxy logs, the external probe and the backup manifest.
