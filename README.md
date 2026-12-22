# HomeHoard 📦

[![HA validate](https://github.com/Amantux/homehoard/actions/workflows/ha-validate.yml/badge.svg)](https://github.com/Amantux/homehoard/actions/workflows/ha-validate.yml)
[![CI](https://github.com/Amantux/homehoard/actions/workflows/ci.yml/badge.svg)](https://github.com/Amantux/homehoard/actions/workflows/ci.yml)
[![HACS: custom](https://img.shields.io/badge/HACS-custom-41BDF5.svg)](https://hacs.xyz/docs/faq/custom_repositories)
[![Home Assistant add-on](https://img.shields.io/badge/Home%20Assistant-add--on-41BDF5.svg?logo=home-assistant&logoColor=white)](https://www.home-assistant.io/addons/)
[![Min HA version](https://img.shields.io/badge/Home%20Assistant-%E2%89%A5%202023.1.0-41BDF5.svg)](https://www.home-assistant.io/)
[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)](LICENSE)

**HomeHoard is my own personal rewrite of [homebox](https://github.com/hay-kot/homebox).**

I love what homebox does, but I wanted three things it didn't give me, so I
rebuilt it from the ground up in Python:

1. **Home Assistant, done properly.** HomeHoard runs as a first-class HA **add-on**
   (one-click install, Ingress, no separate login) and ships a companion
   **HACS integration** with inventory **sensors**, a warranties/maintenance
   **calendar**, **voice intents** ("where is my drill?", "check out the drill",
   "what's in the garage?"), `homehoard.locate` / `check_out` / `check_in` /
   `contents` **services** for notifications & automations, and an in-container
   **MCP server** so an LLM-powered Assist can do **everything except adding or
   deleting items** — search, check in/out, and even edit or move things.
2. **QR codes and barcodes that actually fit my life.** Generate printable QR
   labels *and* register your **own** existing QR labels or product barcodes
   (UPC/EAN), stick as many codes as you like on a single bin, and scan any of
   them from your phone to jump straight to the record.
3. **Planning my upcoming move.** I needed **bins** — pack a bin, label it, and
   know exactly what's inside every box and which room it belongs to. Moving a
   bin to a new room moves everything inside it with it.

It's a faithful reimplementation of homebox's data model (aligned with the
maintained [sysadminsmedia/homebox](https://github.com/sysadminsmedia/homebox)
fork) with a **Flask + SQLAlchemy** backend and a **Vue 3 (Vite)** SPA, packaged
to run as a standalone Docker container, a Home Assistant add-on, or on a
Raspberry Pi 5.

> HomeHoard stands on the shoulders of homebox and, like homebox, is licensed
> under **AGPL-3.0**. Huge thanks to [@hay-kot](https://github.com/hay-kot) and
> the homebox community.

## 🏆 The headline: run your inventory from Home Assistant

HomeHoard exposes your whole inventory to Home Assistant — by **voice** (plain
Assist sentences, no LLM needed) and through an **MCP server that runs inside the
same add-on container** for an LLM-powered Assist. Ask *"where is my drill?"*, say
*"check out the drill"* or *"what's in the garage?"*, and — with an LLM agent —
edit or move things too. **Everything except adding or deleting items**, right
from chat or voice.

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

Open HomeHoard with an empty inventory and the dashboard shows a short
**getting-started checklist** — it disappears once you own your first item.
Three steps:

1. **Create your household** — register from the sign-in page (**Sign in →
   Need an account? Register**); the household is created with it (API:
   `POST /users/register`). Running behind the Home Assistant add-on, or with
   `HBOX_DISABLE_AUTH`? Auth is off and a default household already exists, so
   this step is done for you.
2. **Add your first item** — use the **＋ Create** quick-add in the top bar, or
   the **Items** page (API: `POST /items`).
3. **Open the inventory report** — **Report** under Utilities in the sidebar: a
   valuation and insurance snapshot of everything you own (API:
   `GET /reports/inventory`, or `GET /reports/inventory.csv` for the CSV).

## ✨ What's new

- **⚡ One-click check-out** — one tap checks an item out immediately; add who
  has it, a due date, and notes as an optional next step (in the app and via the
  scanner).
- **🤖 Full MCP surface for Home Assistant** — **13** inventory tools (`where_is`,
  `suggest_placement`, `check_out_item`, `move_item`, `update_item`, …) over
  SSE, in the same container. **Everything except adding/deleting items** is
  available to an LLM-powered Assist. *(Also fixed the MCP host-header check so
  HA's MCP Client can actually connect to the add-on by hostname.)*
- **🗣️ Voice, no LLM required** — Assist sentences for *"where is my drill?"*,
  *"check out / check in the drill"*, and *"what's in the garage?"* (a bin or
  location's contents), plus matching `homehoard.locate` / `check_out` /
  `check_in` / `contents` services for automations & messaging.
- **📷 Scan-to-checkout** — the camera scanner has **Open / Check out / Check in**
  modes: scan a label to lend or return an item on the spot, or scan a bin /
  location to glance at what's inside — inventory-only, no outbound calls.
- **🗃️ Bins** with photos, plus items that inherit (and follow) their bin's
  location.
- **🩺 HA sensors + calendar** — totals, insured value, checked-out count,
  warranties-expiring, maintenance-overdue, and a warranties/maintenance
  **calendar**.
- **🎨 Polished add-on** — a proper HomeHoard icon & logo, and one-tap
  auto-discovery of the companion integration (no duplicate entries).
- **🚀 Reliable CI** — native amd64 + **arm64 (Raspberry Pi 5)** images, merged
  into a multi-arch manifest and auto-versioned on every push.

## 🗺️ Roadmap

- **Consumables / low-stock** thresholds → a to-do / shopping list entity
- **Multi-language Assist sentences**
- Optional **photo recognition** for label-less bins/shelves (AI vision)

## What's new

- **Daily digest with one-tap buttons** — A blueprint tells your phone what is running low and what maintenance is overdue, with **Bought** and **Done** buttons that act right from the notification. See [Daily digest with one-tap buttons](#daily-digest-with-one-tap-buttons).
- **Richer printable QR label sheets** — The Print QR labels page now offers three layout presets (Address labels 3-up, Small labels 4-up, Large labels 2-up), each with its own label and QR size, and remembers your choice. The large layout also prints each item's asset id under its name.


## Home Assistant

HomeHoard ships with **both** halves of a proper Home Assistant integration — a
Supervisor **add-on** (the app itself, via Ingress) and a **HACS integration**
(inventory sensors). Set it up in three clicks:

### Step 1 — Add the Supervisor repository

[![Add repository to Home Assistant Supervisor](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FAmantux%2Fhomehoard)

Or manually: **Settings → Add-ons → Add-on Store → ⋮ → Repositories** → paste
`https://github.com/Amantux/homehoard`

### Step 2 — Add the integration via HACS

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Amantux&repository=homehoard&category=integration)

Or manually in HACS: **Integrations → ⋮ → Custom repositories** → paste
`https://github.com/Amantux/homehoard` → category **Integration** → **Add**.

### Step 3 — Start the add-on, watch it appear automatically

Install **HomeHoard** from the add-on store, then **Start** it. Within seconds a
**New device found** card will appear in **Settings → Devices & Services** — no
manual configuration needed.

[![Start setting up HomeHoard integration](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=homehoard)

The add-on opens from the sidebar (Ingress, no separate login), stores data in
`/share/homehoard`, and builds for **aarch64** (Raspberry Pi 5) and amd64.

#### Connecting a **standalone** HomeHoard (auth enabled)

The add-on runs auth-disabled behind Ingress, so it connects with **no
credentials**. If instead you run HomeHoard standalone (Docker/Pi) **with
authentication on**, give the integration an **API token**:

1. In HomeHoard, open **Home Assistant** in the sidebar → **Generate token** →
   copy it (shown once).
2. In Home Assistant, add the **HomeHoard** integration manually
   (**Settings → Devices & Services → Add Integration → HomeHoard**), enter the
   host/port, and paste the token into **API token**.

The same page shows the exact **MCP** URL to paste into HA's MCP Client. (For the
standalone MCP server, set `HBOX_MCP_API_TOKEN` to a token too.)

#### What the integration gives you

The companion integration (`custom_components/homehoard`) polls a consolidated
`/api/v1/ha/summary` endpoint and creates one **HomeHoard** device with:

- **Sensors** — total items, total value, insured value, locations, bins,
  labels, **warranties expiring (30d)** (with a 90-day + item list attribute),
  **maintenance overdue** (with upcoming + entries attribute), and **restock
  needed** (with the low items as an attribute).
- **Binary sensor** — `Online` (connectivity to the HomeHoard instance).
- **Calendar** — *Warranties & maintenance*: every warranty-expiry and scheduled
  maintenance date as calendar events, so you can automate reminders
  ("notify me 30 days before any warranty expires").
- **Branded icon** — the integration ships its own logo inline
  (`custom_components/homehoard/brand/`, HA 2026.3+ brands proxy), so the
  HomeHoard box shows in Devices & Services with no `home-assistant/brands` PR.

#### Daily digest with one-tap buttons

A blueprint sends your phone one notification a day, only when something is
running low or maintenance is overdue. Its **Bought** buttons add the amount they
name, and its **Done** buttons mark the maintenance done and schedule the next
occurrence. It needs this integration and the Companion app.

[![Import the HomeHoard daily digest blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2FAmantux%2Fhomehoard%2Fmain%2Fblueprints%2Fautomation%2Fhomehoard%2Fhomehoard_daily_digest.yaml)

Or **Settings → Automations & scenes → Blueprints → Import blueprint** and paste
`https://raw.githubusercontent.com/Amantux/homehoard/main/blueprints/automation/homehoard/homehoard_daily_digest.yaml`. Then create an automation from it and pick a time and your phone's notify
action. The add-on's **Documentation** tab covers what each button does, and the
action strings for building your own notifications.

#### Find, check out & query by voice & messaging

You can **find**, **check out / in**, and **look inside** your inventory by voice
or chat. There are two ways to do it — pick one:

> **Recommended: the MCP server + an LLM Assist pipeline.** If your Assist
> conversation agent is an LLM (OpenAI, Google, Ollama, …), just connect the
> **MCP Client** (see [MCP server](#mcp-server-for-assist--llms) below). Nothing
> to install, no sentence files, full natural language — ask *"where's the drill
> and is it lent out?"* and it just works. **This is the easiest path and the one
> to reach for first.**

The alternative below (plain Assist **sentences**) needs **no LLM** but only
understands fixed phrasings and requires a one-time file copy. Use it if you run
the default, non-LLM conversation agent.

- **Voice sentences (no LLM, optional):** sentence files ship for **English
  (`en`), German (`de`), Spanish (`es`), French (`fr`) and Dutch (`nl`)**. Copy
  the file for your Assist language, e.g.
  `custom_components/homehoard/custom_sentences/en/homehoard.yaml` to
  `<your HA config>/custom_sentences/en/homehoard.yaml` (same pattern for
  `de`/`es`/`fr`/`nl` — the directory name is the language code), and restart
  HA. Then say (English shown; each language uses natural equivalents such as
  German *"wo ist mein …"* or Spanish *"dónde está mi …"*):
  - **Find** — *"where is my …"*, *"find the …"*, *"which bin has the …"*
  - **Check out / in** — *"check out the …"*, *"I'm borrowing the …"*,
    *"check in the …"*, *"put back the …"*
  - **Contents** — *"what's in the …"*, *"what's inside the …"*,
    *"contents of the …"* (a bin or location)
- **Services (automations / messaging):** `homehoard.locate` and
  `homehoard.contents` (response services returning `{ speech, … }`), plus
  `homehoard.check_out` / `homehoard.check_in` (by item `name`). Great for
  Telegram/notify bots:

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

  `homehoard.locate` returns `{ speech, results[] }`, where each result has
  `type` (item/bin/location), `name`, `where`, and (for bins/locations) `count`.

#### MCP server (for Assist / LLMs)

HomeHoard ships an **MCP server** that runs **in the same container** (no extra
service) and exposes inventory tools to Home Assistant's **MCP Client**
integration — so an **LLM-powered** Assist can call them directly. Everything
**except adding or deleting items** is available:

- **Query** — `where_is`, `search_inventory`, `get_item`, `get_bin_contents`,
  `get_location_contents`, `list_checkouts`, `inventory_statistics`,
  `suggest_placement` (*"where should this go?"* — ranks bins/locations by where
  similar items already live)
- **Act** — `check_out_item`, `check_in_item`, `set_checkout_details`,
  `update_item` (edit details), `move_item` (into a bin/location)

> Adding and deleting items are intentionally **not** exposed to Home Assistant —
> do that in the app. HA is for finding, checking out, editing, and moving.

- Served over **SSE on port `7766`** (`/sse`), enabled by default (add-on option
  `enable_mcp`). **The port is not published to your host/LAN** — it's reachable
  only on Home Assistant's internal network, so nothing about HomeHoard is
  exposed outside the HA boundary (the UI/API go through Ingress; MCP stays
  internal).
- **Connect it in HA:** **Settings → Devices & Services → Add Integration →
  _Model Context Protocol_** — this is the MCP **Client** (it connects HA *to*
  HomeHoard); it is **not** the *MCP Server* integration, which points the other
  way. Point it at the add-on's **internal container hostname**:
  `http://<addon-hostname>:7766/sse` — e.g. `http://b3264f33-homehoard:7766/sse`
  (shown on the add-on's info page). HA Core reaches this over the Supervisor
  network; there is no host IP to use because the port isn't published.
- The MCP tools are only used when your **conversation agent is an LLM**
  (Settings → Voice assistants → *Conversation agent*). With the default,
  non-LLM agent, use the voice sentences above instead.
- Standalone (outside HA): `python backend/mcp_server.py`
  (`HBOX_MCP_API` points it at the app's API; defaults to `http://127.0.0.1:7745/api/v1`).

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

The HACS integration **ships a custom Lovelace card and auto-registers it** — no
manual resource, no helper entities. Add **HomeHoard Card** from the card picker
(or `type: custom:homehoard-card`) for a full overview in a single card:
inventory stats, **quick actions** (find · *what's inside?* · lend & return ·
scan-to-check-out/in · open the app), the **checked-out** list, **recently
added**, and **locations**. Its quick actions call the `homehoard.*` services
directly (with response), so there's nothing else to wire up.

```yaml
type: custom:homehoard-card
# all optional:
title: HomeHoard
app_path: /hassio/ingress/b3264f33_homehoard   # Open / Scan button target
prefix: sensor.homehoard_                        # entity-id prefix
```

The card is driven by the integration's sensors, whose `total_items`,
`locations`, and `checked_out` entities carry `recent` / `locations` / `items`
attributes. Prefer plain **core Lovelace**? `docs/ha/overview_dashboard_core.yaml`
rebuilds the same thing from built-in cards (with `docs/ha/overview_package.yaml`
for the input/script helpers). All examples live under `docs/ha/`.

## Features

- Items with quantity (fractional), purchase/warranty/sold details, custom
  fields (text/number/boolean/**time**), notes — field set aligned with the
  maintained [sysadminsmedia/homebox](https://github.com/sysadminsmedia/homebox) fork
- Nested **locations** (tree) and **labels/tags** (color, icon, hierarchy)
- **Bins**: a location holds bins, and each bin holds a collection of items.
  Items can sit directly in a location or inside a bin.
- **Multiple QR codes per item, bin, or location** — stick several printed
  codes on one physical object; scanning any of them opens that record. QR
  images and print-ready pages included.
- **Vault (hidden items)** — mark items hidden and they vanish from every
  listing, search, count, total, export and agent answer until you unlock with a
  passphrase. Ask the assistant to "unhide my items", give the phrase, and they
  stay visible until you say "lock" or 12 hours pass. See
  [The vault](#-the-vault-hidden-items).
- **Check in / out** — mark an item as *here* or *checked out* ("yes it's there,
  no it's not"). **One click checks it out immediately**; who has it, a due date,
  and notes are an optional next step. `/checkouts` lists everything currently out
  (with overdue flags); a *Checked out* HA sensor tracks the count.
- **"Where is it?" search** — a spotlight-style search (top bar or the `/` key)
  matching **items, bins, and locations** and showing the full location path
  (e.g. *Drill → Tool Bin · Garage › Shelf*). Also powers HA voice/MCP.
- **Scan to find & act** — the camera scanner (QR + 1D barcodes) is
  **inventory-only, no outbound calls**, with **Open / Check out / Check in**
  modes: a known code opens the record, checks the item out/in, or shows a
  bin/location's contents inline; an unknown code lets you create or link it on
  the spot.
- **Photos on bins too** — attach photos/files to bins the same way as items.
- File **attachments** & photos (primary photo support)
- **Maintenance** logs per item with cost totals
- **CSV import/export** compatible with homebox's `HB.*` columns
- Auto asset IDs (`000-001`), group statistics & reporting
- Multi-tenant **groups** with invitations
- **Optional auth**: JWT login, or disable it entirely to run behind Home
  Assistant ingress (which already authenticates the user)
- Maintenance actions (ensure asset IDs / import refs, zero time fields, set
  primary photos)

### Web UI

The Vue 3 SPA is a full homebox-style interface:

- **App shell** with sidebar navigation, a global search bar, a **＋ Create**
  quick-add (item/bin/location/label), a **camera QR scanner** button, and a
  **light/dark theme** toggle (persisted).
- **Dashboard** with stat tiles, *recently added* item cards, and a locations
  overview, plus a **since-visit strip** that renders **above the stat tiles**
  when the household changed something since your last visit (new items,
  check-ins, warranties expiring within 7 days, maintenance completed) — each
  segment links to the page where you act, and a calm day shows "No changes
  since `<date>`.
- **Items**: card **grid ⇄ table** toggle, search, filter by location/label,
  sort (name / newest / updated / price), archived toggle, pagination.
- **Item detail** with tabs (Details · Attachments · Maintenance · QR),
  breadcrumb location path, hero photo, inline edit, attachment gallery, and a
  maintenance log form.
- **Location & bin detail** pages with tabbed items/bins/sub-locations and QR.
- **Maintenance** page aggregating scheduled/overdue/completed tasks group-wide.
- **Scanner** page/modal using the browser `BarcodeDetector` API to scan a QR or
  barcode with the camera and jump to the item/bin/location — or switch to a
  **Check out / Check in** mode to act on the scanned item, or view a
  bin/location's contents inline (with a manual-entry fallback).
- Toasts, loading skeletons, and empty states throughout.

#### Dashboard: since-visit strip & browser storage

- **localStorage key:** `homehoard:lastVisit` — the last-visit watermark, an ISO-8601
  timestamp string (e.g. `2026-11-27T09:12:34.000Z`).
- **First visit:** no key stored → the strip is **hidden** and the key is seeded at the epoch
  (`1970-01-01T00:00:00Z`), so the first real visit reports everything created since the
  beginning as new.
- **Returning visits:** the Dashboard reads the key, fetches
  `GET /changes?since=<key>`, renders the strip, and — only after the strip has rendered
  successfully — writes the new ISO timestamp back to the key. If the fetch fails the strip stays
  unrendered and the key is left untouched (the next visit recomputes from the previous
  watermark).
- **Watermark lifecycle:** the stored value is the `since` the next delta starts from; after a
  successful delta it rolls forward. Storage reads/writes are best-effort (private mode, blocked
  site data) and never crash the dashboard.

### Bins & QR codes

- A **bin** belongs to a location and contains items. Adding an item to a bin
  inherits the bin's location. Deleting a bin keeps its items (just detaches
  them). See the **Bins** tab.
- **QR codes** are managed from the QR panel on any item, bin, or location
  detail view. Each code has a short token and encodes a scan URL
  (`<app>/#/t/<token>`). Scanning opens the app, resolves the token, and
  navigates to the record. Scan URLs are **Home Assistant ingress aware** —
  they honor the `X-Ingress-Path` / `X-Forwarded-*` headers so printed codes
  keep working when the app is reached through ingress.

## 🔒 The vault (hidden items)

Some things you own are nobody else's business — presents before a birthday,
anything you'd rather not have on a screen someone else is looking at. Marking
an item **hidden** removes it from the app until you unlock the vault.

### What hidden actually means

While the vault is locked, a hidden item appears in **no** listing, search
result, resolve, barcode or QR scan, bin/label/location page, report, statistic,
price total, CSV export, photo or file link, AI suggestion, chat history, HA sensor
or calendar entry, notification, or agent answer.
Not "greyed out" — absent. Its item count doesn't move, its price doesn't appear
in a total, and fetching it by id returns `404`, because "this exists but is
hidden" would itself give it away.

Notifications are stricter still: a warranty or maintenance alert **never** names
a hidden item, even while you're unlocked. An unlock lasts a few hours; a
notification sitting on a phone is permanent and visible to whoever picks it up.
Home Assistant's sensors, which keep history, never name a hidden item either.
Their totals and counts do follow the integration's own token, so they include hidden
items while that token is unlocked (with `disable_auth` off, an MCP client on the HA
network shares it).

### Using it

| Action | In the app | To the assistant |
|---|---|---|
| Set the passphrase | Items → **🔑 Set vault passphrase** (owners only) | — (deliberately not a chat action) |
| Hide something | select items → **Hide** | "hide the telescope" |
| Unlock | click **🔒 N hidden** | "unhide my items" → it asks for the phrase |
| Lock again | click **🔓 Hidden shown — lock** | "lock my items" |
| See what's hidden | unlock: hidden items appear in the Items list | "what's hidden?" |

How far an unlock reaches depends on how you got in. An API token never inherits one:

- **Signed in with a password:** that session only. Your phone stays locked when you
  unlock on a laptop.
- **Through Home Assistant:** your HA user. Your phone and laptop share one unlock,
  another HA user stays locked until they give the phrase themselves, and signing out of
  Home Assistant doesn't close it.
- **In open mode (`disable_auth`) with no Home Assistant identity:** everyone. Anyone
  reaching the app's port directly, and every MCP client, is one shared local user, so
  one unlock opens the vault for all of them until someone locks it or 12 hours pass.

It re-locks when you lock it, when you sign out of HomeHoard, when an owner changes the
passphrase (that closes every open unlock, theirs too), and 12 hours after you unlocked
it, whatever you do in between.

### Forgot the passphrase — the reset

There is no recovery. The passphrase is stored only as a bcrypt hash, so nothing
in HomeHoard can tell you what it was, and nothing can open the vault without it.

What you *can* do is **reset the vault, which permanently deletes everything in
it**. If you might want those items back, take a Home Assistant or `scripts/backup.py`
backup first: one made before the reset still has everything.

Click **Reset vault** on the Items page (household owners only, while locked, once a
passphrase is set: before that, setting one opens whatever a member hid, and nothing need
be deleted). It shows what goes before anything does:

- the hidden items, with their files, QR codes and AI suggestions, and any file or
  document record nothing points at any more. Visible items stored inside them stay;
- the passphrase, and every open unlock;
- in chat history, any turn where the assistant looked one up or was asked to unlock,
  and the later turns of that chat, except those run locked after the item was hidden.
  An older chat doesn't record when it was hidden, so there that is every later turn.
  These read `[Removed when the vault was reset]` from then on, as does a turn still
  being answered with the vault open when the reset runs. A chat that
  only mentions a hidden name stays, as nothing can tell "the Will" from "it will rain".

Standalone, the same thing works over HTTP with a signed-in owner's session. An API key
is refused, whatever its scope: a key that can't read the vault must not be able to erase
it. On the add-on, use the button, as its API is only reachable through Ingress.

```bash
# log in for a session token
curl -X POST http://<host>/api/v1/users/login -H "Content-Type: application/json" \
  -d '{"username": "<email>", "password": "<password>"}'
# -> {"token": "Bearer <jwt>", ...}

# 1. preview — changes nothing, and reports a COUNT only
curl -X POST http://<host>/api/v1/vault/reset \
  -H "Authorization: Bearer <jwt>" -H "Content-Type: application/json" -d '{}'
# -> {"willDestroy": 3, "confirmed": false, "warning": "..."}

# 2. confirm, repeating the preview's count — irreversible
curl -X POST http://<host>/api/v1/vault/reset \
  -H "Authorization: Bearer <jwt>" -H "Content-Type: application/json" \
  -d '{"confirm": true, "willDestroy": 3}'
# -> {"destroyed": 3, "filesLeft": 0, "configured": false, ...}
```

If the vault no longer holds that many, because someone hid or unhid something in
between, the confirm deletes nothing and answers `409` with a fresh preview.

`filesLeft` counts files it couldn't remove from the disk, each named in the log by its
uuid. Nothing in HomeHoard can reach them any more, and the full backup leaves them out,
but someone with the disk still can: delete them by hand.

Afterwards the vault has no passphrase and no contents; set a new phrase and
start again.

**Why it deletes rather than just re-keying.** If a reset simply set a new
passphrase and kept the items, then any household owner could re-key their way
into reading them — and the vault would protect nothing from exactly the people
most likely to look. The reset gives you back the vault, never its contents.

**Why the preview won't name them.** Every other destructive action in HomeHoard
names precisely what it is about to remove. This one reports a number, because
listing the names would hand the contents to someone who has just demonstrated
they can't open the vault.

Owner-only, rate-limited, and two-step: only `{"confirm": true}` with the preview's
`willDestroy`, sent as JSON, acts.

### What this does and does not protect

This is access control **inside the app**, not encryption:

- Hidden rows sit in the database in **plaintext**. Anyone with the database
  file or a filesystem backup, such as `scripts/backup.py` on the host or Home
  Assistant's own backups, can read them regardless of lock state, and for a while
  after a reset too: SQLite leaves deleted text in the file until it reuses the space.
- **Database → Download full backup** and **Migrate to PostgreSQL** copy hidden rows
  too, so while you have hidden items they refuse a session whose vault is locked:
  unlock first. If you forgot the passphrase, the reset above deletes the hidden items
  and both work again. An API key can't use either, whatever its scope or access.
- Those two copy the whole instance, so only the owner of its first household can use
  them: on a standalone install, whoever registered first. With several households, that
  owner's copy includes the others' hidden items too, because their vaults can't be
  allowed to stop it: anyone who registered could otherwise switch off the backup.
- If you unlock through the chat assistant, say "unhide my items" and type the phrase
  when it asks: that goes straight to the vault, never to the LLM provider or the
  history. A phrase written into the request itself does reach your provider, as any
  message does, though it isn't kept: the history reads `[vault passphrase]` instead. A
  phrase the assistant was never asked to use can't be told from any other words, and
  stays. Unlock from the UI if that matters to you.
- A chat turn is withheld while locked if a tool returned a hidden item to it, or it
  ran with the vault open, or tried a passphrase, along with the later turns of that
  chat from before the item was hidden. What you type into a chat while locked stays
  readable to the whole household, a hidden item's name included: withholding it would
  tell anyone typing guesses that they had got one right.
- Older chats, from before HomeHoard recorded any of that, read as a placeholder whole
  while anything is hidden, until you unlock. After a reset they
  read as written again, unless a tool had returned the item by the name it has now: one
  looked up under an older name can't be tied to it, and stays readable.
- A locked session still sees that things are hidden: how many, and when one last
  changed, from the status count and the app's change cursor. Asset ids also skip the
  numbers hidden items hold.
- Anyone can delete a place or label a hidden item is on, as they can't be told it is
  there. The item stays, without that label or place; a place it was in is noted in its
  notes.
- A CSV export while locked omits hidden items. Unlock first if you want a complete
  copy: it marks them, in an `HB.hidden` column, so importing it keeps them hidden.

It stops someone browsing the app, searching, or asking the assistant. It does
not stop someone with access to the machine.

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

Clone the repository:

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

Frontend (hot-reload dev server, proxies /api to :7745):

```bash
cd frontend
npm install
npm run dev             # http://localhost:5173
```

## Production / Docker

```bash
docker compose up --build
# → http://localhost:7745  (frontend + API from one container)
```

The image builds the Vue app and serves it from Flask, so a single container
runs the whole stack.



## Configuration (environment variables)

| Variable | Default | Description |
|---|---|---|
| `HBOX_DATA_DIR` | `./data` | SQLite DB + attachments location |
| `HBOX_DATABASE_URL` | _(sqlite in DATA_DIR)_ | External database. Blank = built-in SQLite. Postgres: `postgresql+psycopg://user:pass@host:5432/db` (`postgres://`/`postgresql://` are accepted and normalized). Schema is created + migrated automatically (Alembic). See `docker-compose.yml` for an opt-in Postgres service. |
| `HBOX_MIGRATE_FROM_SQLITE` | `false` | One-shot: with `HBOX_DATABASE_URL` set to an **empty** Postgres, set `true` and restart once to copy existing SQLite data into it. No-op once the target has data; SQLite source is never modified. Or use **Tools → Migrate to PostgreSQL** in the UI. |
| `HBOX_OLLAMA_SEARCH_KEY` | _(none)_ | An [Ollama](https://ollama.com) API key enabling **AI item descriptions**: look an item up online and store a short searchable description (✨ Describe on an item, or Tools → describe all). Blank = feature off. |
| `HBOX_OLLAMA_URL` | `http://localhost:11434` | Ollama server used to phrase the description from search results (any local Ollama). Optional — falls back to a raw snippet if unreachable. |
| `HBOX_OLLAMA_MODEL` | `llama3.1` | Model for that phrasing step. |
| `HBOX_SECRET_KEY` | `change-me-in-production` | JWT signing key (use ≥ 32 chars) |
| `HBOX_DISABLE_AUTH` | `false` | Skip auth; bind all requests to a default local user/group |
| `HBOX_ALLOW_REGISTRATION` | `true` | Allow public self-registration |
| `HBOX_JWT_HOURS` | `168` | Token lifetime |
| `HBOX_MAX_UPLOAD_MB` | `50` | Max attachment upload size |
| `HBOX_PORT` | `7745` | App (API + UI) port |
| `HBOX_FRONTEND_DIST` | `../frontend/dist` | Built SPA directory |
| `HBOX_MCP_ENABLED` | `true` | Run the MCP server (in-container) |
| `HBOX_MCP_PORT` | `7766` | MCP SSE port |
| `HBOX_MCP_API` | `http://127.0.0.1:7745/api/v1` | API base the MCP server calls |
| `HBOX_MCP_API_TOKEN` | _(none)_ | Bearer token for the MCP server's API calls (only if app auth is on) |

Home Assistant add-on options: `disable_auth`, `allow_registration`, `enable_mcp`,
`mcp_expose_external`, `mcp_require_key`, `ollama_search_key`, `barcode_lookup`,
`barcode_db_key`, `public_url`, `database_url`, `migrate_from_sqlite`,
`use_shared_postgres`, `postgres_provision_token`, `mcp_debug_tools`, `log_level`
— see [`homehoard/DOCS.md`](homehoard/DOCS.md#options) for what each does.

## API

JSON REST API under `/api/v1`, mirroring homebox's routes — e.g.
`/items`, `/items/{id}` (GET/PUT/PATCH/DELETE), `/items/import`,
`/items/export`, `/locations`, `/locations/tree`, `/labels`, `/groups/statistics`,
`/users/login`, `/users/self`, `/notifiers`, `/actions/*`, `/qrcode`, `/status`.

Photo thumbnails: uploading a `photo` attachment writes a JPEG thumbnail
(max 400px long edge) beside the original; `GET /documents/{id}?thumb=1`
serves it, falling back to the original when none exists (pre-existing
photos, non-image files, photos in any format but JPEG, PNG, WebP or GIF —
the only ones decoded). Item and bin cards request `?thumb=1`.
`POST /actions/generate-thumbnails` backfills thumbnails for photos uploaded
before this pipeline existed — idempotent, returns `{generated, skipped}`.

Vault (hidden items):

| Method | Path | Description |
|---|---|---|
| GET | `/vault/status` | `{configured, locked, hiddenCount}` — a count, never contents |
| POST | `/vault/passphrase` | Set (`{phrase}`) or change (`+ {currentPhrase}`, which closes every open unlock and counts against the unlock limit); owner-only |
| POST | `/vault/unlock` | `{phrase}` → unlocks **this session** (see [Using it](#using-it)); 403 wrong, 409 if none set |
| POST | `/vault/lock` | Re-hide immediately |
| POST | `/vault/reset` | Preview; with `{"confirm": true, "willDestroy": <the preview's count>}`, exactly that and as JSON, **deletes every hidden item** and clears the passphrase (a 409 if the count changed). A signed-in owner only: API keys get a 403 |

An item is hidden with `PATCH /items/{id} {"hidden": true}`, and
`GET /items?onlyHidden=true` lists the vault once unlocked (while locked it lists
nothing, like everything else).

Bin & QR extensions:

| Method | Path | Description |
|---|---|---|
| GET/POST | `/bins` | List / create bins (`?location=<id>` filter) |
| GET/PUT/DELETE | `/bins/{id}` | Bin detail / update / delete (items kept) |
| PUT/DELETE | `/bins/{id}/items/{itemId}` | Add / remove an item to/from a bin |
| GET/POST | `/qr-tags` | List (`?kind=&targetId=`) / create a QR tag |
| GET/DELETE | `/qr-tags/{id}` | Get / delete a QR tag |
| GET | `/qr-tags/{id}/image` | PNG of the QR code |
| GET | `/qr-tags/resolve/{token}` | Resolve a scanned token to its target |

`POST /qr-tags` body: `{ "kind": "item"｜"bin"｜"location", "targetId": "<id>", "description": "optional" }`.

Search, scan, check in/out & Home Assistant:

| Method | Path | Description |
|---|---|---|
| GET | `/search?q=` | Find items, bins, and locations with a location path (`?types=item,bin,location`) |
| GET | `/barcode/{code}` | Inventory-only lookup — registered code → record (+ bin/location contents), else `not_found` |
| POST | `/items/{id}/checkout` | Check an item out (`{ person?, due?, notes? }`) |
| PATCH | `/items/{id}/checkout` | Update an active checkout's details (`{ person?, due?, notes? }`) |
| POST | `/items/{id}/checkin` | Check an item back in |
| GET | `/items/{id}/checkout` | Current status + check in/out history |
| GET | `/checkouts` | Everything currently checked out (with `overdue` flags) |
| GET | `/bins/{id}/attachments` … | Bin photos/attachments (mirrors item attachments) |
| GET | `/ha/summary` | Totals + attention counts (warranties expiring, maintenance overdue, checked out) |
| GET | `/ha/calendar?start=&end=` | Warranty-expiry + scheduled-maintenance events |

What changed since your last visit — `GET /changes`:

| Method | Path | Description |
|---|---|---|
| GET | `/changes?since=<ISO8601>` | Per-visit **what-changed** delta for the Dashboard's since-visit strip |

Without `?since`, `GET /changes` answers with the cheap live-sync **cursor** (the latest
`updated_at` across items, bins, locations, labels, holds and maintenance) so the SPA can decide
whether its open views need a refresh. With `?since=<ISO8601>` it answers with the delta instead.

```json
{
  "since": "2026-11-27T09:12:34+00:00",
  "newItems": 2,
  "checkoutsReturned": 1,
  "warrantiesExpiring7": 0,
  "maintenanceCompleted": 0
}
```

- `since` — the normalized UTC instant the delta starts from (echoed back).
- `newItems` — items created in the caller's **current group** since `since`.
- `checkoutsReturned` — check-ins (checkout entries with `action: "in"`) recorded since `since`.
- `warrantiesExpiring7` — warranties **expiring within 7 days** of the household's local today
  (`[today, today + 7]`).
- `maintenanceCompleted` — maintenance entries completed since `since`.

Behaviour and guarantees:

- `since` is **required** for this shape; an unparseable or empty value returns
  `400 {"error": "since must be an ISO-8601 timestamp"}`.
- Counters are scoped to the caller's **current group** and to **vault-visible** items only — a
  locked vault hides hidden items from every counter.
- The endpoint is **read-only** and persists nothing: the caller stores the returned `since` as its
  last-visit watermark after acting on the counts.

An **MCP server** (SSE on `:7766`) exposes these as tools for Home Assistant —
see [MCP server](#mcp-server-for-assist--llms) above.

## Tests & CI

```bash
cd backend
pip install -r requirements.txt pytest
pytest
```

GitHub Actions (`.github/workflows/ci.yml`) on every push to `main`: runs the
backend test suite + frontend build, **auto-bumps the patch version** (keeping
`homehoard/config.yaml` and the integration manifest in lockstep), then builds
the image **natively per arch** — amd64 on `ubuntu-latest`, **arm64 (Raspberry
Pi 5) on `ubuntu-24.04-arm`** — and merges them into a single multi-arch
manifest published to GHCR (`ghcr.io/amantux/homehoard:<version>` and `:latest`).

### Running on a Raspberry Pi 5

```bash
docker run -d --name homehoard -p 7745:7745 \
  -e HBOX_DISABLE_AUTH=false \
  -e HBOX_SECRET_KEY="$(openssl rand -hex 32)" \
  -v homehoard-data:/data \
  ghcr.io/amantux/homehoard:latest
```

## License

HomeHoard is a personal rewrite of homebox and, like homebox, is distributed
under the **GNU Affero General Public License v3.0** (see [`LICENSE`](LICENSE)).
