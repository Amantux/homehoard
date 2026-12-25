# Deployment

HomeHoard deploys as one immutable container image, built and released by CI.

## Pipeline (`.github/workflows/ci.yml`)

On every push to `main` (gating jobs must pass before release):

1. **backend-tests** — pytest (86 tests incl. security + operability + DR round trip).
2. **frontend-build** — `npm ci && npm run build`.
3. **lint** — ruff + eslint.
4. **validate-addon** — `config.yaml`/`manifest.json` shape + version lockstep.
5. **smoke** — build the image, run it, **wait for `/api/v1/ready`**, assert
   non-root + MCP listening, confirm clean shutdown.
6. **bump-version** → **docker-build (amd64+arm64)** → **merge-manifest** →
   **release** (GitHub release for HACS; image `ghcr.io/amantux/homehoard:<ver>`).

**Blocking vs advisory:** jobs 1–5 block the release. The separate
`security-scan` workflow (CodeQL, pip-audit, npm audit, Trivy, gitleaks, SBOM) is
**advisory** — results go to the Security tab; it never blocks a release, so an
upstream CVE can't wedge the pipeline.

## Dependabot and the lock

The image and CI install `backend/requirements.lock` with `--require-hashes`, so
a Dependabot bump of `backend/requirements.txt` is red until the lock is
regenerated. `.github/workflows/relock-dependabot.yml` does that automatically.

**What it does.** For a `dependabot/pip/*` branch of this repo (PR author and
pusher both `dependabot[bot]`) that touches `backend/requirements.txt`, it
runs `scripts/relock.sh` and pushes one `chore(deps): relock
backend/requirements.lock` commit to the PR branch. If the lock already matches,
it does nothing.

**Why this design.** A plain `pull_request` run for a Dependabot PR gets a
read-only token and no Actions secrets, so it cannot push. The workflow uses
`pull_request_target`, which runs the workflow file from `main` with a write
token. That is only safe because it never executes PR content: the checkout is
the base commit without persisted credentials; the PR contributes only
`requirements.txt`, read with `git show` as data (refused if the head commit
touches any other file, or the file has an option/URL line); the only thing run
is the base copy of `scripts/relock.sh` inside a throwaway container with no
token; `contents: write` exists on that one job, applied by a plain
(never forced) push. A test in `backend/tests/test_infra_hardening.py` pins the
trigger, actor gate, permissions and "base checkout only".

**Why not let Dependabot do it.** Dependabot's pip-compile support (pip-tools
7.5.3) only recognises a compiled `*.txt` beside a `*.in` file; `requirements.lock`
is not recognised, and it would run pip-compile on Dependabot's own Python rather
than the image's 3.14. Moving to `requirements.in` + a compiled `requirements.txt`
would touch the Dockerfile, CI, the audit and relock script and still resolve on
the wrong interpreter, so the workflow route was chosen. (Source-read, not trialled.)

**Caveat: without `RELOCK_PUSH_TOKEN` the lock commit has no CI.** Events caused by
the built-in `GITHUB_TOKEN` do not start workflows, so the new head commit has no
checks at all, and `main` has no required status checks, so such a PR can be
merged untested. Before merging a relocked PR either
- add a fine-grained token with `Contents: write` on this repo only as a secret
  named `RELOCK_PUSH_TOKEN`; create it under **both** Actions and Dependabot
  secrets (GitHub's docs are ambiguous about which store a `pull_request_target`
  run on a Dependabot PR reads; the placement is unverified). The push is then
  made as that user and CI re-runs; or
- close and reopen the PR from a user account so CI runs on the head commit.

`@dependabot recreate` does not help without the token: it makes a new Dependabot
commit that is red (stale lock), and the relock again pushes with `GITHUB_TOKEN`,
which starts no CI.

If the branch was edited by a human, Dependabot stops rebasing it; use
`@dependabot recreate` (with the token, so CI runs). The merge to `main` still runs the full gate
regardless, and the main-branch release pipeline is unchanged.

## Configuration model

| Layer | Where | Notes |
|---|---|---|
| Safe defaults | `backend/app/settings.py` (`FIELDS`) | every setting declared once; see [configuration.md](configuration.md) |
| Dev | `python run.py` / vite proxy | set `HBOX_DISABLE_AUTH=1` or a secret |
| Test | `tests/conftest.py` | rate limit off, fixed secret |
| Prod (standalone) | env vars / `.env` (git-ignored) | `docker-compose.yml` |
| Prod (HA add-on) | `/data/options.json`, read by one adapter | `homehoard/config.yaml` schema |
| Secrets | env / secret manager | **never** in git |

Required in production (auth enabled): **`HBOX_SECRET_KEY`** (≥32 random bytes —
the app refuses to boot otherwise). Recommended: `HBOX_PROXY_HOPS`, optionally
`HBOX_CORS_ORIGINS`.

**Behind a reverse proxy (nginx, Traefik, a Cloudflare tunnel) set
`HBOX_PROXY_HOPS`.** Left at `0`, every visitor arrives from the proxy's address,
so the sign-in limits treat them as one person: ten wrong passwords for an email
from anyone pause that email's sign-in for everyone, for a minute at a time.
Failed sign-ins are counted in the database (shared by workers, kept across
restarts). To clear every sign-in pause at once, delete the `login:%` rows of
the `vault_attempts` table, e.g. on the default SQLite database:

```bash
docker compose exec homehoard python3 -c "import sqlite3; c = sqlite3.connect('/data/homehoard.db'); c.execute(\"DELETE FROM vault_attempts WHERE scope_key LIKE 'login:%'\"); c.commit()"
```

Configuration is validated at startup, before the database is opened or a port
is bound: every problem is reported at once and the container refuses to start.
Check a deployment without starting it — this also prints which settings are
non-default and where each came from:

```bash
docker compose run --rm app python3 -m app.config_check
```

**MCP exposure (standalone):** the HA add-on keeps MCP internal (no host port).
For standalone compose it's toggleable via `.env`:

| Goal | Set in `.env` |
|---|---|
| Loopback only (default — HA/MCP client on the same host) | *(nothing)* |
| Exposed to the LAN (HA on another host) | `HBOX_MCP_BIND=0.0.0.0` **and** `HBOX_MCP_SERVER_TOKEN=<token>` |
| Don't run MCP at all | `HBOX_MCP_ENABLED=false` |

There is **no `.env.local` as production source of truth** and **no second repo
clone** in the deploy path — the image is self-contained.

## Deploy a specific version (standalone)

```bash
export HBOX_SECRET_KEY="$(openssl rand -base64 48)"   # once; keep it stable
docker pull ghcr.io/amantux/homehoard:1.0.3
docker rm -f homehoard 2>/dev/null || true
docker run -d --name homehoard -p 7745:7745 \
  -e HBOX_SECRET_KEY -e HBOX_PROXY_HOPS=1 \
  -v homehoard-data:/data ghcr.io/amantux/homehoard:1.0.3
# Wait for readiness (not just "started"):
until curl -fsS http://127.0.0.1:7745/api/v1/ready; do sleep 2; done
```

## Rollback

Immutable tags make rollback a re-pull of the prior version:

```bash
docker rm -f homehoard
docker run -d --name homehoard -p 7745:7745 -e HBOX_SECRET_KEY \
  -v homehoard-data:/data ghcr.io/amantux/homehoard:<previous-version>
until curl -fsS http://127.0.0.1:7745/api/v1/ready; do sleep 2; done
```

Schema migrations are **additive** (`_migrate` only ADDs columns/tables), so an
older image reads a newer DB safely. Take a backup before any upgrade regardless
(`scripts/backup.py`). See `docs/runbooks/failed-deployment.md`.

## Downtime expectation

Single container ⇒ a restart is a brief (seconds) full outage — controlled and
observable via `/ready`. Zero-downtime needs multiple replicas + shared state
(not in scope at current scale).
