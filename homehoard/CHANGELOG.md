# Changelog

## Unreleased

- **Photos and downloads now work when sign-in is on.** With sign-in on, which is the default
  for Docker, item and bin photos did not show and file downloads gave an error. They now
  work on all pages, also in the printed report.
- The report now waits for its photos before it prints, so no photo is missing on paper.
- With sign-in on, uploaded videos now play and download. Before, they gave an error.
- **New guide.** Installation, daily use, backups and troubleshooting, by subject. The link is at the top of
  the add-on's Documentation tab.
- **Install steps for current Home Assistant.** They now use the names Apps and Marketplace (2026.11 and newer),
  and also give the steps for older versions with HACS.
- **Corrected restore steps (Docker).** Before a restore, also keep `homehoard.db-wal` and `homehoard.db-shm`.
  The old steps told you to delete them, but they can contain most of your data. The Database page shows the new steps.
- **The backup check (`scripts/restore_verify.py`) no longer fails for a good backup.** It counted the items of
  one household only, so with sign-in on it reported 0 items.

- **The daily digest blueprint can report that it went out.** A new default-off **Heartbeat-report** input fires the `hoard:digest_sent` report after the notify step, so the group's dead-man's-switch monitor sees a live digest from the Home Assistant path too; `docs/monitoring.md` gains the dead-man's-switch recipe (~26h-grace check, owner-only URL setup, rollback) and the dashboard signals line now includes digest-heartbeat age.

- **The HA add-on can report that a digest went out.** The notification action `hoard:digest_sent` posts to `POST /api/v1/notifiers/heartbeat` with the integration token — no secrets in automations — so the group's dead-man's-switch monitor sees a live digest; the component only reports, and the backend decides whether to ping.

- **The heartbeat dead-man's-switch is configurable over the API.** Owner-only `GET`/`PUT /api/v1/notifiers/heartbeat` store the group's heartbeat URL (the full URL never leaves the backend — the API answers with the URL scheme only), and any authenticated member's `POST` to the same path lets the HA add-on report that a digest was sent, pinging the monitor once per report.

- **Storage for the daily digest's dead-man's-switch heartbeat.** Each household
  can now store one optional per-group heartbeat URL (`groups.heartbeat_url`,
  NULL = feature off) that the digest pings after it goes out, so an external
  monitor can alert when the digest stops arriving. The URL is token-bearing:
  it is never included in any API response.

- **The digest dispatch pings the heartbeat URL on every outcome.** Every `/notifiers/dispatch` call — a send, a quiet-day skip, or a refused `force=1` — now fires the group's `heartbeat_url` exactly once (bounded 3-second GET behind the SSRF guard; a failing ping can never fail the dispatch, and failures log only the exception type and scheme), so the monitor sees a live dispatcher even on days with nothing to report. With no URL stored, dispatch is fully inert and behaves exactly as before.

## 1.1.76

- **A saved AI key goes only to the server that you entered it for.** If you change the
  address on the Tools page, for chat or for background tasks, HomeHoard keeps the key but
  does not send it to the new address. The page tells you before you save. If you go back
  to the old address, the key works again. If you enter a key for the new address, it
  replaces the saved one.
- Keys that you already saved stay with the address in use when you update.
- **A background task set to "Same as chat" now really uses chat's server and key.** Before,
  it could still use an address saved for it earlier, which the page did not show. If you
  want such a task to run on its own server, select a provider for it on the Tools page.
- When you select another AI provider on the Tools page, you now see its saved address and model.
- A key from the environment (`HBOX_…`) goes only to the address from the environment. If you
  set another address on the Tools page, enter the key there too.
- If you empty the base URL and save, HomeHoard now uses the default server. Before, it kept
  the old address.

## 1.1.75

- **OpenAI shuts down `gpt-4o-mini` on 14 January 2027, so HomeHoard now uses
  `gpt-6-luna`.** It costs less per token. OpenAI also shuts down `gpt-4o`, `gpt-4.1`
  and `gpt-4.1-mini` that day. Nothing changes if your base URL is another server, such as
  LiteLLM or Azure. If that server passes requests on to OpenAI, see the documentation.
- **Do you use OpenAI? Look at the model on the Tools page.** HomeHoard keeps a saved
  model, and the old default was saved with it if you saved that form. If the model is
  one of these four, a warning shows below it. Before that date, select
  **Use gpt-6-luna** there, then **Save**.
- When an AI service says it has no such model, HomeHoard now tells you so, and which
  setting to change. AI descriptions stop with that message. Before, they used a piece of a
  search result.

## 1.1.74

This release fixes about 100 points where testers had to stop, guess or repeat.

**New**

- **Trash.** Deleted items, bins and locations go to the Trash for 30 days. Use
  Undo after a delete, or Restore on the Trash page (Utilities). They come back
  with their photos, maintenance and checkout history. "Reset vault" still
  deletes hidden items for good.
- **Forgotten password.** An owner can give a member a temporary password on the
  Household page. If an owner is locked out, the person who runs the server can
  use one command. The guide shows it.
- **Mark done** on maintenance jobs. If the job repeats, HomeHoard plans the next one.
- Change the person, the due date and the notes of a lent-out item at any time.
- Used up or thrown away: archive an expired item with one tap and keep its history.
- Undo for check in, archive, delete and mark done.
- **Take an item out of the vault** again: open the vault, then select "Remove from
  the vault" on the item page or for several items. While the vault is open, a
  banner shows until when, and hidden items carry a mark.
- All reports open on a page. Filter the inventory report by location or label.
- CSV import shows how it reads your columns before it changes anything, accepts
  plain headings such as Name, Quantity and Room, and has a sample file. After an
  import, you can open the imported items or undo the import.
- Mark items as insured in the inventory report, and files as receipt, manual or
  warranty on the item page.
- **MCP:** two new tools, `create_item` and `record_purchase`. Due dates accept
  words such as "Friday". Ask in plain words, such as "where are my batteries". If
  an item is lent out, the answer says who has it. There are now 28 tools.

**Changed**

- If you type a place that does not exist, HomeHoard asks before it saves and can
  create it. Before, it saved the item with no place and no message.
- Search, filters and sort on the Items page stay when you go back or reload. The
  Items page and MCP also find words with small typing errors.
- To hide an item, the household must have a vault passphrase. HomeHoard asks for
  one the first time. Before, MCP could hide an item that nobody could unlock.
- **While the vault is locked, HomeHoard no longer says that it contains items, or
  how many.** If the household has a vault passphrase, a full backup download and
  the move to PostgreSQL need an unlocked vault.
- "Check out" first asks who has the item and when it is due back. Both are optional.
- A location page and the location filter on Items also show what is in sub-locations.
- HomeHoard warns you about a barcode or a bin name that is already in use.
- On a phone, the assistant opens from the top bar and does not cover buttons.
- MCP: `update_item` can set a quantity to 0. List results are one JSON object.

**Fixed**

- The search window closes again. Arrow keys and Enter open a result.
- The Back button closes an open dialog and stays on the page. HomeHoard asks
  before it discards typed text.
- On a phone: the Create form, sign-in and report pages fit the screen, item cards
  are short rows, and Check in is always visible.
- A quantity of 0 stays 0 when you create or edit an item.
- Messages say what to do and do not name server settings.

## 1.1.77

- The household alert digest behind the summary sensor and notification
  messages now ships with automated consistency checks, so the numbers you
  see always match the items actually listed.

## 1.1.73

**Security**

- **The first-account setup code is no longer written to HomeHoard's log files.**
  It still appears in the container's output at startup and in
  `/data/.setup_code`. This only matters on a standalone install that has no
  account yet.

## 1.1.72

**Security**

- **Built-in accounts can no longer sign in with a default password.** This is
  the shared local account and accounts linked to Home Assistant. HomeHoard now
  replaces any default password left over from early versions when it starts.
  Your own account does not change.
- If your install dates from an early version and other people could reach its
  sign-in page, check your API keys after the update.

## 1.1.71

**Fixed**

- On a phone, pages no longer scroll sideways. This affected the item, location,
  bin, report, maintenance and database pages. Tabs and wide tables now scroll
  inside their own area, and long links wrap.
- On a phone, the item edit form shows at most two fields on a line, so you can
  read each one.

## 1.1.70

**Changed**

- **Clearer text everywhere.** Screens, error messages, add-on options, MCP tool
  descriptions and the guides now use short, direct sentences and one word for
  each thing. No setting, tool or service changed its name.
- Some labels are new. "API tokens" is now "API keys", "Migrate to PostgreSQL" is
  now "Move to PostgreSQL", and "Hidden shown — lock" is now "Lock vault".

**Fixed**

- Text that was wrong. For example:
  - The delete and remove dialogs now say what happens to photos, quantities and
    the items that stay.
  - The guide no longer says that an older version can start on a newer
    database. It cannot: restore the backup from before the update.
  - The upload size error no longer names an add-on option that does not exist.

## 1.1.69

**New**

- **Stocktake.** Open a location or bin, tap "Count this location" (or "Count
  this bin"), and mark each item found, missing or a different quantity. You can
  stop and carry on later, and scanning a barcode or QR code jumps to the item.
  Then review exactly what will change and apply it in one step.
  - Items you didn't count stay as they are. Missing items are set to 0 in that
    place, never deleted. Lent-out items are never treated as missing.
  - If stock changed after you counted it, HomeHoard tells you which items to
    count again instead of overwriting them.
  - Hidden items stay out of the count while the vault is locked, and are left
    unchanged. Unlock it first if you want to count them.
  - Find your counts under Utilities, Stocktake.

## 1.1.68

- Maintenance release.

## 1.1.67

**Fixed**

- **Home Assistant sensors, calendar and to-do list were missing when the add-on
  was set up by discovery.** Home Assistant refused the entities because of a
  malformed device link. Update the HomeHoard integration (HACS) as well as the
  add-on, then restart Home Assistant.
- Bug reports from the published app show the real version instead of "dev".

**New**

- **One-click MCP setup.** On Home Assistant 2026.11 or newer the add-on offers
  its MCP server under Settings → Devices & Services, so connecting Assist no
  longer needs a typed address. It is not offered when MCP needs an API key.

**Maintenance**

- `backend/requirements.in` is now the hand-edited dependency list and
  `backend/requirements.txt` the compiled, hash-locked one, which Dependabot
  keeps in step by itself.

## 1.1.66

**Changed — check these before updating**

- **Standalone and Docker installs with sign-in on: creating the first (owner)
  account now needs a one-time setup code.** It is printed in the container log
  at startup and saved in `/data/.setup_code`, and it is deleted once used.
  Existing installs that already have an account are not asked. The Home
  Assistant add-on and open mode are unchanged: no code, no extra step.
- **Too many wrong passwords pause sign-in for that email for a minute.** Failed
  sign-ins are now counted in the database, shared by every worker and kept
  across restarts. Behind a reverse proxy, set `HBOX_PROXY_HOPS`, or every
  visitor looks like one address.
- **MCP over a due date it cannot read is refused.** Checking an item out with a
  due date such as "next Friday" now returns the expected format instead of
  checking it out with no due date.
- The image runs on Python 3.15, with bcrypt 5, the Anthropic SDK 2.5 and the
  OpenAI SDK 3.46. Existing passwords and vault passphrases keep working.

**New**

- **Expiry dates.** Items can carry an optional expiry date. Anything expired or
  expiring within 30 days shows in the daily digest, on the dashboard, in Home
  Assistant's summary and in a filtered Items list, soonest first. CSV export
  and import carry it. Hidden (vault) items are never included.
- **Snooze.** Low-stock items, overdue checkouts and overdue maintenance jobs
  can be snoozed for a week or until a day you pick. A snoozed row leaves the
  daily notification and Home Assistant, stays in the app dimmed with the day it
  returns, and comes back on its own. Buying the item, checking it in or
  finishing the job ends the snooze, so an old snooze never hides a new problem.
- **Rows say why they are flagged.** Restock, the dashboard, reports, the digest
  and Home Assistant's summary show the rule behind each row, for example "At or
  below the restock minimum (2 on hand, minimum 6)" or "Overdue by 3 days".
- **MCP tools are grouped and described.** The 26 tools are sorted into six
  families (Find, Place & stock, Checkouts, Reports & upkeep, Vault,
  Housekeeping) with readable titles, each marked as read-only, changing or
  deleting. Descriptions were rewritten so an assistant picks the right tool
  first time. No tool or argument was renamed. New tool: `items_expiring`.
  Results carry more (labels, notes, serial, warranty, due dates), list tools
  accept a `limit`, and the full reference is in `docs/mcp-tools.md`.
- **MCP status on the Home Assistant page.** It shows whether MCP is running and
  whether clients need a key. If MCP could not start, for example because port
  7766 is published without `mcp_expose_external` or `mcp_require_key`, the page
  names the cause and the fix.

**Fixed**

- One rule for "overdue" everywhere: an item due today is due soon, and becomes
  overdue after your local midnight, on Checkouts, Maintenance, reports, the
  assistant, the digest and Home Assistant alike.
- Merging duplicates keeps the source item's expiry and warranty dates when the
  kept item has none, and undo puts them back.
- Phones: the search box no longer overlaps Create, the top bar fits down to
  320px, and the chat button no longer covers the last row's action button.
- Registering with an email that already has an account now tells you to sign in
  with that account's password, instead of "wrong password".
- Maintenance cost can no longer be negative.
- Downloading a link attachment from a bin returns not-found instead of a server
  error.
- When an MCP name lookup fails because the key was refused or the server had an
  error, the assistant is told that, instead of "No item matching".

**Maintenance**

- Dependency updates: backend and frontend groups, vitest 5, GitHub Actions.
  Dependabot bumps to `backend/requirements.txt` get their lock file
  regenerated automatically.
- The December 2026 security audit report is in `docs/security-audit-2026-12.md`.

## 1.1.65

Security release: fixes from a full security audit. A few defaults change;
those are marked **Changed**.

**Changed — check these before updating**

- **Standalone and Docker installs with sign-in on: the MCP server now needs an
  API key.** Mint one in the app (API tokens, scope MCP) and give it to your MCP
  clients. Set `HBOX_MCP_KEY_REQUIRED=false` to go back to keyless MCP; a server
  listening beyond localhost then refuses to start unless
  `HBOX_MCP_SERVER_TOKEN` is set. Add-on users keep what their
  `mcp_require_key` option says.
- **Add-on: publishing MCP port 7766 without protection now stops the MCP
  server** instead of opening your inventory to the network. Clear the port
  mapping, or turn on `mcp_expose_external` (or `mcp_require_key`) and mint an
  MCP key.
- **Add-on with `disable_auth` on: only Home Assistant itself gets in without a
  key.** Other add-ons and devices reaching the port directly are refused. The
  HomeHoard panel, the built-in MCP server and the discovered integration work
  as before; an integration entry you typed in by hand without a token now
  needs one.
- **Standalone with sign-in off: HomeHoard only answers requests addressed to
  localhost, an IP address, or the host in `public_url`.** If you open it by a
  name such as `http://nas.local:7745`, set `HBOX_PUBLIC_URL` to that address
  or turn sign-in on.
- **Standalone: sign-up closes by itself once the first account exists**,
  unless you set `HBOX_ALLOW_REGISTRATION=true` yourself. Invitations keep
  working. Register your own account right after the first start.
- **Assistant chats are private to the person who started them.** Chats from
  before this update have no recorded author, so only household owners still
  see them.
- **Changing the AI server address needs that server's key in the same save.**
  A saved key is only ever sent to the server it was set for, and a background
  job pointed at its own server no longer borrows the chat key.
- **Signing out ends every session for your account**, sessions can be renewed
  for at most 30 days, and changing your sign-in email asks for your password.
- **Passwords and vault passphrases longer than 72 bytes are refused** rather
  than silently cut short, and a new vault passphrase needs at least 8
  characters. Existing ones keep working.
- **The add-on no longer asks for access to `/share`.** HomeHoard never used it.

**Fixed**

- An MCP request carrying two `Authorization` headers is refused. Another
  household's API key could previously act as the main household this way.
- The assistant can no longer merge items on its own: it shows a Merge button
  and nothing changes until you press it, with Undo afterwards. Over MCP, a
  merge previews first, needs a one-time confirmation, and can be undone with
  the new `undo_merge` tool.
- Merging a vault-hidden item into a visible one is refused, and while the
  vault is unlocked the assistant will not copy hidden details onto visible
  items.
- Very large images (over 40 megapixels) no longer exhaust the add-on's memory;
  they are stored without a thumbnail.
- With sign-in off, other websites can no longer make changes through your
  browser.
- Deleting an item or bin also deletes its uploaded files. A new owner-only
  action (`POST /actions/sweep-orphan-files`) clears files left by earlier
  deletes.
- Too many wrong vault passphrases lock unlocking for a growing time, and the
  count survives restarts. The household-wide lock is capped at 15 minutes.
- Two people checking out the same item, or moving the same stock, at the same
  moment can no longer both succeed. Two Home Assistant users opening HomeHoard
  for the first time together can no longer both become owner.
- The add-on's program files can no longer be modified by the app's own
  unprivileged user.
- Home Assistant re-discovery only follows the add-on it was set up with, and
  only to an address that answers. Shared PostgreSQL setup only talks to the
  Shared PostgreSQL add-on.
- Notifier addresses are checked more strictly, and testing a notifier says
  plainly when nothing can send.
- The SQLite-to-Postgres migration, MCP tool errors and database error logs no
  longer reveal connection details, internal addresses or row contents.
- A file can no longer be retyped as a video to be played inline; videos with
  non-Latin file names play correctly.
- Negative prices are refused, CSV import follows the same limits as the app,
  control characters in attachment titles are removed, and chat messages are
  limited to 4,000 characters.
- The Lovelace card escapes every value it shows.

**New**

- **Household page** (under Utilities). Owners can see everyone in the
  household, make or remove owners, and remove people (their API keys and vault
  access go with them). When an action isn't allowed, the page says why: you
  can't remove the last owner, for example.
- **Invitation codes.** Owners create codes on the Household page (up to 50
  uses, up to 30 days) and can revoke them. The Register form on the sign-in
  page has an Invitation code field, so the person you invite joins your
  household. Under Home Assistant, HA users join automatically and no code is
  needed.

**Maintenance**

- The image installs hash-locked Python dependencies and releases carry build
  provenance. CI scanners are pinned and no longer skip silently.

## 1.1.64

- Maintenance release.

## 1.1.63

- Maintenance: the Home Assistant integration tests pin `habluetooth`, whose
  version 10 stopped every one of them before it started. Nothing in the app
  changes.

## 1.1.62

- Maintenance release.

## 1.1.61

- Maintenance release.

## 1.1.60

- Maintenance release.

## 1.1.59

- Maintenance release.

## 1.1.58

- **Photo previews are made only for JPEG, PNG, WebP and GIF** (phone
  multi-picture JPEGs included), so a crafted upload can't reach the image
  library's other decoders. A TIFF, BMP or AVIF photo still uploads and
  downloads as before but gets no preview: its card loads the full-size file
  (Chrome and Firefox can't display a TIFF, so that card stays blank);
  previews already made are kept.

## 1.1.57

- **The vault can now be unlocked through Home Assistant.** Behind Ingress, and
  with `disable_auth` on, the right passphrase was refused as incorrect, on the
  vault screen and through the assistant. Through Home Assistant an unlock belongs
  to your HA user: your phone and laptop share it, and another HA user stays locked.
  With `disable_auth` on and no Home Assistant identity (the app's port reached
  directly, or any MCP client), there is one shared local user, so one unlock opens
  the vault for everyone reaching it until someone locks it or 12 hours pass.
- **A locked vault now hides everything** — including the hidden-items list,
  placement suggestions and the assistant's by-id lookups. Unlocking is per
  household and per sign-in or API key, so with auth on, one key's unlock never opens
  another caller's vault. Passphrase guesses are limited per person as
  well as per session, whether typed on the vault screen, into the assistant or
  when changing the phrase, and for the household as a whole, so new accounts bring
  no fresh guesses; that is twice one person's allowance, so one person can't use it
  up. Hidden items no longer show up in asset-tag lookups.
- **Hidden items stay hidden in their QR codes too.** While the vault is
  locked, a hidden item's QR code no longer appears in the QR list or the label
  picker, and scanning it finds nothing; before, its name, description, asset
  id and price could be read there. Making or deleting a QR code on a hidden
  item is refused until you unlock the vault. While locked, a code on a hidden item
  reads as free, so you can link it to something else, and once unlocked a scan opens
  whichever was linked first.
- **More of the app now respects a locked vault.** A hidden item's photos, files
  and videos can't be opened by link. Its custom fields and AI suggestions no
  longer show, bin, label and location counts and totals leave it out, and it no
  longer appears as another item's parent or part. Chat history reads as a
  placeholder wherever the assistant looked up a hidden item, ran with the vault open
  or tried a passphrase, and for what followed such a turn before the item was
  hidden, so the assistant can't be asked to repeat it. What you type while locked
  comes back as you typed it. Chats from before this update didn't record any of that,
  so while anything is hidden they read as a placeholder until you unlock. Bulk
  "describe items" no longer sends hidden items' names to web search, and
  the maintenance actions on the Tools page leave hidden items alone while locked.
- **API keys can no longer take the whole database.** The full backup and the
  Postgres migration now need a signed-in owner, so a read-only key or the Home
  Assistant integration's token can't carry a locked vault away. Nor can a key be
  traded for a signed-in session, which also let a read-only key write, whether by
  refreshing or by changing the password. A key can't reset the vault or change the
  account's email or password, and can't make a new key that reaches further or lasts
  longer than it does. Wrong guesses at the current password are now limited.
- **Someone who registers can no longer take everyone's data.** With registration
  open, the default outside the add-on, anyone could create an account, which made
  them the owner of a new household, and then download the full backup (every
  household's items and files, with password and API key hashes) or copy it all to
  their own Postgres server. Both now need the owner of the install's first
  household, which on a standalone install is whoever registered first. So do seeing
  where the database lives and changing the default for streaming chat replies. Other
  households' owners lose the full backup; CSV export still covers their own items.
  The add-on, which has registration off and one household, is unaffected.
- **On a standalone Docker install, whoever registered first can now edit the AI
  provider.** The app made a household of its own at first boot, which counted as
  the first, so the AI cards were hidden from everyone. Set through the environment,
  it kept working either way.
- **A locked vault now covers the full backup and the Postgres migration too.**
  Both copy hidden items, so while you have any they ask you to unlock the vault
  first. If you've forgotten the passphrase, resetting the vault deletes the hidden
  items and both work again. Home Assistant's own backups and `scripts/backup.py` on
  the host read the files directly, so they still include everything: keep those
  somewhere safe.
- **You can now reset the vault from the Items page, and it removes what it says it
  does.** Household owners get a **Reset vault** button once a passphrase is set, as the
  add-on's API can't be reached any other way. (Before one is set, setting it shows what
  members have hidden, so nothing needs deleting.) It deletes the hidden items for good,
  so take a Home Assistant backup first if you might want them. Their files, QR codes
  and AI suggestions go too, as do the passphrase and every open unlock. In chat history
  it overwrites any turn where the assistant looked one up or was asked to unlock, and
  the later turns of that chat, except those run locked after the item was hidden; in
  chats from before this update, every later turn. Other chats are left alone. A full
  backup downloaded afterwards no longer carries any of it, and if a file can't be
  removed from the disk the reset says so. If someone hides or unhides something while
  you're deciding, it deletes nothing and asks you to look again. Opening and closing
  its dialog doesn't use up the five resets an hour.
- **Changing the vault passphrase now closes every open unlock**, yours included, so
  you can shut out someone who has the old one.
- **A passphrase given to the assistant is handled more carefully.** With streaming
  replies on, the phrase you typed when it asked went to your AI provider and into the
  chat history, where another member could read it and open the vault. It now goes
  straight to the vault, as it always did without streaming. A phrase written into a
  request does reach your provider, but the history no longer keeps it.
- **Signing out now closes your vault unlocks.** The button didn't, whatever the docs
  said.
- **A trailing space no longer gets the right passphrase refused**, and setting one no
  longer ends in a red error though it worked. Owners now find **Set vault passphrase**
  on the Items page before anything is hidden.
- **The full backup holds only files something still points at**, so it can't carry a
  deleted item's photo. On a damaged database it still works, and if it can't tell
  which files those are, it takes them all, as it always did.
- **Restoring an unlocked CSV export keeps hidden items hidden.** It marks them in a
  new `HB.hidden` column.
- **Deleting a place or a bin while locked no longer loses track of a hidden item in
  it.** The item's notes say where it was. Nor can an item be put inside itself any
  more, which could stop a vault reset from working.
- **An item with a linked video opens again**, and a failed AI request now shows an
  error you can read, rather than claiming AI isn't set up and dropping your message.
- **Hiding, unlocking and locking through the assistant no longer end in an
  error.** The action worked, but the reply and that turn of the chat were lost.
  Passphrases the assistant tries now count against the same limit as the vault
  screen.
- A QR code or barcode that something you can see already holds is refused, as before;
  another household's codes no longer get in the way, and one that clashes with a
  generated tag no longer fails with a server error.
- Expired API keys are refused on every path, including through the MCP
  server.
- Rate limits are per account rather than per address, so one person can't
  lock the whole household out behind Home Assistant. A new `proxy_hops`
  option is available for reverse-proxy deployments.
- The assistant previews a merge and asks before combining two items.
- **Merging two items keeps the duplicate's QR codes.** They were deleted with it, so a
  printed code scanned as nothing; now it opens the item it was merged into, and undoing
  the merge gives it back.
- The backup hook refuses to follow symbolic links inside the data directory;
  a tampered backups folder fails the backup loudly.
- The MCP server rejects oversized and cross-site browser requests and no
  longer writes key fragments to its logs.
- Importing a malformed or non-UTF-8 CSV explains what's wrong instead of
  failing; imports are capped at 10 000 rows. A price of NaN or Infinity is
  rejected instead of being saved as 0.
- AI provider errors show a reference instead of the provider's raw message;
  AI source links are limited to http(s); attachment labels are validated and
  a missing attachment file reports "not found". A file whose name runs past 218
  characters can now be attached, where it failed with an error; its title is
  shortened to 200 characters.
- DOCS gains a "Security notes" section.

## 1.1.56

- **The daily digest can check overdue loans back in.** Items that are out and past
  due now appear in an "Overdue for return" section of the daily digest (with borrower
  and days overdue), and uniquely-named ones get a **Returned** button in the
  notification that checks the item in through the existing check-in route. Ambiguous
  names stay text-only, and the three-button cap is shared with Bought/Done.

- **See what is due back before it is overdue.** An item checked out with a due
  date in the next three days now shows a **Due soon** badge with that date on
  the **Checkouts** page, and the daily digest (and so its Home Assistant
  notification) names it in a "Due back within 3 days" line. An item that is
  already overdue keeps its **Overdue** badge and is never counted twice.
- **A getting-started checklist for a brand-new household.** While your
  inventory is still empty, the Dashboard shows a three-step checklist — create
  your household, add your first item, open the inventory report. Each step ticks
  off as you finish it and links straight to what's next, and the checklist stops
  showing once your first item exists. It reads data the app already has;
  nothing extra is stored.
- **The frontend test setup no longer trips over Node's own storage globals.**
  The shared setup installs in-memory `localStorage` / `sessionStorage` only where
  the environment has no usable one, so the checklist's tests pass on Node 22+,
  where an inert `localStorage` would otherwise shadow happy-dom's working
  storage and every read would come back `undefined`.

- **A Reports page, with more than one report to choose from.** The inventory
  report is now one of several: **Reports** lists what the app can produce — the
  inventory valuation & insurance summary, an attention digest of what needs a
  look right now, an item data-completeness breakdown, and the expiring & stale
  items list — and each opens on its own page. The inventory report, its
  printable layout and its CSV export work as before. Reports are added by
  registering them on the backend, so the page always lists exactly what the
  app can build.

- **Data-completeness gaps now deep-link into the item list.** The inventory
  report's data-completeness card lists each missing key fact (value, photo,
  location, label, warranty date, purchase date) with its missing count, and each
  gap is now a link into **Items** filtered to just the items lacking it
  (`?missing=<gap>`). The item list reads that query param, shows the active gap
  as a filter with a clear-control, and the report and list share one gap
  vocabulary so they can't drift: a gap's count and the items its link lists are
  checked against each other, so they can't disagree.
- **The Report page now lists what needs your attention.** The inventory
  report's **Attention** section renders the ranked rows the backend already
  computes — expired or expiring warranties, items still checked out past
  their due date, and items missing key facts — each with its severity, the
  specific gap, the due date and a one-tap link to the item. An inventory with
  nothing to report shows its all-clear line instead.
- **The inventory report shows what falls due, and when.** A new **Needs
  attention** card on the Report page lists warranties about to lapse and items
  still out on loan, bucketed against your household's local day: **Expired**,
  **This week** (through the next 7 days) and **This month** (through the next
  30), each row linking to the item. Anything due later, a lifetime warranty or
  an item that is not actually lent out is left out, and an inventory with
  nothing due shows a single "Nothing due" line.
- **Warranty "expiring soon" now turns over on your local day.** The Report
  page measured its "expiring soon" window against UTC's clock while the
  Home Assistant alert digest used the household's local calendar day, so
  near midnight — or outside UTC — the two could disagree and a warranty
  could start or end its warning a day early or late. Both now follow one
  local-day rule: a warranty turns "expiring" and then "expired" on the day
  you actually see it, and the Report page and the digest always agree.
- **Screen readers now hear the status, and every status has words.** Colored
  chips, dots and badges on the dashboard, the inventory report and the Home
  Assistant card always sit beside a visible plain-language label, and each of
  those surfaces carries a polite live region that announces its summary as soon
  as it loads — the Home Assistant card now speaks its online/offline status too.
  Color stays the secondary signal.
- **Choose your label size when printing QR labels, and get that size.**
  **Tools → QR label sheet** now offers three layouts: address labels 3 across
  (63.5×38.1 mm), small labels 4 across (50.8×25.4 mm) and large labels 2
  across (101.6×50.8 mm). The sheet prints with no page margin, so each label
  comes out at its stated size when you print at 100% scale (not "Fit to
  page"); the first label starts at the top-left corner of the page. The large
  layout also prints each item's asset id under its name (an item without one
  prints nothing extra; **Tools → Ensure asset IDs** assigns any that are
  missing), and the layout you pick is remembered in that browser. If a QR
  image can't be loaded, printing is held until you try again or deselect it,
  so a label can't come out without its code. The chat button and any pop-up
  messages no longer print over the labels, and the text prints black on white
  even with a dark theme.
- **One-tap restock.** Each row on the Restock page has a "Bought N" button: one
  tap adds what you bought to the item's count. The row then stays put with an Undo
  button, so nothing moves under your finger while you work down the list, and it
  drops off when you next open the page. An item kept in more than one place can't
  be recorded in one tap: the tap changes nothing and the row becomes a link to the
  item, so you can say where the new stock went.
- **Buying what the Restock list suggests now takes the item off it.** An item with
  only a Min quantity (or a Target no higher than its Min) used to suggest just enough
  to reach the Min, where it still counted as low and stayed listed. It now suggests
  one more, so "buy 5" can read "buy 6" on the Restock page, in the Home Assistant
  to-do list and in notifications. Set a Target to buy up to a specific number.

- **Inventory report: see what’s missing before you hand it to the insurer.**
  The **Report** page now carries a **Data completeness** card beside the warranty
  summary. It lists the key facts your items are missing — value, photo, location,
  label, warranty date and purchase date — with a missing count each, and offers a
  filter link per gap that narrows the item list to the items lacking it.

- **Security updates.** Pillow 13 fixes dozens of image-decoder flaws, some of
  them reachable just by uploading a photo, and the MCP library fixes 4 more.
  Also updates SQLAlchemy to 2.1 and the other backend and frontend libraries.
- **A data folder with something like `%20` in its name keeps working.** The
  SQLAlchemy update would otherwise have opened a different, empty database. The
  add-on's `/data` was never affected.
- **Deal with low stock and overdue maintenance from your phone.** Import the
  new *HomeHoard daily digest* blueprint (see the Documentation tab) and you get
  one notification a day, only when there is something to report, listing what
  is running low and what maintenance is overdue. Its buttons act right there:
  **Bought 11 AA batteries** adds those 11, **Done** marks the maintenance done
  and schedules the next occurrence. An old button can't do damage: it changes
  nothing once the job is done or the item is no longer low. Needs the HomeHoard
  integration and the Companion app.
- **New sensor: Restock needed**, the number of items running low, with the list
  as an attribute.
- **Sold and archived items stop nagging.** They no longer appear on the restock
  list, in overdue maintenance, on the Home Assistant calendar or in notifications.
- **Tighter vault.** Hidden items now stay out of the lists Home Assistant keeps
  (restock, recently added, checked out) even if the vault was unlocked with the
  integration's own key. Because the Dashboard reads the same data, its restock
  count and overdue lends leave them out too, even while you are unlocked. Looking
  up a hidden item by its id no longer finds it while the vault is locked.
- **The digest can say how overdue a checkout is.** The Home Assistant summary
  now carries a whole-days-overdue count (`daysOverdue`) on every checked-out
  item — 0 when not overdue — so the daily digest can show "3d overdue" and
  rank the most overdue items.

## 1.1.55

- Maintenance release.

## 1.1.54

- **Restoring a Home Assistant backup never has to guess.** While HA archives
  the add-on, saves are briefly refused with a clear message (reads keep
  working), so the consistent database copy in the backup is always the one a
  restore uses.
- You can change your password from the user menu.

## 1.1.53

- **Home Assistant backups no longer restart the add-on.** While it runs, the
  backup also carries a consistent copy of the database, which a restore
  prefers; a backup of a stopped add-on still contains the database. A stale
  copy left by an interrupted backup is cleaned up automatically. (Postgres
  users: keep using pg_dump.)
- **Changing your password now signs out every other session**, and API keys
  can be given an optional expiry date — enforced for the web API and the MCP
  server alike.
- HomeHoard picks up your Home Assistant time zone at start-up (override with
  `HBOX_TZ`). Stored timestamps stay UTC and item dates are never shifted; but
  overdue maintenance, expiring warranties and overdue lends now roll over at
  midnight in your zone instead of UTC.
- Stopping the add-on during the first seconds of boot is honoured instead of
  being ignored until the kill timeout.
- The web app can be installed to a phone's home screen when opened directly
  (outside Home Assistant).

## 1.1.52

- **Your lists stay current.** A list refreshes right after you save, loads no
  longer overlap and overwrite each other, and background sync stops when you
  sign out.
- Background refreshes no longer clear a bulk selection or an edit you're in the
  middle of, the list stays on screen while you filter it, and the delete
  confirmation names the items it will delete.
- The barcode scanner turns the camera off if you close it before it finishes
  starting, offers Retry when it can't start, loads its reader in advance so it
  opens faster, and says plainly when linking a code is unavailable.
- The assistant panel announces new replies to screen readers and puts focus
  where you expect when it opens and closes.
- Reports: purchase dates display correctly, the currency symbol recovers if it
  failed to load at start-up, and picker fields no longer act after you've moved
  on from them.
- **When your session expires you get a banner, not a broken page.** Signing in
  again returns you to the page you were on.
- Typing the wrong vault passphrase no longer signs you out.
- MCP tool calls now act as the household that owns the API key, and a
  read-only key stays read-only there too.
- Home Assistant discovery waits until HomeHoard is ready, and rediscovery
  updates the existing entry instead of adding a duplicate.
- Behind the scenes: the secret scanner's test allowlist is anchored to exact
  values, CI tests the integration on Home Assistant 2024.11.0 and the latest
  release, and backend dependencies are pinned.
- **Upgrades are safer.** Before migrating an existing database HomeHoard saves
  a copy to `/data/backups/pre-upgrade-*.db` (the last two are kept) and refuses
  to upgrade if that copy can't be written. Stopping the add-on during start-up
  no longer kills it mid-migration. Home Assistant backups now stop HomeHoard
  for a few seconds so the backup holds a consistent copy of your database —
  expect a brief restart during nightly backups.
- Fixed: installing on PostgreSQL no longer fails during database setup with
  "default expression is of type integer". CI now boots a fresh install against
  a real PostgreSQL on every change.
- If you run the MCP server outside the add-on with your own API key as its
  token, keyed tool calls are now rejected; the server says so at start-up.
  Leave the token unset to use the integration token.
- **Keyboard and screen-reader users can now get around.** Item, bin and
  location cards are real links with a visible focus ring; every page has a
  heading and its own browser-tab title, focus moves to it when you change
  page, Back restores your scroll position; the account menu closes with Esc
  or a click outside; notifications are announced, pause while you hover
  them, and old errors clear when you change page; photos have descriptions;
  maintenance status reads "Overdue"/"Done"/"Scheduled" rather than relying
  on colour; the sign-in form works with password managers and Enter.
- Confirmation dialogs close when you navigate away instead of lingering over
  the next page. If the server fails or the network drops mid-chat you get a
  clear message, and one garbled line from the AI no longer cuts off the reply.
- Settings that fail to load now say so and can be retried, with Save disabled
  until they do, so a network hiccup can't overwrite your real AI or chat
  settings with defaults. Vault status failures are shown instead of hidden.
- The "move an existing item" and scan-to-link pickers search all your items
  instead of stopping silently at 500, and Duplicates says when it only
  checked part of a large inventory.
- Sign-up, profile and location forms reject malformed input with a clear
  message instead of a server error, and the built-in Home Assistant and
  local account addresses can no longer be claimed. The login response no
  longer includes the unused `attachmentToken` field.
- Faster page loads in open/ingress mode: the legacy-password safety check
  runs once per user instead of on every request, and a busy database no
  longer turns a valid API-key request into an error.
- Locations and the Home Assistant summary load faster for large households
  (counts come from the database instead of loading every item), hidden items
  no longer show up in the summary's per-location counts while the vault is
  locked, a corrupted location hierarchy can't crash the location tree, and
  the HA calendar accepts start/end times with any UTC offset.
- The assistant no longer passes internal error details (which could include
  connection strings) to the AI model or into chat history when a tool fails;
  you see "internal error, ref <id>" and the same id appears in the add-on
  log. Validation messages still come through so the assistant can correct
  itself.
- A notifier that fails to send now logs a warning with the error type and
  provider, never the URL or its token. Login and registration rate limits
  are covered by tests (the limit applies per server worker, so the effective
  limit is twice the configured value).
- The app's initial download is about 19% smaller: the scanner, search,
  create and bug-report dialogs load on demand.
- Behind the scenes: CI now boots the container on an older database to prove
  an upgrade takes a backup first and keeps your data, checks that stopping
  during start-up exits cleanly and that the voice/MCP server comes back after
  a crash; the container healthcheck follows `HBOX_PORT`; the Documentation
  tab gains "Backup and restore" and "Time zone" sections and the voice-sentence
  install steps, and corrects where data is stored (`/data`) and what
  `log_level` hides; chat sessions, background jobs, AI suggestions and
  notifiers all use the shared household check and the cross-household test
  now covers them, foreign ids in request bodies, and another member's
  notifiers.

## 1.1.51

- **Read this before updating: quantities are now exact decimals.** On first
  start after the update HomeHoard rebuilds its quantity tables and rounds every
  stored quantity to 3 decimal places, so a large inventory can take a little
  longer to come up once. Afterwards 0.1 + 0.2 really is 0.3, and a quantity
  with more than 3 decimals (or a yes/no value) is rejected with a clear error
  instead of being stored as-is.
- **Timestamps from the API now carry an explicit UTC offset** (`+00:00`).
  If you wrote an automation or script that parses HomeHoard dates, check it
  still does. Dates in the app no longer show a day early west of UTC.
- **The MCP (assistant/voice) server restarts itself if it crashes**, instead of
  staying down until you restart the add-on, and `/ready` reports whether it is
  up.
- New option `mcp_require_key`: turn it on to require an API key for every MCP
  request, even from inside Home Assistant. Off by default, so nothing changes
  unless you set it.
- **Security fixes.** Read-only API keys are now enforced on every route, not
  just most of them. Printing QR labels no longer runs script hidden in an item
  name. The barcode lookup URL is validated before it is used. Error messages
  no longer echo internal details such as AI provider responses.
- If login is disabled and HomeHoard is reached outside Home Assistant, the app
  and the log now warn you that anyone who can reach that port has full access.
- **Easier to use with a keyboard, touch screen or screen reader:** larger tap
  targets, labelled icon buttons, dialogs that keep focus and close with Esc,
  list rows you can tab to, and error messages that are announced.
- Detail pages show loading, error and not-found states instead of a blank
  screen, a mistyped address shows a proper not-found page, and buttons say what
  they are doing while they work ("Saving…").
- Faster: location and bin lists load in fewer queries, pages load on demand,
  and the bin item picker searches as you type.
- Home Assistant discovery retries in the background if Home Assistant isn't up
  yet when the add-on starts.
- The companion integration now needs **Home Assistant 2024.11.0 or newer**.
- You stay signed in across this update.

## 1.1.50

- **New: a vault for items you'd rather nobody saw.** Mark an item hidden and it
  disappears from every list, search, count, price total, export, HA sensor,
  notification and assistant answer until you unlock it with a passphrase you
  set. Ask the assistant to "unhide my items", give the phrase, and they stay
  visible until you say "lock" (or log out, or 12 hours pass). Unlocking applies
  to the session you did it in, so unlocking on a laptop doesn't reveal anything
  on a phone, and an API token never inherits it.
- **If you forget the vault passphrase, it cannot be recovered** — it is stored
  only as a hash. You can reset the vault, but doing so **permanently deletes
  everything in it**; the reset previews a count first and needs an explicit
  confirmation. It deletes rather than re-keying deliberately, so that an owner
  cannot simply re-key their way into reading it.
- **The vault is access control inside the app, not encryption.** Hidden items
  are still stored as ordinary rows, so anyone with your database file, a backup
  or an admin API token can read them regardless. And if you unlock by chatting
  with the assistant, the passphrase goes to your LLM provider and stays in the
  chat history — unlock from the UI if that matters to you.

- **HomeHoard now checks its settings before it starts.** If something is wrong
  — a typo in an option, a port already in use by the MCP server, an unusable
  database URL — it says so in the log, lists *every* problem at once, and stops
  instead of starting up and failing later in a way that looks like a bug.
- **Read this before updating if you edited options by hand.** A setting that
  isn't a valid yes/no (something like `maybe`) used to be quietly treated as
  "no". It is now an error, so an add-on that has been running on a typo will
  refuse to start until you correct it. The log names the option and what it
  accepts. Options set through the Configuration tab are unaffected.
- The startup log now shows which settings are non-default and where each came
  from (add-on option, environment, or built-in), which is the fastest way to
  answer "but I set that". Passwords, keys and database URLs are redacted —
  including credentials embedded in a provider URL.
- Fixed: with an incomplete options file, self-registration could be left
  enabled when it should have been off.

## 1.1.0 — Stable release

A stability milestone bringing this cycle's work together.

- **Faster capture.** Scan a barcode to create a bin, snap a photo when creating an
  item, and stock the same item in a bin more than once (quantities combine). Camera
  photos now save the right way up, and search no longer jumps you off the item
  you're on.
- **One database, one AI setup across your apps.** Auto-provision HomeHoard's database
  on the **Shared PostgreSQL** add-on (opt-in — `use_shared_postgres`), copy AI provider
  settings between HomeHoard / Edibl / myMeal (optionally including the key), and a
  Database-page helper for pointing all three at one Postgres.
- **MCP, reachable and safe.** Expose the MCP server outside Home Assistant behind
  per-client, revocable API keys (`mcp_expose_external` + a new mapped port). Every key
  now has an **access class — Read-Only or Read-Write** — and a scope (Full / REST /
  MCP), enforced on both the API and the MCP tools.
- **Report a bug from chat.** The assistant walks you through a short report and opens
  a prefilled GitHub issue; streaming replies are a Settings toggle.
- **Understand scanned barcodes (1D + 2D).** Items now carry a product barcode,
  and scanning distinguishes 1D product codes (UPC/EAN/Code128…) from 2D codes
  (QR/DataMatrix…). Scanning a code you've saved on an item jumps straight to it.
  With the new `barcode_lookup` option on, scanning an unknown product identifies
  it online (product DB → Open Food Facts → Ollama web-search) and prefills the
  new item's name — all still optional and off by default; scans resolve your own
  tags and items offline either way. New `barcode_lookup` / `barcode_db_key`
  add-on options. You can also type or paste a barcode straight onto an item from
  its detail page, and the barcode now round-trips through CSV import/export
  (new `HB.barcode` column).

## 1.0.10

- **The same item in multiple places.** An item can now be stocked across several
  bins/locations with a quantity in each (e.g. "20 AA batteries: 8 in the kitchen
  drawer, 12 in the garage bin"), rolling up to a total. The item page has a
  **Placements** section to add, edit, move, and remove placements; a bin or
  location now shows each item's quantity **there**; and item cards note "in N
  places". Assist/MCP can add a placement and read where things are stocked by
  voice. Existing items are migrated automatically (each becomes one placement),
  and single-placement items work exactly as before.

## 1.0.8

- **Multi-user behind Home Assistant.** Each HA user now gets their own HomeHoard
  identity (auto-provisioned from the ingress sign-in), all sharing one
  household — so items, bins, and locations are shared but identity is
  per-person. The **first** user is the **owner** and can change household config
  (API keys, household name/currency, invitations); everyone else is a **member**
  with full inventory use. Trust boundary enforced: the identity headers are
  honored only from the Home Assistant Supervisor proxy — a forged header from a
  directly published port is ignored. Standalone installs are unchanged.

## 1.0.0
- **First stable release.**
- **Nested locations / multi-site support** — sites (homes, storage lockers,
  rentals) with rooms, shelves, and bins nested inside, as a navigable tree.
- **Free-text create flow** — natural-language quick-add, create-on-the-fly
  bin/location pickers, and one-tap suggested placements.
- **Bulk item actions** (move / label / archive / delete).
- **API tokens + in-app Home Assistant page** so a standalone (auth-enabled)
  instance can connect the HA integration; the integration now sends its token
  on every call (sensors **and** calendar).
- **`suggest_placement` MCP tool** — "where should this go?" (13 MCP tools).
- MCP + an LLM Assist pipeline is now the recommended voice/chat path.

## 0.2.0
- **Rebrand: Shelfie is now HomeHoard.** New name, add-on slug (`homehoard`),
  image (`ghcr.io/amantux/homehoard`), and companion integration domain
  (`homehoard`). If you ran the old add-on/integration, reinstall under the new
  name. Fresh database — start hoarding!

## 0.1.1
- **Fix: add-on failed to install (`manifest unknown`, 404).** The add-on is now
  published to GHCR under a version tag that matches `config.yaml`, so Supervisor
  can pull `ghcr.io/amantux/homehoard:<version>`.
- CI now auto-bumps the patch version on every push and publishes a matching
  multi-arch image (amd64 + aarch64 / Raspberry Pi 5).

## 0.1.0
- Initial release of the **HomeHoard** Home Assistant add-on.
- Home inventory & organization — a personal rewrite of homebox.
- Ingress UI (no separate login when `disable_auth` is on), QR codes & barcodes,
  and moving-box **bins**.
- Registers Supervisor discovery so the companion HACS integration configures
  itself automatically.
