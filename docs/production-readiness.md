# Production Readiness

This page tells you if HomeHoard is ready for your type of deployment, and gives the evidence.

## Readiness by deployment tier

### Tier A — internal / homelab / forgiving users → **READY**
For one person or a household that hosts it themselves. These limits are acceptable:
- One SQLite database and one container. If you lose data, restore a backup.
- The service targets below are proposals, not measurements.
- The add-on's MCP server needs no key on the Home Assistant network.

**Do this:** set a strong `HBOX_SECRET_KEY`, schedule `scripts/backup.py`, and run
`restore_verify.py` each month.

### Tier B — customer-facing / multi-tenant → **READY WITH CONDITIONS**
Do these first:
- [ ] **Offsite, encrypted, scheduled backups** (now: you start them, and they are local).
- [ ] **External uptime monitoring** on `/api/v1/ready` with alerts.
- [ ] **TLS/HSTS reverse proxy** in front (app sets HSTS only when `is_secure`).
- [ ] **MCP:** keep `:7766` off untrusted networks and keep keys required (the default with
      authentication on). The add-on does not publish `:7766`.
- [ ] Set `HBOX_PROXY_HOPS` to the number of proxies in front.
- [ ] Measure the recovery time with your own data.

### Tier C — revenue / operations-critical → **NOT READY (by design at this scale)**
- **No replication.** SQLite runs on one node, so a restart or a host failure stops the service.
  High availability needs a replicated Postgres. See `BUILD-PLAN.md` P4.
- **One container.** Each update stops the service for some seconds.
- **Short-term rate limits are in memory.** Replicas do not share them.

## Checklist (with evidence)

| Control | State | Evidence |
|---|---|---|
| Readiness ≠ liveness | ✅ | `/api/v1/ready` vs `/status`; `test_operability.py` |
| Container healthcheck | ✅ | `Dockerfile HEALTHCHECK` → `healthy` (verified) |
| Unsafe config refused | ✅ | the app refuses a default or weak secret; `test_security.py` |
| Non-root container | ✅ | the server processes run as uid 1000 (smoke) |
| CI gate (lint+test+smoke) | ✅ | `.github/workflows/ci.yml` |
| Security scanning | ✅ | CodeQL, pip-audit, Trivy, gitleaks, SBOM |
| Backup and tested restore | ✅ | `docs/disaster-recovery.md` |
| SQLite durability (WAL/FK/timeout) | ✅ | `extensions.py`; tested |
| Outbound URL check (SSRF) | ✅ | `url_is_safe`; `test_security.py` |
| Rate limiting | ✅ | Flask-Limiter in memory, for each worker. The database also counts failed sign-ins, password checks, setup codes and vault guesses, so these counts stay after a restart |
| External monitoring/alerting | ⚠️ | the app has `/ready`; you connect the monitor |
| Offsite scheduled backups | ❌ | you start each backup |
| Database replication | ❌ (needed only for Tier C) | one SQLite database |
| Update without downtime | ❌ | one container |
| Broker or scheduler monitoring | **N/A** | HomeHoard has none |

## Proposed SLIs/SLOs

These are proposals. No production data exists.

| SLI | Definition | Source | Proposed target | Data today? |
|---|---|---|---|---|
| Availability | `/ready` 200 ratio | external probe | 99.5% (Tier B) | not collected |
| API latency | p95 `/api/v1/items` | proxy/app logs | < 300ms | not collected |
| Error rate | 5xx / total | proxy logs | < 0.5% | not collected |
| Readiness freshness | probe interval | monitor | ≤ 60s stale | not collected |
| Backup freshness | now − last backup | backup manifest ts | ≤ 24h | manual |
| Restore success | `restore_verify` exit 0 | CI + cron | 100% | ✅ (CI) |

Before you promise a target, collect real data with an external probe and proxy metrics.

## Known limitations

- The recovery times come from a **small test database**.
- CI tests the add-on image as a container, **not in a live Home Assistant**.
- There is no fallback AI provider. If the provider fails, the AI features return an error and all
  other functions continue to work.
