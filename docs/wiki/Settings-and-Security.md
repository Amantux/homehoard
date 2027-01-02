# Settings and security

## Where the settings are

- **Add-on:** the **Configuration** tab. [What each option does](../../homehoard/DOCS.md#options).
- **Docker:** `environment:` in `docker-compose.yml`. [All settings](../configuration.md).

Settings that people change most often with Docker:

| Setting | Default | Use it to |
|---|---|---|
| `HBOX_TZ` | `UTC` | set your time zone, so that "today" is correct |
| `HBOX_PROXY_HOPS` | `0` | set the number of reverse proxies in front of HomeHoard |
| `HBOX_PUBLIC_URL` | empty | put links in notifications |
| `HBOX_ALLOW_REGISTRATION` | open until the first account exists | keep registration open (`true`) or closed (`false`) |
| `HBOX_MAX_UPLOAD_MB` | `50` | allow larger photos and files |
| `HBOX_BARCODE_LOOKUP` | `false` | look up unknown product barcodes online |
| `HBOX_MCP_ENABLED` | `true` | turn the MCP server off |
| `HBOX_DATABASE_URL` | empty (SQLite) | use PostgreSQL |

To check your settings without a restart:

```bash
docker compose run --rm -w /app/backend homehoard python3 -m app.config_check
```

## Is my install safe?

- [ ] You do not set `HBOX_DISABLE_AUTH=true` with Docker. It gives full access to everyone who can open the
      address. It is correct only behind Home Assistant.
- [ ] HTTPS is in front if you open HomeHoard from outside your home. A VPN is safer.
- [ ] `HBOX_PROXY_HOPS` is the real number of proxies. If it is too high, a client can avoid the sign-in limits.
- [ ] Port 7766 (MCP) is not open to the internet.
- [ ] Backups go to another computer, and you tested one.
- [ ] You update regularly. Only the latest version gets security fixes.

For the add-on, see its [security notes](../../homehoard/DOCS.md#security-notes).

## What HomeHoard sends to the internet

With the default settings, HomeHoard sends nothing. It has no telemetry. These features send data, and only if you turn
them on: [AI features](AI-Features.md#what-goes-to-the-provider), online barcode lookup, notifiers that you
set up with the API, and video links (YouTube or Vimeo) that you add to an item.

## Report a security problem

Do not open a public issue. Use [the private form](https://github.com/Amantux/homehoard/security/advisories/new).
See [the policy](../../.github/SECURITY.md).
