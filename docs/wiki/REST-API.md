# REST API

HomeHoard's web app, the Home Assistant integration and the MCP server all use this API. You can use
it for your own scripts.

## Sign in to the API

1. In HomeHoard, open **Home Assistant** in the sidebar. Under **API keys**, create a key with the
   scope **REST only** or **Full**. For a script that only reads, set **Access** to **Read only**.
2. Send the key with each request:

```bash
curl -H "Authorization: Bearer <your API key>" "http://<host>:7745/api/v1/items?pageSize=5"
```

If sign-in is off (the Home Assistant add-on's default), the API needs no key. Do not publish its port.

## Main routes

The JSON REST API is under `/api/v1` and follows the homebox routes, for example `/items`,
`/items/{id}` (GET/PUT/PATCH/DELETE), `/items/import`, `/items/import/preview`,
`/items/import/undo`, `/items/import/sample`, `/items/export`, `/locations`,
`/locations/tree`, `/labels`, `/groups/statistics`, `/users/login`, `/users/self`,
`/notifiers`, `/qrcode`, `/status`. `/reports` lists the reports; `/reports/{id}` and `/reports/{id}.csv` give one,
for example `/reports/inventory.csv`.

`POST /actions/<name>` starts a maintenance action from the **Tools** page: `ensure-asset-ids`, `ensure-import-refs`,
`zero-item-time-fields`, `set-primary-photos`, `generate-thumbnails` or `sweep-orphan-files`.

## Thumbnails

A `photo` upload also makes a JPEG thumbnail (maximum 400px on the long
edge). `GET /documents/{id}?thumb=1` returns it, or the original if there is no thumbnail.
HomeHoard makes thumbnails only from JPEG, PNG, WebP and GIF. To add thumbnails to older
photos, use `POST /actions/generate-thumbnails`. It returns `{generated, skipped}`, and you
can run it again safely.

## Vault

| Method | Path | Description |
|---|---|---|
| GET | `/vault/status` | `{configured, locked, hiddenCount, unlockedUntil}`. `hiddenCount` is `null` while a vault with a passphrase is locked, with items in it or not |
| POST | `/vault/passphrase` | Set (`{phrase}`) or change (add `{currentPhrase}`). A change closes all unlocks and counts against the unlock limit. Owner only |
| POST | `/vault/unlock` | `{phrase}` → unlock (see [The vault](The-Vault.md#using-it)). 403 if wrong, 409 if no passphrase is set |
| POST | `/vault/lock` | Lock the vault now |
| POST | `/vault/reset` | Preview. With `{"confirm": true, "willDestroy": <the preview's value>}` as JSON, **deletes every hidden item** and the passphrase. 409 if it changed. Signed-in owner only: API keys get a 403 |

To hide an item, use `PATCH /items/{id} {"hidden": true}`. `GET /items?onlyHidden=true` lists
the hidden items while the vault is unlocked, and nothing while it is locked.

## Trash

Each `DELETE` of an item, bin or location answers `204` with the header
`X-HomeHoard-Trash-Id`:

| Method | Path | Description |
|---|---|---|
| GET | `/trash` | What was deleted, newest first |
| POST | `/trash/{id}/restore` | Put it back with the same ids. `notices` says what could not go back as it was |
| DELETE | `/trash/{id}` | Delete it for good |
| POST | `/trash/empty` | Preview. With `{"confirm": true, "willDelete": <the preview's count>}`, delete everything for good. 409 if the count changed |

## Bins and QR codes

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

## Search, checkouts and Home Assistant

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
