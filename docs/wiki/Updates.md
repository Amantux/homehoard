# Updates

New versions come often, and most are small. Read what changed in the
[changelog](../../homehoard/CHANGELOG.md) or on the
[releases page](https://github.com/Amantux/homehoard/releases).

## Home Assistant

HomeHoard has two parts, and each one updates separately. Update both:

1. **Settings → Apps → HomeHoard → Update** (**Add-ons** before version 2026.2). Keep the option to back up first.
2. **Settings → Marketplace → HomeHoard → Update** (**HACS** before version 2026.11).
3. Restart Home Assistant.

## Docker

[Back up](Backup-and-Restore.md#docker), then run this in the folder of your `docker-compose.yml`:

```bash
docker compose pull
docker compose up -d
```

HomeHoard updates its database when it starts. To control when you update, replace `latest` in
`docker-compose.yml` with a version, for example `1.1.77`.

## Go back to an older version

**Docker:** put the older version in `docker-compose.yml` and run `docker compose up -d`. If the log shows
`Can't locate revision identified by`, the update changed the database. You must then also restore the database
from before the update. HomeHoard saved a copy. See
[An update failed](../runbooks/failed-deployment.md).

**Add-on:** restore the Home Assistant backup from before the update.
