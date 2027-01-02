# Disaster Recovery

HomeHoard keeps its data in files. This page describes `scripts/backup.py` and
`scripts/restore_verify.py` for a **standalone** install with SQLite. For the Home Assistant
add-on, see "Backup and restore" in the add-on's Documentation tab. For Postgres, use `pg_dump`.

The image does not contain the scripts. Run them from a clone of the repository. With a Docker volume,
use the commands in [the guide](wiki/Backup-and-Restore.md#docker).

## Backup inventory

| Item | Backed up | How | Classification |
|---|---|---|---|
| `homehoard.db` (SQLite) | ✅ | online `.backup()` (consistent under load, incl. WAL) | **durable** |
| `attachments/` (photos/docs) | ✅ | `attachments.tar.gz` | **durable** |
| `manifest.json` (checksums, counts) | ✅ | generated per backup | integrity metadata |
| Short-term rate limits (Flask-Limiter) | ❌ | in memory | not needed |
| Failed sign-in and vault guess counts | ✅ | in the DB | durable |
| Frontend build (`frontend/dist`) | ❌ | made again from source | not needed |
| Secrets (`HBOX_SECRET_KEY`, `.secret_key`, `.integration_token`) | ❌ (by design) | see "Secrets recovery" below | keep separately |
| Deployment manifests | ✅ (in git) | `Dockerfile`, compose, workflows | versioned |
| Schema/migration state | ✅ (implicit) | the DB holds the schema and its Alembic revision | in-DB |

HomeHoard has no Redis or message broker to back up.

## Frequency / retention / RPO / RTO

- **Frequency:** you run `scripts/backup.py` yourself. We recommend a cron job or systemd
  timer, each hour or each day.
- **Retention:** you decide how many backups to keep. Nothing deletes old backups.
- **Encryption:** backups are plain text and can contain personal data (serial numbers,
  prices, hidden items). Encrypt them where you store them (for example `age`, S3 SSE).
- **RPO (recovery point):** the time between backups. With daily backups, you can lose up to
  24 hours of data.
- **RTO (recovery time):** **0.9s measured** for a 6-item / 188 KB test database (see below).
  It increases with the size of the data, so measure it with your own.
- **Owner:** the person who runs the install.

## Create a backup

```bash
# HomeHoard can be running or stopped:
python3 scripts/backup.py --data-dir /data --out /backups/homehoard-$(date +%Y%m%d-%H%M%S)
```

The script writes `homehoard.db`, `attachments.tar.gz` and `manifest.json` in `--out`.

## Check that you can restore a backup (do this regularly)

```bash
python3 scripts/restore_verify.py --backup /backups/homehoard-<ts> --report restore-report.json
echo "exit=$?"   # 0 = PASS
cat restore-report.json
```

The script **never writes to the backup or to your live install.** It does these steps in a
temporary directory:

1. Restore the backup and compare the SHA-256 checksums with the manifest.
2. Run `PRAGMA integrity_check` and `quick_check`.
3. Start the app with the restored data and check `/ready`.
4. Run some queries and compare the item count with the manifest.
5. Delete the temporary directory.

### Example result (test database)

```
Restore verification: PASS  (0.91s)
  [OK ] db_checksum                  sha256 matches manifest
  [OK ] attachments_checksum         sha256 matches manifest
  [OK ] integrity_check              ok
  [OK ] quick_check                  ok
  [OK ] schema_migrate               create_all + _migrate succeeded
  [OK ] readiness                    HTTP 200
  [OK ] items_query                  total=6
  [OK ] item_count_matches_backup    restored=6 manifest=6
  [OK ] locations_query              HTTP 200
  [OK ] search_query                 HTTP 200
  [OK ] read_is_stable               6 == 6
```

CI does the same backup and restore: `pytest tests/test_operability.py::test_backup_and_restore_verification_roundtrip`.

## Full restore into production (runbook)

See **`docs/runbooks/restore-failure.md`** for the steps and for when to stop.

## Secrets recovery

These backups do **not** contain the key that signs sessions. Keep `HBOX_SECRET_KEY` in your
secret manager or in an `.env` file outside the repository. If you did not set it, keep a copy of
`/data/.secret_key`. After a restore with a *new* key, everyone must sign in again. API keys
continue to work, because the database holds their hashes. See `docs/deployment.md`.

## Not yet tested

- A restore of a **large** database (the numbers above are from a small one).
- A restore on a live **Home Assistant add-on** (the Supervisor controls `/data`).
- An offsite or immutable backup copy (`--out` is a local directory).
