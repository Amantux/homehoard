# HomeHoard 📦

[![HA validate](https://github.com/Amantux/homehoard/actions/workflows/ha-validate.yml/badge.svg)](https://github.com/Amantux/homehoard/actions/workflows/ha-validate.yml)
[![CI](https://github.com/Amantux/homehoard/actions/workflows/ci.yml/badge.svg)](https://github.com/Amantux/homehoard/actions/workflows/ci.yml)
[![HACS: custom](https://img.shields.io/badge/HACS-custom-41BDF5.svg)](https://hacs.xyz/docs/faq/custom_repositories)
[![Home Assistant add-on](https://img.shields.io/badge/Home%20Assistant-add--on-41BDF5.svg?logo=home-assistant&logoColor=white)](https://www.home-assistant.io/addons/)
[![Min HA version](https://img.shields.io/badge/Home%20Assistant-%E2%89%A5%202024.11.0-41BDF5.svg)](https://www.home-assistant.io/)
[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)](LICENSE)

**HomeHoard is a personal rewrite of [homebox](https://github.com/hay-kot/homebox) in Python.**
It adds three things:

1. **Home Assistant support.** HomeHoard runs as an **add-on** with one-click
   install, Ingress and no separate sign-in. A **HACS integration** adds
   **sensors**, a warranty and maintenance **calendar**, **voice intents** and
   **services** for automations. An **MCP server** in the same container lets an
   LLM-powered Assist find, check out, change and move items.
2. **QR codes and barcodes.** Print QR labels, or register the QR labels and product
   barcodes (UPC/EAN) that you already have. One bin can have many codes. Scan any
   of them with your phone to open the record.
3. **Bins, for example to move house.** Pack a bin, label it, and see what is in it
   and which location it belongs to. When you move a bin, its items move with it.

HomeHoard uses the homebox data model, aligned with the maintained
[sysadminsmedia/homebox](https://github.com/sysadminsmedia/homebox) fork. The
backend is **Flask + SQLAlchemy** and the web app is **Vue 3 (Vite)**. It runs as a
Docker container, as a Home Assistant add-on, or on a Raspberry Pi 5.

> HomeHoard is based on homebox and has the same license, **AGPL-3.0**. Thank you to
> [@hay-kot](https://github.com/hay-kot) and the homebox community.

## 🏆 Use your inventory from Home Assistant

Ask Assist *"where is my drill?"*, or say *"check out the drill"* or *"what's in the
garage?"*. This works with plain **voice** sentences (no LLM) and with an LLM through
the **MCP server**. An LLM can also add, change and move items. Assist cannot
delete items.

![HomeHoard MCP integration with Home Assistant Assist](docs/screenshots/mcp.png)

## 📸 Screenshots

| Dashboard | Find where something is |
|---|---|
| ![Dashboard](docs/screenshots/dashboard.png) | ![Search](docs/screenshots/search.png) |
| **Item detail — checked out** | **QR codes & barcodes** |
| ![Item detail](docs/screenshots/item-detail.png) | ![QR codes](docs/screenshots/qr-codes.png) |
| **Bins** | **Items grid** |
| ![Bin detail](docs/screenshots/bin-detail.png) | ![Items](docs/screenshots/items.png) |

## 🚀 Getting started

The dashboard shows these three steps until you add your first item.

1. **Create your household.** On the sign-in page, select **Sign in → Need an
   account? Register** (API: `POST /users/register`). The first account becomes the
   owner and needs a one-time **setup code**.
   - The container log shows the code at startup while no account exists:
     `docker compose logs homehoard | grep "setup code"`.
   - The code is also in `/data/.setup_code` in the container. HomeHoard deletes it
     after use. In the API, send it as `setupCode`.
   - With the supplied `docker-compose.yml`, registration closes after the first
     account. To keep it open, set `HBOX_ALLOW_REGISTRATION=true` in your `.env`.
   - The Home Assistant add-on and `HBOX_DISABLE_AUTH` do not need this step. A
     default household already exists.
2. **Add your first item.** Use **＋ Create** in the top bar or the **Items** page
   (API: `POST /items`).
3. **Open the inventory report.** Select **Reports** under Utilities. The report
   shows the value and insurance data of your items (API: `GET /reports/inventory`,
   or `GET /reports/inventory.csv` for CSV). To see one room or one label, select a
   filter (API: `?location=<id>`, which includes its sub-locations, and `?label=<id>`).

## What's new

- **Stocktake** — Count what is in a location or bin, review the differences, then
  apply them in one step. See [Features](#features).
- **Daily digest with one-tap buttons** — A blueprint tells your phone what is
  running low, what is overdue for return and which maintenance is overdue. See
  [Daily digest with one-tap buttons](#daily-digest-with-one-tap-buttons).
- **QR label sheets** — The Print QR stickers page has three layouts: 3, 4 or 2 labels
  across. It remembers your selection. The large layout also prints the asset ID.

## 🗺️ Roadmap

- Optional **photo recognition** for bins and shelves without a label (AI vision)

## Home Assistant

HomeHoard has two parts for Home Assistant: the **add-on** (the app) and the **HACS
integration** (sensors, calendar, to-do list, voice and services).

### Step 1 — Add the Supervisor repository

[![Add repository to Home Assistant Supervisor](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FAmantux%2Fhomehoard)

Or go to **Settings → Add-ons → Add-on Store → ⋮ → Repositories** and paste
`https://github.com/Amantux/homehoard`.

### Step 2 — Add the integration via HACS

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Amantux&repository=homehoard&category=integration)

Or in HACS, go to **Integrations → ⋮ → Custom repositories**, paste
`https://github.com/Amantux/homehoard`, select the category **Integration**, and
select **Add**.

### Step 3 — Start the add-on and confirm the integration

1. Install **HomeHoard** from the add-on store, then select **Start**.
2. Go to **Settings → Devices & Services** and confirm the **New device found** card.

[![Start setting up HomeHoard integration](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=homehoard)

The add-on opens from the sidebar. It keeps its data in its private `/data` volume.
Images exist for **aarch64** (Raspberry Pi 5) and amd64.

#### Connecting a **standalone** HomeHoard (auth enabled)

The add-on connects with no credentials. A standalone HomeHoard with authentication
on needs an API key:

1. In HomeHoard, open **Home Assistant** in the sidebar and select **Create API key**.
   Copy it now, because HomeHoard shows it only once.
2. In Home Assistant, go to **Settings → Devices & Services → Add Integration →
   HomeHoard**.
3. Enter the host and port, and paste the key into **API key**.

The same HomeHoard page shows the **MCP** URL for the Home Assistant MCP Client. If
you start the MCP server yourself, set `HBOX_MCP_API_TOKEN` to an API key too. The
Docker image does this for you.

#### What the integration gives you

The integration (`custom_components/homehoard`) polls `/api/v1/ha/summary` and makes
one **HomeHoard** device with:

- **Sensors** — total items, total value, insured value, locations, bins, labels,
  checked out, warranties expiring (30d), maintenance overdue and restock needed.
  Attributes hold the lists: the items out, the 90-day warranty list, the
  maintenance entries and the low items.
- **Binary sensor** — `Online` (the connection to HomeHoard).
- **Calendar** — *Warranties & maintenance*: each warranty expiry and scheduled
  maintenance date, for use in your automations.
- **To-do list** — *Restock list*: the items that are running low.
- **Icon** — the integration includes its own icon (Home Assistant 2026.3 or newer).

#### Daily digest with one-tap buttons

A blueprint sends your phone one notification a day. It sends nothing if no item is
running low, no checkout is overdue and no maintenance is overdue. **Bought** adds
the amount on the button, **Returned** checks the item in, and **Done** completes the
maintenance and schedules the next occurrence. You need this integration and the
Companion app.

[![Import the HomeHoard daily digest blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2FAmantux%2Fhomehoard%2Fmain%2Fblueprints%2Fautomation%2Fhomehoard%2Fhomehoard_daily_digest.yaml)

1. Select the button above. Or go to **Settings → Automations & scenes → Blueprints →
   Import blueprint** and paste
   `https://raw.githubusercontent.com/Amantux/homehoard/main/blueprints/automation/homehoard/homehoard_daily_digest.yaml`.
2. Create an automation from the blueprint.
3. Select a time and the notify action of your phone.

The add-on's **Documentation** tab tells you what each button does and how to build
your own notifications.

#### Find, check out & query by voice & messaging

**Recommended: an LLM and the MCP server.** If the conversation agent of your Assist
pipeline is an LLM (OpenAI, Google, Ollama, …), connect the **MCP Client** (see
[MCP server](#mcp-server-for-assist--llms)). You install nothing more, and you can
ask in your own words.

**Without an LLM: voice sentences.** The default agent understands only fixed
sentences, and you must copy one file. Files exist for English (`en`), German (`de`),
Spanish (`es`), French (`fr`) and Dutch (`nl`).

1. Copy `custom_components/homehoard/custom_sentences/en/homehoard.yaml` to
   `<your HA config>/custom_sentences/en/homehoard.yaml`. For another language,
   replace `en` in both paths.
2. Restart Home Assistant.
3. Say one of these sentences, or the equivalent in your language:
   - **Find** — *"where is my …"*, *"find the …"*, *"which bin has the …"*
   - **Check out / in** — *"check out the …"*, *"I'm borrowing the …"*,
     *"check in the …"*, *"put back the …"*
   - **Contents** of a bin or location — *"what's in the …"*, *"what's inside the …"*,
     *"contents of the …"*

**Services, for automations and messaging.** `homehoard.locate` and
`homehoard.contents` take a `query`. `homehoard.check_out` and `homehoard.check_in`
take the item `name`. Each one returns `speech`, a sentence that you can send:

```yaml
# Reply to a Telegram message like "where is my passport"
- alias: HomeHoard locate over Telegram
  trigger:
    - platform: event
      event_type: telegram_text
  action:
    - service: homehoard.locate
      data:
        query: "{{ trigger.event.data.text }}"
      response_variable: found
    - service: telegram_bot.send_message
      data:
        message: "{{ found.speech }}"
```

`homehoard.locate` returns `{ speech, results[] }`. Each result has `type`
(item/bin/location), `name` and `where`. Bins and locations also have `count`.

#### MCP server (for Assist / LLMs)

The **MCP server** runs in the same container and gives inventory tools to the Home
Assistant **MCP Client** integration.

<!-- mcp-tools:start -->
<!-- Generated by tools/gen_mcp_docs.py from the tool registry. Do not edit. -->
**28 tools** in six families:

- **Find** — `where_is`, `search_inventory`, `get_item`, `get_bin_contents`, `get_location_contents`
- **Place & stock** — `suggest_placement`, `move_item`, `add_item_placement`, `record_purchase`, `create_item`, `whats_running_low`
- **Checkouts** — `list_checkouts`, `check_out_item`, `check_in_item`, `set_checkout_details`
- **Reports & upkeep** — `inventory_statistics`, `inventory_value`, `warranties_expiring`, `maintenance_due`, `items_expiring`
- **Vault** — `hide_item`, `unhide_items`, `lock_items`, `list_hidden`
- **Housekeeping** — `update_item`, `describe_item`, `merge_duplicate_items`, `undo_merge`

For what each tool does and which tools a read-only key can call, see the [MCP tool reference](https://github.com/Amantux/homehoard/blob/main/docs/mcp-tools.md).
<!-- mcp-tools:end -->

- Each tool tells the client if it only reads, changes data or can delete data.
- HomeHoard never guesses a name with more than one possible match. The tool changes
  nothing and returns the candidates.
- A merge of duplicates shows a preview first and needs a confirmation token.
- Home Assistant cannot delete items. Do that in the app. Only an LLM with the MCP
  server can add them.

**Connect it in Home Assistant:**

- **Home Assistant 2026.11 or newer:** go to **Settings → Devices & Services** and
  confirm the discovered _Model Context Protocol_ entry. Home Assistant does not
  offer this entry if MCP needs an API key, because its client cannot send one.
- **By hand:** go to **Settings → Devices & Services → Add Integration → _Model
  Context Protocol_**. This is the MCP **Client**, not the *MCP Server* integration.
  Enter `http://<addon-hostname>:7766/sse`, for example
  `http://b3264f33-homehoard:7766/sse`. The add-on's info page shows the hostname.

Assist uses the MCP tools only if its **conversation agent is an LLM** (**Settings →
Voice assistants → Conversation agent**).

The server uses SSE on port `7766` (`/sse`) and is on by default (option
`enable_mcp`). **The add-on does not publish this port to your host or LAN.** Only the
internal Home Assistant network can reach it.

**Standalone:** the Docker image starts the MCP server. To start it yourself, run
`python backend/mcp_server.py`. `HBOX_MCP_API` sets the API address (default
`http://127.0.0.1:7745/api/v1`).

- With authentication on (`HBOX_DISABLE_AUTH=false`), each MCP request needs an API
  key with the MCP or Full scope, unless you set `HBOX_MCP_KEY_REQUIRED=false`.
- Without required keys, a server on a non-loopback address does not start unless you
  set `HBOX_MCP_SERVER_TOKEN`.
- A read-only key limits a client only while keys are required. On an open endpoint,
  the client can omit the key.

Example automation:

```yaml
automation:
  - alias: HomeHoard warranty warning
    trigger:
      - platform: numeric_state
        entity_id: sensor.homehoard_warranties_expiring_30d
        above: 0
    action:
      - service: notify.notify
        data:
          title: HomeHoard
          message: >-
            {{ states('sensor.homehoard_warranties_expiring_30d') }} warranty(s)
            expiring within 30 days.
```

#### The HomeHoard card (Lovelace)

The integration installs and registers a Lovelace card. Add **HomeHoard Card** from
the card picker. The card shows inventory totals, checked-out items, recently added
items and locations. Its buttons find an item, show what is inside a bin, check items
out or in, scan a code, and open the app.

```yaml
type: custom:homehoard-card
# all optional:
title: HomeHoard
app_path: /hassio/ingress/b3264f33_homehoard   # Open / Scan button target
prefix: sensor.homehoard_                        # entity-id prefix
```

The card reads the `recent`, `locations` and `items` attributes of the `total_items`,
`locations` and `checked_out` sensors. To use built-in cards instead, see
`docs/ha/overview_dashboard_core.yaml`. It needs the helpers in
`docs/ha/overview_package.yaml`.

## Features

- **Items** — fractional quantity, purchase, warranty and sold details, notes, and
  custom fields (text, number, boolean, **time**). Asset IDs are automatic (`000-001`).
- **Locations** in a tree, and **labels** with color, icon and hierarchy.
- **Bins** — an item is in a bin or directly in a location. An item in a bin takes the
  location of the bin. If you delete a bin, its items stay.
- **Trash** — a deleted item, bin or location stays in **Utilities → Trash** for 30 days, with its
  photos, codes and history. Select **Undo** in the message after a delete, or **Restore** in the
  Trash. HomeHoard keeps up to 1000 entries for each household. If you undo an import, it can keep more.
- **Check in / out** — a check out first asks who has the item, the due date and notes. All are
  optional. `/checkouts` lists the items that are out and shows which are overdue.
- **Search** — press `/` or use the top bar to find items, bins and locations with their
  full path (for example *Drill → Tool Bin · Garage › Shelf*). Voice and MCP use the
  same search.
- **Scanner** — scan a QR code or barcode with the camera to look it up, check an item
  out or in, add items to a bin or location, or make a new bin. You can also enter the
  code by hand. For an unknown code, make a new record or link the code. The scanner finds your own codes without an outbound call.
- **QR codes** — an item, bin or location can have more than one code. HomeHoard makes
  QR images and print-ready pages.
- **Stocktake** — select **Count this location** or **Count this bin** and mark each
  item found, missing or a different quantity. Review the changes, then apply them in one
  step. Items that you did not count do not change. A missing item goes to 0 in that place
  and is not deleted.
- **Restock** — set a minimum quantity to get a list of what to buy.
- **Vault (hidden items)** — hidden items do not show anywhere until you enter a
  passphrase. See [The vault](#-the-vault-hidden-items).
- **Photos and files** on items and bins, with a primary photo.
- **Maintenance** records for each item, with cost totals.
- **CSV import and export**, compatible with the homebox `HB.*` columns. The import also
  reads plain column names, for example Name, Quantity, Location, Labels and Price. It shows
  what it found before it changes anything. To see the format, download the sample CSV.
- **Households** (groups) with invitations, and statistics and reports for each one.
- **Optional authentication** — sign in with a password, or turn authentication off
  behind Home Assistant Ingress, which already identifies the user. For a forgotten password, see
  [deployment](docs/deployment.md#forgotten-passwords).
- **Maintenance actions** — add missing asset IDs and import refs, set the time fields
  to zero, and set primary photos.

### Web UI

- A sidebar, a search bar, a **＋ Create** button (item, bin, location or label), a camera
  scanner button, and a light or dark theme.
- **Dashboard** — totals, recently added items and locations.
- **Items** — a grid or a table with search, filters, sort, archived items and pages.
- **Item detail** — tabs for details, attachments, maintenance, videos and QR codes.
- **Location and bin detail** — items, bins, sub-locations and QR codes.
- **Maintenance** — scheduled, overdue and completed tasks for the household.

### Bins & QR codes

Use the QR panel on an item, bin or location to add its codes. Each code has a short
token and a scan URL (`<app>/#/t/<token>`). When you scan it, the app opens the record.
Behind Home Assistant Ingress, the URL includes the Ingress path (`X-Ingress-Path` or
`X-Forwarded-*` headers), so printed codes continue to work.

## 🔒 The vault (hidden items)

Use the vault for items that other people must not see, for example a birthday present.

### What hidden actually means

While the vault is locked, a hidden item is in **no** list, search result, scan, bin,
label or location page, report, statistic, total, CSV export, photo or file link, AI
suggestion, chat history, Home Assistant sensor or calendar entry, notification or
assistant answer. Counts and totals do not include it. If you get it by ID, the answer
is `404`. A locked vault also does not say if it contains items, or how many.

- Notifications **never** name a hidden item, even while the vault is unlocked. A
  notification stays on the phone after the vault locks again.
- Home Assistant sensors never name a hidden item, because they keep history. Their
  totals and counts follow the integration's own API key: while that key is unlocked,
  they include hidden items. With `disable_auth` off, an MCP client on the Home Assistant
  network shares that key.

### Using it

| Action | In the app | To the assistant |
|---|---|---|
| Set the passphrase | Items → **🔑 Set vault passphrase** (owners only) | — (not a chat action) |
| Hide an item | select items, or open one → **More actions** → **Hide in vault** | "hide the telescope" |
| Take it out again | unlock, then select items or open one → **Remove from the vault** | — |
| Unlock | Items → **🔒 Unlock vault** | "unhide my items" → it asks for the phrase |
| Lock again | **Lock now** in the banner on each page | "lock my items" |
| See what is hidden | unlock: hidden items show in the lists with the mark **🔒 Hidden** | "what's hidden?" |

How you signed in sets who an unlock applies to:

- **With a password:** only that session. If you unlock on a laptop, your phone stays locked.
- **Through Home Assistant:** your Home Assistant user, on all your devices. Other users
  stay locked. If you sign out of Home Assistant, the vault does not lock.
- **With `disable_auth` on and no Home Assistant identity:** everyone. All people who
  open the app's port directly, and all MCP clients, are one shared local user.
- **With an API key:** a key never gets an unlock from another session.

The vault locks again when you lock it, when you sign out of HomeHoard, when an owner
changes the passphrase (this closes all unlocks), and 12 hours after the unlock.

### Forgot the passphrase — the reset

You cannot recover the passphrase. HomeHoard stores only a bcrypt hash of it. You can
only reset the vault.

> **Warning: a reset permanently deletes every hidden item.** To keep
> them, make a Home Assistant or `scripts/backup.py` backup first.

Only a household owner can do a reset. The vault must be locked and must have a
passphrase. On the Items page, select **Reset vault**. It shows what it deletes and asks you to
confirm. It cannot tell you how many items are hidden, because the vault is locked. A reset removes:

- the hidden items with their files, QR codes and AI suggestions, and file records that
  nothing uses. Visible items stored inside a hidden item stay;
- the passphrase and all unlocks;
- the text of each chat turn where the assistant looked up a hidden item or was asked to
  unlock, and of the later turns in that chat. Turns that ran locked after the item was
  hidden stay. An older chat has no record of that time, so all its later turns go. A turn
  that is still in progress with the vault open goes too.

These turns then show `[Removed when the vault was reset]`. A chat that only mentions a
hidden name stays, because HomeHoard cannot tell "the Will" from "it will rain".

On a standalone install, an owner can also use the API with a signed-in session. API keys
are refused. On the add-on, use the button.

```bash
# log in for a session token
curl -X POST http://<host>/api/v1/users/login -H "Content-Type: application/json" \
  -d '{"username": "<email>", "password": "<password>"}'
# -> {"token": "Bearer <jwt>", ...}

# 1. preview — changes nothing. While the vault is locked it has no count
curl -X POST http://<host>/api/v1/vault/reset \
  -H "Authorization: Bearer <jwt>" -H "Content-Type: application/json" -d '{}'
# -> {"willDestroy": null, "confirmed": false, "warning": "...", ...}

# 2. confirm, repeating the preview's willDestroy — irreversible
curl -X POST http://<host>/api/v1/vault/reset \
  -H "Authorization: Bearer <jwt>" -H "Content-Type: application/json" \
  -d '{"confirm": true, "willDestroy": null}'
# -> {"destroyed": null, "filesLeft": 0, "configured": false, ...}
```

- With the vault unlocked, `willDestroy` is the number of hidden items. If that number changed
  after the preview, or the vault locked, the reset deletes nothing and answers `409` with a new
  preview. With the vault locked, the reset deletes each item that is hidden at that moment.
- `filesLeft` is the number of files that HomeHoard could not delete from the disk. The
  log gives the uuid of each one. Delete them by hand. The full backup does not include them.
- You can confirm a reset 5 times an hour.

**Why a reset deletes the items:** if an owner could only set a new passphrase, any owner
could read the hidden items. **Why the preview shows only a count:** the names would show
the contents to a person who cannot open the vault.

### What this does and does not protect

The vault controls access **inside the app**. It is not encryption, and it does not stop a
person who has access to the machine.

- **Files:** hidden items are **plain text** in the database. Anyone with the database file
  or a backup can read them, locked or not. After a reset, the text stays in the file until
  SQLite uses the space again.
- **Full copies:** **Database → Download full backup** and **Move to PostgreSQL** copy
  hidden items too. If the vault has a passphrase, unlock it first, also when nothing is
  hidden. If you forgot the passphrase, a reset lets you use both again. API keys cannot use either one.
- **Many households:** those two functions copy the whole install, with the hidden items of
  all households. Only an owner of the first household can use them (on a standalone
  install, the person who registered first).
- **Passphrase in chat:** say "unhide my items" and enter the phrase when the assistant asks.
  It goes directly to the vault, not to the LLM provider or the history. A phrase in your
  first message goes to your provider. The history then shows `[vault passphrase]`. If you
  enter a phrase that the assistant did not ask for or use, it stays in the history. To
  prevent this, unlock in the app.
- **Chat history:** while the vault is locked, HomeHoard withholds a turn if a tool returned a
  hidden item, if the vault was open, or if the turn tried a passphrase. It also withholds the
  later turns of that chat from before the item was hidden.
- **Your own words in chat:** what you enter while the vault is locked stays readable in that
  chat, even the name of a hidden item. To withhold it would confirm a correct guess. Only the
  person who started a chat can open it. Owners can also open old chats with no recorded starter.
- **Older chats** without these records show a placeholder while any item is hidden and the
  vault is locked. After a reset they are readable again, except the turns that the reset
  removed. A turn that used an earlier name of the item can stay.
- **What a locked session can see:** the number of hidden items, when one last changed, and
  gaps in the asset IDs.
- **Places and labels:** anyone can delete a location, bin or label that a hidden item uses,
  because HomeHoard cannot tell them about the item. The item stays, and its notes record the
  deleted place.
- **Trash:** a hidden item that you delete goes to the Trash. While the vault is locked, the Trash
  does not show it or count it. A reset deletes it.
- **CSV:** an export while locked omits hidden items. For a complete copy, unlock first. The
  `HB.hidden` column keeps them hidden when you import the file.

## Project layout

```
homehoard/
├── backend/            # Flask API + SQLAlchemy models
│   ├── app/
│   │   ├── api/        # route blueprints (items, bins, qr, checkout, search, ha, …)
│   │   ├── models/     # SQLAlchemy models
│   │   ├── schemas/    # JSON serializers (homebox-compatible camelCase)
│   │   ├── services/   # CSV import/export
│   │   ├── auth.py     # optional JWT auth layer
│   │   └── __init__.py # app factory (+ SPA serving, additive migrations)
│   ├── mcp_server.py   # MCP server exposed to Home Assistant (SSE)
│   ├── ha_discovery.py # Supervisor discovery registration
│   ├── seed.py         # demo data
│   ├── run.py          # dev entrypoint
│   └── tests/          # pytest suite
├── frontend/           # Vue 3 + Vite SPA
├── custom_components/  # HACS integration (custom_components/homehoard)
├── homehoard/          # HA add-on (config.yaml, DOCS.md, CHANGELOG.md)
├── repository.yaml     # HA add-on repository manifest (root, for Supervisor)
├── hacs.json           # HACS repository manifest
├── docker-entrypoint.sh# starts the app + MCP server in one container
├── Dockerfile          # standalone / add-on multi-arch image
└── docker-compose.yml
```

## Quick start (development)

```bash
git clone https://github.com/Amantux/homehoard.git
cd homehoard
```

Backend:

```bash
cd backend
pip install -r requirements.txt
python seed.py          # optional demo data
python run.py           # serves http://localhost:7745
```

With authentication on, the first account needs the setup code. HomeHoard prints it when you
first try to register, and saves it in `<HBOX_DATA_DIR>/.setup_code`.

Frontend (hot reload, sends `/api` to :7745):

```bash
cd frontend
npm install
npm run dev             # http://localhost:5173
```

**Dependencies:** edit `backend/requirements.in`, run `scripts/relock.sh` (needs Docker), and
commit it together with `backend/requirements.txt`. The image installs the second file, which
is hash-locked. Dependabot updates both files itself.

## Production / Docker

Set `HBOX_SECRET_KEY` in a `.env` file next to `docker-compose.yml`, then:

```bash
docker compose up --build
# → http://localhost:7745  (frontend + API from one container)
```

See [`docs/deployment.md`](docs/deployment.md) for updates, rollback and reverse proxies.

## Configuration (environment variables)

These are the most used settings. [`docs/configuration.md`](docs/configuration.md) lists all of them.

| Variable | Default | Description |
|---|---|---|
| `HBOX_DATA_DIR` | `./data` | Directory for the SQLite database and attachments |
| `HBOX_DATABASE_URL` | _(SQLite in the data directory)_ | External Postgres: `postgresql+psycopg://user:pass@host:5432/db` (`postgres://` and `postgresql://` also work). HomeHoard makes and updates the schema. |
| `HBOX_MIGRATE_FROM_SQLITE` | `false` | Set to `true` and restart once to copy your SQLite data into an **empty** Postgres. The SQLite data does not change. Or use **Database → Move to PostgreSQL**. |
| `HBOX_SECRET_KEY` | _(made once and saved in the data directory)_ | Key that signs sessions (32 characters or more) |
| `HBOX_DISABLE_AUTH` | `false` | Turn authentication off. All requests use one local user. |
| `HBOX_ALLOW_REGISTRATION` | _(open until the first account exists)_ | `true` keeps registration open. `false` closes it from the start. |
| `HBOX_JWT_HOURS` | `72` | How long a session is valid |
| `HBOX_MAX_UPLOAD_MB` | `50` | Maximum upload size |
| `HBOX_PORT` | `7745` | Port for the app (API and web UI) |
| `HBOX_AI_PROVIDER` | _(off)_ | AI provider for chat and AI tools. You can also set it in **Tools → AI provider**. |
| `HBOX_OLLAMA_SEARCH_KEY` | _(off)_ | [Ollama](https://ollama.com) API key for **AI descriptions**: HomeHoard looks an item up online and stores a short searchable description |
| `HBOX_MCP_ENABLED` | `true` | Run the MCP server |
| `HBOX_MCP_PORT` | `7766` | Port for the MCP server (SSE) |

For the add-on options, see [`homehoard/DOCS.md`](homehoard/DOCS.md#options).

## API

The JSON REST API is under `/api/v1` and follows the homebox routes, for example `/items`,
`/items/{id}` (GET/PUT/PATCH/DELETE), `/items/import`, `/items/import/preview`,
`/items/import/undo`, `/items/import/sample`, `/items/export`, `/locations`,
`/locations/tree`, `/labels`, `/groups/statistics`, `/users/login`, `/users/self`,
`/notifiers`, `/actions/*`, `/qrcode`, `/status`.

**Thumbnails:** a `photo` upload also makes a JPEG thumbnail (maximum 400px on the long
edge). `GET /documents/{id}?thumb=1` returns it, or the original if there is no thumbnail.
HomeHoard makes thumbnails only from JPEG, PNG, WebP and GIF. To add thumbnails to older
photos, use `POST /actions/generate-thumbnails`. It returns `{generated, skipped}`, and you
can run it again safely.

Vault (hidden items):

| Method | Path | Description |
|---|---|---|
| GET | `/vault/status` | `{configured, locked, hiddenCount, unlockedUntil}`. `hiddenCount` is `null` while a vault with a passphrase is locked, with items in it or not |
| POST | `/vault/passphrase` | Set (`{phrase}`) or change (add `{currentPhrase}`). A change closes all unlocks and counts against the unlock limit. Owner only |
| POST | `/vault/unlock` | `{phrase}` → unlock (see [Using it](#using-it)). 403 if wrong, 409 if no passphrase is set |
| POST | `/vault/lock` | Lock the vault now |
| POST | `/vault/reset` | Preview. With `{"confirm": true, "willDestroy": <the preview's value>}` as JSON, **deletes every hidden item** and the passphrase. 409 if it changed. Signed-in owner only: API keys get a 403 |

To hide an item, use `PATCH /items/{id} {"hidden": true}`. `GET /items?onlyHidden=true` lists
the hidden items while the vault is unlocked, and nothing while it is locked.

Trash. Each `DELETE` of an item, bin or location answers `204` with the header
`X-HomeHoard-Trash-Id`:

| Method | Path | Description |
|---|---|---|
| GET | `/trash` | What was deleted, newest first |
| POST | `/trash/{id}/restore` | Put it back with the same ids. `notices` says what could not go back as it was |
| DELETE | `/trash/{id}` | Delete it for good |
| POST | `/trash/empty` | Preview. With `{"confirm": true, "willDelete": <the preview's count>}`, delete everything for good. 409 if the count changed |

Bin & QR extensions:

| Method | Path | Description |
|---|---|---|
| GET/POST | `/bins` | List / create bins (`?location=<id>` filter) |
| GET/PUT/DELETE | `/bins/{id}` | Bin detail / update / delete (items kept) |
| PUT/DELETE | `/bins/{id}/items/{itemId}` | Add / remove an item to/from a bin |
| GET/POST | `/qr-tags` | List (`?kind=&targetId=`) / create a QR tag |
| GET/DELETE | `/qr-tags/{id}` | Get / delete a QR tag |
| GET | `/qr-tags/{id}/image` | PNG of the QR code |
| GET | `/qr-tags/resolve/{token}` | Find the target of a scanned token |

`POST /qr-tags` body: `{ "kind": "item"｜"bin"｜"location", "targetId": "<id>", "description": "optional" }`.

Search, scan, check in/out & Home Assistant:

| Method | Path | Description |
|---|---|---|
| GET | `/search?q=` | Find items, bins, and locations with a location path (`?types=item,bin,location`) |
| GET | `/barcode/{code}` | Find a code in your inventory only (with the bin or location contents), else `not_found` |
| POST | `/items/{id}/checkout` | Check an item out (`{ person?, due?, notes? }`) |
| PATCH | `/items/{id}/checkout` | Change the details of an active checkout (`{ person?, due?, notes? }`) |
| POST | `/items/{id}/checkin` | Check an item in |
| GET | `/items/{id}/checkout` | Current status + check in/out history |
| GET | `/checkouts` | All items that are checked out (with `overdue` flags) |
| GET | `/bins/{id}/attachments` … | Bin photos/attachments (same as item attachments) |
| GET | `/ha/summary` | Totals + attention counts (warranties expiring, maintenance overdue, checked out) |
| GET | `/ha/calendar?start=&end=` | Warranty-expiry + scheduled-maintenance events |

## Tests & CI

```bash
cd backend
pip install -r requirements.txt   # hash-locked, so install pytest separately
pip install pytest
pytest
```

A bare `pytest` (or `python -m pytest`) from the repo root collects the same
backend suite: the repo-root `pytest.ini` restates `backend/pytest.ini`'s
`pythonpath` and `testpaths` against the real paths. It covers only that bare
form — `testpaths` is ignored when pytest is given an explicit path, so
`pytest tests` still means a directory that only exists under `backend/`.

The Home Assistant integration suite needs its own environment and its own
config (the repo-root one belongs to the backend interpreter):

```bash
python -m venv .venv-ha
.venv-ha/bin/python -m pip install -r custom_components/homehoard/tests/requirements_test.txt
.venv-ha/bin/python -m pytest custom_components/homehoard/tests -q \
    -c custom_components/homehoard/tests/pytest.ini
```

On each push to `main`, GitHub Actions (`.github/workflows/ci.yml`) runs the tests, builds the
frontend and **increases the patch version** in `homehoard/config.yaml` and the integration
manifest. It then builds amd64 and **arm64 (Raspberry Pi 5)** images on native runners and
publishes one multi-arch image to GHCR (`ghcr.io/amantux/homehoard:<version>` and `:latest`).

### Running on a Raspberry Pi 5

```bash
docker run -d --name homehoard -p 7745:7745 \
  -e HBOX_DISABLE_AUTH=false \
  -e HBOX_SECRET_KEY="$(openssl rand -hex 32)" \
  -v homehoard-data:/data \
  ghcr.io/amantux/homehoard:latest
```

## License

HomeHoard has the same license as homebox: the
**GNU Affero General Public License v3.0** (see [`LICENSE`](LICENSE)).
