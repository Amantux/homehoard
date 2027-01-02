# The vault

Use the vault for items that other people must not see, for example a birthday present.

## What hidden actually means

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

## Using it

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

## Forgot the passphrase — the reset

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

## What this does and does not protect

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
- **What a locked session can still notice:** a gap in the asset IDs, and the time of the last
  change in the household, which a change to a hidden item also moves. HomeHoard does not say why.
- **Places and labels:** anyone can delete a location, bin or label that a hidden item uses,
  because HomeHoard cannot tell them about the item. The item stays, and its notes record the
  deleted place.
- **Trash:** a hidden item that you delete goes to the Trash. While the vault is locked, the Trash
  does not show it or count it. A reset deletes it.
- **CSV:** an export while locked omits hidden items. For a complete copy, unlock first. The
  `HB.hidden` column keeps them hidden when you import the file.

## Related

- [Backup and restore](Backup-and-Restore.md)
- [People and sign-in](People-and-Sign-In.md)
