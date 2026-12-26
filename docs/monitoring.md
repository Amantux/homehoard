# Monitoring

HomeHoard exposes health signals; the *monitoring backend is external* (the app
is a single container with no bundled metrics stack). This doc says what to watch
and how — with copy-pasteable probes.

## What the app exposes

| Signal | Endpoint / source | Meaning |
|---|---|---|
| Liveness | `GET /api/v1/status` → 200 | process is up |
| Readiness | `GET /api/v1/ready` → 200/503 | DB reachable **and** data dir writable; body has `dbLatencyMs` |
| Container health | Docker `HEALTHCHECK` (probes `/ready`) | `healthy`/`unhealthy` |
| Auth events | app log `homehoard.auth` | login ok/fail, unauthorized (audit) |
| MCP liveness | TCP `:7766` reachable | HA tool endpoint up |
| Backup freshness | `manifest.json.createdAt` | age of last backup |
| Restore success | `restore_verify.py` exit code | recoverability |

**Not applicable** (grep-verified absent): queue depth/age, consumer counts,
periodic-job freshness, broker/DLQ metrics, per-worker heartbeats through a
message bus. HomeHoard has no queues, broker, or scheduler — a "worker not
consuming its queue" alert has nothing to monitor.

## Minimal external monitoring (recommended)

Point any uptime monitor (Uptime Kuma, Blackbox exporter, healthchecks.io) at
readiness — **freshness-based**, not "process exists":

```yaml
# Blackbox-style HTTP probe
target: https://<host>/api/v1/ready
expect_status: 200
interval: 60s
# Alert if 2 consecutive probes fail OR status != 200 (a 503 = a dependency down).
```

Cron-report backup freshness (dead-man's-switch pattern):

```bash
# after each backup, ping a healthchecks.io check; alert fires if no ping in >24h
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

## Alerts (thresholds are INITIAL ASSUMPTIONS — tune with real data)

| Alert | Condition | Sev | Runbook |
|---|---|---|---|
| Not ready | `/ready` != 200 for ≥2 probes (≥2m) | critical | `runbooks/container-wont-start.md` (+ DB/disk) |
| DB slow | `dbLatencyMs` > 500 sustained | warning | `runbooks/disk-full.md` (often I/O/disk) |
| Disk full | `/ready` storage=error | critical | `runbooks/disk-full.md` |
| Backup stale | now − `createdAt` > 24h | warning | `runbooks/restore-failure.md` |
| Restore failing | `restore_verify` exit != 0 | critical | `runbooks/restore-failure.md` |
| MCP exposed | `:7766` reachable from untrusted net + no token | warning | `runbooks/mcp-exposure.md` |
| Auth brute force | spike in `login failed` logs / 429s | warning | rotate/limit; check `HBOX_PROXY_HOPS` |

Every alert should carry: what failed, environment, the current `/ready` body,
first diagnostic step, and a link to the runbook above. Use a 2-probe window to
avoid flapping; send a recovery notification when `/ready` returns to 200.

## Dashboards (suggested panels)

Availability (readiness success ratio) · p95 API latency (proxy) · 5xx rate ·
`dbLatencyMs` trend · backup age · last restore-verify result · MCP reachability ·
digest-heartbeat age.
Data sources are the reverse proxy logs + the external probe + the backup
manifest; wire these when a monitoring backend is chosen.
