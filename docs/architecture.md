# Architecture

HomeHoard is one container. It needs no other service. Postgres and an AI provider are optional.

## Service & dependency map

```
                    ┌──────────────────────── container (non-root uid 1000) ───────────────────────┐
   browser ──HTTP──▶│  gunicorn (2 sync workers) ──▶ Flask app  ──▶  SQLite (WAL) /data/homehoard.db │
   (SPA + API)      │        │  serves Vue SPA (frontend/dist)  ──▶  attachments /data/attachments/  │
                    │        └─ /api/v1/{status,ready,...}                                            │
   HA MCP Client ──▶│  uvicorn: MCP SSE server :7766  ──HTTP──▶ local Flask API (127.0.0.1:7745)     │
   (LLM Assist)     │        (API key: see Trust boundaries)                                         │
                    └──────────────────────────────────────────────────────────────────────────────┘
   HA Supervisor ──▶ add-on discovery (docker-entrypoint → /discovery)      Volume: /data (durable)
```

## Processes

| Process | Command | Role | Health |
|---|---|---|---|
| gunicorn master + 2 workers | `gosu app gunicorn ... app:create_app()` | HTTP API + SPA | `/api/v1/ready` |
| MCP server | `gosu app python3 mcp_server.py` | tools for the Home Assistant LLM (SSE :7766) | `checks.mcp` in `/ready` |
| entrypoint (PID 1) | schema migration before the workers start | starts, watches and stops the processes above | container state |

Each gunicorn worker also has one thread that runs AI jobs (descriptions, categorize,
cluster) from the `jobs` table. There is no Celery, scheduler or message broker. `/ha/summary`
calculates warranty and maintenance data on each request.

## Data flows

- **Read/write inventory:** browser → gunicorn → SQLAlchemy → SQLite (parameterized).
- **Attachments:** upload → `/data/attachments`, with a UUID in front of the file name. A download needs a
  sign-in and works only for the same household.
- **Home Assistant sensors/calendar:** the integration polls `/ha/summary` + `/ha/calendar`.
- **Home Assistant voice/chat:** MCP Client → `:7766/sse` → MCP tools → local `/api/v1`.
- **AI features:** chat or an AI job → the AI provider that you configured.

## Failure domains

| Domain | Blast radius | Degradation |
|---|---|---|
| SQLite file damaged or lost | you lose all data without a backup | restore from a backup |
| Disk full (`/data`) | writes fail | `/ready` storage check → 503 |
| Container down | full outage | restart it; `HEALTHCHECK` shows the state |
| MCP process down | Home Assistant voice/chat only | REST API + SPA continue; the entrypoint restarts MCP up to 5 times |
| Restart | short-term rate limits start again | failed sign-in and vault guess counts stay (in the database) |

## Trust boundaries

- Browser ↔ API: session or API key (unless `DISABLE_AUTH` is on behind Home Assistant Ingress).
- API ↔ SQLite and files: same process and container.
- Home Assistant LLM ↔ MCP `:7766`: in the add-on, the Home Assistant network needs no key by default. With
  authentication on, each request needs an API key. See `docs/runbooks/mcp-exposure.md`.
- Outbound notifiers (Apprise): `url_is_safe` blocks unsafe addresses (SSRF).

See `docs/production-readiness.md` for the requirements of each deployment tier.
