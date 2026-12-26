<script setup>
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import { api } from '../api'
import { useUI } from '../stores/ui'
import { useJobRunner } from '../composables/useJobRunner'
import ErrorState from '../components/ErrorState.vue'
import NotifierSettings from '../components/NotifierSettings.vue'

const ui = useUI()

// AI provider config — the LLM/SLM used for chat + tooling. Instance-global,
// overrides the add-on options. Only the instance admin (founding household owner)
// may read/edit it; others get 403, so we hide the card rather than show a form
// that can't save.
const PROVIDER_LABELS = {
  ollama: 'Ollama (self-hosted)',
  ollama_cloud: 'Ollama Cloud (ollama.com)',
  openai: 'OpenAI-compatible (incl. local SLMs)',
  claude: 'Anthropic Claude',
}
const ai = ref({ provider: '', baseUrl: '', model: '', apiKeySet: false, hasSearchKey: false, validProviders: [] })
const aiForm = ref({ provider: '', baseUrl: '', model: '', apiKey: '', ollamaSearchKey: '' })
const aiModels = ref([])
const aiSaving = ref(false)
const aiLoadingModels = ref(false)
const canEditAi = ref(false)
const aiLoadError = ref('')

// Ollama + OpenAI point at a server (base URL); Claude + Ollama Cloud are hosted
// (no base URL — the cloud host is pinned to ollama.com).
const needsBaseUrl = computed(() => ['ollama', 'openai'].includes(aiForm.value.provider))
// Providers whose models we can enumerate from the server, incl. Ollama Cloud.
const canListModels = computed(() => ['ollama', 'ollama_cloud', 'openai'].includes(aiForm.value.provider))

async function loadAi() {
  aiLoadError.value = ''
  try {
    ai.value = await api.get('/settings/ai')
    aiForm.value = { provider: ai.value.provider, baseUrl: ai.value.baseUrl,
      model: ai.value.model, apiKey: '', ollamaSearchKey: '' }
    canEditAi.value = true
  } catch (e) {
    canEditAi.value = false
    // 403 = not the instance admin: hide the card. Anything else is a real
    // failure the admin needs to see, not a silently missing card.
    if (e.status !== 403) aiLoadError.value = e.message || 'Could not load the AI settings.'
  }
}

// Household default for streaming chat replies (owner-editable). Each browser can
// override it on the Assistant page; the default is classic POST.
const chatStreamDefault = ref(false)
const chatSaving = ref(false)
// Set when the current value couldn't be read (non-403): saving would overwrite
// the real setting with the default, so the control stays disabled until a retry works.
const chatLoadError = ref('')
async function loadChatDefault() {
  chatLoadError.value = ''
  try { chatStreamDefault.value = !!(await api.get('/settings/chat')).stream } catch (e) {
    // 403 = not allowed to read it: keep the default (the card is hidden anyway).
    if (e.status !== 403) chatLoadError.value = 'Couldn’t load the chat default. ' + (e.message || 'Check your connection and try again.')
  }
}
async function saveChatDefault(on) {
  chatSaving.value = true
  try {
    chatStreamDefault.value = !!(await api.put('/settings/chat', { stream: on })).stream
    ui.toast('Saved chat default')
  } catch (e) { ui.error(e.message || 'Could not save') } finally { chatSaving.value = false }
}
onMounted(loadChatDefault)

// Async-job AI preference: a provider+model default for background jobs, separate
// from chat. Blank provider = same as chat. A per-run choice still wins.
const blankJobArea = () => ({ provider: '', model: '', baseUrl: '', apiKey: '', apiKeySet: false })
const jobAi = ref({ enrich: blankJobArea(), organize: blankJobArea() })
const jobAiSaving = ref(false)
const jobAiLoadError = ref('')   // non-403 load failure: Save stays disabled (see chatLoadError)
const JOB_AREAS = [
  { k: 'enrich', l: 'Enrichment (descriptions)' },
  { k: 'organize', l: 'Background (auto-categorize + groupings)' },
]
async function loadJobAi() {
  jobAiLoadError.value = ''
  try { jobAi.value = await api.get('/settings/ai/jobs') } catch (e) {
    // 403 = admin-only: keep the defaults (the card is hidden anyway).
    if (e.status !== 403) jobAiLoadError.value = 'Couldn’t load the background-task AI settings. ' + (e.message || 'Check your connection and try again.')
  }
}
async function saveJobAi() {
  jobAiSaving.value = true
  try {
    // Send the typed key only when one was typed: blank means "leave the stored
    // key alone", so posting '' on every save would wipe it.
    const body = {}
    for (const a of ['enrich', 'organize']) {
      const v = jobAi.value[a]
      body[a] = { provider: v.provider, model: v.model, baseUrl: v.baseUrl }
      if (v.apiKey) body[a].apiKey = v.apiKey
      if (v.clearApiKey) body[a].clearApiKey = true
    }
    jobAi.value = await api.put('/settings/ai/jobs', body)
    ui.toast('Saved background-task AI')
  } catch (e) { ui.error(e.message || 'Could not save') } finally { jobAiSaving.value = false }
}

function clearJobKey(area) {
  jobAi.value[area].apiKey = ''
  jobAi.value[area].clearApiKey = true
  jobAi.value[area].apiKeySet = false
}
onMounted(loadJobAi)

// Model picker for the background-task preference: probe the chosen provider
// (blank = the chat provider) for its models, so you can pick a small/local SLM
// instead of typing its name. Uses that provider's saved config.
const jobModels = ref({ enrich: [], organize: [] })
const jobModelsLoading = ref({ enrich: false, organize: false })
async function listJobModels(area) {
  jobModelsLoading.value[area] = true
  try {
    const r = await api.post('/settings/ai/models', { provider: jobAi.value[area].provider })
    jobModels.value[area] = r.models || []
    if (!jobModels.value[area].length) ui.toast('No models reported — type the model name.')
  } catch (e) { ui.error(e.message || 'Could not list models') } finally { jobModelsLoading.value[area] = false }
}
async function loadAiModels() {
  aiLoadingModels.value = true
  try {
    const r = await api.post('/settings/ai/models', {
      provider: aiForm.value.provider, baseUrl: aiForm.value.baseUrl, apiKey: aiForm.value.apiKey })
    aiModels.value = r.models || []
    if (!aiModels.value.length) ui.toast('No models returned — check the URL/key, or type the model name.')
  } catch (e) { ui.error(e.message || 'Could not list models') } finally { aiLoadingModels.value = false }
}
// Switching provider: drop the previous provider's URL/model/key from the form so
// they can't be saved under the new provider's namespace. (Save also omits blanks.)
watch(() => aiForm.value.provider, (next, prev) => {
  if (prev === undefined || next === prev) return
  // Returning to the currently-saved provider restores its loaded values.
  if (next === ai.value.provider) {
    aiForm.value.baseUrl = ai.value.baseUrl
    aiForm.value.model = ai.value.model
  } else {
    aiForm.value.baseUrl = ''
    aiForm.value.model = ''
  }
  aiForm.value.apiKey = ''
})

function _aiPayload(extra = {}) {
  // Always send the provider; send URL/model/keys only when non-blank, so an
  // untouched field never overwrites or cross-pollutes a saved value.
  const f = aiForm.value
  const p = { provider: f.provider, ...extra }
  if (f.baseUrl) p.baseUrl = f.baseUrl
  if (f.model) p.model = f.model
  if (f.apiKey) p.apiKey = f.apiKey
  if (f.ollamaSearchKey) p.ollamaSearchKey = f.ollamaSearchKey
  return p
}
async function saveAi() {
  aiSaving.value = true
  try {
    ai.value = await api.put('/settings/ai', _aiPayload())
    aiForm.value.apiKey = ''
    aiForm.value.ollamaSearchKey = ''
    ui.toast('AI provider saved')
  } catch (e) { ui.error(e.message || 'Save failed') } finally { aiSaving.value = false }
}
async function clearAiKey() {
  try {
    ai.value = await api.put('/settings/ai', _aiPayload({ clearApiKey: true }))
    aiForm.value.apiKey = ''
    ui.toast('Saved API key cleared')
  } catch (e) { ui.error(e.message || 'Could not clear key') }
}

// ── Cross-app sync: copy this app's AI config to Edibl / myMeal as a code string.
// The API key is NEVER included; field names are app-agnostic so the string is
// interchangeable across the three apps.
const syncPasteInput = ref('')
const syncApplying = ref(false)
// Opt-in: also embed the API key in the copied code. Off by default. Uses its
// OWN field (the provider form's apiKey is write-only and cleared after save).
const syncIncludeKey = ref(false)
const syncKeyInput = ref('')
function copyAiSettings() {
  const cfg = {
    v: 1,
    provider: ai.value.provider || '',
    baseUrl: ai.value.baseUrl || '',
    model: ai.value.model || '',
    stream: !!chatStreamDefault.value,
    // Named fields ONLY. Spreading the whole area object used to be safe and
    // stopped being safe the moment it could hold a typed apiKey — that would
    // have ridden along inside a keyless AICFG1 code. baseUrl is deliberately
    // excluded too: the async server is specific to this machine, and the code
    // is meant to be pasted into the app running on a different one.
    jobEnrich: { provider: jobAi.value.enrich?.provider || '', model: jobAi.value.enrich?.model || '' },
    jobOrganize: { provider: jobAi.value.organize?.provider || '', model: jobAi.value.organize?.model || '' },
  }
  const withKey = syncIncludeKey.value && !!syncKeyInput.value.trim()
  if (withKey) cfg.apiKey = syncKeyInput.value.trim()
  // AICFG2 signals the code carries a secret; keyless codes stay AICFG1.
  const str = (withKey ? 'AICFG2:' : 'AICFG1:') +
    btoa(unescape(encodeURIComponent(JSON.stringify(cfg))))
  navigator.clipboard.writeText(str).then(
    () => { syncKeyInput.value = ''
      ui.toast(withKey ? 'Copied with API key — treat it like a password'
        : 'Copied — paste into your other apps’ Settings') },
    () => ui.error('Could not copy to clipboard'))
}
async function applyAiSettings() {
  const raw = (syncPasteInput.value || '').trim()
  const prefix = ['AICFG1:', 'AICFG2:'].find((p) => raw.startsWith(p))
  if (!prefix) { ui.error('That doesn’t look like an AI-settings code.'); return }
  let cfg
  try { cfg = JSON.parse(decodeURIComponent(escape(atob(raw.slice(prefix.length))))) }
  catch { ui.error('Couldn’t read that code — copy it again.'); return }
  if (!cfg || !cfg.provider) { ui.error('That code has no provider.'); return }
  syncApplying.value = true
  try {
    // Provider / URL / model — blanks omitted (match saveAi). The key is only
    // sent when the code carried one (AICFG2); blank leaves the stored key as-is.
    const hasKey = typeof cfg.apiKey === 'string' && !!cfg.apiKey.trim()
    const p = { provider: cfg.provider }
    if (cfg.baseUrl) p.baseUrl = cfg.baseUrl
    if (cfg.model) p.model = cfg.model
    if (hasKey) p.apiKey = cfg.apiKey.trim()
    await api.put('/settings/ai', p)
    if (typeof cfg.stream === 'boolean') await api.put('/settings/chat', { stream: cfg.stream })
    if (cfg.jobEnrich || cfg.jobOrganize) {
      await api.put('/settings/ai/jobs', {
        enrich: cfg.jobEnrich || { provider: '', model: '' },
        organize: cfg.jobOrganize || { provider: '', model: '' } })
    }
    // Reload so the UI reflects what was applied.
    ai.value = await api.get('/settings/ai')
    aiForm.value = { provider: ai.value.provider, baseUrl: ai.value.baseUrl,
      model: ai.value.model, apiKey: '', ollamaSearchKey: '' }
    chatStreamDefault.value = !!(await api.get('/settings/chat')).stream
    await loadJobAi()
    syncPasteInput.value = ''
    ui.toast(hasKey ? 'AI settings and API key applied.'
      : 'AI settings applied — add this app’s API key if the provider needs one.')
  } catch (e) { ui.error(e.message || 'Could not apply settings.') } finally { syncApplying.value = false }
}
onMounted(loadAi)

async function runAction(path, label) {
  const res = await api.post('/actions/' + path)
  ui.toast(`${label}: ${res.completed} updated`)
}

// Enrichment now runs as a background job (async, survives navigation). We enqueue
// and poll for progress; on mount we resume showing any job already running.
const enrichJob = ref(null)
const enrichForm = ref({ note: '', provider: '', model: '' })
const enrichStarting = ref(false)
let enrichTimer = null
const enrichActive = computed(() =>
  enrichJob.value && ['pending', 'running'].includes(enrichJob.value.status))

async function startEnrich() {
  if (enrichStarting.value) return
  enrichStarting.value = true
  const body = {}
  if (enrichForm.value.note.trim()) body.note = enrichForm.value.note.trim()
  if (enrichForm.value.provider) body.provider = enrichForm.value.provider
  if (enrichForm.value.model.trim()) body.model = enrichForm.value.model.trim()
  try {
    enrichJob.value = await api.post('/jobs/enrich', body)
    pollEnrich()
  } catch (e) { ui.error(e.message || 'Could not start enrichment.') }
  finally { enrichStarting.value = false }
}
let enrichPollFails = 0
async function pollEnrich() {
  if (!enrichJob.value) return
  const id = enrichJob.value.id
  try {
    enrichJob.value = await api.get(`/jobs/${id}`)
    enrichPollFails = 0
    if (enrichJob.value.status === 'done') {
      const r = enrichJob.value.result || {}
      ui.toast(`Described ${r.described ?? 0} item(s).` +
        (r.remaining ? ` ${r.remaining} still missing — run again to continue.` : ''))
      return
    }
    if (enrichJob.value.status === 'error') {
      ui.error(enrichJob.value.error || 'Enrichment failed.')
      return
    }
  } catch (e) {
    // Give up after a few consecutive failures (job gone / server down) rather
    // than spinning forever.
    if (++enrichPollFails >= 5) {
      enrichJob.value = null
      ui.error('Lost track of the enrichment job.')
      return
    }
  }
  enrichTimer = setTimeout(pollEnrich, 1500)
}
// Non-403 failure to check for a running job: starting another could double up,
// so Start stays disabled until a retry works.
const enrichResumeError = ref('')
async function resumeEnrich() {
  enrichResumeError.value = ''
  try {
    const r = await api.get('/jobs?kind=enrich')
    const active = (r.items || []).find(j => ['pending', 'running'].includes(j.status))
    if (active) { enrichJob.value = active; pollEnrich() }
  } catch (e) {
    if (e.status !== 403) enrichResumeError.value = 'Couldn’t check for a running enrichment job. ' + (e.message || 'Check your connection and try again.')
  }
}
onMounted(resumeEnrich)
onUnmounted(() => clearTimeout(enrichTimer))

// AI organize: auto-categorize (label) items + propose clusters. Both are jobs.
const {
  job: catJob, starting: catStarting, active: catActive,
  start: startCategorize, resume: resumeCategorize, stop: stopCategorize,
} = useJobRunner('categorize', {
  onDone: (j) => j.status === 'error'
    ? ui.error(j.error || 'Categorize failed.')
    : ui.toast(`Categorize: ${j.result?.applied ?? 0} applied, ${j.result?.queued ?? 0} to review.`),
})
const {
  starting: cluStarting, active: cluActive,
  start: startCluster, resume: resumeCluster, stop: stopCluster,
} = useJobRunner('cluster', {
  onDone: (j) => j.status === 'error'
    ? ui.error(j.error || 'Clustering failed.')
    : ui.toast(`Found ${j.result?.proposed ?? 0} grouping(s) to review.`),
})
const organizeForm = ref({ note: '', model: '' })
function organizeBody() {
  const b = {}
  if (organizeForm.value.note.trim()) b.note = organizeForm.value.note.trim()
  if (organizeForm.value.model.trim()) b.model = organizeForm.value.model.trim()
  return b
}
onMounted(() => { resumeCategorize(); resumeCluster() })
onUnmounted(() => { stopCategorize(); stopCluster() })

const actions = [
  { p: 'ensure-asset-ids', l: 'Ensure asset IDs', d: 'Assign missing asset IDs' },
  { p: 'ensure-import-refs', l: 'Ensure import refs', d: 'Backfill import references' },
  { p: 'zero-item-time-fields', l: 'Zero time fields', d: 'Strip time from date fields' },
  { p: 'set-primary-photos', l: 'Set primary photos', d: 'Pick a primary photo per item' },
]
</script>

<template>
  <div class="page-head"><h1>Tools</h1></div>

  <div v-if="aiLoadError" class="card">
    <h2>AI provider</h2>
    <ErrorState :message="aiLoadError" @retry="loadAi" />
  </div>

  <div v-else-if="canEditAi" class="card">
    <h2>AI provider</h2>
    <p class="muted">The LLM or local SLM used for chat and tooling (AI descriptions,
      barcode identify). Set it here (overrides the add-on options) or in the add-on
      configuration. Pick <strong>OpenAI-compatible</strong> and a base URL to use a local
      model server (LM Studio, vLLM, llama.cpp, Ollama's <code>/v1</code>).</p>
    <label class="field-narrow">
      <span class="muted txt-sm">Provider</span>
      <select v-model="aiForm.provider" class="input-block">
        <option value="">Disabled</option>
        <option v-for="p in ai.validProviders" :key="p" :value="p">{{ PROVIDER_LABELS[p] || p }}</option>
      </select>
    </label>
    <label v-if="needsBaseUrl" class="field-narrow">
      <span class="muted txt-sm">Base URL</span>
      <input v-model="aiForm.baseUrl"
        :placeholder="aiForm.provider === 'ollama' ? 'http://localhost:11434' : 'http://localhost:1234/v1'"
        class="input-block" />
    </label>
    <p v-if="aiForm.provider === 'ollama_cloud'" class="muted" style="font-size:0.8rem;max-width:520px;margin:-2px 0 10px">
      Ollama's hosted cloud — pinned to <code>ollama.com</code>. Paste your ollama.com API key below,
      then <em>List models</em> to pick one.
    </p>
    <label v-if="aiForm.provider" class="field-narrow">
      <span class="muted txt-sm">Model</span>
      <input v-model="aiForm.model" list="ai-model-list" placeholder="model name" class="input-block" />
      <datalist id="ai-model-list"><option v-for="m in aiModels" :key="m" :value="m" /></datalist>
      <button v-if="canListModels" class="secondary sm mt-6"
        :disabled="aiLoadingModels" @click="loadAiModels">
        {{ aiLoadingModels ? 'Listing…' : 'List models' }}</button>
    </label>
    <label v-if="aiForm.provider" class="field-narrow">
      <span class="muted txt-sm">API key</span>
      <input v-model="aiForm.apiKey" type="password"
        :placeholder="aiForm.provider === 'ollama' ? 'optional for a local server'
          : (aiForm.provider === 'ollama_cloud' ? 'ollama.com API key (required)' : 'provider API key')"
        class="input-block" />
      <span v-if="ai.apiKeySet" class="muted" style="font-size:0.78rem">A key is saved — leave blank to keep it.
        <a href="#" style="color:var(--danger)" @click.prevent="clearAiKey">Clear saved key</a></span>
    </label>
    <label class="field-narrow">
      <span class="muted txt-sm">Ollama web-search key (for enrichment)</span>
      <input v-model="aiForm.ollamaSearchKey" type="password" placeholder="ollama.com API key"
        class="input-block" />
      <span v-if="ai.hasSearchKey" class="muted" style="font-size:0.78rem">A key is saved — leave blank to keep it.</span>
    </label>
    <p class="muted" style="font-size:0.8rem;max-width:520px">Enrichment's <em>web search</em> uses
      Ollama's hosted search (ollama.com) regardless of the provider above; the provider only
      writes the description.</p>
    <div class="row" style="justify-content:flex-end;max-width:520px">
      <button :disabled="aiSaving" @click="saveAi">{{ aiSaving ? 'Saving…' : 'Save' }}</button>
    </div>
  </div>

  <div v-if="canEditAi" class="card">
    <h2>Sync to your other apps</h2>
    <p class="muted w-narrow">Deploying Edibl, HomeHoard, and myMeal together? Copy this
      app's AI settings — provider, URL, model, streaming default, and background-task models — and paste
      the code into the other apps so you configure the LLM once. By default <strong>the API key is
      not included</strong>; add each app's key separately, or opt in below to embed it.</p>
    <label style="display:flex;gap:8px;align-items:center;max-width:520px">
      <input type="checkbox" class="w-auto" v-model="syncIncludeKey" />
      <span>Also include my API key in the code</span>
    </label>
    <div v-if="syncIncludeKey" class="w-narrow mt-8">
      <input aria-label="API key to embed" type="password" v-model="syncKeyInput" placeholder="Paste the API key to embed"
        autocomplete="off" style="width:100%" />
      <p class="muted" style="font-size:0.85rem;margin-top:4px">Your API key will be embedded in the
        copied text — treat it like a password and only paste it into your own apps.</p>
    </div>
    <div class="row w-narrow mt-8">
      <button class="secondary" @click="copyAiSettings">📋 Copy AI settings</button>
    </div>
    <label style="display:block;max-width:520px;margin-top:12px">
      <span class="muted txt-sm">Paste a settings code from another app</span>
      <input v-model="syncPasteInput" placeholder="AICFG1:… or AICFG2:…" class="input-block" />
    </label>
    <div class="row" style="justify-content:flex-end;max-width:520px;margin-top:8px">
      <button class="secondary" :disabled="syncApplying || !syncPasteInput.trim()" @click="applyAiSettings">
        {{ syncApplying ? 'Applying…' : 'Apply' }}</button>
    </div>
  </div>

  <div v-if="canEditAi" class="card">
    <h2>Chat</h2>
    <p class="muted">Household default for how chat replies arrive. <strong>Stream</strong>
      shows the answer as it's written; <strong>classic</strong> shows it all at once.</p>
    <ErrorState v-if="chatLoadError" :message="chatLoadError" @retry="loadChatDefault" />
    <label style="display:flex;gap:8px;align-items:center;max-width:520px">
      <input type="checkbox" class="w-auto" :checked="chatStreamDefault" :disabled="chatSaving || !!chatLoadError"
        @change="saveChatDefault($event.target.checked)" />
      <span>Stream chat responses by default</span>
    </label>
  </div>

  <div v-if="canEditAi" class="card">
    <h2>AI for background tasks</h2>
    <ErrorState v-if="jobAiLoadError" :message="jobAiLoadError" @retry="loadJobAi" />
    <p class="muted">Run background jobs on a different model — and a different
      <strong>server</strong> — from chat. The usual setup is a fast hosted model for chat
      and a small local model on your own machine for the slow bulk work, which can take as
      long as it likes because nobody is waiting on it.
      <strong>Same as chat</strong> uses the provider above.
      A per-run choice (on <em>AI descriptions</em> / <em>AI organize</em>) still wins.</p>
    <div v-for="area in JOB_AREAS" :key="area.k" style="max-width:520px;margin-bottom:14px">
      <div class="muted" style="font-size:0.85rem;font-weight:600;margin-bottom:4px">{{ area.l }}</div>
      <div class="row" style="gap:8px">
        <select :aria-label="area.l + ' provider'" v-model="jobAi[area.k].provider" class="fill">
          <option value="">Same as chat</option>
          <option v-for="p in ai.validProviders" :key="p" :value="p">{{ PROVIDER_LABELS[p] || p }}</option>
        </select>
        <select :aria-label="area.l + ' model'" v-if="jobModels[area.k].length" v-model="jobAi[area.k].model" class="fill">
          <option value="">Default model</option>
          <option v-for="m in jobModels[area.k]" :key="m" :value="m">{{ m }}</option>
          <option v-if="jobAi[area.k].model && !jobModels[area.k].includes(jobAi[area.k].model)"
                  :value="jobAi[area.k].model">{{ jobAi[area.k].model }} (current)</option>
        </select>
        <input :aria-label="area.l + ' model'" v-else v-model="jobAi[area.k].model" placeholder="model (optional)" class="fill" />
        <button type="button" class="secondary sm" :disabled="jobModelsLoading[area.k]"
                @click="listJobModels(area.k)">{{ jobModelsLoading[area.k] ? '…' : 'List' }}</button>
      </div>
      <!-- Its own server + key. Blank = the same one chat uses. -->
      <div v-if="jobAi[area.k].provider" class="row job-row" style="gap:8px;margin-top:6px">
        <input :aria-label="area.l + ' server URL'" v-model="jobAi[area.k].baseUrl" style="flex:2"
               placeholder="server, e.g. http://192.168.1.50:11434 (blank = same as chat)" />
        <input :aria-label="area.l + ' API key'" v-model="jobAi[area.k].apiKey" type="password" class="fill"
               :placeholder="jobAi[area.k].apiKeySet
                 ? '•••• (saved — leave blank to keep)' : 'API key (optional)'" />
        <button v-if="jobAi[area.k].apiKeySet" type="button" class="secondary sm"
                @click="clearJobKey(area.k)">Clear</button>
      </div>
    </div>
    <div class="row" style="justify-content:flex-end;max-width:520px">
      <button :disabled="jobAiSaving || !!jobAiLoadError" @click="saveJobAi">{{ jobAiSaving ? 'Saving…' : 'Save' }}</button>
    </div>
  </div>

  <div class="card">
    <h2>AI descriptions</h2>
    <p class="muted">Look items up online (Ollama web search) and store a short searchable description,
      so search finds them by what they actually are. Needs an Ollama search key set in the add-on options
      (or <code>HBOX_OLLAMA_SEARCH_KEY</code>). Runs in the background — you can leave this page.
      Per-item, use ✨ Describe on the item page.</p>
    <div v-if="!enrichActive">
      <label style="display:block;max-width:520px;margin-bottom:8px">
        <span class="muted txt-sm">Note (optional guidance for the AI)</span>
        <textarea v-model="enrichForm.note" rows="2"
          placeholder="e.g. these are camping items — note brand and model" class="input-block"></textarea>
      </label>
      <div style="display:flex;gap:8px;max-width:520px;margin-bottom:10px">
        <label class="fill">
          <span class="muted txt-sm">Model to use</span>
          <select v-model="enrichForm.provider" class="input-block">
            <option value="">Default provider</option>
            <option value="ollama">Ollama</option>
            <option value="openai">OpenAI-compatible</option>
            <option value="claude">Anthropic Claude</option>
          </select>
        </label>
        <label class="fill">
          <span class="muted txt-sm">Model name (optional)</span>
          <input v-model="enrichForm.model" placeholder="override model" class="input-block" />
        </label>
      </div>
      <ErrorState v-if="enrichResumeError" :message="enrichResumeError" @retry="resumeEnrich" />
      <button class="secondary" :disabled="enrichStarting || !!enrichResumeError" @click="startEnrich">
        {{ enrichStarting ? 'Starting…' : '✨ Describe items missing a description' }}</button>
    </div>
    <div v-else class="w-narrow">
      <div class="muted" style="font-size:0.85rem;margin-bottom:6px">
        Describing… {{ enrichJob.done }}<span v-if="enrichJob.total">/{{ enrichJob.total }}</span> items</div>
      <progress :value="enrichJob.done" :max="enrichJob.total || 1" style="width:100%"></progress>
    </div>
  </div>

  <div class="card">
    <h2>AI organize</h2>
    <p class="muted">Use your AI provider to auto-label items and propose groupings.
      Confident labels are applied automatically; the rest wait for your review, and
      your accept/reject choices teach later runs.</p>
    <div style="display:flex;gap:8px;max-width:520px;margin-bottom:10px">
      <label style="flex:2">
        <span class="muted txt-sm">Note (optional guidance)</span>
        <input v-model="organizeForm.note" placeholder="e.g. group by room" class="input-block" />
      </label>
      <label class="fill">
        <span class="muted txt-sm">Model (optional)</span>
        <input v-model="organizeForm.model" placeholder="override model" class="input-block" />
      </label>
    </div>
    <div class="row" style="gap:8px;flex-wrap:wrap;align-items:center">
      <button class="secondary" :disabled="catStarting || catActive" @click="startCategorize(organizeBody())">
        {{ catActive ? `Categorizing… ${catJob.done}/${catJob.total || '…'}` : 'Auto-categorize items' }}
      </button>
      <button class="secondary" :disabled="cluStarting || cluActive" @click="startCluster(organizeBody())">
        {{ cluActive ? 'Finding groupings…' : 'Propose groupings' }}
      </button>
      <router-link to="/review" class="muted" style="font-size:.9rem">Review suggestions →</router-link>
    </div>
  </div>

  <div class="card">
    <h2>Inventory report</h2>
    <p class="muted">A valuation &amp; insurance summary of everything you own — totals by location and label,
      warranty status, and a photo appendix. Print to PDF or export CSV for your insurer.</p>
    <router-link to="/report"><button class="secondary">📄 Open inventory report</button></router-link>
  </div>

  <div class="card">
    <h2>QR label sheet</h2>
    <p class="muted">Pick any of your generated QR codes — across items, bins, and locations — and print
      them as a tidy grid in your choice of three label sizes (address 3-up, small 4-up, large 2-up).</p>
    <router-link to="/labels/print"><button class="secondary">🖨️ Print sheet…</button></router-link>
  </div>

  <NotifierSettings />

  <div class="card">
    <h2>Maintenance actions</h2>
    <div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(230px,1fr))">
      <div v-for="a in actions" :key="a.p" class="card" style="box-shadow:none">
        <h3>{{ a.l }}</h3>
        <p class="muted txt-sm">{{ a.d }}</p>
        <button class="secondary sm" @click="runAction(a.p, a.l)">Run</button>
      </div>
    </div>
  </div>
</template>
