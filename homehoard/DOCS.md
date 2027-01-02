# HomeHoard

HomeHoard is a home inventory app, a personal rewrite of
[homebox](https://github.com/hay-kot/homebox). It has Home Assistant support, QR codes
and barcodes, bins for moving and storage, check in and check out, and an **MCP server**
so that Assist can answer *"where is my drill?"*.

![HomeHoard + Home Assistant MCP](https://raw.githubusercontent.com/Amantux/homehoard/main/docs/screenshots/mcp.png)

**Help:** [guide](https://github.com/Amantux/homehoard/blob/main/docs/wiki/Home.md) ·
[troubleshooting](https://github.com/Amantux/homehoard/blob/main/docs/wiki/Troubleshooting.md) ·
[ask a question or report a bug](https://github.com/Amantux/homehoard/blob/main/.github/SUPPORT.md)

## Installation

Home Assistant 2026.2 and newer call add-ons **apps**. It is the same thing.

1. Add this repository to the app store (**Settings → Apps → Install app → ⋮ → Repositories**).
2. Install **HomeHoard**, then select **Start**.
3. Open HomeHoard from the sidebar (Ingress). You do not need a separate sign-in.

![Dashboard](https://raw.githubusercontent.com/Amantux/homehoard/main/docs/screenshots/dashboard.png)

## Options

| Option | Default | Description |
|---|---|---|
| `disable_auth` | `true` | Skip the HomeHoard sign-in, because Ingress already identifies you. Set to `false` to sign in with a username and password. If a member forgets the password, an owner resets it on the **Household** page. An owner can always open HomeHoard from the Home Assistant sidebar. |
| `allow_registration` | `false` | Let people make new accounts. Has an effect only while authentication is on. |
| `enable_mcp` | `true` | Run the MCP server (SSE on port `7766`) for the Home Assistant MCP Client. |
| `mcp_expose_external` | `false` | Let clients **outside** Home Assistant use the MCP server. You must first make an MCP or Full API key (MCP is recommended), or the server does not start. You must also map port `7766` in the Network tab. See "Reaching the MCP server from OUTSIDE Home Assistant". |
| `mcp_require_key` | `false` | Require an MCP or Full API key on **every** MCP request, also from the Home Assistant network. Discovery gives the HomeHoard integration a key, so it continues to work. Other internal MCP clients then need a key. |
| `mcp_debug_tools` | `false` | Let an AI client read this add-on's logs over MCP. The client always needs an API key with the `debug` scope. **Logs contain sign-in emails, and errors that can include database credentials.** Turn this off after use. |
| `ollama_search_key` | `""` | [Ollama](https://ollama.com) API key. HomeHoard uses it to look items up online and write a short searchable description. Blank = off. |
| `barcode_lookup` | `false` | Look up an unknown product barcode (UPC/EAN) online to get the name and brand of a new item. HomeHoard tries a product database, then Open Food Facts, then an Ollama web search. While this is off, scans still find your own codes and items. |
| `barcode_db_key` | `""` | API key for the product barcode database. The default database needs no key. Set this only if you use a provider that needs one. |
| `public_url` | `""` | The URL that you open HomeHoard at. Notification digests use it for links. If it is blank, digests have no links. |
| `database_url` | `""` | External Postgres, for example `postgresql+psycopg://user:pass@host:5432/homehoard`. Blank = built-in SQLite, or the shared add-on below. **If you change this without `migrate_from_sqlite`, HomeHoard starts with an empty database.** |
| `migrate_from_sqlite` | `false` | Copy your SQLite data into an **empty** Postgres when you move to `database_url` or `use_shared_postgres`. Turn it on and restart once. You can leave it on: it does nothing after the target has data. |
| `use_shared_postgres` | `false` | Make a private database on the **Shared PostgreSQL** add-on, which you must install first. Ignored if `database_url` is set. If you have SQLite data, also turn on `migrate_from_sqlite`. |
| `postgres_provision_token` | `""` | Provisioning token for the Shared PostgreSQL add-on. Leave it blank to get the token automatically (recommended). Set it only if that does not work. |
| `log_level` | `INFO` | Detail in the add-on log (`DEBUG`/`INFO`/`WARNING`/`ERROR`). Use `DEBUG` only to find a problem: it writes many lines and can include request paths. The log always names the database backend at startup. |
| `proxy_hops` | `0` | Number of your own reverse proxies in front of the add-on (0-10). Leave it at `0` for Ingress and direct access. If it is too high, a client can fake its address and avoid the sign-in limits. If it is too low, all users look like the proxy. |

HomeHoard keeps its data (the SQLite database and attachments) in the add-on's private
`/data` directory. See "Backup and restore" below.

## Highlights

- **Search** — find items, bins and locations with their full path, for example
  *Drill → Tool Shelf · Garage*.
- **Check in / out** — mark an item as here or out, and record who has it and the due date.
- **QR codes and product barcodes** — print HomeHoard QR labels, or register your own
  QR, UPC or EAN codes. A scan finds your own codes without the internet. With
  `barcode_lookup` on, HomeHoard looks up unknown product codes online.
- **Bins** with photos. An item in a bin takes the location of the bin.
- **Stocktake** — open a location or bin and select **Count this location** or **Count
  this bin**. Mark each item found, missing or a different quantity. Review the changes,
  then apply them in one step. Items that you did not count do not change. A missing item
  goes to 0 in that place and is not deleted. Your counts are under **Utilities → Stocktake**.
- **Trash** — a deleted item, bin or location stays in **Utilities → Trash** for 30 days. Select
  **Undo** in the message after a delete, or **Restore** in the Trash.
- **Vault** — hide items behind a passphrase. See below.

![Find where something is](https://raw.githubusercontent.com/Amantux/homehoard/main/docs/screenshots/search.png)

## The vault (hidden items)

While the vault is locked, a **hidden** item does not show anywhere: not in lists, search,
counts, totals, exports, QR codes, photos, files, Home Assistant sensors, notifications,
chat history or assistant answers. Home Assistant sensors, the calendar and notifications
never name a hidden item, even while the vault is unlocked, because their history stays.
A locked vault also does not say if it contains items, or how many.

- **Set it up:** Items → **🔑 Set vault passphrase** (household owner only).
- **Hide:** select items, or open one, → **More actions** → **Hide in vault**, or tell the assistant "hide the telescope".
- **Take out of the vault:** unlock it. Then select items, or open one, → **Remove from the vault**.
- **Unlock:** Items → **🔒 Unlock vault**, or tell the assistant "unhide my items" and enter the
  phrase when it asks.
- **Lock:** select **Lock now** in the banner on each page, or wait 12 hours. A passphrase change also closes all unlocks,
  yours too.

How you open HomeHoard sets who an unlock applies to:

- **Through Home Assistant:** your Home Assistant user, on all your devices. Other users stay
  locked. If you sign out of Home Assistant, the vault does not lock.
- **With `disable_auth` on and no Home Assistant identity** (the app's port opened directly, or
  any MCP client): everyone. These clients share one local user.
- **With a password:** only that session. The vault locks when you sign out of HomeHoard.
- **With an API key:** a key never gets an unlock from another session.

### If you forget the passphrase

You cannot recover the passphrase, because HomeHoard stores only a hash of it. A household
owner can select **Reset vault** on the Items page.

> **Warning: a reset permanently deletes all hidden items**, with their files, QR codes and AI
> suggestions, and removes the passphrase. To keep them, make a Home Assistant backup first.

- The button shows what the reset deletes and asks you to confirm. It cannot tell you how many items
  are hidden, because the vault is locked.
- The reset also overwrites each chat turn where the assistant looked up a hidden item or was
  asked to unlock, and the later turns of that chat. Turns that ran locked after the item was
  hidden stay. In older chats, all later turns go.
- If an owner could only set a new passphrase, any owner could read the hidden items. For this
  reason, a reset deletes them.

### What the vault does not protect

The vault is **not encryption**.

- Hidden items are plain text in the database. Anyone with the database file or a Home Assistant
  backup can read them, locked or not. After a reset, the text stays in the file until SQLite uses
  the space again.
- **Database → Download full backup** and **Move to PostgreSQL** copy hidden items. If
  the vault has a passphrase, unlock it first, also when nothing is hidden. If you forgot the passphrase, a reset lets you use both
  again. An API key cannot use them or reset the vault.
- When the assistant asks for the passphrase, your answer goes directly to the vault. A passphrase
  in your first message goes to your LLM provider, but not into the history. To prevent this, unlock
  in the app.
- What you enter in a chat while the vault is locked stays readable in that chat, even the name of a
  hidden item. To withhold it would confirm a correct guess. Only the person who started a chat can
  open it. Owners can also open old chats with no recorded starter.
- Older chats have no record of what they showed. While the vault is locked, they show a
  placeholder. After a reset they are readable again, and can contain an earlier name of an item.
- Anyone can delete a location, bin or label that a hidden item uses, because HomeHoard cannot tell
  them about the item. The item stays, and its notes record the deleted place.
- A hidden item that you delete goes to the Trash. While the vault is locked, the Trash does not show
  it or count it. A reset deletes it.
- **Database → Download full backup** and **Move to PostgreSQL** do not copy the Trash. A Home
  Assistant backup does.

## AI features

Set up one AI provider in **Tools → AI provider**. All the features below use it.

- **Ollama** — your own Ollama server.
- **Ollama Cloud** — ollama.com. Paste your API key, then select **List models**.
- **OpenAI-compatible** — OpenAI, or a local model server such as LM Studio, vLLM, llama.cpp or
  Ollama's `/v1`. Set the base URL to that server. With OpenAI itself, HomeHoard uses
  `gpt-6-luna` unless you choose another model; with another server, `gpt-4o-mini`, as
  before. OpenAI shuts down `gpt-4o-mini`, `gpt-4o`,
  `gpt-4.1` and `gpt-4.1-mini` on 14 January 2027.

  **Does your own gateway pass requests on to OpenAI?** HomeHoard cannot see that, so it shows no
  warning. A blank model or a saved `gpt-4o-mini` stops working there on 14 January 2027 too.
  Before that date, set the model to one that your gateway offers. If you choose `gpt-6-luna`,
  chat may be refused unless the gateway adds `reasoning_effort: none`, because chat uses
  tools. That last point comes from OpenAI's documentation; we have not tried it.
- **Anthropic Claude**.

HomeHoard sends AI requests only to your provider. Web search for AI descriptions uses ollama.com.

- **Assistant (chat)** — ask where an item is or what is in a location, or tell it to label an item.
  It uses your own inventory to answer.
- **AI descriptions** — *Tools → AI descriptions* looks items up online and stores a short description,
  so that search finds them. It runs in the background and needs an ollama.com web-search key.
- **AI organize** — *Tools → AI organize*:
  - **Auto-categorize** suggests one label for each item without a label. HomeHoard applies a confident
    match to an existing label. All other suggestions wait for you.
  - **Propose groupings** suggests named collections ("Camping gear", "Kids winter clothes").
  - Accept or reject suggestions in **Review**. Later runs use your decisions as examples. For each run,
    you can add a *note* or enter a *model*.

One provider setting applies to all households. Only an owner of the first household can change it (on a
standalone install, the person who registered first).

## Actionable notifications

Set `public_url` in the Configuration tab to the URL that you open HomeHoard at. Each notification digest
then has links to the Restock, Checked-out and Maintenance pages.

### One-tap buttons: the daily digest blueprint

The **HomeHoard daily digest** blueprint sends one notification a day if an item is running low, a checkout
is overdue or maintenance is overdue. If not, it sends nothing.

You need the **HomeHoard integration** (below) and the **Home Assistant Companion app** on the phone. Only
the Companion app shows the buttons.

1. Import the blueprint: [![Import the HomeHoard daily digest blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2FAmantux%2Fhomehoard%2Fmain%2Fblueprints%2Fautomation%2Fhomehoard%2Fhomehoard_daily_digest.yaml)

   Or go to **Settings → Automations & scenes → Blueprints → Import blueprint** and paste:
   `https://raw.githubusercontent.com/Amantux/homehoard/main/blueprints/automation/homehoard/homehoard_daily_digest.yaml`
2. Open the blueprint and **create an automation** from it.
3. Set the **time**.
4. Enter your **notifier**: the notify action of the phone, such as `mobile_app_my_phone`. To find it, search
   for `notify.mobile_app` in **Developer Tools → Actions**. A notify group of Companion apps also works.

**What the buttons do:**

- **Bought 11 AA batteries** adds 11 to the stock of that item. This is the amount in the message (*"AA
  batteries (buy 11)"*). While the item is low, the tap adds that amount even if the count changed after the
  notification. An item in more than one place has no button, because HomeHoard cannot tell where to add
  the stock. Change it in the app.
- **Returned: Projector** checks the item in.
- **Done: Furnace - Filter change** completes that maintenance today. If the task repeats, HomeHoard schedules
  the next one.

**Which buttons you see:**

- Android shows a maximum of 3 buttons. **Returned** buttons come first, then **Done**, then **Bought**. If no
  checkout is overdue, **Bought** comes first and one button stays for overdue maintenance.
- Low items are in order, lowest stock first.
- The message counts everything and names up to 10 of each type.
- Two rows that look the same get no button, so that a tap cannot change the wrong one. The message still
  lists them.

**If a tap does nothing:** a refused tap changes nothing. The Home Assistant log (**Settings → System → Logs**)
gives the reason, for example: the item is no longer low, the maintenance is already done, or HomeHoard did not
answer. You cannot undo a tap from the phone. Correct the count or the entry in the app.

**When notifications go away:** a new digest replaces the previous one. On Android, a digest also goes away after
24 hours.

**What the digest does not show:** hidden items. The low-stock and maintenance lists also omit sold and archived
items. If HomeHoard does not answer at the
set time, Home Assistant sends no digest that day.

**Entity names:** the digest finds its sensors by the end of their entity ids (`_restock_needed`,
`_maintenance_overdue` and `_checked_out`). You can rename the device, but do not change these endings. If you have
more than one HomeHoard, the digest and its buttons use the first one that Home Assistant set up. A reload can change
which one is first.

### Building your own notification

With the integration installed, any Companion app notification can use these actions:

| Action | What a tap does |
|---|---|
| `hoard:restock:<item id>:<quantity>` | Adds that many to an item that is low |
| `hoard:maintenance_done:<item id>:<entry id>` | Completes a maintenance entry today |
| `hoard:checkout:<name or item id>` | Checks an item out |
| `hoard:checkin:<name or item id>` | Checks an item in |

- Get ids and suggested quantities from the attributes of `sensor.homehoard_restock_needed` (`items`) and
  `sensor.homehoard_maintenance_overdue` (`entries`).
- If `oneTap` is false, the item is in more than one place and HomeHoard refuses the restock action.
- The quantity is a plain number with up to 3 decimal places. Use the number that your message shows, because the
  suggestion can change before the tap.
- If a name has more than one possible match, nothing changes and the log tells you.

A button can also open a page. This example adds a "Show restock list" button to a daily digest:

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

Install the **HomeHoard** integration
([steps](https://github.com/Amantux/homehoard/blob/main/docs/wiki/Installation.md#2-install-the-integration-recommended)) to get one **HomeHoard** device with:

- **Sensors** — total items, total value, insured value, locations, bins, labels, warranties expiring (30d),
  maintenance overdue, **checked out** and **restock needed** (with the low items as an attribute).
- **Binary sensor** — Online.
- **Calendar** — warranty expiry dates and scheduled maintenance.
- **To-do list** — the restock list (*"AA batteries — buy 11"*), with the same suggestions as the Restock page. If you
  check an item off here, Home Assistant hides it but your inventory does not change. To record the purchase, use the
  **Bought** button on the Restock page. If you do not record it, the item can show again while the stock is still low.
- **Services** — `homehoard.locate`, `homehoard.contents`, `homehoard.check_out` and `homehoard.check_in`, for
  automations and messaging (Telegram, …).
- **Voice and chat** — ask *"where is my drill?"* or say *"check out the drill"*. With an LLM Assist pipeline, use the
  **MCP server** below: you copy no files. Without an LLM, use the sentence files for **English, German, Spanish,
  French and Dutch**:
  1. Find `custom_components/homehoard/custom_sentences/<lang>/homehoard.yaml` in your Home Assistant config. The integration put
     it there. `<lang>` is `en`, `de`, `es`, `fr` or `nl`.
  2. Copy it to `<your HA config>/custom_sentences/<lang>/homehoard.yaml`.
  3. Restart Home Assistant. Then say *"where is my …"*, *"check out the …"* or *"what's in the …"*, or the equivalent
     in your language.

While this add-on runs, Home Assistant discovers the integration ("New device found"). The add-on connects without a key
from you. A *standalone* HomeHoard with authentication on needs an API key: make one in HomeHoard → **Home Assistant** and
paste it into **API key** in the integration.

## MCP server — the easy voice & chat path (Assist / LLMs)

The add-on runs an **MCP server** (SSE on port **7766**, `/sse`) for the Home Assistant **MCP Client**. With an **LLM**
as your Assist conversation agent, you can talk to your inventory in your own words. The add-on **does not publish this
port to your host or LAN**: only the internal Home Assistant network can reach it.

- **Home Assistant 2026.11 or newer:** go to **Settings → Devices & Services** and confirm the discovered _Model Context
  Protocol_ entry. Home Assistant does not offer this entry if MCP needs an API key.
- **Older versions:** go to **Settings → Devices & Services → Add Integration → Model Context Protocol** and enter the
  add-on's internal hostname, which its info page shows:

```
http://<slug>-homehoard:7766/sse
```

Assist can then find items, list checkouts, check items in or out, add new items, record purchases, and
change or move items. To turn the server off, use the `enable_mcp` option.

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

You cannot delete items over MCP. Do that in the app. If a name has more than one possible match, the tool changes
nothing and asks which one you mean.

**If MCP stops answering:**

- The add-on restarts a crashed MCP server up to 5 times, after 1, 2, 4, 8 and 16 seconds. The log shows
  `MCP server exited (status N), restart k/5`.
- After that, the log shows `MCP server gave up after 5 restarts`. The lines above it give the cause. Restart the add-on to
  try again. The web app and REST API continue to run.
- `GET /api/v1/ready` shows `checks.mcp` as `ok`, `down` or `disabled`. If MCP is `down`, the add-on stays healthy, so Home
  Assistant does not restart it.

### Reaching the MCP server from OUTSIDE Home Assistant

By default, the MCP server is internal and **needs no key**. To connect an external MCP client (for example Claude Desktop),
do these steps in this order.

> **Warning:** MCP tools can **change** your inventory, and the API key is the only protection. If clients outside your LAN can
> reach the port, put it behind TLS (a reverse proxy). If a key leaks, revoke it in the key list.

1. **Make an MCP key.** In HomeHoard → **Home Assistant → API keys**, make a key with **Scope = MCP only**. Copy it now,
   because HomeHoard shows it only once. The REST API refuses MCP keys. Make one key for each client, so that you can revoke
   one and keep the others.
   - For a client that must not change anything, set **Access = Read only**. Such a key can also only read (GET) on the REST API.
   - A read-only key limits a client only while keys are required (`mcp_expose_external` or `mcp_require_key` on). On an open
     endpoint, the client can omit the key and then has read and write access.
2. **Turn on `mcp_expose_external`** in the add-on **Configuration**, then restart the add-on. Each MCP request now needs an MCP
   or Full key. The MCP server **does not start** until such a key exists, so it is never open.
3. **Publish the port.** In the add-on's **Network** tab, map container port `7766` to a host port.
4. **Connect the client** to `http://<your-ha-host>:<mapped-port>/sse` with the header `Authorization: Bearer <your MCP key>`.

## Backup and restore

HomeHoard keeps everything in the add-on's `/data` directory: the SQLite database, photos, documents, and its key files.
`.secret_key` signs sessions. The Home Assistant integration uses `.integration_token`. A Home Assistant backup includes all
of these.

> **Warning:** a backup contains hidden items as plain text. Keep backups in a safe place.

**Restore a Home Assistant backup:**

1. Stop the HomeHoard add-on.
2. Go to **Settings → System → Backups** and restore the backup, or only the HomeHoard add-on from it.
3. Start the add-on. The log gives the time of the database copy that it restored.

**Restore by hand**, for example from a downloaded backup:

1. Stop the add-on.
2. Copy `data/backups/ha-backup.db` from the backup archive to `/data/homehoard.db`.
3. Delete `/data/homehoard.db-wal` and `/data/homehoard.db-shm` if they exist.
4. Start the add-on.

**Restore all of `/data`, not only the database.** Without `.secret_key`, HomeHoard makes a new key and everyone must sign in
again with their usual password. API keys, hidden items and the vault passphrase are in the database and continue to work.

**How backups work:**

- **HomeHoard continues to run.** Before the backup, it writes a consistent copy of the database to `/data/backups/ha-backup.db`,
  and deletes the copy after the backup. The backup also includes the live database files. If HomeHoard cannot write the copy,
  Home Assistant reports the HomeHoard part of the backup as failed. If the add-on is stopped, the backup has only the live
  files. These are consistent, because nothing writes to them.
- **You cannot save changes during a backup.** HomeHoard answers "A Home Assistant backup is in progress. Try again in a moment."
  (HTTP 503). You can still read everything. If a backup is interrupted, you can save again after the next add-on start or after
  two hours.
- **After a restore,** the add-on uses the consistent copy instead of the live files. If the live database is damaged, the add-on
  keeps it as `homehoard.db.corrupt-<time>` and leaves it out of later backups.
- **Before an update changes the database,** the add-on saves a copy to `/data/backups/pre-upgrade-<revision>-<time>.db` and keeps
  the newest two. If it cannot write the copy, the update stops and your data does not change. Use these copies only to go back to
  an older version by hand.
- **External Postgres is not in the backup.** With `database_url` or `use_shared_postgres`, back up that Postgres server too. The
  Home Assistant backup still includes attachments and the key files.

**Download a copy at any time:** open **Database → Download full backup**. You get a ZIP with a database copy and all attachments
(built-in SQLite only). Only an owner of the first household can do this, signed in as a person: API keys are refused. If you have
hidden items, unlock the vault first, because the copy includes them. For a standalone Docker install, `scripts/backup.py` in the
repository makes a similar copy (`python scripts/backup.py --data-dir /data --out <dir>`).

## If an owner forgets the password

You need this only if you set `disable_auth: false` and sign in with an email and a password. A member
asks an owner, who selects **Reset password** on the **Household** page. An owner uses a command:

1. Install the **Advanced SSH & Web Terminal** add-on. Turn off its **Protection mode**, because the
   command needs access to Docker.
2. Open its terminal and run this command. Replace the email.

   ```bash
   docker exec -w /app/backend "$(docker ps -qf 'name=_homehoard$')" python3 -m app.reset_password you@example.com
   ```

3. Sign in with the temporary password that the command shows. Then choose a new password.
4. Turn on **Protection mode** again.

## Security notes

- **Registration.** The add-on has `allow_registration: false`. On a standalone Docker install, registration closes after the first
  account, unless you set `HBOX_ALLOW_REGISTRATION`. The first person to register owns the install. Only that person can download the
  full backup, run the Postgres migration, or change the AI and chat settings, because these apply to all households. The full backup
  includes the hidden items of other households.
- **Add-on privileges.** The add-on has the Supervisor `manager` role (`hassio_role: manager`). Only `use_shared_postgres` needs it, to
  find the Shared PostgreSQL add-on. While that option is off (the default), the app never lists your add-ons. The add-on does not mount
  `/share`.
- **Sessions.** A session is valid for 72 hours (`HBOX_JWT_HOURS`, standalone only). The browser keeps it in local storage. When you sign
  out, HomeHoard ends all your sessions on all devices and closes your vault unlocks. On a shared computer, always sign out.
- **MCP on the Home Assistant network.** While `enable_mcp` is on and `mcp_require_key` is off, anything on the internal network that can
  reach port `7766` can read and change your inventory without a key. If you publish the port in the **Network** tab while
  `mcp_expose_external` and `mcp_require_key` are off, the MCP server does not start. With `disable_auth` on, all MCP clients share one
  local user, so one vault unlock applies to all of them.
- **MCP browser origins.** The MCP server refuses a request from a web page (with an `Origin` header) with a 403, unless the `Origin` and
  `Host` are both loopback, `homeassistant.local`, `*.local.hass.io` or the host of your `public_url`. Clients without an `Origin` (Home
  Assistant, scripts) are not affected.
- **Rate limits.** Each Home Assistant user, sign-in and API key has its own limits. With `disable_auth` on and no Home Assistant identity,
  everyone who opens the app's port directly shares one set. Vault passphrase guesses also count for the household: 20 a minute and 120 an
  hour, twice the limit for one person. One person cannot use up the household limit, but two or more people can. Then nobody can unlock the
  vault for up to an hour.
- **Hardened install:**
  - Set `disable_auth: false` if you do not use only Ingress.
  - Set `allow_registration: false` and `mcp_require_key: true`. Give your other MCP clients a key.
  - Leave `mcp_expose_external` and `mcp_debug_tools` off.
  - On a standalone install, use a short `HBOX_JWT_HOURS`.
  - Keep the vault locked while you do not use it.

## Time zone

The add-on uses the time zone of Home Assistant (**Settings → System → General**) for dates such as "today". Log lines from the
app use UTC and end in `Z`. The add-on saves the zone
in `/data`, so that a restart works without the Supervisor. If it cannot find a zone, it uses UTC and writes this in the log. Outside Home
Assistant, set `HBOX_TZ` (or `TZ`) to an IANA name such as `Europe/Brussels`. If the name is unknown, HomeHoard reports it at startup and
uses UTC.

HomeHoard stores times in UTC. The time zone never moves item dates (purchase, warranty, sold). Checks for overdue and expiring items use the
calendar day in your zone, so "today" changes at your local midnight.
