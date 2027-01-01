# Installation

Choose one:

| You have | Install | Sign-in |
|---|---|---|
| Home Assistant OS or Supervised | [The add-on](#home-assistant-add-on) | Home Assistant signs you in |
| A server, a NAS or a Raspberry Pi 5 with Docker | [Docker](#docker) | Email and password |

HomeHoard runs on 64-bit processors: amd64 and arm64. It needs no other service.

## Home Assistant add-on

Home Assistant 2026.2 and newer call add-ons **apps**. It is the same thing.

### 1. Install the add-on

[![Add repository to Home Assistant Supervisor](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FAmantux%2Fhomehoard)

1. Select the button above. Or go to **Settings → Apps → Install app → ⋮ → Repositories** and add
   `https://github.com/Amantux/homehoard`. Before version 2026.2, the menu is **Settings → Add-ons → Add-on Store**.
2. Install **HomeHoard**, then select **Start**.
3. Turn on **Show in sidebar**, then open HomeHoard from the sidebar. You do not sign in again.

### 2. Install the integration (recommended)

The integration adds sensors, a calendar, a restock list, a dashboard card and voice sentences. It needs
Home Assistant 2024.11 or newer.

[![Open this repository in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Amantux&repository=homehoard&category=integration)

**Home Assistant 2026.11 or newer** has the Marketplace, which replaces HACS:

1. Select the button above. Or go to **Settings → Marketplace → Add from link** and enter
   `https://github.com/Amantux/homehoard`. If it asks for the type, select the integration. Home Assistant asks you
   to connect a GitHub account, because HomeHoard is not in the standard catalog.
2. Open **HomeHoard** and select **Install**.

**Older versions** need [HACS](https://hacs.xyz/):

1. Select the button above. Or in HACS, select **⋮ → Custom repositories**, add
   `https://github.com/Amantux/homehoard` and select the type **Integration**.
2. Download **HomeHoard**, then restart Home Assistant.

**All versions:** go to **Settings → Devices & Services**. Home Assistant shows HomeHoard as discovered. Select it
and confirm. You do not need an address or a key.

Next: [First steps](First-Steps.md), then [Voice and Assist](Voice-and-Assist.md).

For each add-on option, see the **Documentation** tab of the add-on, or
[the same text here](../../homehoard/DOCS.md#options).

## Docker

### 1. Start HomeHoard

Save this text as `docker-compose.yml` in an empty folder:

```yaml
services:
  homehoard:
    image: ghcr.io/amantux/homehoard:latest
    container_name: homehoard
    restart: unless-stopped
    ports:
      - "7745:7745"              # the web app
      - "127.0.0.1:7766:7766"    # MCP, for programs on this computer only
    environment:
      HBOX_TZ: Europe/Brussels   # your time zone
    volumes:
      - homehoard-data:/data
volumes:
  homehoard-data:
    name: homehoard-data
```

Then run:

```bash
docker compose up -d
```

### 2. Make the first account

The first account is the owner. It needs a setup code, so that no other person can take your install.

1. Show the code:

   ```bash
   docker compose logs homehoard | grep "setup code"
   ```

2. Open `http://<your server>:7745` and select **Need an account? Register**.
3. Enter your name, email, password and the setup code. HomeHoard sends no email.

Registration then closes. To add people, see [People and sign-in](People-and-Sign-In.md#add-a-person).

Next: [First steps](First-Steps.md).

### 3. Make it ready for daily use

- **HTTPS.** Browsers allow the camera only on HTTPS, so scanning with a phone needs it. Put a reverse proxy
  such as Caddy, Traefik or nginx in front, and set `HBOX_PROXY_HOPS: "1"`. Without that setting, the
  sign-in limits treat all people as one.
- **Backups.** Set up [a backup](Backup-and-Restore.md#docker) before you add a lot of data.
- **Internet.** Do not open port 7745 or 7766 to the internet without HTTPS in front.

### Connect it to Home Assistant

Use this only if HomeHoard runs in Docker and not as an add-on.

1. In HomeHoard, open **Home Assistant** in the sidebar and select **Create API key**. Copy the key.
   HomeHoard shows it only once.
2. Install the integration, as described [above](#2-install-the-integration-recommended).
3. In Home Assistant, go to **Settings → Devices & Services → Add Integration → HomeHoard**.
4. Enter the host and port of HomeHoard, and the key.

### Use PostgreSQL

The built-in SQLite database is correct for most homes. To use your own PostgreSQL server, make an empty database there.
Its address is `postgresql+psycopg://user:password@host:5432/homehoard`.

- **New install:** set `HBOX_DATABASE_URL` to the address. HomeHoard makes its tables.
- **You already have data:** copy it before you change the setting. If not, HomeHoard starts empty.
  1. Open **Database → Advanced: database server**, enter the address and select **Copy data**.
  2. Set `HBOX_DATABASE_URL` to the same address and restart HomeHoard.

## Remove HomeHoard

- **Add-on:** make a backup if you want to keep your data, then uninstall the add-on. Uninstalling deletes its data.
- **Docker:** `docker compose down` removes the container and keeps your data in the volume `homehoard-data`.
