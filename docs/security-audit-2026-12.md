# HomeHoard — Application Security Audit

> **Status:** every finding below was fixed or decided in v1.1.65; see the
> remediation table. The reproduction detail is kept as a record.

| | |
|---|---|
| Target | `Amantux/homehoard`, commit `b46a1f2` (v1.1.62). `origin/main` moved to `14918d6` (v1.1.64) during the audit; the delta is UI and Lovelace-card only and does not change any finding (checked with `git diff --stat`). |
| Date | 2026-12-25 |
| Type | White-box source review plus non-destructive local reproduction. No source was modified. No production system, published image or third-party host was touched. |
| Result | 1 High, 6 Medium, 15 Low, 2 Informational. No Critical. No SQL injection, command injection, path traversal, unsafe deserialization, stored XSS, cross-household IDOR, or locked-vault leak was found. |

---

## Remediation status (updated 2026-12-25)

All findings were addressed in pull request #145, released as v1.1.65, except
where marked. Each fix has a test that fails when its guard is removed.

| Finding | Status | Note |
|---|---|---|
| HH-01 MCP duplicate `Authorization` header | Fixed | Duplicate header is a 400; the relayed key is the one the guard validated. |
| HH-02 MCP keyless default, open mode trusts every peer | Fixed, with one accepted exception | Standalone: key required when sign-in is on; unsafe binds refuse to start. Add-on open mode: only the ingress peer and loopback are keyless on REST. **Accepted:** the add-on keeps MCP keyless on the Home Assistant network by default so Assist works with no setup (owner decision); `mcp_require_key` turns keys on. |
| HH-03 No release gate | **Not changed (owner decision)** | Release pipeline gates are left as they were. |
| HH-04 AI merge confirmation in the prompt only | Fixed | Chat can only propose; MCP merge needs a one-time token; both have undo. A model that follows injected text across two MCP calls can still merge, and undo is the backstop. |
| HH-05 PNG decompression bomb | Fixed | 40-megapixel cap before decode. |
| HH-06 `/app` writable by the app user | Fixed | Root-owned; asserted in the smoke test. |
| HH-07 Open-mode CSRF, no Host check | Fixed | JSON content type, `Sec-Fetch-Site`, Host validation. |
| HH-08 Unpinned CI scanners | Fixed | Pinned with checksums. |
| HH-09 Chat sessions shared across the household | Fixed | Per user; legacy chats owner-only. |
| HH-10 Provider key sent to a changed URL | Fixed | A new address needs a fresh key. |
| HH-11 JWT lifecycle | Fixed | Sign-out revokes, 30-day refresh cap, password to change email. |
| HH-12 72-byte bcrypt limit, vault passphrase rules | Fixed in part | Limits and a database-backed vault lockout. Other rate limits are still per worker; no hash-scheme migration. |
| HH-13 Standalone registration defaults | Fixed | Closes after the first account. A first visitor can still claim a fresh exposed install. |
| HH-14 Membership lifecycle | Fixed | API plus the Household page. |
| HH-15 Notifier SSRF guard | Fixed | |
| HH-16 Discovery trust | Fixed in part | Slug pinning and allow-list; no DSN host check. |
| HH-17 migrate-postgres error text | Fixed | |
| HH-18 Races | Fixed | Row locks; not exercised under concurrency on Postgres. |
| HH-19 Orphan files | Fixed | Deleted with their owner; sweep action for old ones. |
| HH-20 Dependency hashes, image signing | Fixed | Hash-locked install; provenance attestation (non-blocking, first run is on release). |
| HH-21 Add-on privilege | Fixed in part | `/share` mapping removed; the manager role stays for shared Postgres. |
| HH-22 Card `innerHTML` | Fixed | |
| HH-23 Attachment retype | Fixed | |
| HH-24 Minor items | Fixed | Negative maintenance costs are still accepted. |

---

## 1. Executive summary

HomeHoard has clearly been through several hardening rounds, and it shows. Every
REST route was inventoried: the only unauthenticated ones are the five that are
meant to be. Every object lookup by id is scoped to the caller's household,
including ids nested in request bodies. A locked vault returned nothing across 55
read surfaces and 17 write routes. Uploads cannot become stored XSS. Secrets are
generated once, stored `0600`, redacted from logs and never returned by the API.
All GitHub Actions are pinned to verified commit SHAs and no dependency-installing
job holds a write token.

The weaknesses that remain cluster in three places:

1. **The MCP sidecar is the soft spot in the trust model.** It holds an
   owner-level token and decides on its own who the caller is.
   - **HH-01 (High, reproduced):** sending two `Authorization` headers makes the
     sidecar authenticate one key and act as a different identity. Any holder of
     a valid MCP key, including a read-only key from another household, can read
     and write the founding household.
   - **HH-02 (Medium):** by default the sidecar needs no key at all, even when the
     REST API requires login. Anything that can reach port 7766 is the household
     owner.
2. **The AI assistant can delete data on the say-so of text it reads (HH-04,
   Medium).** The "confirm before merging" step is a prompt instruction, not a
   server check. Item names and notes are attacker-writable by any household
   member, CSV import or MCP client.
3. **Nothing stands between a merge and every user's next update (HH-03,
   Medium).** Main has no required checks and no required review. Machine-written
   `[forge]` PRs merge under the owner's own account, and every push publishes
   `:latest` to an add-on that holds the Supervisor `manager` role.

One availability issue is cheap to exploit and cheap to fix: a 353 KB PNG makes
the thumbnailer allocate about 1 GB (**HH-05**, reproduced).

Scanner output was checked rather than trusted. The open Pillow advisory, all
three `npm audit` results and all three open CodeQL alerts are not exploitable
here (§7).

**Recommended order:** HH-01 and HH-05 first (small, self-contained, high value),
then HH-02 and HH-04, then decide the release-gate question in HH-03.

---

## 2. Architecture and threat model

### 2.1 Components

| Component | Technology | Notes |
|---|---|---|
| REST API | Flask 3.1, SQLAlchemy 2.1, gunicorn (2 workers) | `backend/app`, about 14k lines. The only implementation of domain logic. |
| Database | SQLite (WAL) by default; optional Postgres via psycopg 3 | Alembic migrations run in-process at boot under a file lock. |
| SPA | Vue 3 + Vite, hash routing | Served by Flask. Bearer token in `localStorage`. No cookies. |
| MCP sidecar | FastMCP over SSE, uvicorn, port 7766 | `backend/mcp_server.py`. Proxies to REST on loopback. |
| AI assistant | In-app chat with 15 tools; providers Ollama / OpenAI-compatible / Anthropic | `backend/app/services/ai/`. Background jobs for categorise and enrich. |
| HA integration | `custom_components/homehoard` | Polls REST with the integration token; services, voice intents, actionable notifications, Lovelace card. |
| Packaging | Docker image on GHCR; HA add-on (`homehoard/config.yaml`) | Ingress on 7745; `hassio_role: manager`; root entrypoint drops to uid 1000 with gosu. |
| CI/CD | GitHub Actions: `CI/CD`, `Security scan`, `HA validate` | Auto-bumps the version on every push to main, builds multi-arch images, creates a release. |

### 2.2 Identities and credentials

| Credential | Issued by | Grants |
|---|---|---|
| Login JWT (HS256, 72 h) | `/users/login` | The user's household, read and write. |
| API key `hh_…` | Household owner | Scope `full` / `rest` / `mcp` / `debug` × access `read` / `write`. Acts as the minting owner. |
| Integration token | Entrypoint at boot, file `.integration_token` | Owner of the shared household, full scope, no expiry. Used by the HA integration and by the MCP sidecar. |
| HA ingress identity | `X-Remote-User-*` headers from peer `172.30.32.2` only | Auto-provisioned per-HA-user account. |
| Open mode (`DISABLE_AUTH`) | Configuration; the add-on default | Any request with no credential is the shared owner. |
| Vault unlock | Passphrase, per credential | Visibility of hidden items for that credential. |
| Instance admin | Implicit: owner of the earliest household | `/backup`, `/migrate/postgres`, AI provider settings, `debug` keys. |

### 2.3 Sensitive assets

Inventory contents (what a household owns, where it is, what it is worth);
vault-hidden items; uploaded receipts and photos; password hashes; the signing
key; the integration token; AI provider and barcode API keys; the Postgres DSN;
the Supervisor token (manager role); the GHCR publishing path.

### 2.4 Trust boundaries

```
 Browser ──(HA ingress, 172.30.32.2)──┐
 Browser ──(published port, bearer)───┤
 HA Core integration ──(token)────────┼──▶ REST :7745 ──▶ SQLite/Postgres, /data
 Other add-ons on the hassio net ─────┤        ▲                    
 MCP clients / HA Assist ──▶ MCP :7766 ─(integration token + X-HBOX-Acting-Key)
 REST ──▶ AI provider, barcode DB, web search, Supervisor API   (outbound)
 GitHub push ──▶ Actions ──▶ GHCR :latest ──▶ every add-on install
```

The boundary that carries the most risk is MCP → REST: the sidecar authenticates
callers itself and then speaks to REST with an owner token, so any disagreement
between the two about who the caller is becomes a privilege escalation (HH-01).

### 2.5 STRIDE summary

| Threat | Where it applies | State |
|---|---|---|
| **S**poofing | Ingress identity headers; MCP caller identity; Supervisor discovery | Ingress: sound (exact peer, pre-ProxyFix address). MCP: **HH-01, HH-02**. Discovery: HH-16. |
| **T**ampering | Cross-household writes; prompt-injected tool calls; release pipeline | IDOR: sound. Tool calls: **HH-04**. Pipeline: **HH-03**. |
| **R**epudiation | Who did what | MCP audit ring records a key-hash prefix. Chat sessions are household-shared and unattributed (HH-09). Forge merges are indistinguishable from the owner's (HH-03). |
| **I**nformation disclosure | Vault; other households; secrets in errors and logs | Vault and tenancy: sound when locked. Errors: sound apart from HH-17. Logs: sound apart from SQL parameters (HH-24). |
| **D**enial of service | Uploads; chat; rate limits | **HH-05**. Chat bounds and per-worker limiter noted in HH-24, HH-12. |
| **E**levation of privilege | Read key → write; member → owner; app user → root | Read-only enforcement: sound on REST; bypassed via **HH-01**. Roles: sound. Container: HH-06. |

OWASP references used: Top 10 (2021), API Security Top 10 (2023), Top 10 for LLM
Applications (2025).

---

## 3. Attack surface inventory

| Surface | Exposure | Authentication | Findings |
|---|---|---|---|
| REST `/api/v1/*` (about 120 routes) | Ingress; hassio network; published port when standalone | Bearer JWT or key; ingress identity; open mode | HH-02, HH-07, HH-11–14 |
| Unauthenticated REST: `/status`, `/ready`, `/currency`, `/users/login`, `/users/register` | Same | None, by design | HH-13, HH-24 |
| MCP SSE `:7766` (24 domain tools, 4 debug tools) | hassio network; host loopback in compose; LAN if mapped | None by default; key when `mcp_expose_external` or `mcp_require_key` | **HH-01**, HH-02, HH-04 |
| File uploads (`/items/<id>/attachments`, `/bins/<id>/attachments`, videos, CSV import) | Any member with write | As REST | HH-05, HH-19, HH-23 |
| AI chat `/chat`, `/chat/stream`; jobs | Any member; jobs owner-only | As REST, 30/min | HH-04, HH-09 |
| Admin: `/backup`, `/migrate/postgres`, `/settings/ai*`, `/db/target` | Instance admin, signed-in only (no API keys) | JWT or ingress + role + vault unlocked | HH-10, HH-17 |
| Outbound HTTP: AI providers, barcode DB, Open Food Facts, web search, notifiers, Supervisor | From the container | n/a | HH-10, HH-15, HH-16 |
| HA integration: config flow, coordinator, services, notification actions, Lovelace card | HA Core | Integration token | HH-16, HH-22 |
| Supervisor API (`manager` role), `/share` (rw) | From the container | `SUPERVISOR_TOKEN` | HH-21 |
| Build and release pipeline | GitHub | Owner account; `GITHUB_TOKEN` | HH-03, HH-08, HH-20 |

---

## 4. Prioritized vulnerability register

| ID | Title | Severity | Confidence | CVSS 3.1 | Effort |
|---|---|---|---|---|---|
| HH-01 | MCP: duplicate `Authorization` header makes a keyed caller act as the owner-level integration token | **High** | Confirmed (reproduced) | 8.1 | S |
| HH-02 | MCP needs no key by default, and open mode trusts every peer on the container network | Medium (High if the port is LAN-reachable) | Confirmed (code) | 8.1 adjacent | M |
| HH-03 | No review or required check between a merge and a published `:latest` image | Medium | Confirmed | n/a | M |
| HH-04 | AI tools: destructive merge is gated only by the prompt (chat) or not at all (MCP) | Medium | Confirmed (scripted model) | 5.4 | M |
| HH-05 | Thumbnailer decompression bomb: about 1 GB RAM from a 353 KB upload | Medium | Confirmed (reproduced) | 6.5 | S |
| HH-06 | `/app` is writable by the unprivileged user but executed by root | Medium | Confirmed (code); runtime unverified | 6.7 local | S |
| HH-07 | Open mode accepts cross-site `text/plain` JSON; no `Host` validation | Medium (standalone open mode only) | Confirmed server-side | 6.5 | S |
| HH-08 | CI scanners fetched unpinned and fail open | Low | Confirmed | n/a | S |
| HH-09 | Chat sessions are shared household-wide; a member can steer another member's assistant | Low | Probable | 3.5 | M |
| HH-10 | Stored AI provider key is sent to whatever base URL the admin supplies | Low | Confirmed (code) | 2.7 | S |
| HH-11 | JWTs survive logout, refresh indefinitely, and can change the login email without a password | Low | Confirmed | 3.7 | M |
| HH-12 | Passwords truncated at 72 bytes; vault passphrase has no minimum; limiter is per-worker memory | Low | Confirmed | 3.1 | S–M |
| HH-13 | Standalone defaults: open registration, first registrant is permanent instance admin | Low | Confirmed | 5.3 on a fresh exposed install | S |
| HH-14 | Invitations cannot be listed or revoked; members cannot be removed | Low | Confirmed | n/a | M |
| HH-15 | Notifier SSRF guard does not inspect the effective target (latent) | Low | Guard bypass confirmed; impact unverified | n/a today | S |
| HH-16 | Supervisor discovery is trusted loosely (HA config flow; shared-Postgres provisioning) | Low | Unverified / Probable | n/a | S |
| HH-17 | `/migrate/postgres` returns driver error text and works as an internal port probe | Low | Confirmed | 2.7 | S |
| HH-18 | Lost-update races in holdings, checkout and first-owner provisioning | Low | Probable | n/a | M |
| HH-19 | Deleting an item or bin leaves its attachment files on disk | Low | Confirmed | n/a | S |
| HH-20 | Python dependencies not hash-locked; published images unsigned | Low | Confirmed | n/a | M |
| HH-21 | Add-on holds more privilege than the default configuration uses | Low | Confirmed | n/a | S |
| HH-22 | Lovelace card writes some values into `innerHTML` unescaped | Low | Confirmed (code); not exploitable from this backend | n/a | S |
| HH-23 | Retyping an attachment as "video" serves it inline | Info | Confirmed | n/a | S |
| HH-24 | Minor hardening items (grouped) | Info | Mixed | n/a | S each |

Effort: S = under half a day, M = one to two days, including tests.

---

## 5. Detailed findings

### HH-01 — MCP: duplicate `Authorization` header makes a keyed caller act as the integration token

- **Severity:** High. **Confidence:** Confirmed, reproduced end to end on loopback.
- **CVSS 3.1:** 8.1 (`AV:N/AC:L/PR:L/UI:N/S:U/C:H/I:H/A:N`).
- **CWE-290** (authentication bypass by spoofing), **CWE-863**. **OWASP** API1:2023, API5:2023, A01:2021.
- **Files:**
  - `backend/mcp_server.py:983-987` — the guard builds `hdrs = dict(scope.get("headers") or [])`. With repeated headers the **last** one wins, and that is the key it authenticates and authorises.
  - `backend/mcp_server.py:60-85` — `_caller_headers()` reads `req.headers.get("authorization", "")`. Starlette returns the **first** one. If it does not start with `hh_`, the function returns `{}`.
  - `backend/app/auth.py:429-449` — with no `X-HBOX-Acting-Key`, REST runs the call as the integration token itself: owner, write, shared household.
- **Root cause:** two components each parse the caller's credential independently, and the relay fails open (no acting key means "act as the sidecar").
- **Preconditions:**
  1. Auth is on, so the sidecar holds the integration token.
  2. The attacker can reach port 7766 and holds any valid `mcp` or `full` key. Any household owner can mint one, and registration is on by default outside Home Assistant.
  3. Where MCP keys are not required at all, this adds nothing: the endpoint is already open (HH-02).
- **Impact:**
  - Another household's key reads and writes the founding household. A **read-only** key gains every read tool there; a write key gains every write tool, including `merge_duplicate_items` (deletes a row) and `hide_item`.
  - The caller inherits the integration token's vault-unlock state instead of its own.
  - On a single-household install the gain is limited to that vault-state swap and to a read-only key becoming effectively write.
- **Evidence:** a loopback script ran the real Flask app and the real `_guard(mcp.sse_app())` under uvicorn with two households.
  - Control, household B's read-only key: `search_inventory` returned only B's item.
  - Attack, headers `Authorization: Bearer x` then `Authorization: Bearer <B's read-only key>`: the same call returned the founding household's item.
  - With B's write key: `update_item` returned "Updated …" and the founding household's row changed in the database.
  - Tested on mcp 1.27.0. The repository pins 1.30.0, which was not tested; the mismatch is in this repository's own code, so I expect the same result.
- **Remediation:**
  1. In `_guard`, reject any request carrying more than one `authorization` header.
  2. Make the guard the single source of truth: stash the key it validated in the ASGI `scope` and have `_caller_headers` read that instead of re-parsing.
  3. Fail closed in the relay: when the sidecar holds a token and the guard authenticated an API key, never fall back to `{}`.
- **Regression tests:** drive the real guard and `sse_app` with two `Authorization` headers in both orders; expect 400, or that REST receives an acting key equal to the one the guard validated. Assert a cross-household search returns nothing. Mutation-check by removing the duplicate-header rejection.
- **Effort:** S.

### HH-02 — MCP needs no key by default, and open mode trusts every peer on the container network

- **Severity:** Medium; High wherever port 7766 or 7745 is reachable from a LAN. **Confidence:** Confirmed by code reading; not exercised against a running add-on.
- **CVSS 3.1:** 8.1 base (`AV:A/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:N`). Rated Medium because the default exposure is the Home Assistant internal network, which the project documents as trusted.
- **CWE-306**, **CWE-1188**. **OWASP** API2:2023, A05:2021, A07:2021.
- **Files:**
  - `backend/mcp_server.py:1033-1039` — domain tools are authenticated only `if external or require_key`, or when a static server token is set. All three default off (`backend/app/settings.py:389-403`).
  - `backend/app/settings.py:382` — `MCP_HOST` defaults to `0.0.0.0`.
  - `docker-entrypoint.sh:171-182, 272-279` — with auth **on**, the entrypoint mints the integration token and hands it to the sidecar. A keyless MCP caller then acts as owner while the REST API in the same container demands a login.
  - `backend/app/auth.py:392-394` — in open mode, the shared-owner fallback applies to **any** peer, not only the ingress proxy or loopback. `_warn_open_mode_exposure` only logs.
  - `docker-compose.yml:14` publishes MCP on host loopback; `:44-46` says a token is required when binding to `0.0.0.0`, but nothing enforces it.
- **Root cause:** "reachable on the internal network" is treated as equivalent to "authorised as owner", and the MCP default does not follow the REST auth setting.
- **Preconditions and impact:**
  - **Add-on, default config:** any other add-on or container on the hassio network has full owner access through REST `:7745` and MCP `:7766`. Setting `disable_auth: false` closes REST but not MCP.
  - **Standalone compose, auth on:** any local process on the Docker host reaches MCP on `127.0.0.1:7766` with owner rights, bypassing the login the operator believes protects the data.
  - **Port mapped to the LAN without `mcp_expose_external`:** the whole LAN is owner. Only a startup NOTE warns about this (`mcp_server.py:1158-1162`).
  - A read-only MCP key is meaningless while the endpoint is open: drop the key and the call is treated as write (`_request_access` returns `None` for keyless).
- **Remediation:**
  1. Default `MCP_KEY_REQUIRED` to true whenever `DISABLE_AUTH` is false. Advertise an MCP-scoped key over Supervisor discovery so Assist still works without setup.
  2. In open mode under the Supervisor, restrict the keyless fallback to the ingress peer and loopback. The HA integration and the sidecar already authenticate by token or loopback, so nothing legitimate depends on the wider trust.
  3. In the add-on, read `network` from `/addons/self/info` and refuse to serve MCP when 7766 is host-mapped while `mcp_expose_external` is off.
  4. Default `MCP_HOST` to `127.0.0.1` outside Home Assistant.
- **Regression tests:** sidecar with auth on and no key → `tools/call` returns 401. Open-mode REST request from a non-ingress, non-loopback peer under a simulated Supervisor → 401. Mutation-check each guard.
- **Effort:** M (the discovery change needs care to avoid breaking existing installs).

### HH-03 — No review or required check between a merge and a published `:latest` image

- **Severity:** Medium. **Confidence:** Confirmed.
- **CWE-284**, **CWE-1357**. **OWASP** A08:2021, CICD-SEC-1 (insufficient flow control).
- **Evidence:**
  - Branch protection on `main` contains only `allow_force_pushes: false` and `allow_deletions: false`. There are no required status checks, no required reviews, no rulesets and no environments. **Note:** the require-a-PR rule was removed earlier in this engagement, with the owner's approval, because it blocked the release bot's direct push. That trade-off is what this finding is about.
  - `.github/workflows/ci.yml:603-611` — every push to main runs `bump-version`, which pushes a commit with `contents: write`. `:675-746` publishes `ghcr.io/amantux/homehoard:<version>` and `:latest`. `:752-779` creates the release.
  - `[forge]` PRs are opened and merged under the owner's own account by an external automation. Twelve sampled merged forge PRs had zero reviews. `git log --first-parent origin/main` also shows 188 agent-authored commits pushed straight to main.
  - The `Security scan` workflow is separate and does not gate the release. `ci.yml:611` omits the `config` job from `bump-version`'s `needs`, so a release can ship while the configuration-contract job is red.
- **Preconditions:** an automated agent produces a harmful or broken change that passes tests (through prompt injection, a poisoned dependency suggestion, or an ordinary mistake), or the owner credential the agents use is compromised.
- **Impact:** the change reaches every add-on install at its next update, in a container that holds the Supervisor `manager` role (HH-21). The test jobs are the only control.
- **Remediation, in order of value:**
  1. Put `docker-build` and `release` behind a GitHub `environment` with a required reviewer or a wait timer. This keeps direct pushes and the bump bot working while adding one human decision before publication.
  2. Add required status checks on main (the CI/CD test jobs, gitleaks, dependency-review), with a bypass for the bump commit.
  3. Give forge its own identity: a GitHub App or a fine-grained token limited to `forge/*` branches and pull requests, so its actions are attributable and revocable.
  4. Alternatively publish automated merges to an `:edge` tag and promote to `:latest` manually.
  5. Add `config` to `bump-version`'s `needs`.
- **Control:** a scheduled job that fails when `branches/main/protection` lacks the expected checks.
- **Effort:** M. The owner needs to choose between options 1 and 4.

### HH-04 — AI tools: destructive merge is gated only by the prompt (chat) or not at all (MCP)

- **Severity:** Medium. **Confidence:** Confirmed with a scripted provider. Whether a production model obeys injected text was not tested and will vary by model.
- **CVSS 3.1:** 5.4 (`AV:N/AC:L/PR:L/UI:R/S:U/C:N/I:H/A:N` adjusted for the model-compliance condition).
- **OWASP LLM01** (prompt injection), **LLM06** (excessive agency). **CWE-862**, **CWE-356**.
- **Files:**
  - `backend/app/services/ai/agent.py:413` — `if args.get("confirm") is not True:` is the only gate. Nothing ties `confirm=true` to an earlier preview or to a later user turn. The tool description says "Never set confirm=true on your own", which is advice to the model, not a control.
  - `agent.py:426-428` — the tool result carries no undo payload, although the REST merge returns one (`backend/app/api/items.py:412-437, 474`).
  - `backend/mcp_server.py:318-338` — the MCP `merge_duplicate_items` tool merges in a single call with no preview, and discards the undo object.
  - Model-visible untrusted text: item name, description, notes, labels, location and bin names, `checked_out_to` (`backend/app/api/lookup.py:148-161`, `agent.py:245-257, 356`).
- **Root cause:** confirmation is expressed in the prompt rather than enforced by the server, so anything that can influence the model can supply the confirmation.
- **Preconditions:** text the model reads contains instructions. Any household member, a CSV import, or an MCP or HA client with write access can author it.
- **Impact:** an item row is deleted during an unrelated question, and its description, notes and serial are lost wherever the kept item already has values. The same pattern, with no confirm at all, lets injected text call `hide_item`, `lock_items`, `check_out_item` and `add_label_to_item`. There is no exfiltration channel: chat output is plain text, with no markdown, links or images, and no tool fetches URLs.
- **Evidence:** with a scripted provider, the user asked "where is my junk drawer?", the model called `search_items` then `merge_duplicate_items(confirm=True)`, and the source row was gone. The existing test `tests/test_agent_merge_confirm.py::test_merge_with_confirm_merges` already shows that a first call with `confirm=True` merges immediately.
- **Remediation:**
  1. Make confirmation server-side. Persist the preview (session id, keep and source ids, a nonce) and honour `confirm` only in a later user turn that matches it. Simpler still: remove `confirm` from the tool and have the chat UI render a button that calls REST `/items/<id>/merge`.
  2. Return and store the undo payload on both surfaces, and add an undo tool to MCP.
  3. Give the MCP tool the same two-step flow.
  4. Wrap tool results as clearly delimited untrusted data in the prompt.
- **Regression tests:** `run_chat` with a scripted provider that calls merge with `confirm=True` in its first turn → the source still exists. A second turn with no stored preview → still refused. MCP tool without confirm → preview returned, source exists.
- **Effort:** M.

### HH-05 — Thumbnailer decompression bomb

- **Severity:** Medium. **Confidence:** Confirmed, reproduced (Pillow 12.1.1 locally; the image pins 13.0.0).
- **CVSS 3.1:** 6.5 (`AV:N/AC:L/PR:L/UI:N/S:U/C:N/I:N/A:H`).
- **CWE-409**, **CWE-400**. **OWASP** API4:2023.
- **Files:** `backend/app/services/thumbnails.py:42-47`; callers `backend/app/api/attachments.py:78-79, 166-167`; backfill via `backend/app/api/misc.py:534-544`.
- **Root cause:** no pixel-count check before decoding. Pillow's built-in guard only *refuses* above roughly 179 million pixels; below that it warns, and `generate()` swallows every exception and warning. PNG has no reduced-size decode, so the whole image is expanded.
- **Preconditions:** any authenticated member with write access. Uploads are not rate-limited.
- **Impact:** a handful of concurrent uploads can get the add-on OOM-killed, on hosts that are often Raspberry Pi class. Repeatable at will.
- **Evidence:** a generated solid-colour 11000×11000 PNG of 352,897 bytes passed through `thumbnails.generate()`; the thumbnail was written in 1.9 s and peak RSS rose from 11 MB to 980 MB.
- **Remediation:** after `Image.open`, reject when `im.width * im.height` exceeds a cap (about 40 megapixels covers every phone camera) before any pixel data is loaded. Optionally add `im.draft()` for JPEG and a per-user upload rate limit.
- **Regression test:** a generated 9000×9000 PNG → `generate()` returns `False` and no `.thumb.jpg` exists. Mutation-check by removing the cap.
- **Effort:** S.

### HH-06 — `/app` is writable by the unprivileged user but executed by root

- **Severity:** Medium (defence in depth; needs a prior code-execution bug). **Confidence:** Confirmed in the Dockerfile; not verified inside a running container.
- **CVSS 3.1:** 6.7 (`AV:L/AC:L/PR:H/UI:N/S:U/C:H/I:H/A:H`).
- **CWE-732**, **CWE-269**.
- **Files:** `Dockerfile:40-42` (`chown -R app:app /app /data`); `homehoard/config.yaml` (`backup_pre` / `backup_post` run `python3 /app/backend/backup_hook.py`, which the Supervisor executes as root); `docker-entrypoint.sh` runs as root at every container start.
- **Impact:** code running as uid 1000 can rewrite `backup_hook.py`, the entrypoint, or a `.pyc`, and becomes container root at the next Home Assistant backup or restart. That undoes the gosu privilege drop and the careful symlink hardening in `backup_hook.py`.
- **Remediation:** leave `/app` owned by root (`chown -R app:app /data` only) and set `PYTHONDONTWRITEBYTECODE=1` or precompile at build time.
- **Control:** in the container smoke job, assert as the app user that `/app/backend/backup_hook.py` and `/app/docker-entrypoint.sh` are not writable.
- **Effort:** S.

### HH-07 — Open mode accepts cross-site `text/plain` JSON; no `Host` validation

- **Severity:** Medium for a standalone deployment running `DISABLE_AUTH=true`; not applicable when auth is on, and not reachable through the add-on's unpublished port. **Confidence:** Confirmed server-side; browser delivery not exercised.
- **CVSS 3.1:** 6.5 (`AV:N/AC:L/PR:N/UI:R/S:U/C:N/I:H/A:N`).
- **CWE-352**, **CWE-350**. **OWASP** A01:2021.
- **Files:** `backend/app/api/_validation.py:27-42` (`request.get_json(force=True)`); `backend/app/auth.py:392-394`. No `Host` or trusted-hosts check exists anywhere in `backend/app`.
- **Root cause:** open mode has no credential, so the browser's same-origin rules are the only barrier, and `force=True` accepts a body type that needs no CORS preflight.
- **Impact:** a web page the user visits can send `fetch(url, {mode: 'no-cors', method: 'POST', headers: {'Content-Type': 'text/plain'}, body: '{…}'})` and the handler runs as owner. Verified server-side: `POST /api/v1/tokens` returned 201 and `POST /api/v1/vault/passphrase` returned 200 with that content type and no credentials. Useful blind writes include registering an attacker's notifier webhook (which later receives digests) and setting a vault passphrase the owner does not know. PUT, PATCH and DELETE are preflighted and blocked. Separately, with no `Host` validation a DNS-rebinding page would get full read access, including `/backup`; this is from code reading only.
- **Existing awareness:** `/vault/reset` already requires `request.is_json` (`backend/app/api/vault.py:212-214`), and `DISABLE_AUTH` combined with CORS origins is a startup error.
- **Remediation:** in `json_body()`, require a JSON content type at least when the request has no `Authorization` header. Add an app-level check that rejects a mutating `/api/v1` request whose `Sec-Fetch-Site` is `cross-site`. In open mode, validate `Host` against the configured public URL, the Supervisor hostname and loopback.
- **Regression test:** open-mode client, `POST /api/v1/tokens` with `content_type="text/plain"` → 415 and zero token rows. Mutation-check by restoring `force=True`.
- **Effort:** S.

### HH-08 — CI scanners fetched unpinned and fail open

- **Severity:** Low. **Confidence:** Confirmed. **CWE-494**, **CWE-829**.
- **Files:** `.github/workflows/security-scan.yml:106-107` pipes Trivy's `install.sh` from the mutable `main` branch into `sh`, in a job holding `security-events: write`. `:111-123` exits 0 when the install fails and runs with `--exit-code 0`. `:141-149` downloads the gitleaks tarball with no checksum and skips the scan if the download fails. `:58` installs `pip-audit` unpinned.
- **Impact:** a compromised upstream script could run on the runner and forge or suppress SARIF results. No repository secrets exist and `contents` is read-only, so the blast radius is the Security tab. The larger practical problem is silent non-coverage: the one blocking secret scan passes when its tool fails to download.
- **Remediation:** pin Trivy and gitleaks by version and sha256, or use their SHA-pinned official actions. Treat "tool could not run" as a failure on scheduled runs.
- **Effort:** S.

### HH-09 — Chat sessions are shared household-wide

- **Severity:** Low. **Confidence:** Probable (code paths confirmed; not tested with a real model). **OWASP LLM01**, **CWE-639**.
- **Files:** `backend/app/api/chat.py:43-52, 81-86, 171` with `backend/app/api/_scoping.py:14-19`. Sessions are scoped by household only; there is no `user_id`.
- **Impact:** any member can read, delete, and post into another member's session. Their text is stored as a `user` turn and replayed as history. If the victim later chats while their vault is unlocked and the model follows the planted text, hidden-item details can be copied into fields the attacker can read (the free-text `person` on a checkout, `agent.py:368-376`, or a merge of a hidden item into a visible one, `agent.py:433-466`). Without the vault, the attacker gains only misattribution and the ability to read others' chats.
- **Remediation:** add `user_id` to `ChatSession` and scope by it. Refuse write tools in a turn that has read hidden items, or require a UI confirmation.
- **Regression test:** member B gets 404 on GET and POST for member A's session.
- **Effort:** M (schema migration).

### HH-10 — Stored AI provider key is sent to whatever base URL the admin supplies

- **Severity:** Low. **Confidence:** Confirmed by code trace. **CWE-522**, **CWE-918**.
- **CVSS 3.1:** 2.7 (`AV:N/AC:L/PR:H/UI:N/S:U/C:L/I:N/A:N`).
- **Files:** `backend/app/services/ai/provider_config.py:248-268, 302-312`; `backend/app/api/misc.py:338-363, 383-401`; `backend/app/services/ai/url_guard.py:33-43`.
- **Impact:** the instance admin can make a write-only secret readable by pointing the base URL at a listener and probing with a blank key field. That includes keys the operator supplied through environment or add-on options, which the admin role was never meant to read. The URL guard blocks only link-local addresses by design, so the admin also has limited SSRF to loopback and LAN hosts, with only parsed model names reflected.
- **Remediation:** when the submitted base URL differs from the stored one, require a fresh key in the same request, in the probe, the save and the job override alike.
- **Regression test:** probe with a new `baseUrl` and no `apiKey` → the outbound request carries no `Authorization` header.
- **Effort:** S.

### HH-11 — JWT session lifecycle

- **Severity:** Low. **Confidence:** Confirmed. **CWE-613**. **OWASP** A07:2021.
- **Files:** `backend/app/api/users.py:153-177, 186-210`; `backend/app/auth.py:53-56`; `backend/app/settings.py:298`.
- **Impact:** a stolen JWT keeps working after logout (verified: `GET /users/self` returned 200 after `POST /users/logout`). It can be renewed forever through `/users/refresh`, with the old token still valid. It can change the account's login email with no password. The only kill switch is a password change.
- **Remediation:** add a per-user `sessions_valid_after` timestamp bumped on logout, reusing the existing `password_changed_at` check. Cap refresh chains with an original-issue claim. Require the current password to change the email.
- **Effort:** M.

### HH-12 — Password and passphrase strength

- **Severity:** Low. **Confidence:** Confirmed. **CWE-916**, **CWE-521**, **CWE-307**.
- **Files:** `backend/app/auth.py:42-50`; `backend/app/api/users.py:60-67`; `backend/app/api/vault.py:28-39, 109-115`; `backend/app/extensions.py:40-42`.
- **Details:**
  - bcrypt silently ignores everything past 72 bytes. Verified: an account registered with 72 `a`s plus one tail logged in with a different tail.
  - A one-character vault passphrase is accepted.
  - The vault guess limit is 120 per hour per household, held in memory per gunicorn worker and reset on restart. With two workers that is about 5,760 guesses a day, so a four-digit PIN falls in under two days to a household member.
- **Remediation:** use `bcrypt_sha256` with a verify-then-rehash path, or reject inputs over 72 bytes. Enforce a minimum passphrase length. Persist failed-attempt counters in the database.
- **Effort:** S for the limits, M for the hash migration.

### HH-13 — Standalone defaults

- **Severity:** Low. **Confidence:** Confirmed. **CWE-1188**, **CWE-284**.
- **Files:** `backend/app/settings.py:304-311, 706-712`; `backend/app/api/users.py:103-107`; `backend/app/api/misc.py:283-307`; `docker-compose.yml:6, 23`.
- **Impact:** the compose file publishes 7745 on all interfaces with registration on. On a fresh reachable install, whoever registers first becomes the permanent instance admin (backups of every household, AI provider settings, debug keys), and no API route can take that back. Registration then stays open, so any visitor can create a household and spend the operator's AI provider. Tenant isolation itself held in testing.
- **Remediation:** close registration automatically after the first account unless explicitly enabled, or require a bootstrap token printed at first boot.
- **Effort:** S.

### HH-14 — Membership lifecycle

- **Severity:** Low. **Confidence:** Confirmed. **CWE-284**.
- **Files:** `backend/app/api/groups.py:36-55`; `backend/app/api/users.py:213-229`.
- **Details:** invitations cannot be listed or revoked, their use count and expiry are caller-chosen and unbounded, and the token is stored in plaintext. An owner cannot remove a member or transfer ownership, although an error message tells users to "make someone else an owner". Every API key acts as its minting owner, and a password change does not revoke keys.
- **Remediation:** owner-only invitation list and revoke, member removal (also deleting that user's keys and vault unlocks), an ownership grant, bounded invitation parameters, and hashed invite tokens.
- **Effort:** M.

### HH-15 — Notifier SSRF guard (latent)

- **Severity:** Low as shipped. **Confidence:** guard bypass confirmed; downstream behaviour unverified. **CWE-918**.
- **Files:** `backend/app/services/notify.py:37-72, 79-82`; `backend/app/api/notifiers.py:39, 61, 121, 131-135`.
- **Details:** `url_is_safe` inspects only the first URL's hostname. It returns `True` for `discord://a/b, json://127.0.0.1:8123/` and for `mailto://u:p@8.8.8.8?smtp=127.0.0.1`. Apprise is not in `backend/requirements.txt`, so nothing is sent today. If Apprise is ever added, this would become blind SSRF available to any member.
- **Related functional defect:** with Apprise absent, `POST /notifiers/test` returns 204 for any string containing `://`, so the UI reports success for notifiers that can never send.
- **Remediation:** reject whitespace and commas, allowlist schemes, and forbid host-override query parameters. Make the test endpoint report that no sender is installed.
- **Effort:** S.

### HH-16 — Supervisor discovery is trusted loosely

- **Severity:** Low. **Confidence:** Unverified (config flow) and Probable (provisioning). I did not establish what the Supervisor lets one add-on announce on another's behalf. **CWE-346**, **CWE-319**.
- **Files:**
  - `custom_components/homehoard/config_flow.py:185-188` — a re-fired discovery updates the stored host and port before the reachability probe and without user confirmation, while keeping the stored integration token. Home Assistant would then send that owner-level token to the new host.
  - `backend/app/pg_provision.py:73-96, 112-119, 176-192` — with `use_shared_postgres` on, any add-on whose name or slug contains "postgres" is sent the provisioning bearer token over plain HTTP, and a returned DSN is accepted on a prefix check. A discovery-supplied `provision_url` reaches `urlopen` with no scheme check.
- **Remediation:** match add-ons by exact slug. On re-discovery update only the token; treat a host change as a re-authentication step. Require an `http://` scheme and a host taken from the Supervisor's own add-on info.
- **Effort:** S.

### HH-17 — `/migrate/postgres` error text and probing

- **Severity:** Low (instance admin, signed-in session only). **Confidence:** Confirmed. **CWE-209**, **CWE-918**.
- **Files:** `backend/app/api/misc.py:595-630`; `backend/app/services/db_copy.py:129-147, 168, 204-214`.
- **Details:** a refused connection returns `Migration failed: OperationalError: … connection to server at "127.0.0.1", port 1 failed: Connection refused`. The password is redacted, but host and port state is disclosed, which makes the route an internal port probe. `SourceUnreadable(str(exc))` returns raw SQLAlchemy text, against the project's own rule of curated messages only. libpq URL parameters such as `passfile` and `sslkey` were not examined.
- **Remediation:** return a fixed message with the request id, log details server-side, and rebuild the target URL from parsed host, port, database, user and password only.
- **Effort:** S.

### HH-18 — Lost-update races

- **Severity:** Low (integrity). **Confidence:** Probable; not reproduced under concurrency. **CWE-362**.
- **Files:** `backend/app/api/holdings.py:76-114, 133-170`; `backend/app/api/bins.py:138-163`; `backend/app/api/checkout.py:35-54`; `backend/app/auth.py:301-320`.
- **Details:** quantity moves and checkouts are read-modify-write with no lock, so two concurrent requests can lose stock or record a double checkout. The restock route already takes a lock (`backend/app/api/items.py:574-583`), so the pattern exists. Separately, two Home Assistant users making their first-ever requests at the same moment can both become owner, because the owner count and the insert happen outside the bootstrap lock.
- **Remediation:** atomic `UPDATE … WHERE quantity >= :n` and `UPDATE items SET checked_out = 1 WHERE checked_out = 0` with a row-count check; hold the bootstrap lock across the owner count and insert.
- **Effort:** M.

### HH-19 — Deleted items leave files behind

- **Severity:** Low (privacy and disk). **Confidence:** Confirmed. **CWE-459**.
- **Files:** `backend/app/api/items.py:695-707`; `backend/app/api/bins.py:115-135`; the merge path.
- **Details:** after deleting an item, its uploaded receipt was still present under `<DATA_DIR>/attachments/`. It is no longer served (`GET /documents/<id>` returns 404), but it persists indefinitely and is included in Home Assistant backups of `/data`. Per-attachment delete does remove files, and `services/vault.py:535-549` already shows the collect-then-unlink pattern.
- **Remediation:** collect document paths and thumbnails before the delete and unlink them after the commit. Add a one-off sweep for existing orphans.
- **Effort:** S.

### HH-20 — Dependency locking and image signing

- **Severity:** Low. **Confidence:** Confirmed. **CWE-1357**, **CWE-345**.
- **Details:** `backend/requirements.txt` pins direct dependencies with `==` but has no hashes and no constraints for transitive packages. Werkzeug, which supplies `safe_join` and `ProxyFix`, floats at every image build (`Dockerfile:35`). Several CI installs are unpinned (`ci.yml:33-34, 50-51, 144, 536, 590-591`). Published images carry BuildKit's default unsigned provenance only: no cosign signature, no attestation, and consumption by the mutable `:latest` tag.
- **Sound:** the frontend lockfile is v3 with integrity hashes for all 246 packages, and the Dockerfile uses `npm ci`. Both base images and the CI Postgres image are digest-pinned.
- **Remediation:** `pip-compile --generate-hashes` and `pip install --require-hashes`; `actions/attest-build-provenance` or keyless cosign on the merged manifest digest.
- **Effort:** M.

### HH-21 — Add-on privilege

- **Severity:** Low. **Confidence:** Confirmed. **CWE-250**.
- **Files:** `homehoard/config.yaml` (`hassio_role: manager`, `map: share:rw`); `backend/app/pg_provision.py:58, 90`.
- **Details:** `manager` is used only to list sibling add-ons for the optional shared-Postgres feature, which defaults off. `/share` is mapped read-write but nothing in the backend or entrypoint uses it. Any code execution in the app inherits both.
- **Remediation:** drop `map: share:rw`. Document `manager` as the cost of shared Postgres, or find a narrower way to locate it.
- **Effort:** S.

### HH-22 — Lovelace card `innerHTML`

- **Severity:** Low. **Confidence:** Confirmed by code reading; not exploitable with data from this backend, which supplies numbers. **CWE-79**.
- **Files:** `custom_components/homehoard/homehoard-card.js` — the tile value `${v}` and `${l.itemCount}` / `${l.binCount}` are interpolated without `_esc` (lines 181-183, 205 at the audited commit; 253 and 276 on current main). Neighbouring fields are escaped.
- **Impact:** script execution in the Home Assistant frontend origin would need a compromised backend or a card pointed at attacker-controlled entities.
- **Remediation:** pass every interpolated value through `_esc`.
- **Effort:** S.

### HH-23 — Attachment retyping serves a file inline

- **Severity:** Informational. **Confidence:** Confirmed. **CWE-434**.
- **Files:** `backend/app/api/attachments.py:113-116, 331-340, 356-359`.
- **Details:** uploading `evil.html`, then `PUT {"type": "video", "title": "a.mp4"}`, makes `GET /videos/<id>/stream` return the HTML with `Content-Type: video/mp4` and `Content-Disposition: inline`. `nosniff` and `script-src 'self'` prevent execution, so no XSS was demonstrated. It is a gap in a stated invariant ("only a known video is served inline").
- **Remediation:** disallow changing `type` to or from `video` in the generic update; derive the MIME type from the stored file's extension.

### HH-24 — Minor hardening items

| Item | Location | Note |
|---|---|---|
| Unhandled database errors log full SQL parameters | Engine options in `backend/app/__init__.py:85` | Row contents, possibly hidden-item fields, reach `<DATA_DIR>/logs`, which the debug tools read. Set `hide_parameters=True`. Confirmed. |
| `jwt.decode` does not require `exp`, `iat`, `sub` | `backend/app/auth.py:61-63, 76-78` | Needs the signing key to matter. Add `options={"require": [...]}`. |
| Ingress identity is trusted from `172.30.32.2` outside Home Assistant too | `backend/app/auth.py:233-244` | In a standalone Docker network a host with that address can assert any identity. Honour only when `SUPERVISOR_TOKEN` is present. |
| Rate limits | `backend/app/extensions.py:40-42`; `backend/app/__init__.py:128-131` | Per-worker memory. With `PROXY_HOPS=1` and the port also directly reachable, a rotating `X-Forwarded-For` bypasses the login limiter (60 attempts, no 429). |
| Account enumeration | `backend/app/api/users.py:83-84` | Register returns 409 for an existing email. |
| `DELETE /users/self` accepts an API key | `backend/app/api/users.py:213-215` | Add `@no_api_key`. |
| `undo-merge` status oracle | `backend/app/api/items.py:499-507` | 404 for another household's id, 409 for a missing one. Ids are UUID4. |
| CSV import skips API validation | `backend/app/services/csv_io.py:217-257` | No length caps; `HB.hidden=true` creates hidden rows. |
| Negative prices accepted | `backend/app/services/money.py:26-52` | Flows into valuations. |
| CR/LF in an attachment title | `backend/app/api/attachments.py:32-36` | Makes that file undownloadable (500). No header injection. |
| Chat resource bounds | `backend/app/services/ai/agent.py:523, 582`; `backend/app/api/chat.py:81-86` | Unbounded tool calls per model turn, untrimmed history, message size capped only by the upload limit. |
| MCP tool errors include the internal REST URL | `backend/mcp_server.py:113-125` | Host, port and path only. |
| Vault passphrase transits the LLM provider | `backend/app/api/chat.py:99-181`; `backend/mcp_server.py:474-499` | By design, and stored history is redacted. Worth stating in the docs. |
| f-string DDL in migrations | `backend/migrations/versions/0014, 0015, 0019, 0020` | Constants only, so not exploitable, but it breaks the house rule on identifiers. |
| `seed.py` creates a fixed owner login | `backend/seed.py:36-41, 135` | Manual developer use only; never invoked by the image. |
| `.dockerignore` has no `.env*` entry | `.dockerignore`; `Dockerfile:37` | A local build with `backend/.env` present would bake it in. |
| `ha-validate.yml` lacks workflow-level `permissions:` | `.github/workflows/ha-validate.yml` | Each job declares `contents: read`; add the workflow default too. |
| Stale `owner_required` docstring | `backend/app/auth.py:537-538` | Says notifiers are owner-only; they are not. |

---

## 6. Security control gaps

| Area | Gap | Related |
|---|---|---|
| Caller identity across services | No single source of truth between the MCP guard and its REST relay; the relay fails open | HH-01 |
| Network trust | Position on the container network equals owner; the MCP default ignores the REST auth setting | HH-02 |
| Human-in-the-loop for destructive AI actions | Confirmation lives in the prompt, not the server | HH-04 |
| Release governance | No required checks, no reviewer, no environment gate, shared identity for automation | HH-03 |
| Resource limits | No pixel cap on images, no upload rate limit, loose chat bounds, in-memory rate limiter | HH-05, HH-12, HH-24 |
| Browser-origin defences in open mode | No content-type, `Sec-Fetch-Site` or `Host` checks | HH-07 |
| Session management | No server-side revocation | HH-11 |
| Membership management | No way to remove a member or revoke an invitation | HH-14 |
| Audit trail | No durable record of who changed or deleted what; chat is unattributed; MCP audit is an in-memory ring | HH-09 |
| Data lifecycle | Deleted records leave files; no retention or purge for logs and snapshots | HH-19 |
| Build integrity | No hash-locked Python dependencies, no image signature or attestation | HH-20 |
| Container least privilege | App tree writable by the app user; unused `/share` mount; `manager` role always on | HH-06, HH-21 |

**Controls that are present and verified** (selected):

- Every by-id lookup is household-scoped through `get_owned_or_404` or an explicit comparison; body-supplied foreign ids are checked. 202 existing security tests pass.
- Read-only keys are blocked centrally (`enforce_read_only`) and again in each decorator; method-override tricks are ignored.
- JWT algorithm pinned to HS256; `alg=none` and wrong-key tokens are rejected; a password change invalidates older tokens.
- The signing key is generated once and stored `0600`; startup fails on a placeholder or short key with auth on.
- Ingress identity is honoured only from the exact Supervisor peer, read before `ProxyFix`.
- Login runs a dummy hash for unknown users and returns a uniform 401.
- Uploads are stored under `uuid4 + secure_filename`, always served as attachments with `nosniff`; thumbnails are re-encoded JPEG.
- CSP is `script-src 'self'; object-src 'none'`; the SPA has no `v-html`, no markdown renderer, no third-party scripts.
- CSV export neutralises formula-leading cells.
- The global error handler never returns exception text; logs pass through a redacting filter.
- All 14 distinct GitHub Actions are pinned to SHAs that match their tagged versions; no workflow uses `pull_request_target`; jobs that install dependencies hold no write token; the repository has no Actions secrets.
- Secret scanning, push protection, Dependabot security updates and private vulnerability reporting are enabled.

---

## 7. Dependency and supply-chain assessment

### 7.1 Scanner results, verified

| Source | Result | Verdict |
|---|---|---|
| `pip-audit` / Dependabot #83 | Pillow 13.0.0, GHSA-rr9w-vmjp-9cg9 (ImageMath division overflow), no fixed release | **Not reachable.** The app never imports `ImageMath`, and TIFF decoding, the route to the affected image mode, is blocked by the format allowlist in `thumbnails.py`. Dismiss with that justification and re-check when a fix ships. |
| `npm audit` | `ws` (high), `semver` (moderate), `postcss-selector-parser` (moderate; Dependabot #84) | **Development only.** All three are `dev: true` in the lockfile, reached only through test and lint tooling, and absent from the built bundle. Update at leisure. |
| CodeQL #136, #137 | `py/stack-trace-exposure`, `backend/app/api/chat.py:193, 285` | **False positive.** The text is a `ProviderError`, whose raise sites are literals and whose constructor redacts and truncates. |
| CodeQL #103 | `py/stack-trace-exposure`, `backend/app/api/misc.py:442` | **False positive.** `CsvImportError` has three curated raise sites. The same class of issue is real, but minor, at `misc.py:622` (HH-17). |
| ruff `S310` | `urlopen` in `pg_provision.py`, `ha_discovery.py` | Constant Supervisor and loopback URLs, except the discovery-supplied `provision_url` (HH-16). |
| ruff `S608` | Migration 0019 | Identifiers come from a module constant. Not exploitable. |
| ruff `S105`, `S104`, `S101`, `S110` | Token-name constants, bind addresses, asserts, best-effort excepts | Benign on inspection. |
| Secret scanning; gitleaks history scan in CI | 0 open alerts | Git history contains no `data/`, `*.db` or `.env`. |

### 7.2 Posture

| Aspect | State |
|---|---|
| Direct Python dependencies | Pinned with `==`. No hashes; transitive packages float (HH-20). |
| Frontend dependencies | Lockfile v3, integrity on every package, `npm ci`. Sound. |
| Base images | Digest-pinned (`node:26-alpine`, `python:3.14-slim`). |
| GitHub Actions | All SHA-pinned and tag-verified. Repository setting `sha_pinning_required` is off; turning it on would enforce this. |
| Scanner tooling | Unpinned and fail-open (HH-08). |
| Published artefacts | Public GHCR image, mutable `:latest`, unsigned (HH-20). |
| Release path | Unreviewed and ungated (HH-03). |
| HA integration | `manifest.json` declares no third-party requirements. |

---

## 8. Prioritized remediation roadmap

**Now (this week) — small changes, highest value**

| # | Finding | Change |
|---|---|---|
| 1 | HH-01 | Reject duplicate `Authorization` headers; the relay uses the key the guard validated; fail closed. |
| 2 | HH-05 | Pixel cap in `thumbnails.generate`. |
| 3 | HH-06 | Root-owned `/app`; smoke-test assertion. |
| 4 | HH-07 | Require a JSON content type and reject cross-site fetches in open mode. |
| 5 | HH-19 | Unlink files on item and bin delete; orphan sweep. |

**Next (two to four weeks) — design decisions needed**

| # | Finding | Change |
|---|---|---|
| 6 | HH-02 | MCP requires a key whenever REST requires login; narrow open-mode trust to ingress and loopback; advertise an MCP key through discovery. |
| 7 | HH-04 | Server-side confirmation and undo for merge, on chat and MCP. |
| 8 | HH-03 | Environment gate or `:edge` channel for automated merges; separate forge identity; required checks. |
| 9 | HH-08, HH-20 | Pin and verify scanner tools; hash-locked Python requirements; image attestation. |
| 10 | HH-10, HH-17, HH-15 | Fresh key on base-URL change; curated migration errors; tighter notifier guard. |

**Later (backlog)**

| # | Finding | Change |
|---|---|---|
| 11 | HH-11, HH-12 | Session revocation; `bcrypt_sha256`; passphrase minimum; persistent attempt counters. |
| 12 | HH-09, HH-14 | Per-user chat sessions; member removal; invitation management. |
| 13 | HH-13, HH-21, HH-16 | Registration closes after first account; drop `/share`; strict discovery matching. |
| 14 | HH-18, HH-22, HH-23, HH-24 | Atomic quantity updates; card escaping; the minor items. |

Each fix should ship with a regression test that fails when the guard is removed.

---

## 9. Areas that could not be verified

- **Version skew.** Reproductions ran on the host's Python 3.10 with mcp 1.27.0, Pillow 12.1.1 and PyJWT 2.7.0. The image uses Python 3.14 with mcp 1.30.0, Pillow 13.0.0 and PyJWT 2.15.1. HH-01 and HH-05 arise from this repository's own code and I expect them to hold, but they were not run against the pinned versions or the published image.
- **No running add-on.** Nothing was tested under a real Supervisor: network reachability of 7745 and 7766 from other add-ons, what one add-on may announce through discovery (HH-16), `manager` role capabilities, AppArmor under enforcement, and whether the Supervisor recreates or restarts the container (HH-06).
- **No real model.** HH-04 and HH-09 used a scripted provider. Whether current models follow injected item text was not measured.
- **Browser behaviour.** Cross-site delivery, Chrome's Private Network Access, DNS rebinding and Home Assistant's ingress cookie attributes (HH-07, HH-02) were reasoned from code, not exercised.
- **Postgres.** All dynamic checks ran on SQLite.
- **Concurrency.** The races in HH-18 were not reproduced.
- **Apprise and libpq.** Apprise URL parsing (HH-15) and libpq URL parameters in the migration target (HH-17) were not tested.
- **Forge.** The external automation's code, token scope and credential storage were not reviewed; only its pull-request metadata was.
- **GitHub.** GHCR package settings were inferred from an anonymous pull. The justifications on 20 previously dismissed CodeQL alerts were not re-reviewed.
- **Not read in full:** `scripts/` (searched for command execution and deserialization only), four of five voice-sentence language files, about 400 lines of `services/ai/agent.py`, and the chat-history withholding logic in `services/vault.py:297-545`. `tests/test_vault.py` was not re-run in this audit.

### Method, tools and files

- **Manual review**, split by trust boundary: authentication, authorisation and tenancy; injection, files and outbound requests; AI, MCP and Home Assistant; frontend, container and CI. The two findings rated highest (HH-01, HH-05) were re-run independently, and the code behind HH-02, HH-04, HH-06 and HH-07 was re-read before inclusion.
- **Tools run:** `pip-audit` against `backend/requirements.txt`; `npm audit` against the existing lockfile; `ruff --select S`; the `gh` CLI, read-only, for code-scanning, secret-scanning and Dependabot alerts, branch protection and Actions settings; 14 existing security test modules (202 passed); and short local reproduction scripts using Flask's test client and loopback servers against temporary data directories outside the repository. gitleaks, Trivy and semgrep are not installed locally and nothing was installed for this audit; their CI results were read instead.
- **Network:** no HTTP left the host. One DNS lookup of `example.com` occurred when testing the notifier guard.
- **Files reviewed:** all of `backend/app` (API, services, models, auth, settings), `backend/mcp_server.py`, `backend/ha_discovery.py`, `backend/backup_hook.py`, `backend/migrations/versions`, `custom_components/homehoard`, `frontend/src`, `Dockerfile`, `docker-compose.yml`, `docker-entrypoint.sh`, `homehoard/config.yaml`, `homehoard/apparmor.txt`, `.github/workflows`, `.github/dependabot.yml`, `.gitleaks.toml`, `.trivyignore`.
- **Residue:** temporary test databases remain under the session scratch directory and in `/tmp/hh-audit-*`. They contain synthetic data only and can be deleted.

---

## 10. Recommended automated security controls for CI/CD

| Control | Purpose | Blocking? |
|---|---|---|
| Required status checks on `main`: test jobs, `config`, gitleaks, dependency-review | Make "red" mean "cannot ship" | Yes |
| `environment:` with a reviewer or wait timer on `docker-build` and `release` | One human decision before `:latest` moves | Yes |
| Scheduled assertion that branch protection still has the expected checks | Detect silent removal | Yes, on schedule |
| Pin Trivy and gitleaks by version and checksum; fail scheduled runs when a tool cannot run | End fail-open scanning | Scheduled: yes. PRs: advisory |
| `pip install --require-hashes` from a compiled lock file; Dependabot on that file | Reproducible, tamper-evident builds | Yes |
| Build-provenance attestation or keyless cosign on the merged image digest | Let users verify what they pull | Yes |
| Container smoke assertions: app user cannot write `/app`; every server process is unprivileged; MCP returns 401 without a key when auth is on | Lock in HH-02 and HH-06 | Yes |
| Mutation checks for security tests (remove the guard, expect a failure) for HH-01, HH-05, HH-07 | Prove the tests test something | Yes, in the test job |
| Route-inventory test: every `/api/v1` route has an auth decorator or is on an explicit public allowlist | New routes cannot ship unauthenticated | Yes |
| MCP tool-inventory test: every tool is classified read, write or destructive, and destructive tools require server-side confirmation | New tools are safe by default | Yes |
| Semgrep or CodeQL custom queries: `get_json(force=True)`, `innerHTML` without `_esc`, `os.path.join` with request data, f-string SQL | Catch the patterns found here | Advisory at first |
| Turn on the repository setting that requires SHA-pinned actions | Enforce what is already practised | Yes |
| Weekly `pip-audit` and `npm audit` with a reachability note required to dismiss | Keep the Security tab meaningful | Advisory |
