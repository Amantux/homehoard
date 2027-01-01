# Backup and restore

> **A backup contains your hidden items as plain text.** Keep it in a safe place.

## Home Assistant add-on

**Back up:** use the normal Home Assistant backup (**Settings → System → Backups**) and include HomeHoard.
Automatic backups work too. HomeHoard continues to run, but you cannot save changes while the backup runs.

**Restore:**

1. Stop the HomeHoard add-on.
2. Open **Settings → System → Backups**, select the backup and restore only the HomeHoard add-on.
3. Start the add-on and look at your items.

If you use PostgreSQL, the backup does not contain your items. Back up that server too. For more, see
[the add-on documentation](../../homehoard/DOCS.md#backup-and-restore).

## Docker

These steps are for the built-in SQLite database and the container name `homehoard`.

### Back up

1. Download the script one time:

   ```bash
   curl -fsSLO https://raw.githubusercontent.com/Amantux/homehoard/main/scripts/backup.py
   ```

2. Make a backup. HomeHoard can continue to run.

   ```bash
   docker exec -i -u app homehoard python3 - --data-dir /data --out /tmp/homehoard-backup < backup.py
   docker cp homehoard:/tmp/homehoard-backup "./homehoard-$(date +%F)"
   ```

You get a folder with `homehoard.db` (all your data), `attachments.tar.gz` (photos and files) and
`manifest.json`. Copy it to another computer. A backup on the same disk does not help if the disk fails.

Also keep the file `/data/.secret_key`, or your `HBOX_SECRET_KEY`. Without it, everyone must sign in again after
a restore. No data is lost.

**Without a command line:** the owner of the first household can select **Database → Download full backup**. If
your vault has a passphrase, unlock it first. This ZIP file does not contain the Trash.

### Check a backup

A backup that you never tested is a hope. This makes a temporary copy, starts HomeHoard with it and counts the
items. It does not touch your data. It needs Python, and the HomeHoard source with its requirements:

```bash
git clone https://github.com/Amantux/homehoard.git && cd homehoard
python3 -m venv .venv && .venv/bin/pip install -r backend/requirements.txt
.venv/bin/python scripts/restore_verify.py --backup ../homehoard-2027-01-31
```

The first line of the result must say `PASS`.

### Restore

Replace `homehoard-2027-01-31` with the folder of your backup.

```bash
docker stop homehoard
docker run --rm -v homehoard-data:/data -v "$PWD/homehoard-2027-01-31:/restore:ro" \
  ghcr.io/amantux/homehoard:latest sh -ec '
    old=/data/before-restore-$(date +%s)
    mkdir -p "$old" /data/attachments
    mv /data/homehoard.db* "$old"
    cp /restore/homehoard.db /data/homehoard.db
    [ ! -s /restore/attachments.tar.gz ] || tar -xzf /restore/attachments.tar.gz -C /data/attachments
    chown -R 1000:1000 /data'
docker start homehoard
```

Open HomeHoard and look at your items. The old database stays in `/data/before-restore-<number>`. Keep its files
together: `homehoard.db-wal` can contain most of the data.

On a **new server**, first do [step 1 of the installation](Installation.md#1-start-homehoard), then these steps.
If your volume has a different name, `docker volume ls` shows it.

## PostgreSQL

Use `pg_dump` for the database. Back up the photos too: they are in `/data/attachments`.

## More

- [Disaster recovery](../disaster-recovery.md): schedules, encryption and what was measured
- [If a restore fails](../runbooks/restore-failure.md)
