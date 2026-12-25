# AI features — troubleshooting guide (TSG)

This guide is for the AI features of **HomeHoard**, **Edibl** and **myMeal**: the provider
settings, the chat assistant, AI descriptions (enrichment), and "AI organize" (auto-categorize and
cluster) with its review queue.

## How to use this guide (for humans and LLMs)

Each issue has the same fields:

- **ID** — a fixed identifier (`T-##`).
- **Symptom** — what you see (error text, HTTP status or behavior).
- **Apps** — the apps that the issue applies to.
- **Cause** — why it occurs.
- **Fix** — what to do.
- **Verify** — how to check the fix.

Read the **Symptom** lines from top to bottom and use the first match. If a setting is different
for each app, use the env prefix and location from the **App reference** table at the end. All API
paths are under `/api/v1`.

---

## 0. Quick triage (decision order)

1. Is no provider selected? → **T-01**.
2. Do calls fail because the provider settings are not complete? → **T-02**.
3. Can the app not connect to a local model server? → **T-03**, **T-04**, **T-05**.
4. Does enrichment or import-by-name find nothing? → **T-10**.
5. Does a job stay `pending`? → **T-20**. Does a job show `error`? → **T-22**.
6. Does categorize apply 0 and queue everything? → **T-30**. Does it never apply a label? → **T-31**.
7. Does chat return 503 or not use its tools? → **T-40**, **T-41**.
8. Can you not change the provider settings (403)? → **T-50**.

---

## Provider setup

### T-01 — No AI provider is set
- **Symptom:** Chat returns HTTP **503** "No AI provider is set" (other apps and older versions: "No AI provider configured"). A categorize or cluster job ends with `status:"error"` and the same text. Enrichment writes only raw snippets (T-11).
- **Apps:** all.
- **Cause:** `AI_PROVIDER` (HomeHoard/myMeal) or `llm_provider` (Edibl) is blank.
- **Fix:** Set a provider in the app: HomeHoard **Tools → AI provider**, Edibl/myMeal **Settings**. Or set the env var `<PREFIX>_AI_PROVIDER` to `ollama`, `openai` or `claude` (HomeHoard and myMeal also accept `ollama_cloud`). Edibl uses `<PREFIX>_LLM_PROVIDER` and also accepts `anthropic` and `homeassistant`.
- **Verify:** `GET /settings/ai` (HomeHoard) shows a `provider`. Run the job again → `status:"done"`.

### T-02 — The provider settings are not complete
- **Symptom:** The error "The settings of the AI provider '<x>' are not complete" (other apps and older versions: "selected but not fully configured").
- **Apps:** all.
- **Cause:** A required field is missing. **openai/claude** need an API key. **ollama** needs a host and a model.
- **Fix:** Enter the missing field.
  - OpenAI or Claude: `<PREFIX>_OPENAI_API_KEY` or `<PREFIX>_ANTHROPIC_API_KEY`.
  - Ollama: `<PREFIX>_OLLAMA_URL`/`_HOST` and a model that the server has.
  - An OpenAI-compatible **local** server usually needs no key. Set its **base URL** (T-03).
- **Verify:** `GET /settings/ai` shows `apiKeySet:true` (hosted) or a `baseUrl` (local). The provider list shows `available:true`.

---

## Local SLM (OpenAI-compatible)

### T-03 — Use a local model server (LM Studio / vLLM / llama.cpp / LocalAI)
- **Symptom:** You want to use a local model server, but the list has no "LM Studio" option.
- **Apps:** all.
- **Cause:** Local servers use the **OpenAI-compatible** provider.
- **Fix:** Select the provider **`openai`**. Set the **base URL** (it usually ends in `/v1`) and the model name. Most local servers need no key. The env var is `<PREFIX>_OPENAI_BASE_URL` (Edibl: `<PREFIX>_LLM_BASE_URL`). Examples:
  - LM Studio: `http://<host>:1234/v1`
  - vLLM or llama.cpp: `http://<host>:8000/v1`
  - Ollama: `http://<host>:11434/v1`
- **Verify:** In HomeHoard, select **List models**. It shows the models of the server. Then run a job.

### T-04 — The app refuses the base URL (422)
- **Symptom:** You save the base URL and get **422** "the host in the base URL is not allowed" or "the base URL must start with http:// or https://" (older versions: "base URL host is not allowed", "base URL must be http or https").
- **Apps:** all (HomeHoard checks on save and on the model list; Edibl/myMeal accept any host).
- **Cause:** The SSRF guard blocks **link-local and cloud-metadata** addresses (`169.254.x.x`, `fe80::`, IPv4-mapped equivalents), so that the server cannot call internal metadata endpoints.
- **Fix:** Use a loopback or LAN address (`http://localhost:1234/v1`, `http://192.168.x.x:1234/v1`). Do not use `169.254.*`.
- **Verify:** Save again → 200. The provider is active.

### T-05 — The add-on cannot reach the local server
- **Symptom:** A job shows a connection error or timeout. **List models** is empty.
- **Apps:** all.
- **Cause:** The model server listens only on its own loopback (`127.0.0.1`), or the host or port is wrong.
- **Fix:**
  1. Let the model server listen on `0.0.0.0`. For Ollama, start it with `OLLAMA_HOST=0.0.0.0`.
  2. Use the LAN name or IP of the host. Do not use `localhost`: that is the add-on itself.
  3. Check the port. In myMeal, `GET /ai/discover-ollama` tries common Ollama addresses.
- **Verify:** `curl http://<host>:<port>/v1/models` from another machine returns data. **List models** shows models.

---

## Enrichment & web search

### T-10 — Enrichment / "describe" / import-by-name finds nothing
- **Symptom:** The "AI descriptions" job ends with `described:0`. Describe on one item returns **409/422**. myMeal import-by-name returns **503**.
- **Apps:** HomeHoard (items), Edibl (products), myMeal (import-by-name).
- **Cause:** Web search always uses **ollama.com** and needs its **own** key, separate from the AI provider. Without this key, the app cannot search.
- **Fix:** Set `<PREFIX>_OLLAMA_SEARCH_KEY` to an ollama.com API key. You can use any provider to write the description.
- **Verify:** `GET /settings/ai` shows `hasSearchKey:true` (HomeHoard). Run again → `described > 0` if the web has results.

### T-11 — Enrichment writes a raw snippet instead of a clean description
- **Symptom:** A description looks like text copied from a web page.
- **Apps:** all.
- **Cause:** The search key is set, but **no AI provider** is available to write the description. The app then stores the text of the top search result.
- **Fix:** Configure a provider (T-01).
- **Verify:** Run again → a description has 1–2 sentences and keywords.

---

## Background jobs & the worker

### T-20 — A job stays `pending` and never runs
- **Symptom:** `GET /jobs/<id>` stays at `status:"pending"`.
- **Apps:** all.
- **Cause:** The background **worker** does not run. `<PREFIX>_WORKER_ENABLED=false` turns it off. The test suite and the MCP process also run without it. In HomeHoard, jobs also wait during a Home Assistant backup.
- **Fix:** Remove `<PREFIX>_WORKER_ENABLED` or set it to true (the default). The add-on runs `gunicorn -w 2`, and each worker process starts one job worker.
- **Verify:** The job changes to `running`, then `done`. The log shows "job worker started".

### T-21 — A second click on a job does nothing
- **Symptom:** You click a job button again and get the same job (HTTP **202**).
- **Apps:** all.
- **Cause:** This is correct. Each household can have **one active job of each kind**. A second request returns the active job.
- **Fix:** Wait until the job ends, then run it again.
- **Verify:** `GET /jobs?kind=<kind>` shows one active job.

### T-22 — Job shows `status:"error"`
- **Symptom:** `GET /jobs/<id>` shows `status:"error"` and an `error` message.
- **Apps:** all.
- **Cause:** Usually the provider is not available (T-01, T-02), or an enrich job has no search key (T-10). A model failure on one item does **not** stop the job.
- **Fix:** Read `error` and use the fix that matches.
- **Verify:** Run again → `status:"done"`.

### T-23 — A long job appears to run twice
- **Symptom:** You think that a long job started again.
- **Apps:** all.
- **Cause:** If a `running` job shows **no progress for more than 20 minutes**, the app assumes that its worker stopped and puts the job back in the queue. A job that makes progress never starts again.
- **Fix:** Do nothing while the job makes progress. If its worker did stop, the restart is correct.
- **Verify:** `updated_at` and `done` increase while the job runs.

---

## Auto-categorize, cluster & review

### T-30 — Categorize applied 0 and queued many items
- **Symptom:** The result is `applied:0, queued:N`, and items wait in **Review**.
- **Apps:** all.
- **Cause:** This is correct. The app applies a label, tag or category only if (a) the confidence of the model is at or above the limit **and** (b) the label or tag exists, or the Edibl category is known. All other suggestions go to review.
- **Fix:** Review the queue and accept the good suggestions. Later runs use your decisions as examples. To apply more automatically, make the labels first, or decrease `<PREFIX>_AI_CONFIDENCE_THRESHOLD` (default `0.8`, range 0–1).
- **Verify:** Run again → `applied` increases for confident matches to existing labels.

### T-31 — The app never applies a label, even for clear matches
- **Symptom:** Correct labels always go to review.
- **Apps:** all (myMeal tags, HomeHoard labels, Edibl categories).
- **Cause:** The label or tag does not exist yet, the category is not in Edibl's `CATEGORIES` set, or the confidence limit is too high.
- **Fix:** Accept some suggestions to make the labels or tags. Later runs can then apply them. Edibl applies only known categories (it changes "dry goods" to "dry_goods"). You can also decrease the limit.
- **Verify:** When the label exists, run again → the app applies confident matches.

### T-32 — Edibl: each run processes the same item, but nothing changes
- **Symptom:** Each categorize run processes the same Edibl product.
- **Apps:** Edibl.
- **Cause:** The model answers `"other"`, which means "no category" in Edibl. The app does not apply it, so the next run tries the product again.
- **Fix:** Set the category by hand, or add a *note* to the run to help the model.
- **Verify:** After you set a category, the next run does not include the product.

### T-33 — The review queue has duplicates of the same item
- **Symptom:** The same item is in **Review** many times after some runs.
- **Apps:** all, old versions only.
- **Cause:** Old versions queued an item again while it had a pending suggestion.
- **Fix:** Update to the current version and reject the duplicates once.
- **Verify:** Run categorize twice → the number of pending suggestions for those items does not increase.

### T-34 — A note or model for one run has no visible effect
- **Symptom:** The Note or Model field on "AI organize" or "AI descriptions" changes nothing.
- **Apps:** all.
- **Cause:** The note changes only the prompt, so its effect can be small. The Model field changes the model, **not** the provider. The app ignores blank fields.
- **Fix:** Enter a model that the provider has. To use a different provider in HomeHoard, select it on **AI descriptions** or in **Tools → AI for background tasks**. In the other apps, change the provider setting.
- **Verify:** `GET /jobs/<id>` → `params` shows the note and model.

### T-35 — Accepting a cluster/family labels too few items
- **Symptom:** After "Accept & group/label", some items have no label.
- **Apps:** all.
- **Cause:** The app checks the items again when you accept, and skips items that someone deleted. It never suggests a cluster with fewer than 2 items.
- **Fix:** This is correct. If your items changed, run cluster again.
- **Verify:** The answer shows `applied:<count>`, the number of items.

---

## Chat assistant

### T-40 — Chat returns 503 "No AI provider is set"
- **Symptom:** The chat panel shows a setup message or 503.
- **Apps:** all.
- **Cause:** The same as **T-01**.
- **Fix:** Configure a provider.
- **Verify:** Chat answers.

### T-41 — Chat answers but never uses its tools
- **Symptom:** The answers are general. Chat does not search the inventory, add stock, etc.
- **Apps:** all.
- **Cause:** The model **cannot call tools**. This is common with small Ollama models. The `homeassistant` provider in Edibl also cannot use tools.
- **Fix:** Use a model that supports tools (recent Llama or Qwen tool variants, or an OpenAI or Claude model).
- **Verify:** Ask "where is my drill?" (HomeHoard). The answer has a location from your data.

---

## Provider config permissions & platform

### T-50 — You cannot change the AI provider (403)
- **Symptom:** `GET/PUT /settings/ai` returns **403** "Only an owner of the first household on this server can do this" (older versions: "instance admin privileges required"), and the app does not show the provider card.
- **Apps:** HomeHoard.
- **Cause:** All households share the AI provider, so only an **owner of the first household** can change it. This is the oldest household with an owner who can sign in (on a standalone install, the person who registered first). Edibl/myMeal have a provider **for each household**.
- **Fix:** Sign in as that owner, or set the provider with env vars.
- **Verify:** That owner sees the AI provider card and can save.

### T-51 — Startup or first use fails with an httpx `proxies` TypeError
- **Symptom:** `TypeError: Client.__init__() got an unexpected keyword argument 'proxies'` on the first use of the OpenAI/Anthropic provider.
- **Apps:** all.
- **Cause:** The `openai`/`anthropic` SDK is too old for httpx 0.28.
- **Fix:** Build again with the current requirements (`openai` 1.55.3 or newer, `anthropic` 0.42.0 or newer). An Ollama-only install does not load these SDKs.
- **Verify:** Select OpenAI or Claude and run a job. It completes.

### T-52 — A saved API key does not clear, or "Off" goes back to an env provider
- **Symptom:** You leave the key blank or select "Off", but the old value comes back.
- **Apps:** HomeHoard.
- **Cause:** A blank field means "no change", so it never deletes a saved key. The app uses the add-on or env value if no value is saved.
- **Fix:** To turn AI off, select **Off** in the provider list. This also overrides the env value. To delete a saved key, select **Delete saved key**.
- **Verify:** `GET /settings/ai` shows `provider:""` and `apiKeySet:false`.

---

## App reference

Replace `<PREFIX>` and the locations with the values for your app.

| | HomeHoard | Edibl | myMeal |
|---|---|---|---|
| Env prefix | `HBOX_` | `EDIBL_` | `MYMEAL_` |
| Provider config | **Tools → AI provider** (owner of the first household) | **Settings** / add-on options (per household) | **Settings** / add-on options (per household) |
| Provider var | `HBOX_AI_PROVIDER` | `EDIBL_LLM_PROVIDER` | `MYMEAL_AI_PROVIDER` |
| Providers | ollama, ollama_cloud, openai, claude | ollama, openai, anthropic, homeassistant | claude, openai, ollama, ollama_cloud |
| Base URL var | `HBOX_OPENAI_BASE_URL` | `EDIBL_LLM_BASE_URL` | `MYMEAL_OPENAI_BASE_URL` (`openai_base_url` add-on option) |
| Web-search key | `HBOX_OLLAMA_SEARCH_KEY` | `EDIBL_OLLAMA_SEARCH_KEY` | `MYMEAL_OLLAMA_SEARCH_KEY` |
| Confidence threshold | `HBOX_AI_CONFIDENCE_THRESHOLD` | `EDIBL_AI_CONFIDENCE_THRESHOLD` | `MYMEAL_AI_CONFIDENCE_THRESHOLD` |
| Worker toggle | `HBOX_WORKER_ENABLED` | `EDIBL_WORKER_ENABLED` | `MYMEAL_WORKER_ENABLED` |
| Chat | chat button (bottom-right) | chat button (bottom-right) | chat widget |
| Bulk AI job(s) | `enrich`, `categorize`, `cluster` | `enrich`, `categorize`, `cluster` | `nutrition`, `categorize`, `cluster` |
| Categorize target | item labels (M2M) | product `category` (+ `family` for cluster) | recipe tags (M2M) |
| Review page | **Review** (Utilities nav) | **Review** (Utilities nav) | **Review** (nav) |

### Rules that always apply
- Web search always uses `ollama.com` and needs its own key, separate from the AI provider.
- The app never makes a new label or tag without your review.
- Each household has one active background job of each kind.
- The default confidence limit is `0.8`. The app applies only existing labels/tags (and known Edibl categories).
- A model that you enter for one run does not change the provider.
