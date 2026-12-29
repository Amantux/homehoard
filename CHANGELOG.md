# Changelog

All notable changes to HomeHoard are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.0.0/);
versions follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [Unreleased]

### Added
- **Richer printable QR label sheets.** The Print QR labels page now offers multiple layout presets: Address labels 3-up (63.5×38.1mm), Small labels 4-up (50.8×25.4mm), and Large labels 2-up (101.6×50.8mm). The large layout also prints each item's asset id under its name (an item without one prints nothing extra). The chosen layout is remembered in the browser (localStorage). The sheet prints with no page margin, so labels come out at their stated size at 100% scale; a QR image that fails to load holds printing until it is retried or deselected.
- **MCP tools sharpened (HA voice / agents).** New tools: `inventory_value`
  (what it's worth / insured vs. uninsured / by room & label), `warranties_expiring`,
  `maintenance_due`, and `describe_item` (AI web-search enrich). Clarified that
  `update_item`'s `quantity` only applies to single-location items.
- **AI item descriptions (Ollama web search).** Look an item up online and store a
  short, factual **searchable description** so search finds it by what it actually
  is (e.g. a model number → the product). Per-item **✨ Describe** on the item page,
  or **Tools → describe items missing a description** in bulk. Set an Ollama search
  key (add-on option `ollama_search_key` / `HBOX_OLLAMA_SEARCH_KEY`). The generated
  text is folded into item search. First real Alembic delta migration (`0002`).
- **Inventory report (valuation & insurance).** A new **Report** page (and Tools
  link) summarising documented value (purchase price × quantity), insured vs.
  uninsured totals, warranty status, and value broken down by location and label,
  with a full item table and a photo appendix. Print to PDF (clean print layout)
  or export CSV for your insurer. Endpoints: `GET /api/v1/reports/inventory` and
  `/reports/inventory.csv` (group-scoped).
- **Optional PostgreSQL backend.** Set `HBOX_DATABASE_URL` to a
  `postgresql+psycopg://…` URL to use an external Postgres instead of the built-in
  SQLite (still the default). `postgres://` / `postgresql://` URLs are accepted and
  normalized to the bundled psycopg 3 driver. `docker-compose.yml` ships an opt-in
  Postgres service.
- **SQLite → PostgreSQL data migration.** Move your existing data across, two ways:
  **Tools → Migrate to PostgreSQL** in the UI (paste an empty Postgres URL), or set
  `HBOX_MIGRATE_FROM_SQLITE=true` and restart once. A faithful, id-preserving,
  all-tables copy into an **empty** target (it refuses a non-empty one); the SQLite
  source is never modified.

### Changed
- **QR codes follow the vault.** `GET /qr-tags` (and by id, `/image`, `/resolve`) and `GET /barcode/<code>` no longer return a hidden item's tag, name, description, asset id or price while the vault is locked, and `POST`/`DELETE /qr-tags` on a hidden item answer 404. A code held only by a hidden item now reads as free while locked: `POST /qr-tags` and `POST /bins` answer 201, and `GET /barcode/<code>` and `GET /qr-tags/resolve/<code>` take the first tag the session may read, oldest first. A visible holder or a token in the household still answers a bare 409, with no `tag`. **An external tag's `token` is now always generated, never the code**, so it can't clash with another household's; existing tags keep theirs.
- **More routes follow the vault.** While locked, `GET /documents/<id>` (and `?thumb=1`) and `GET`/`DELETE /videos/<id>` answer 404 for a hidden item's file, as does `GET /documents/<id>` for a file with no attachment left. `GET /items/fields`, `/items/fields/values`, `/suggestions`, `/bins` (`itemCount`), `/search` (`count`), `/groups/statistics/labels`, `/groups/statistics/locations` and an item's `parent`/`children` leave hidden items out; `parentId` naming one, `POST /suggestions/<id>/accept|reject` on a suggestion about one and `DELETE /bins/<id>/items/<id>` answer 404. `GET /chat/sessions` and `/chat/sessions/<id>` return a placeholder, and an empty `toolTrace`, for any turn a tool returned a hidden item to by id, for the turns after it up to the hide, and for any turn run with the vault open or trying a passphrase. A stored trace gains a stamp of the vault's state, never returned by the API. A turn with no stamp, from before this, is withheld whole while anything is hidden. `POST /actions/*` leave hidden items alone while locked, and count only what the session can see.
- **`GET /backup`, `POST /migrate/postgres`, `POST /vault/reset`, `GET /users/refresh`, `PUT /users/change-password` and `PUT /users/self` refuse every API key** with a 403, whatever its scope or access, the integration token and relayed MCP keys among them. The first three need a signed-in owner's session or ingress. The refresh and the password change traded a key for a session that could write and take the backup. `PUT /users/change-password` is also limited per user. `POST /tokens` called with a key refuses a scope beyond its own and caps the new key's expiry at its own.
- **`POST /vault/reset` removes what it says it does.** `confirm` must be exactly `true`, in a JSON request, alongside `willDestroy`, the count the preview returned (422 without it). If the vault holds a different number by then, nothing changes and it answers 409 with a fresh preview. With no passphrase set and something hidden it answers 409 too: a first passphrase needs no old one, and opens them. Confirmed, it also deletes the hidden items' `Document` rows, files and thumbnails, any `Document` with no attachment left, and cluster suggestions naming them, and overwrites with `[Removed when the vault was reset]` chat turns whose tool result returned one, turns that called `unhide_items`, and the turns after a lookup, except those run locked after the hide. The response gains `filesLeft`, the files it couldn't remove from the disk. Non-owners no longer use up its rate limit, or that of `POST /vault/passphrase`, only a confirm counts toward its 5 an hour, and with no vault it changes nothing.
- `POST /vault/unlock`, the current phrase on `POST /vault/passphrase` and the `unhide_items` tool also draw on a per-household budget of 20 a minute and 120 an hour, twice one user's, reached only by an attempt the user's own budget allowed.
- `POST /vault/passphrase` draws on the unlock guess budget when a phrase is set, closes every open unlock on a change, and answers 422 to a phrase holding a NUL. `POST /vault/unlock` trims the phrase, as setting it always has. `DELETE /users/self` no longer answers 500 with an unlock open. Rate limits key on `X-HBOX-Acting-Key` when present, so relayed MCP callers each have their own, and with no credential behind Ingress on `X-Remote-User-Id` (trusted from the Supervisor's address only), so each Home Assistant user has their own.
- `POST /items/<id>/merge` and the `merge_duplicate_items` tool move the source's QR tags to the kept item instead of letting them cascade away; the undo payload's `moved` gains `qrTagIds`, which `POST /items/undo-merge` moves back, and the tool's preview counts them as `willCombine.qrCodes`.
- `POST /items/<id>/attachments` and `/bins/<id>/attachments` shorten a `name` (or file name) past 200 characters to 200, keeping its extension, and the stored file's name with it, rather than refusing it; `PUT` still refuses a `title` past 200.
- `POST /items/import` and `GET /items/export` round-trip a new `HB.hidden` column. `PATCH /items/<id>` answers 422 to a `parentId` that would put an item inside itself. `POST /users/logout` during a backup adds `"vaultStillOpen": true`. `GET /backup` zips only the files the snapshot's attachments name, with their thumbnails, and falls back to copying pages when `VACUUM INTO` fails on a damaged database, and to every file in the attachments folder when the copy's `documents` or `attachments` table can't be read.
- A failed provider call now reads `The AI service returned an error (ref …)`. A chat tool's stored arguments and the stored lines no longer hold a passphrase handed to `unhide_items`, and every chat tool's result about an item carries its `id`.
- Chat tools `hide_item`, `unhide_items` and `lock_items` no longer commit inside the turn's savepoint, so `POST /chat` no longer answers 500 and `/chat/stream` no longer ends in an error after them, and a failed turn leaves nothing behind. `unhide_items` draws from the same rate-limit bucket as `POST /vault/unlock`. `/vault/unlock`, `/vault/passphrase` and `/vault/reset` answer 422 to a body that isn't a JSON object, and a phrase that isn't a string counts as a wrong one.
- `GET /resolve?q=<id>` no longer resolves a hidden item while locked, and `GET /ha/summary`'s `recentItems`, `checkedOutItems` and `restock` leave hidden items out even when the credential is unlocked.
- **Schema is now managed by Alembic** (`backend/migrations/`) on both SQLite and
  Postgres, replacing the bespoke `create_all` + `_migrate` startup path. Existing
  SQLite databases are brought up to the baseline and adopted automatically on
  first start — no manual migration. Connection pooling uses `pool_pre_ping` so a
  dropped remote-Postgres connection is recycled transparently.

### Fixed
- **The full test run from the repo root no longer stops before a test.**
  `cd <repo root> && python -m pytest -q` exited 2 with
  `ERROR backend/tests - ModuleNotFoundError: No module named 'app'` and
  `no tests collected, 2 errors`, naming no failing test: `backend/pytest.ini`'s
  `pythonpath = .` and `testpaths = tests` only apply when pytest starts in
  `backend/`. The new repo-root `pytest.ini` restates them against the real paths
  (`pythonpath = backend`, `testpaths = backend/tests`), so the bare root command
  collects the backend suite — 2397 tests at 41c7ab85, the base this was fixed on
  (2414 at idea 293's head `ef47d388`). It covers only the bare form, because
  `testpaths` is ignored when pytest is given an explicit path. The Home Assistant
  integration suite now has its own
  `custom_components/homehoard/tests/pytest.ini` (`asyncio_mode = auto`) passed
  with `-c`, so `pythonpath = backend` never leaks into that venv. A collect-only
  regression test runs the root invocation on every backend test run.
  Proved cold twice at `b7a6976`: two fresh `git clone`s, each with its own
  `.venv-backend` built from `backend/requirements.txt` (`pip install
  --require-hashes`, `pytest==9.2.0`), then `python -m pytest -q` from the repo
  root. Both runs exited 0 with `2386 passed, 12 skipped` — 0 failed, 0 errors,
  2398 collected, and no test named twice. The 12 skips are the env-gated ones
  (Postgres-only, and the fixtures with no service behind them); a skip in this
  suite is a test that did not run, so `postgres-schema` stays a separate CI job
  rather than being trusted to the SQLite run. The rest of the gate, run as CI
  runs it: `cd frontend && npm ci && npm run build && npx vitest run` (64 files,
  664 tests, build 1.4 s), `npm run lint` (clean), `ruff check backend` (clean,
  the BLE/S608/DTZ advisory tier still exit 0), both integration legs
  (`171 passed` on the `latest` harness under Python 3.14, `171 passed` on the
  `minimum` harness under 3.12 with installed HA 2024.11.0 == `hacs.json`), and
  the `config` job (`tests/test_config_contract.py` 94 passed,
  `tools/gen_config_docs.py --check` in sync). `ruff format --check` and `mypy`
  are not this repo's gate: there is no mypy config and no CI step for either,
  and `ruff format --check` would restyle 272 pre-existing files, so neither was
  added here.

---

## [1.0.0] – 2026-07-19

First stable release.

### Added
- **Nested locations / multi-site support.** Locations form a tree — top-level
  sites (homes, storage lockers, rentals) with rooms, shelves, and bins nested
  inside. New collapsible site-tree view, full-path breadcrumbs
  (`GET /locations/<id>/path`), and path-qualified parent pickers.
- **Free-text create flow.** Natural-language quick-add ("3 AA batteries in the
  kitchen drawer"), typeahead bin/location pickers with create-on-the-fly, and
  one-tap **suggested placements** based on where similar items already live
  (`GET /items/suggest-placement`).
- **Bulk item actions.** Select items in grid or table and move, label, archive,
  or delete them in one pass.
- **Long-lived API tokens** for machine clients, managed on a new in-app **Home
  Assistant** page, so a standalone (auth-enabled) instance can drive the HA
  integration.
- **`suggest_placement` MCP tool** ("where should this go?"), bringing the Home
  Assistant MCP surface to 13 inventory tools.

### Changed
- The MCP Client + an LLM Assist pipeline is now the documented, recommended
  path for voice and chat; the no-LLM Assist sentences are an optional fallback.

### Fixed
- Home Assistant integration sends its API token on every request (coordinator
  **and** calendar), so auth-enabled standalone servers no longer show empty
  sensors/calendar; the config flow validates the authenticated endpoint.
- Guardrails on nested locations: a location can't be parented under itself or a
  descendant, and cross-group parents are rejected.

---

## [0.2.0] – 2026-07-02

### Changed
- **Rebrand: Shelfie → HomeHoard.** Renamed across the board — GitHub repo,
  GHCR image (`ghcr.io/amantux/homehoard`), Home Assistant add-on slug, HACS
  integration domain (`custom_components/homehoard`), UI, and docs. The `HBOX_`
  environment-variable prefix is retained as an internal detail. Reinstall the
  HA add-on and integration under the new name; the database starts fresh.

---

## [0.1.1] – 2026-07-02

### Fixed
- **Home Assistant add-on install failed with `manifest unknown` (404).** The
  add-on pins `image: ghcr.io/amantux/homehoard` at the version in `config.yaml`,
  but no matching image tag had been published (only `latest` + commit SHAs).
  CI now publishes a version-tagged multi-arch image so the pinned version
  always resolves.

### Added
- **Versioning & release automation.** CI auto-bumps the patch version in both
  `homehoard/config.yaml` and `custom_components/homehoard/manifest.json` on every
  push to `main`, keeping the add-on and integration versions in lockstep, then
  publishes `ghcr.io/amantux/homehoard:<version>` and `:latest`
  (linux/amd64 + linux/arm64 for Raspberry Pi 5).
- **Functional changelogs.** A root changelog (this file) plus a per-add-on
  `homehoard/CHANGELOG.md` that Home Assistant surfaces in the add-on store.
- CI `validate-addon` job asserts the add-on and integration versions match.

---

## [0.1.0] – 2026-07-02

### Added
- Initial public release: a personal rewrite of
  [homebox](https://github.com/hay-kot/homebox) in **Flask + SQLAlchemy** with a
  **Vue 3** SPA.
- **Bins** (location → bin → items); moving a bin moves its items with it.
- **QR codes & barcodes**: printable HomeHoard QR labels, plus register your own
  QR/UPC/EAN codes and scan them (native `BarcodeDetector` with a ZXing fallback
  for iOS/Safari).
- **Home Assistant**: Supervisor add-on (Ingress + discovery) and a HACS
  integration exposing inventory sensors.
- CSV import/export compatible with homebox's `HB.*` columns.
- Optional auth (disabled by default behind Ingress).

[0.1.1]: https://github.com/Amantux/homehoard/releases/tag/0.1.1
[0.1.0]: https://github.com/Amantux/homehoard/releases/tag/0.1.0
