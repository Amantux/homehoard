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
- **Daily alert digest is change-aware.** The notifier dispatch (`POST
  /api/v1/notifiers/dispatch`, normally driven by a daily HA automation) now
  records a sha256 fingerprint of the delivered digest per group. When nothing
  has changed since the last *successful* send, the run is skipped
  (`"skipped": "unchanged"`) instead of re-notifying the household; after a
  week it sends one condensed `Still open (N): …` reminder, at most weekly,
  until something changes or is resolved. A changed digest, a first send, or
  `?force=1` (owner-only) always goes out in full. A run where no notifier
  accepted the send records nothing, so the next run retries — a delivery
  failure never silences alerts. The digest payload gains an additive
  `lowStock` row list; existing keys, counts and text are unchanged, and the
  HA summary and report endpoints are unaffected.
- **Schema is now managed by Alembic** (`backend/migrations/`) on both SQLite and
  Postgres, replacing the bespoke `create_all` + `_migrate` startup path. Existing
  SQLite databases are brought up to the baseline and adopted automatically on
  first start — no manual migration. Connection pooling uses `pool_pre_ping` so a
  dropped remote-Postgres connection is recycled transparently.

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
