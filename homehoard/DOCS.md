# HomeHoard

Home inventory & organization — a personal rewrite of
[homebox](https://github.com/hay-kot/homebox) with first-class Home Assistant
support, QR codes / barcodes, moving-box "bins", check in/out, and an **MCP
server** so Assist can answer *"where is my drill?"*.

![HomeHoard + Home Assistant MCP](https://raw.githubusercontent.com/Amantux/homehoard/main/docs/screenshots/mcp.png)

## Installation

1. Add this repository to the add-on store (or install directly if you found it
   via the HomeHoard repository).
2. Install **HomeHoard** and **Start** it.
3. Open it from the sidebar (Ingress) — no separate login needed.

![Dashboard](https://raw.githubusercontent.com/Amantux/homehoard/main/docs/screenshots/dashboard.png)

## Options

| Option | Default | Description |
|---|---|---|
| `disable_auth` | `true` | Skip in-app auth (Ingress already authenticates you). Set `false` for username/password login. |
| `allow_registration` | `false` | Allow creating new accounts (only relevant when auth is enabled). |
| `enable_mcp` | `true` | Run the MCP server (SSE on port `7766`) for the Home Assistant MCP Client. |
| `mcp_expose_external` | `false` | Allow the MCP server to be reached from **outside** HA. Requires a minted MCP or Full API key (the server refuses to start without one; an MCP-scoped key is recommended) and mapping port `7766` in the Network tab. See "Reaching the MCP server from outside Home Assistant". |
| `ollama_search_key` | `""` | Optional [Ollama](https://ollama.com) API key to look items up online and generate a short searchable description. Blank = off. |
| `barcode_lookup` | `false` | Identify an unknown scanned product barcode (UPC/EAN) online — product DB → Open Food Facts → Ollama web-search — to prefill a new item's name/brand. Off = scans still resolve your own QR tags and items, just no online product lookup. |
| `barcode_db_key` | `""` | Optional API key for the product-barcode DB. The default lookup endpoint is keyless — set this only if you've pointed the lookup at a keyed provider. |
| `database_url` | `""` | Optional external Postgres, e.g. `postgresql+psycopg://user:pass@host:5432/homehoard`. Blank = built-in SQLite (or the shared add-on below). Switching without `migrate_from_sqlite` serves an **empty** database. |
| `migrate_from_sqlite` | `false` | One-shot copy of your built-in SQLite data into the (empty) Postgres when you move to `database_url` or `use_shared_postgres`. Turn it on and restart once; leaving it on is harmless (no-op once the target has data). Without it, switching to Postgres serves an **empty** database. |
| `use_shared_postgres` | `false` | Auto-provision a private database on the **Shared PostgreSQL** add-on (must be installed). Ignored if `database_url` is set. Have existing SQLite data? Also enable `migrate_from_sqlite`. |
| `postgres_provision_token` | `""` | Provisioning token for the Shared PostgreSQL add-on. Leave blank to auto-obtain it (recommended); set it only if auto-discovery can't reach the add-on's token. |
| `mcp_debug_tools` | `false` | Let an AI client read this add-on's own logs over MCP. Needs an API key with the `debug` scope even inside HA, because logs contain login emails and errors that can include database credentials. Turn it off when you are done. |
| `mcp_require_key` | `false` | Require an MCP or Full API key on **every** MCP request, even from the Home Assistant network. Off keeps today's behaviour. Discovery already hands the HomeHoard integration a key, so it keeps working; other internal MCP clients (e.g. the HA MCP Client) then need a key configured. |
| `log_level` | `INFO` | How much detail goes into the add-on log (`DEBUG`/`INFO`/`WARNING`/`ERROR`). Leave at INFO unless chasing a problem: DEBUG is noisy and can include request paths. The startup line naming the database backend is printed regardless of `log_level`. |

Data (SQLite database + attachments) is stored in the add-on's private `/data`
directory — see "Backup and restore" below.

## Highlights

- **Find where something is** — search items, bins, and locations with the full
  path (e.g. *Drill → Tool Shelf · Garage*).
- **Check in / out** — mark items *here* or *out* ("yes it's there, no it's
  not"), note who has them and a due date.
- **QR codes & product barcodes** — print HomeHoard QR labels or register your
  existing QR/UPC/EAN codes. Scanning (1D UPC/EAN and 2D QR/DataMatrix) resolves
  your own tags and items offline; with `barcode_lookup` on, an unknown product
  code is identified online to prefill a new item.
- **Bins** with photos; items inherit and follow their bin's location.
- **Vault** — hide items behind a passphrase; they vanish from every list,
  search, total and notification until you unlock. See below.

![Find where something is](https://raw.githubusercontent.com/Amantux/homehoard/main/docs/screenshots/search.png)

## The vault (hidden items)

Mark an item **hidden** and it disappears from the whole add-on — listings,
search, counts, price totals, exports, QR codes, photos and files, HA sensors,
notifications, chat history and anything the assistant answers — until you
unlock with a passphrase. Home Assistant's sensors and calendar never carry a
hidden item's name, even then: their history outlives an unlock.

- **Set it up:** Items → **🔑 Set vault passphrase** (household owner only).
- **Hide:** select items → **Hide**, or tell the assistant "hide the telescope".
- **Unlock:** click **🔒 N hidden**, or say "unhide my items" and give the
  phrase. It stays open until you lock it or 12 hours pass.
  Through Home Assistant it belongs to your HA user: your phone and laptop share
  it, another HA user stays locked until they give the phrase, and signing out of
  Home Assistant doesn't close it. With `disable_auth` on and no Home Assistant
  identity (the app's port reached directly, or any MCP client), there is one
  shared local user, so one unlock opens the vault for everyone reaching it until
  someone locks it or 12 hours pass. Signed in with a password, it is that session
  alone, and signing out of HomeHoard closes it. An API key never inherits an unlock.
  Changing the passphrase closes every open unlock, your own too.

**Forgot the passphrase?** There is no recovery — it is stored only as a hash.
A household owner can click **Reset vault** on the Items page, which **permanently
deletes everything inside it**, with its files, QR codes and AI suggestions, and removes
the passphrase. If you might want those items back, take a Home Assistant backup first:
one made before the reset still has everything. It also overwrites any chat turn where
the assistant looked an item up or was asked to unlock, and the later turns of that chat,
except those run locked after the item was hidden; in older chats, every later turn. The
button shows a count and asks first.
It deletes rather than simply re-keying on purpose: if an owner could re-key
their way in, the passphrase would protect nothing from the people most likely
to look.

**What it is not:** encryption. Hidden rows are plaintext in the database, so
anyone with the database file or a Home Assistant backup can read them whatever the
lock state, and for a while after a reset, until SQLite reuses the space.
**Database → Download full backup** and **Migrate to PostgreSQL** copy them too, so
while you have hidden items they need the vault unlocked; if you forgot the passphrase,
a reset deletes the hidden items and both work again. An API key can't use either, or
reset the vault. If you unlock via chat, type the phrase when the assistant asks: that
goes straight to the vault. A phrase written into your request reaches your configured
LLM provider, though the history doesn't keep it — unlock from the UI if that matters.
What you type into a chat while locked stays readable to the whole household, a hidden
item's name included: withholding it would confirm a guess. Older chats can't be checked,
so while anything is hidden they read as a placeholder, until you unlock.
After a reset they read as written again, even one that looked an item up under a name it
has since lost, as nothing ties that to the item. Anyone can delete a place or label a
hidden item is on,
since they can't be told it is there: the item stays, and a place it was in is noted in
its notes.

## AI features

Wire up any LLM or local SLM once in **Tools → AI provider**, then it powers
everything below. Choose **Ollama** (self-hosted), **Ollama Cloud** (ollama.com —
paste your API key, then *List models* to pick one), **OpenAI-compatible** — point
the base URL at a local model server such as LM Studio, vLLM, llama.cpp, or Ollama's
`/v1` — or **Anthropic Claude**. Everything runs against *your* provider; nothing is
sent anywhere else.

- **Assistant (chat)** — ask where things are, what's in a location, or to tag an
  item. It answers by looking up your own inventory.
- **AI descriptions** — *Tools → AI descriptions* looks items up online and stores a
  short searchable description, so search finds them by what they actually are. Runs
  in the background with a progress bar (needs an ollama.com web-search key).
- **AI organize** — *Tools → AI organize*:
  - **Auto-categorize** proposes a label per unlabeled item. Confident matches to an
    existing label apply automatically; anything less certain waits for you.
  - **Propose groupings** suggests named collections ("Camping gear", "Kids winter
    clothes").
  - Review pending suggestions in **Review** (accept/reject). Your choices are fed
    back as examples, so later runs match your preferences. Optionally add a *note*
    or pick a specific *model* per run.

Provider config is instance-wide and editable only by the founding household's owner
(on a standalone install, whoever registered first).

## Actionable notifications

Set **public_url** (Configuration tab) to the URL you open HomeHoard at, and
every notification digest gains tap-through links straight to the Restock,
Checked-out and Maintenance pages.

### One-tap buttons: the daily digest blueprint

Import the **HomeHoard daily digest** blueprint and, on any day something is
running low or maintenance is overdue, your phone gets one notification listing
it, with buttons to deal with it right there. Quiet days send nothing.

You need the **HomeHoard integration** (below) and the **Home Assistant Companion
app** on the phone: the buttons only exist in the Companion app.

1. Import it: [![Import the HomeHoard daily digest blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2FAmantux%2Fhomehoard%2Fmain%2Fblueprints%2Fautomation%2Fhomehoard%2Fhomehoard_daily_digest.yaml)

   Or go to **Settings → Automations & scenes → Blueprints → Import blueprint**
   and paste:
   `https://raw.githubusercontent.com/Amantux/homehoard/main/blueprints/automation/homehoard/homehoard_daily_digest.yaml`
2. Open the blueprint and **create an automation** from it. Pick a **time** and
   your **notifier**: the phone's notify action, such as `mobile_app_my_phone`
   (under **Developer Tools → Actions**, search for `notify.mobile_app`). A notify
   group of Companion apps works too.

What the buttons do:

- **Bought 11 AA batteries** adds 11, the amount the message suggested (*"AA
  batteries (buy 11)"*), to that item's stock. As long as the item is still low,
  it adds that amount even if the count has changed since the notification went
  out, because that is what you were told to buy. An item kept in several places is
  listed but gets no button:
  HomeHoard can't tell which place the purchase went to, so update it in the app.
- **Done: Furnace - Filter change** marks that overdue maintenance done today. A
  recurring task schedules its next occurrence, as it does in the app.

Android shows at most 3 buttons, so the digest offers the lowest-stock items
first, keeping one button for overdue maintenance when there is both. The message
counts everything and names up to 10 of each, and whatever is left comes up in the
next digest. Two rows nothing tells apart (same name and amount, or the same job on
same-named items) are listed without a button, so that a tap can't land on the
wrong one.

A tap that can't act changes nothing and says why in the Home Assistant log
(**Settings → System → Logs**): for example, the item is no longer low, the
maintenance was already marked done in the app or on another phone, or HomeHoard
was unreachable. A tap that worked can't be undone from the phone: if it was a
mistake, correct the count or the entry in the app.

A new digest replaces the previous one on the phone, so old buttons don't pile up.
On a day with nothing to report nothing replaces it, so on Android it goes away by
itself after 24 hours.

Vault-hidden items never appear in the digest, whether the vault is locked or not,
and neither do items you have sold or archived. If HomeHoard can't be reached at
the time you picked, no digest goes out that day.

The digest finds its two sensors by how their entity ids end
(`_restock_needed` and `_maintenance_overdue`), so renaming the device is fine. If
you change those endings by hand it finds nothing to report. With more than one
HomeHoard connected, it reports on the first one set up, and the buttons act on
that same one. Reloading a HomeHoard can change which one that is.

### Building your own notification

Any notification from the Companion app can carry these action identifiers, with
the integration installed:

| Action | What a tap does |
|---|---|
| `hoard:restock:<item id>:<quantity>` | Adds that many to an item that is low |
| `hoard:maintenance_done:<item id>:<entry id>` | Marks a maintenance entry done today |
| `hoard:checkout:<name or item id>` | Checks an item out |
| `hoard:checkin:<name or item id>` | Checks an item back in |

Ids and suggested quantities come from the attributes of
`sensor.homehoard_restock_needed` (`items`, with `oneTap` false on an item kept in
several places, which refuses this action) and
`sensor.homehoard_maintenance_overdue` (`entries`). The quantity is a plain number
with up to 3 decimal places: put the one your message shows in the action, since
the suggestion can have changed by the time of the tap. A name is resolved exactly
as it is for voice: if it could mean more than one item, nothing happens and the
log says so.

A button can also open a page. Example: a daily digest with a "Show restock list"
action:

```yaml
automation:
  - alias: HomeHoard daily digest
    trigger: [{ platform: time, at: "08:00:00" }]
    action:
      - service: rest_command.homehoard_dispatch     # POST /api/v1/notifiers/dispatch
      - service: notify.mobile_app_your_phone
        data:
          message: "HomeHoard has updates"
          data:
            actions:
              - action: URI
                title: "Show restock list"
                uri: "/api/hassio_ingress/YOUR_TOKEN/#/restock"
```

## Home Assistant integration

Install the **HomeHoard** HACS integration for one **HomeHoard** device with:

- **Sensors** — total items, total value, insured value, locations, bins,
  labels, warranties-expiring (30d), maintenance-overdue, **checked-out**, and
  **restock-needed** (with the low items as an attribute).
- **Binary sensor** — Online.
- **Calendar** — warranty expirations + scheduled maintenance.
- **To-do list** — the restock (shopping) list as a native HA to-do list
  (*"AA batteries — buy 11"*), same suggestions as the app's Restock page.
  Checking an item off means "I bought it" and only hides it from the list —
  it never silently changes inventory. Record the purchase in HomeHoard (the
  **Bought** button on the Restock page does it in one tap) and the item leaves
  the restock feed for real; if you don't, it reappears on a later refresh while
  the inventory still says it's low.
- **Voice & chat** — ask *"where is my drill?"*, *"check out the drill"*. The
  easiest way is the **MCP server** below with an LLM Assist pipeline (no setup).
  A no-LLM option (plain Assist sentences) also ships in **English, German,
  Spanish, French and Dutch** — it needs a one-time copy of the sentence file
  for your Assist language:
  1. Find `custom_components/homehoard/custom_sentences/<lang>/homehoard.yaml`
     in your HA config (HACS put it there; `<lang>` is `en`, `de`, `es`, `fr`
     or `nl`).
  2. Copy it to `<your HA config>/custom_sentences/<lang>/homehoard.yaml`.
  3. Restart Home Assistant, then say *"where is my …"*, *"check out the …"* or
     *"what's in the …"* (each language uses natural equivalents).
- **Service** — `homehoard.locate` for notifications / messaging (Telegram, …).

When this add-on is running, Home Assistant offers the integration automatically
via discovery ("New device found"). The add-on runs auth-disabled behind Ingress,
so it connects with no token. (Connecting a *standalone* HomeHoard with auth on?
Generate an **API token** in HomeHoard → **Home Assistant** and paste it into the
integration — see the README.)

## MCP server — the easy voice & chat path (Assist / LLMs)

This add-on also runs an **MCP server** (SSE on port **7766**, `/sse`) exposing
inventory tools to Home Assistant's **MCP Client**. The port is **not published to
your host/LAN** — it's reachable only on Home Assistant's internal network, so
HomeHoard stays entirely inside the HA boundary (UI/API via Ingress, MCP
internal-only). With an **LLM-powered** Assist conversation agent this is the
simplest way to talk to your inventory — full natural language, no sentence files.
On Home Assistant 2026.11 or newer, confirm the _Model Context Protocol_ entry it
discovers in **Settings → Devices & Services**. On older versions, add it in
**Settings → Devices & Services → Add Integration → Model Context Protocol** using the add-on's internal container hostname (shown on the add-on's
info page):

```
http://<slug>-homehoard:7766/sse
```

Assist can then *find items, list checkouts, check things in/out, edit, and move*
by voice or chat. Disable with the `enable_mcp` option.

<!-- mcp-tools:start -->
<!-- Generated by tools/gen_mcp_docs.py from the tool registry. Do not edit. -->
**26 tools** in six families:

- **Find** — `where_is`, `search_inventory`, `get_item`, `get_bin_contents`, `get_location_contents`
- **Place & stock** — `suggest_placement`, `move_item`, `add_item_placement`, `whats_running_low`
- **Checkouts** — `list_checkouts`, `check_out_item`, `check_in_item`, `set_checkout_details`
- **Reports & upkeep** — `inventory_statistics`, `inventory_value`, `warranties_expiring`, `maintenance_due`, `items_expiring`
- **Vault** — `hide_item`, `unhide_items`, `lock_items`, `list_hidden`
- **Housekeeping** — `update_item`, `describe_item`, `merge_duplicate_items`, `undo_merge`

For what each tool does and which tools a read-only key can call, see the [MCP tool reference](https://github.com/Amantux/homehoard/blob/main/docs/mcp-tools.md).
<!-- mcp-tools:end -->

Adding and deleting items is deliberately not offered over MCP; do that in the
app. A name that could mean several things is never guessed: the tool changes
nothing and asks which one you meant.

**If MCP stops answering:** the add-on restarts a crashed MCP server up to 5 times
(waiting 1, 2, 4, 8, then 16 s), logging `MCP server exited (status N), restart
k/5`. After that it logs `MCP server gave up after 5 restarts` and stops trying —
the web app and REST API keep running; the lines above it in the log say why it
crashed, and restarting the add-on starts it fresh. `GET /api/v1/ready` reports
`checks.mcp` as `ok`, `down` or `disabled`; a `down` MCP does **not** make the
add-on unhealthy, so Home Assistant won't restart the whole add-on for it.

### Reaching the MCP server from OUTSIDE Home Assistant

By default the MCP server is internal-only and **unauthenticated** (safe because it
isn't reachable from your host/LAN). To connect an external MCP client (e.g. Claude
Desktop, another agent) you must turn on authentication **and** publish the port —
both, in this order:

1. **Mint an MCP key.** In HomeHoard → **Home Assistant → API tokens**, generate a
   token with **Scope = MCP only**. Copy it (shown once). MCP keys are rejected by
   the REST API, so they only grant MCP access, and you can revoke one client without
   touching the others. Set **Access = Read only** to give a client that can query
   inventory but cannot move/check-out/edit anything (read-only keys are also limited
   to GET on the REST API); leave it **Read & write** for a full client. Read-only
   only restricts a client while keys are required (`mcp_expose_external` or
   `mcp_require_key` on): on an open endpoint the same client can simply drop the
   key and be treated as read & write.
2. **Turn on `mcp_expose_external`** in the add-on **Configuration**. With this on,
   every MCP request must carry a valid MCP (or Full) key, and the MCP server
   **refuses to start** until at least one MCP or Full key exists — so it can never
   come up open. An MCP-scoped key is recommended (it can't touch the REST API).
   Restart the add-on after minting the key.
3. **Publish the port.** In the add-on's **Network** tab, map container port `7766`
   to a host port. Point your client at `http://<your-ha-host>:<mapped-port>/sse`
   with header `Authorization: Bearer <your MCP key>`.

⚠️ Anything reachable over MCP includes **mutating** tools (move/check-in/out/edit).
The bearer key is the only control — put it behind TLS (a reverse proxy) if you
expose it beyond your LAN, and revoke the key in the token list if it leaks.

## Backup and restore

Everything HomeHoard keeps lives in the add-on's `/data` directory: the SQLite
database, uploaded photos and documents, and the add-on's own key files
(`.secret_key`, which signs logins, and `.integration_token`, which the HA
integration uses). A normal Home Assistant backup includes all of it.

- **HA backups are consistent, and HomeHoard keeps running.** The backup
  always includes the live database files. If the add-on is running, it also
  writes a consistent copy of the SQLite database to
  `/data/backups/ha-backup.db` just before the backup (using SQLite's own
  online-backup mechanism, so writes in progress can't tear it), and deletes
  the copy again afterwards. If the copy can't be written, Home Assistant
  reports the HomeHoard part of the backup as failed. If the add-on is stopped,
  Home Assistant runs no hooks and the backup holds the live files only, which
  are consistent because nothing is writing to them.
- **Pre-upgrade copies.** Before an update changes the database layout, the
  add-on saves a copy of the SQLite database to
  `/data/backups/pre-upgrade-<revision>-<time>.db` and keeps the newest two. If
  that copy can't be written, the update refuses to migrate rather than risk
  your data. These copies are for a manual rollback; restoring an HA backup is
  the normal path.
- **Restoring.** Stop the HomeHoard add-on, then restore the HA backup (or just
  the HomeHoard add-on from it) under **Settings → System → Backups**, and
  start the add-on again. On start, if the backup holds the consistent copy,
  the add-on puts it in place as `/data/homehoard.db` in preference to the live
  files that travelled with it. It also uses the copy if the existing database
  is missing or fails SQLite's integrity check; the damaged file is kept beside
  it as `homehoard.db.corrupt-<time>` (and left out of later backups). The
  add-on log names the copy's time.
- **While a backup runs, edits are paused.** From the moment the consistent
  copy is taken until Home Assistant has finished archiving the add-on, saves
  are refused with "A Home Assistant backup is in progress. Try again in a
  moment." (HTTP 503). Reads keep working. This guarantees nothing changes
  between the copy and the archive, so a restore never has to guess which file
  is newer. If a backup is interrupted, the pause clears on the next add-on
  start, or by itself after two hours.
- **Restoring by hand** (e.g. from a downloaded backup): stop the add-on, copy
  `data/backups/ha-backup.db` from the backup archive to `/data/homehoard.db`,
  delete any `/data/homehoard.db-wal` and `/data/homehoard.db-shm`, and start
  the add-on.
- **Restore the whole `/data`, not just the database.** The signing key travels
  with the backup. Putting only the database file onto a fresh install gives it
  a newly generated key, which signs everyone out; they log in again with their
  usual passwords. API keys keep working (they are stored as hashes). Hidden
  (vault) items and the vault passphrase live in the database, so they come
  along either way. The vault is not encryption, so a backup holds hidden
  items in plain text. Store backups somewhere safe.
- **External Postgres is not included.** With `database_url` or
  `use_shared_postgres`, your inventory lives in that Postgres server. Back it
  up there. The HA backup still covers attachments and the key files.
- **On-demand copy.** As the household's owner, open **Database → Download full backup** for a
  ZIP with a consistent database snapshot plus every attachment's file (built-in SQLite
  only). It needs a person signed in (API keys are refused) and, if you have hidden
  items, the vault unlocked, since the copy includes them. For a standalone
  Docker install, `scripts/backup.py` in the repository does the same from the
  command line
  (`python scripts/backup.py --data-dir /data --out <dir>`).

## Security notes

Deliberate trade-offs, so you can decide whether they fit your setup:

- **Registration.** The add-on ships with `allow_registration: false`. A
  standalone Docker install leaves registration open by default so the first
  person can create the first account; close it (`HBOX_ALLOW_REGISTRATION=false`)
  once your household has signed up. Whoever registers first owns the install:
  only they can download the full backup, run the Postgres migration, or change the
  AI and chat settings, because those reach every household. That copy includes other
  households' hidden items. Registering with an email that already exists answers
  "already registered", which reveals that the email has an account.
- **Add-on privileges.** The add-on holds the Supervisor `manager` role
  (`hassio_role: manager`). That is needed only by `use_shared_postgres`, which
  lists your add-ons to find the Shared PostgreSQL add-on; with it off (the
  default) the app never lists add-ons. The add-on does not mount `/share`; all
  data lives in its private `/data` volume.
- **Sessions.** Signing in issues a token that stays valid for 72 hours
  (`HBOX_JWT_HOURS`, standalone only) and is kept in the browser's local
  storage. Logging out closes your vault unlocks but cannot revoke the token
  itself; it simply stops being used once the browser discards it. On a shared
  machine, log out and clear the site's data.
- **MCP on the Home Assistant network.** With `enable_mcp` on, the MCP server
  accepts requests from the HA network without a key unless `mcp_require_key`
  is on. Anything that can reach port `7766` inside that network can use it,
  and a read-only key means nothing there (drop the key and the call is
  read & write). If port `7766` is published in the **Network** tab while
  `mcp_expose_external` and `mcp_require_key` are off, the MCP server refuses
  to start rather than open itself to your LAN.
  With `disable_auth` on, every MCP client acts as the one shared local user, so
  one client's vault unlock opens the vault for the others until someone locks it
  or 12 hours pass.
- **MCP browser origins.** A request carrying an `Origin` header (that is, from
  a web page) is accepted only when both the Origin and the `Host` header are
  loopback, `homeassistant.local`, `*.local.hass.io`, or the host of your
  configured public URL; anything else gets 403. Clients without an `Origin`
  (Home Assistant, scripts) are unaffected.
- **Rate limits.** Each Home Assistant user behind Ingress has their own, as each
  sign-in and API key does, so one person can't use up the others'. With
  `disable_auth` on and no Home Assistant identity, everyone reaching the app's port
  directly is one user and shares them. Vault passphrase guesses also count for the
  household as a whole, up to twice what one person may try (20 a minute, 120 an hour),
  so new accounts bring no fresh guesses. One person can't use that up, but two or more
  together can, and then nobody can unlock for up to an hour.
- **Hardened install.** Set `disable_auth: false` if you are not using Ingress
  only, `allow_registration: false`, `mcp_require_key: true` (give other MCP
  clients a key), leave `mcp_expose_external` and `mcp_debug_tools` off, use a
  short `HBOX_JWT_HOURS` if you run standalone, and keep the vault locked when
  you are not using it.

## Time zone

At startup the add-on asks the Supervisor for Home Assistant's time zone
(Settings > System > General) and uses it as the container's local time, so
the add-on log shows your local time. The zone is remembered in `/data`, so a
restart while the Supervisor is unreachable keeps it; if it cannot be found at
all, the add-on uses UTC and says so in the log. Outside Home Assistant, set
`HBOX_TZ` (or `TZ`) to an IANA name such as `Europe/Brussels`; an unknown name
is reported at startup and UTC is used.

Stored timestamps are always UTC, and item dates (purchase, warranty, sold)
are calendar dates that are never shifted by the time zone. Overdue and
expiring-soon checks (checkouts, warranties, maintenance) use your zone's
calendar day, so for notifications and the HA sensors "today" rolls over at
your local midnight.
