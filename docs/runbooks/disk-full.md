# Runbook: The disk is full or `/data` is not writable

**Symptom:** `/api/v1/ready` returns 503 with `storage:error` (and/or
`database:error`). Uploads and changes fail. The log shows `disk I/O error` or `No space
left on device`.

## 1. Check the space
```bash
curl -s http://127.0.0.1:7745/api/v1/ready | python3 -m json.tool
docker exec homehoard df -h /data
docker exec homehoard du -sh /data/homehoard.db /data/homehoard.db-wal /data/attachments 2>/dev/null
```

## 2. Free space (in this order)
```bash
# a) Move a large WAL file back into the main database:
docker exec homehoard python3 - <<'PY'
import sqlite3; c=sqlite3.connect('/data/homehoard.db'); print(c.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone())
PY

# b) On the host, delete old images and backups (NOT /data):
docker image prune -f
ls -1dt /backups/homehoard-* | tail -n +8 | xargs -r rm -rf   # keep newest 7

# c) If attachments use most of the space, move old backups to another place,
#    then make the volume larger.
```

## 3. Check the result
```bash
until curl -fsS http://127.0.0.1:7745/api/v1/ready; do sleep 2; done
docker exec homehoard df -h /data
```

## Prevention
- Set an alert for less than 15% free space on `/data` (see `docs/monitoring.md`).
- Keep backups on a **separate** volume/host from `/data`.
- SQLite empties the `-wal` file by itself. If the file stays very large, restart the app.

**Stop** if the full disk damaged the database. Go to
`docs/runbooks/restore-failure.md`.
