# Runbook: The container does not start or is never ready

**Symptom:** `docker ps` shows the container restarting, or `/api/v1/ready` never
returns 200, or the Docker healthcheck is `unhealthy`.

## 1. Look at the state and the log
```bash
docker ps -a --filter name=homehoard
docker inspect -f '{{.State.Health.Status}} {{.State.ExitCode}}' homehoard
docker logs --tail 80 homehoard
```

## 2. Common causes (most likely first)

**a) Weak secret.** The log shows `HBOX_SECRET_KEY is a known placeholder value` or
`HBOX_SECRET_KEY is only N characters`. Set a new key:
```bash
export HBOX_SECRET_KEY="$(openssl rand -base64 48)"   # then recreate the container
```

**b) `/data` is not writable, or the disk is full.** The log shows `is not writable by the
'app' user` or disk errors, or `/ready` returns `storage:error`. See
`docs/runbooks/disk-full.md`.

**c) Damaged database.** The log shows `sqlite3.DatabaseError: database disk image is
malformed`. See `docs/runbooks/restore-failure.md`.

**d) The port is in use.** The log shows `bind: address already in use`. Stop the other
program, or map a different host port.

**e) The image is older than the database.** The log shows `Can't locate revision identified
by`. See `docs/runbooks/failed-deployment.md`.

## 3. Check that the app is ready, not only that the container runs
```bash
until curl -fsS http://127.0.0.1:7745/api/v1/ready; do sleep 2; done
curl -s http://127.0.0.1:7745/api/v1/ready | python3 -m json.tool
```
A `503` shows which part failed: `database:error` or `storage:error`.

## 4. If it still fails
Go back to the last image that worked (`docs/runbooks/failed-deployment.md`). Open an issue
and attach the `docker logs` output and the `/ready` body.

**Stop** if the database is damaged and you have no recent backup. Do not delete
`/data/homehoard.db`, `-wal` or `-shm`. Stop the container and copy all three first
(`mkdir -p /data/before-restore && cp /data/homehoard.db* /data/before-restore/`), then
[ask for help](../../.github/SUPPORT.md).
