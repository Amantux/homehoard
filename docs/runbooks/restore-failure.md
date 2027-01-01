# Runbook: A restore failed or the database is damaged

**When:** the database is damaged or lost, `scripts/restore_verify.py` does not exit with 0, or you
move to a new host. These steps are for a standalone install with SQLite.

## 0. Keep the current database
```bash
# Stop the app, then copy before you change anything. The -wal file can contain most of the data.
docker stop homehoard
mkdir -p /data/before-restore && cp /data/homehoard.db* /data/before-restore/
```

These steps use `/data` for the data folder on the host. With a Docker volume, use
[the steps in the guide](../wiki/Backup-and-Restore.md#restore): they run in a container.

## 1. Select a backup and check it
```bash
ls -1dt /backups/homehoard-*        # newest first
python3 scripts/restore_verify.py --backup /backups/homehoard-<ts> --report /tmp/rv.json
echo "exit=$?"                       # must be 0
python3 -m json.tool /tmp/rv.json    # every check ok:true
```
If the check fails, try the next older backup. Do not restore a backup that fails
`integrity_check`.

## 2. Stop the app and restore
```bash
# Restore the database and attachments from the backup:
cp /backups/homehoard-<ts>/homehoard.db /data/homehoard.db
rm -f /data/homehoard.db-wal /data/homehoard.db-shm   # old WAL from the damaged database
mkdir -p /data/attachments
tar -xzf /backups/homehoard-<ts>/attachments.tar.gz -C /data/attachments
chown -R 1000:1000 /data                    # app runs as uid 1000
```

## 3. Start the app and check that it is ready
```bash
docker start homehoard
until curl -fsS http://127.0.0.1:7745/api/v1/ready; do sleep 2; done
curl -s http://127.0.0.1:7745/api/v1/ready         # ready:true, database:ok, storage:ok
# Check the app status:
curl -s "http://127.0.0.1:7745/api/v1/status"
```

## 4. Check the restored database
```bash
docker exec homehoard python3 - <<'PY'
import sqlite3; print(sqlite3.connect('/data/homehoard.db').execute('PRAGMA integrity_check').fetchone()[0])
PY
```

## What to expect
- **Data loss:** you lose all changes made after the backup.
- **Time:** seconds for a small database, more for a large one.
- **API keys** continue to work, because the database holds their hashes.
- **Stop** if no backup passes `restore_verify`. Do not delete the damaged database. The SQLite
  `.recover` command can possibly get some rows back.
