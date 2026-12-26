# Runbook: An update failed

**When:** after an update, `/ready` never returns 200, the container restarts again and again, or
a function no longer works.

## 1. Look at the state and the log
```bash
docker inspect -f '{{.State.Health.Status}}' homehoard   # unhealthy?
until curl -fsS http://127.0.0.1:7745/api/v1/ready; do sleep 2; done   # hangs?
docker logs --tail 100 homehoard
```

## 2. Go back to the last image that worked
Use `HBOX_PROXY_HOPS=1` only behind one reverse proxy. If not, leave it out.

```bash
# List available versions:
#   https://github.com/Amantux/homehoard/releases   (or GHCR tags)
PREV=1.0.2   # the last-good version
docker rm -f homehoard
docker run -d --name homehoard -p 7745:7745 \
  -e HBOX_SECRET_KEY -e HBOX_PROXY_HOPS=1 \
  -v homehoard-data:/data ghcr.io/amantux/homehoard:${PREV}
until curl -fsS http://127.0.0.1:7745/api/v1/ready; do sleep 2; done
```

### If the log shows `Can't locate revision identified by`

The update changed the database schema, and the older image cannot use it. Restore the database
from before the update.

> **Warning:** you lose all changes made after the update.

With SQLite, HomeHoard saved a copy before the change:

```bash
docker rm -f homehoard
# Find the newest pre-upgrade copy:
docker run --rm -v homehoard-data:/data ghcr.io/amantux/homehoard:${PREV} ls -lt /data/backups
# Keep the current database, then put the copy in its place:
docker run --rm -v homehoard-data:/data ghcr.io/amantux/homehoard:${PREV} sh -c '
  cd /data && mv homehoard.db homehoard.db.after-upgrade && rm -f homehoard.db-wal homehoard.db-shm &&
  cp backups/pre-upgrade-<revision>-<time>.db homehoard.db'
```

Then start the older image again (above). With Postgres, restore your own `pg_dump`.

## 3. Before the next release
- Check that the CI `smoke` job ran for that commit.
- Test the image locally:
```bash
docker build -t homehoard:test .
docker run -d --name hh-test -p 7748:7745 -e HBOX_SECRET_KEY="$(openssl rand -base64 48)" homehoard:test
until curl -fsS http://127.0.0.1:7748/api/v1/ready; do sleep 2; done && echo OK
docker rm -f hh-test
```

## Record
Write down which version you installed, when, who did it, and which version you went back to. The
GitHub release and the commit SHA identify the image. CI records its digest.

**Stop** if the older image is also not ready. The cause is then the data or the configuration.
Go to `container-wont-start.md`.
