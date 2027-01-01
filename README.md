<p align="center">
  <img src="custom_components/homehoard/brand/logo.png" alt="HomeHoard" width="420">
</p>

<p align="center"><strong>Know what you own, where it is and who has it.</strong><br>
A home inventory that you host yourself, with QR labels and Home Assistant voice control.</p>

<p align="center">
  <a href="https://github.com/Amantux/homehoard/releases/latest"><img src="https://img.shields.io/github/v/release/Amantux/homehoard" alt="Latest release"></a>
  <a href="https://github.com/Amantux/homehoard/actions/workflows/ci.yml"><img src="https://github.com/Amantux/homehoard/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/Amantux/homehoard/actions/workflows/ha-validate.yml"><img src="https://github.com/Amantux/homehoard/actions/workflows/ha-validate.yml/badge.svg" alt="HA validate"></a>
  <a href="https://hacs.xyz/docs/faq/custom_repositories"><img src="https://img.shields.io/badge/HACS-custom-41BDF5.svg" alt="HACS: custom repository"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0-blue.svg" alt="License: AGPL-3.0"></a>
</p>

<p align="center">
  <a href="#install">Install</a> ·
  <a href="docs/wiki/Home.md">Guide</a> ·
  <a href="docs/wiki/Troubleshooting.md">Troubleshooting</a> ·
  <a href=".github/SUPPORT.md">Get help</a> ·
  <a href="homehoard/CHANGELOG.md">What's new</a>
</p>

![The HomeHoard dashboard: overdue loans, low stock, totals and recent items](docs/screenshots/dashboard.png)

## What it does

- **Find things.** Search shows the full path: *Family tent → Camping bin · Attic*. Small typing errors do not matter.
- **Label boxes.** Print a QR label, stick it on a box, and scan it to see what is inside. If you move the box, its
  items move with it.
- **Lend things.** Record who has an item and when it is due back.
- **Keep up.** See what runs low, which maintenance is due and which warranties end soon.
- **Show your insurer.** Print a report with values, photos and serial numbers, or export it.
- **Ask out loud.** *"Where is my drill?"* works in Home Assistant, by voice or chat.
- **Hide a present.** Items in the vault do not show anywhere until you enter a passphrase.
- **Undo mistakes.** Deleted things stay in the Trash for 30 days.

Your data stays on your own server. There is no telemetry, and the AI features are optional and off at first.

| Search | An item that is lent out |
|---|---|
| ![Search results with the place of each item](docs/screenshots/search.png) | ![Item page with the borrower and due date](docs/screenshots/item-detail.png) |
| **QR labels** | **Insurance report** |
| ![A sheet of QR labels ready to print](docs/screenshots/qr-codes.png) | ![Report with the total and insured value](docs/screenshots/report.png) |

## Install

### Home Assistant add-on

Home Assistant now calls add-ons "apps". For Home Assistant OS and Supervised, on amd64 or a Raspberry Pi with a 64-bit system.

[![Add repository to Home Assistant Supervisor](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FAmantux%2Fhomehoard)
[![Open this repository in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Amantux&repository=homehoard&category=integration)

1. **The app:** select the first button, install **HomeHoard**, start it and open it from the sidebar.
2. **Sensors, calendar, card and voice:** select the second button and install **HomeHoard**. Before Home
   Assistant 2026.11, this needs HACS and a restart.
3. Go to **Settings → Devices & Services** and confirm the discovered HomeHoard.

You do not need a password or a key. [Full instructions](docs/wiki/Installation.md#home-assistant-add-on)

### Docker

Save this as `docker-compose.yml`:

```yaml
services:
  homehoard:
    image: ghcr.io/amantux/homehoard:latest
    container_name: homehoard
    restart: unless-stopped
    ports:
      - "7745:7745"
    environment:
      HBOX_TZ: Europe/Brussels   # your time zone
    volumes:
      - homehoard-data:/data
volumes:
  homehoard-data:
    name: homehoard-data
```

```bash
docker compose up -d
docker compose logs homehoard | grep "setup code"
```

Open `http://<your server>:7745`, select **Need an account? Register** and enter the setup code. That first account
is the owner. Scanning with a phone camera needs HTTPS:
[make it ready for daily use](docs/wiki/Installation.md#3-make-it-ready-for-daily-use).

## Talk to your inventory

HomeHoard includes an MCP server with 28 tools. With the add-on and an LLM as your Assist agent, you can say
*"lend the projector to Priya until Friday"* or *"what is in the camping bin?"*. Without an LLM, fixed voice sentences
work in English, German, Spanish, French and Dutch. Assist can add and change items, but it cannot delete them.

[Set up voice and Assist](docs/wiki/Voice-and-Assist.md) · [All tools](docs/mcp-tools.md)

## Documentation

| | |
|---|---|
| **Start** | [Installation](docs/wiki/Installation.md) · [First steps](docs/wiki/First-Steps.md) |
| **Use** | [Everyday use](docs/wiki/Everyday-Use.md) · [QR codes](docs/wiki/QR-Codes-and-Scanning.md) · [Reports and import](docs/wiki/Reports-Import-and-Export.md) · [The vault](docs/wiki/The-Vault.md) · [AI features](docs/wiki/AI-Features.md) |
| **Home Assistant** | [Sensors, card and automations](docs/wiki/Home-Assistant.md) · [Voice and Assist](docs/wiki/Voice-and-Assist.md) · [Add-on options](homehoard/DOCS.md#options) |
| **Run** | [People and sign-in](docs/wiki/People-and-Sign-In.md) · [Backup](docs/wiki/Backup-and-Restore.md) · [Updates](docs/wiki/Updates.md) · [Security](docs/wiki/Settings-and-Security.md) · [All settings](docs/configuration.md) |
| **Develop** | [REST API](docs/wiki/REST-API.md) · [Architecture](docs/architecture.md) · [Contributing](.github/CONTRIBUTING.md) · [All technical documents](docs/README.md) |

## Help

- **Something does not work:** look at [Troubleshooting](docs/wiki/Troubleshooting.md) first.
- **A question, a bug or an idea:** see [how to get help](.github/SUPPORT.md).
- **A security problem:** [report it privately](.github/SECURITY.md).

HomeHoard is made for homes and maintained in spare time. Back up your data, and
[test your backup](docs/wiki/Backup-and-Restore.md).

## Credits and license

HomeHoard is a personal rewrite in Python of [homebox](https://github.com/hay-kot/homebox) by
[@hay-kot](https://github.com/hay-kot), and follows the data model of the maintained
[sysadminsmedia/homebox](https://github.com/sysadminsmedia/homebox). Thank you to both.

The license is the same as homebox: [AGPL-3.0](LICENSE).
