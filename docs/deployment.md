# Deployment

HomeHoard is one immutable container image. CI builds and releases it.

## Pipeline (`.github/workflows/ci.yml`)

On each push to `main`, these jobs must pass before a release:

1. **backend-tests** — pytest, with the security, operability and restore tests.
2. **frontend-build** — `npm ci`, build and unit tests.
3. **lint** — ruff + eslint.
4. **validate-addon** — the shape of `config.yaml` and `manifest.json`, and equal versions.
5. **smoke** — build the image, start it, **wait for `/api/v1/ready`**, and check the
   non-root user, the MCP server, the upgrade path, the backup hooks and a clean stop.
6. **integration-tests** — the integration in the latest and the oldest supported Home Assistant.
7. **postgres-schema** — the schema and migration on Postgres.

Then CI runs **bump-version** → **docker-build (amd64+arm64)** → **merge-manifest** →
**release** (GitHub release for HACS; image `ghcr.io/amantux/homehoard:<ver>`).

The separate `security-scan` workflow (CodeQL, pip-audit, npm audit, Trivy, gitleaks,
SBOM) is **advisory**. It never blocks a release, so a new upstream CVE cannot stop a fix.

## Python dependencies and Dependabot

Edit `backend/requirements.in`. pip-compile makes `backend/requirements.txt` from it, with
a hash for each package. The image and CI install that file with `--require-hashes`.

- **By hand:** edit `requirements.in`, run `scripts/relock.sh`, and commit both files.
- **Dependabot** updates both files in one PR. If CI then fails at
  `pip install --require-hashes`, the result does not match the image's Python. Run
  `scripts/relock.sh` on the branch.

## Configuration model

| Layer | Where | Notes |
|---|---|---|
| Safe defaults | `backend/app/settings.py` (`FIELDS`) | each setting is declared once; see [configuration.md](configuration.md) |
| Dev | `python run.py` / vite proxy | set `HBOX_DISABLE_AUTH=1` or a secret |
| Test | `tests/conftest.py` | rate limit off, fixed secret |
| Prod (standalone) | env vars / `.env` (git-ignored) | `docker-compose.yml` |
| Prod (HA add-on) | `/data/options.json`, read by one adapter | `homehoard/config.yaml` schema |
| Secrets | env / secret manager | **never** in git |

**`HBOX_SECRET_KEY`:** `docker-compose.yml` requires it. With authentication on, it must have
32 characters or more, or the app does not start. If you do not set it, HomeHoard makes a key
once and saves it in `<HBOX_DATA_DIR>/.secret_key`.

**`HBOX_CORS_ORIGINS`:** set it only if a different website must call the API.

**`HBOX_PROXY_HOPS`:** set it if you use a reverse proxy (nginx, Traefik, a Cloudflare
tunnel). At `0`, all visitors have the address of the proxy, so the sign-in limits treat them
as one person. Ten wrong passwords for an email, from anyone, then pause sign-in with that
email for everyone, for a minute at a time.

The database counts failed sign-ins, so the counts stay after a restart. To clear all
sign-in pauses, delete the `login:%` rows of the `vault_attempts` table. For the default
SQLite database:

```bash
docker compose exec homehoard python3 -c "import sqlite3; c = sqlite3.connect('/data/homehoard.db'); c.execute(\"DELETE FROM vault_attempts WHERE scope_key LIKE 'login:%'\"); c.commit()"
```

### Forgotten passwords

HomeHoard sends no email, so a person must reset the password.

- **A member:** an owner opens **Household** and selects **Reset password** next to the name.
- **An owner:** run `python3 -m app.reset_password EMAIL` in the HomeHoard container, in the folder
  `/app/backend`. This is the command for Docker Compose, if the service has the name `homehoard`.
  Replace the email. For the Home Assistant add-on, see
  [the add-on documentation](../homehoard/DOCS.md#if-an-owner-forgets-the-password).

```bash
docker compose exec -w /app/backend homehoard python3 -m app.reset_password you@example.com
```

Both give a temporary password, one time. All sessions of that person end. At the next sign-in they
must choose a new password before they can do anything else. Their API keys continue to work. If you
think that another person used the account, delete the keys too.

### Configuration check

HomeHoard checks the configuration at startup, before it opens the database or a port. If it
finds a problem, it reports all problems and does not start. To check a configuration without
a start, and to see which settings are not at their default:

```bash
docker compose run --rm -w /app/backend homehoard python3 -m app.config_check
```

**MCP exposure (standalone):** the Home Assistant add-on keeps MCP internal (no host port).
With `docker-compose.yml`, set it in `.env`. Authentication is on in that file, so each MCP
request needs an API key with the MCP or Full scope:

| Goal | Set in `.env` |
|---|---|
| Loopback only (default: the MCP client is on the same host) | *(nothing)* |
| Open to the LAN (the MCP client is on another host) | `HBOX_MCP_BIND=0.0.0.0` |
| Do not run MCP | `HBOX_MCP_ENABLED=false` |

The image is self-contained. You do not need a clone of the repository to deploy it.

## Deploy a specific version (standalone)

Use `HBOX_PROXY_HOPS=1` only behind one reverse proxy. If not, leave it out.

```bash
export HBOX_SECRET_KEY="$(openssl rand -base64 48)"   # once; keep the same key
docker pull ghcr.io/amantux/homehoard:1.0.3
docker rm -f homehoard 2>/dev/null || true
docker run -d --name homehoard -p 7745:7745 \
  -e HBOX_SECRET_KEY -e HBOX_PROXY_HOPS=1 \
  -v homehoard-data:/data ghcr.io/amantux/homehoard:1.0.3
# Wait for readiness (not just "started"):
until curl -fsS http://127.0.0.1:7745/api/v1/ready; do sleep 2; done
```

## Rollback

> **Before you update,** make a backup (`scripts/backup.py`). With SQLite, HomeHoard also saves
> `/data/backups/pre-upgrade-<revision>-<time>.db` before it changes the database schema.

Start the previous version:

```bash
docker rm -f homehoard
docker run -d --name homehoard -p 7745:7745 -e HBOX_SECRET_KEY \
  -v homehoard-data:/data ghcr.io/amantux/homehoard:<previous-version>
until curl -fsS http://127.0.0.1:7745/api/v1/ready; do sleep 2; done
```

If the update changed the database schema, the older image does not start. The log shows
`Can't locate revision identified by`. You must then also restore the database from before the
update. See `docs/runbooks/failed-deployment.md`.

## Downtime expectation

HomeHoard is one container, so a restart stops it for some seconds. `/ready` shows when it is
back. An update without downtime needs more than one replica and shared state. HomeHoard does
not support this.
