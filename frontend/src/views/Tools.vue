<script setup>
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import { api } from '../api'
import { useUI } from '../stores/ui'
import { useJobRunner } from '../composables/useJobRunner'
import ErrorState from '../components/ErrorState.vue'
import ModelNotice, { sameServer } from '../components/ModelNotice.vue'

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
// Only an owner can start a background task, so only an owner sees the buttons.
const isOwner = ref(false)
onMounted(async () => { try { isOwner.value = !!(await api.get('/me')).isOwner } catch { /* the buttons stay hidden */ } })
const aiLoadError = ref('')

// Ollama + OpenAI point at a server (base URL); Claude + Ollama Cloud are hosted
// (no base URL — the cloud host is pinned to ollama.com).
const needsBaseUrl = computed(() => ['ollama', 'openai'].includes(aiForm.value.provider))
// Providers whose models we can enumerate from the server, incl. Ollama Cloud.
const canListModels = computed(() => ['ollama', 'ollama_cloud', 'openai'].includes(aiForm.value.provider))

// What the form shows at first for the selected provider: what is in use, also when that
// comes from the add-on options. Untouched, it is not sent, so it keeps following those.
const aiShown = computed(() => (aiForm.value.provider === ai.value.provider
  ? ai.value : ai.value.connections?.[aiForm.value.provider]) || {})
// A typed key always goes with the address in the box. An emptied box means the default server.
const aiAddress = () => (needsBaseUrl.value
  && (aiForm.value.apiKey || aiForm.value.baseUrl !== (aiShown.value.baseUrl || ''))
  ? { baseUrl: aiForm.value.baseUrl } : {})
// A key goes only to the server it was entered for. The page says so before Save, for the
// address in the box; `at` is where a blank one leads.
function originOf(url) {
  try { const u = new URL(url.trim()); return u.protocol.startsWith('http') ? u.origin : '' } catch { return '' }
}
function keyNote(typed, baseUrl, at, keyServers) {
  const server = baseUrl ? originOf(baseUrl) : at
  if (typed || !server || !keyServers?.length || keyServers.includes(server)) return ''
  return `The API key is for ${keyServers[0]}. HomeHoard does not send it to ${server}. If this server needs a key, enter it here. It replaces a saved key.`
}
const aiKeyNote = computed(() => {
  const conn = ai.value.connections?.[aiForm.value.provider]
  return keyNote(aiForm.value.apiKey, aiForm.value.baseUrl,
    conn?.defaultServer, conn?.keyServers)
})
// A task uses its own key, or chat's for the same provider, whichever is for its server.
function jobKeyNote(area) {
  const v = jobAi.value[area]
  if (!v.provider) return ''        // same as chat, which has its own note
  const chat = ai.value.connections?.[v.provider]
  const own = v.clearApiKey ? [] : v.keyServers || []
  // Claude has no address of its own: one left in the box does nothing.
  return keyNote(v.apiKey, v.provider === 'claude' ? '' : v.baseUrl, chat?.server, [...own, ...(chat?.keyServers || [])])
}

// Where a blank address of a task leads: the saved server of its provider.
function jobUrlHint(area) {
  const at = ai.value.connections?.[jobAi.value[area].provider]?.server
  return at ? `server URL (blank = ${at})` : 'server URL (optional)'
}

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
    if (e.status !== 403) aiLoadError.value = e.message || 'Cannot load the AI settings.'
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
    if (e.status !== 403) chatLoadError.value = 'Cannot load the chat setting. ' + (e.message || 'Check your connection, then try again.')
  }
}
async function saveChatDefault(on) {
  chatSaving.value = true
  try {
    chatStreamDefault.value = !!(await api.put('/settings/chat', { stream: on })).stream
    ui.toast('Chat setting saved')
  } catch (e) { ui.error(e.message || 'Cannot save the settings.') } finally { chatSaving.value = false }
}
onMounted(loadChatDefault)

// Async-job AI preference: a provider+model default for background jobs, separate
// from chat. Blank provider = same as chat. A per-run choice still wins.
const blankJobArea = () => ({ provider: '', model: '', baseUrl: '', apiKey: '', apiKeySet: false })
const jobAi = ref({ enrich: blankJobArea(), organize: blankJobArea() })
const jobAiSaving = ref(false)
const jobAiLoadError = ref('')   // non-403 load failure: Save stays disabled (see chatLoadError)
const JOB_AREAS = [
  { k: 'enrich', l: 'AI descriptions' },
  { k: 'organize', l: 'AI organize (labels and groupings)' },
]
const jobSaved = ref({})         // the last answer, to tell what was edited
function setJobAi(v) {
  jobAi.value = v
  jobSaved.value = structuredClone(v)
}
async function loadJobAi() {
  jobAiLoadError.value = ''
  try { setJobAi(await api.get('/settings/ai/jobs')) } catch (e) {
    // 403 = admin-only: keep the defaults (the card is hidden anyway).
    if (e.status !== 403) jobAiLoadError.value = 'Cannot load the AI settings for background tasks. ' + (e.message || 'Check your connection, then try again.')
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
      else if (v.clearApiKey) body[a].clearApiKey = true
    }
    setJobAi(await api.put('/settings/ai/jobs', body))
    ui.toast('AI settings for background tasks saved')
  } catch (e) { ui.error(e.message || 'Cannot save the settings.') } finally { jobAiSaving.value = false }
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
    if (!jobModels.value[area].length) ui.toast('The server gave no models. Enter the model name.')
  } catch (e) { ui.error(e.message || 'Cannot list the models.') } finally { jobModelsLoading.value[area] = false }
}
async function loadAiModels() {
  aiLoadingModels.value = true
  try {
    const r = await api.post('/settings/ai/models', {
      provider: aiForm.value.provider, ...aiAddress(), apiKey: aiForm.value.apiKey })
    aiModels.value = r.models || []
    if (!aiModels.value.length) ui.toast('The server gave no models. Check the URL and the API key, or enter the model name.')
  } catch (e) { ui.error(e.message || 'Cannot list the models.') } finally { aiLoadingModels.value = false }
}
// Switching provider: show the new one's saved URL and model, so the previous provider's
// can't be saved under its namespace.
watch(() => aiForm.value.provider, (next, prev) => {
  if (prev === undefined || next === prev) return
  aiForm.value.baseUrl = aiShown.value.baseUrl || ''
  aiForm.value.model = aiShown.value.model || ''
  aiForm.value.apiKey = ''
})

function _aiPayload(extra = {}) {
  // Always send the provider; send the model only when changed and keys only when non-blank,
  // so an untouched field never overwrites a saved value. The URL: see aiAddress.
  const f = aiForm.value
  const p = { provider: f.provider, ...aiAddress(), ...extra }
  if (f.model && f.model !== aiShown.value.model) p.model = f.model
  if (f.apiKey) p.apiKey = f.apiKey
  if (f.ollamaSearchKey) p.ollamaSearchKey = f.ollamaSearchKey
  return p
}
async function saveAi() {
  aiSaving.value = true
  try {
    ai.value = await api.put('/settings/ai', _aiPayload())
    aiForm.value.baseUrl = ai.value.baseUrl
    aiForm.value.apiKey = ''
    aiForm.value.ollamaSearchKey = ''
    ui.toast('AI provider saved')
  } catch (e) { ui.error(e.message || 'Cannot save the AI provider.') } finally { aiSaving.value = false }
}
async function clearAiKey() {
  try {
    ai.value = await api.put('/settings/ai', _aiPayload({ clearApiKey: true }))
    aiForm.value.baseUrl = ai.value.baseUrl
    aiForm.value.apiKey = ''
    ui.toast('API key deleted')
  } catch (e) { ui.error(e.message || 'Cannot delete the API key.') }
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
      ui.toast(withKey ? 'Copied with the API key. Keep this code secret, like a password.'
        : 'Copied. Paste the code into your other apps.') },
    () => ui.error('Cannot copy to the clipboard.'))
}
async function applyAiSettings() {
  const raw = (syncPasteInput.value || '').trim()
  const prefix = ['AICFG1:', 'AICFG2:'].find((p) => raw.startsWith(p))
  if (!prefix) { ui.error('This is not an AI settings code. It must start with AICFG1: or AICFG2:.'); return }
  let cfg
  try { cfg = JSON.parse(decodeURIComponent(escape(atob(raw.slice(prefix.length))))) }
  catch { ui.error('Cannot read this code. Copy it again.'); return }
  if (!cfg || !cfg.provider) { ui.error('This code has no AI provider.'); return }
  syncApplying.value = true
  try {
    // Provider / URL / model — blanks omitted (match saveAi). The key is only
    // sent when the code carried one (AICFG2); blank leaves the stored key as-is.
    const hasKey = typeof cfg.apiKey === 'string' && !!cfg.apiKey.trim()
    const p = { provider: cfg.provider }
    // A key in a code without an address is for the provider's own server, not for the
    // address in use here.
    if (cfg.baseUrl) p.baseUrl = cfg.baseUrl
    else if (hasKey) p.baseUrl = cfg.provider === 'openai' ? 'https://api.openai.com/v1' : ''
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
      : 'AI settings applied. If the provider needs an API key, enter it here.')
  } catch (e) { ui.error(e.message || 'Cannot apply the settings.') } finally { syncApplying.value = false }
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
  } catch (e) { ui.error(e.message || 'Cannot start AI descriptions.') }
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
      ui.toast(`Items described: ${r.described ?? 0}.` +
        (r.remaining ? ` Items without a description: ${r.remaining}. Start again to continue.` : ''))
      return
    }
    if (enrichJob.value.status === 'error') {
      ui.error(enrichJob.value.error || 'AI descriptions stopped with an error.')
      return
    }
  } catch (e) {
    // Give up after a few consecutive failures (job gone / server down) rather
    // than spinning forever.
    if (++enrichPollFails >= 5) {
      enrichJob.value = null
      ui.error('Cannot read the status of AI descriptions. The job can still be in progress.')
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
    if (e.status !== 403) enrichResumeError.value = 'Cannot check if AI descriptions are in progress. ' + (e.message || 'Check your connection, then try again.')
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
    ? ui.error(j.error || 'Auto-categorize stopped with an error.')
    : ui.toast(`Labels added: ${j.result?.applied ?? 0}. Labels to review: ${j.result?.queued ?? 0}.`),
})
const {
  starting: cluStarting, active: cluActive,
  start: startCluster, resume: resumeCluster, stop: stopCluster,
} = useJobRunner('cluster', {
  onDone: (j) => j.status === 'error'
    ? ui.error(j.error || 'Propose groupings stopped with an error.')
    : ui.toast(`Groupings to review: ${j.result?.proposed ?? 0}.`),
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
  { p: 'ensure-asset-ids', l: 'Ensure asset IDs', d: 'Give an asset ID to each item that has none.' },
  { p: 'ensure-import-refs', l: 'Ensure import refs', d: 'Give an import reference to each item that has none.' },
  { p: 'zero-item-time-fields', l: 'Zero time fields', d: 'Remove the time from the dates of each item.' },
  { p: 'set-primary-photos', l: 'Set primary photos', d: 'If an item has photos but no primary photo, use its first photo.' },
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
    <p class="muted">HomeHoard uses this AI model for chat, AI descriptions and barcode names. The settings here
      replace the add-on options. To use a local model server (LM Studio, vLLM, llama.cpp or the
      Ollama <code>/v1</code> address), select <strong>OpenAI-compatible</strong> and enter its base URL.</p>
    <label class="field-narrow">
      <span class="muted txt-sm">Provider</span>
      <select v-model="aiForm.provider" class="input-block">
        <option value="">Off</option>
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
      Ollama Cloud always uses <code>ollama.com</code>. Enter your ollama.com API key below. Then select
      <em>List models</em> to see the models.
    </p>
    <label v-if="aiForm.provider" class="field-narrow">
      <span class="muted txt-sm">Model</span>
      <input v-model="aiForm.model" list="ai-model-list" placeholder="model name" class="input-block" />
      <datalist id="ai-model-list"><option v-for="m in aiModels" :key="m" :value="m" /></datalist>
      <button v-if="canListModels" class="secondary sm mt-6"
        :disabled="aiLoadingModels" @click="loadAiModels">
        {{ aiLoadingModels ? 'Listing…' : 'List models' }}</button>
    </label>
    <ModelNotice v-if="sameServer(aiForm, ai)" v-model="aiForm.model" :notice="ai.modelNotice"
      :saved="ai.model" class="field-narrow" />
    <label v-if="aiForm.provider" class="field-narrow">
      <span class="muted txt-sm">API key</span>
      <input v-model="aiForm.apiKey" type="password"
        :placeholder="aiForm.provider === 'ollama' ? 'optional for a local server'
          : (aiForm.provider === 'ollama_cloud' ? 'ollama.com API key (required)' : 'provider API key')"
        class="input-block" />
      <span v-if="ai.apiKeySet" class="muted" style="font-size:0.78rem">A key is saved. Leave this blank to keep it.
        <a href="#" style="color:var(--danger-text)" @click.prevent="clearAiKey">Delete saved key</a></span>
      <span v-if="aiKeyNote" class="key-note txt-sm" style="display:block;color:var(--danger-text)">{{ aiKeyNote }}</span>
    </label>
    <label class="field-narrow">
      <span class="muted txt-sm">Ollama web search key (for AI descriptions)</span>
      <input v-model="aiForm.ollamaSearchKey" type="password" placeholder="ollama.com API key"
        class="input-block" />
      <span v-if="ai.hasSearchKey" class="muted" style="font-size:0.78rem">A key is saved. Leave this blank to keep it.</span>
    </label>
    <p class="muted" style="font-size:0.8rem;max-width:520px">AI descriptions always use the Ollama web search (ollama.com). The provider above only
      writes the description.</p>
    <div class="row" style="justify-content:flex-end;max-width:520px">
      <button :disabled="aiSaving" @click="saveAi">{{ aiSaving ? 'Saving…' : 'Save' }}</button>
    </div>
  </div>

  <div v-if="canEditAi" class="card">
    <h2>Copy AI settings to your other apps</h2>
    <p class="muted w-narrow">If you also use Edibl or myMeal, you can use the same AI settings there. Copy the code
      here, then paste it into the other app. The code contains the provider, URL, model, chat setting
      and background task models. <strong>It does not contain the API key</strong> unless you select
      that below.</p>
    <label style="display:flex;gap:8px;align-items:center;max-width:520px">
      <input type="checkbox" class="w-auto" v-model="syncIncludeKey" />
      <span>Include my API key in the code</span>
    </label>
    <div v-if="syncIncludeKey" class="w-narrow mt-8">
      <input aria-label="API key to include" type="password" v-model="syncKeyInput" placeholder="Paste the API key"
        autocomplete="off" style="width:100%" />
      <p class="muted" style="font-size:0.85rem;margin-top:4px">The copied code contains your API key. Keep it secret, like a password. Paste it only
        into your own apps.</p>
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
    <p class="muted">This setting is for everyone who uses this HomeHoard. If it is on, you see each reply
      while the AI writes it. If it is off, you see the full reply at the end.</p>
    <ErrorState v-if="chatLoadError" :message="chatLoadError" @retry="loadChatDefault" />
    <label style="display:flex;gap:8px;align-items:center;max-width:520px">
      <input type="checkbox" class="w-auto" :checked="chatStreamDefault" :disabled="chatSaving || !!chatLoadError"
        @change="saveChatDefault($event.target.checked)" />
      <span>Show chat replies while the AI writes them</span>
    </label>
  </div>

  <div v-if="canEditAi" class="card">
    <h2>AI for background tasks</h2>
    <ErrorState v-if="jobAiLoadError" :message="jobAiLoadError" @retry="loadJobAi" />
    <p class="muted">Background tasks can use a different model and a different <strong>server</strong> from
      chat. For example, use a fast hosted model for chat and a small local model for slow tasks.
      <strong>Same as chat</strong> uses the provider above. If you select a model in
      <em>AI descriptions</em> or <em>AI organize</em>, that task uses it instead.</p>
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
      <ModelNotice v-if="sameServer(jobAi[area.k], jobSaved[area.k])" v-model="jobAi[area.k].model"
        :notice="jobSaved[area.k].modelNotice" :saved="jobSaved[area.k].model" />
      <!-- Its own server + key. Blank = the same one chat uses. -->
      <div v-if="jobAi[area.k].provider" class="row job-row" style="gap:8px;margin-top:6px">
        <input v-if="jobAi[area.k].provider !== 'claude'" :aria-label="area.l + ' server URL'" v-model="jobAi[area.k].baseUrl" style="flex:2"
               :placeholder="jobUrlHint(area.k)" />
        <input :aria-label="area.l + ' API key'" v-model="jobAi[area.k].apiKey" type="password" class="fill"
               :placeholder="jobAi[area.k].apiKeySet
                 ? '•••• (saved, blank = keep)' : 'API key (optional)'" />
        <button v-if="jobAi[area.k].apiKeySet" type="button" class="secondary sm"
                @click="clearJobKey(area.k)">Clear</button>
      </div>
      <p v-if="jobKeyNote(area.k)" class="key-note txt-sm" style="color:var(--danger-text)">{{ jobKeyNote(area.k) }}</p>
    </div>
    <div class="row" style="justify-content:flex-end;max-width:520px">
      <button :disabled="jobAiSaving || !!jobAiLoadError" @click="saveJobAi">{{ jobAiSaving ? 'Saving…' : 'Save' }}</button>
    </div>
  </div>

  <div v-if="isOwner" class="card">
    <h2>AI descriptions</h2>
    <p class="muted">HomeHoard looks online (Ollama web search) for each item that has no description and saves a
      short description. Search
      then uses this description too. This needs an “Ollama web search key”. Enter it in AI provider on
      this page. You can leave this page while the task
      runs. For one item, use ✨ Describe on the item page.</p>
    <div v-if="!enrichActive">
      <label style="display:block;max-width:520px;margin-bottom:8px">
        <span class="muted txt-sm">Note for the AI (optional)</span>
        <textarea v-model="enrichForm.note" rows="2"
          placeholder="e.g. These are camping items. Include brand and model." class="input-block"></textarea>
      </label>
      <div style="display:flex;gap:8px;max-width:520px;margin-bottom:10px">
        <label class="fill">
          <span class="muted txt-sm">Provider</span>
          <select v-model="enrichForm.provider" class="input-block">
            <option value="">Default provider</option>
            <option value="ollama">Ollama</option>
            <option value="openai">OpenAI-compatible</option>
            <option value="claude">Anthropic Claude</option>
          </select>
        </label>
        <label class="fill">
          <span class="muted txt-sm">Model name (optional)</span>
          <input v-model="enrichForm.model" placeholder="model name" class="input-block" />
        </label>
      </div>
      <ErrorState v-if="enrichResumeError" :message="enrichResumeError" @retry="resumeEnrich" />
      <button class="secondary" :disabled="enrichStarting || !!enrichResumeError" @click="startEnrich">
        {{ enrichStarting ? 'Starting…' : '✨ Describe items' }}</button>
    </div>
    <div v-else class="w-narrow">
      <div class="muted" style="font-size:0.85rem;margin-bottom:6px">
        Describing… {{ enrichJob.done }}<span v-if="enrichJob.total">/{{ enrichJob.total }}</span> items</div>
      <progress :value="enrichJob.done" :max="enrichJob.total || 1" style="width:100%"></progress>
    </div>
  </div>

  <div v-if="isOwner" class="card">
    <h2>AI organize</h2>
    <p class="muted">The AI finds labels for items that have none, and proposes groupings. If the AI is
      confident and the label exists, HomeHoard adds the label itself. You review all the others. The
      AI uses your answers the next time.</p>
    <div style="display:flex;gap:8px;max-width:520px;margin-bottom:10px">
      <label style="flex:2">
        <span class="muted txt-sm">Note for the AI (optional)</span>
        <input v-model="organizeForm.note" placeholder="e.g. group by room" class="input-block" />
      </label>
      <label class="fill">
        <span class="muted txt-sm">Model (optional)</span>
        <input v-model="organizeForm.model" placeholder="model name" class="input-block" />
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
    <p class="muted">This report shows the value of what you own, for insurance. It has totals by location and
      label, the warranty status and photos. Print it, save it as a PDF or export a CSV file.</p>
    <router-link to="/report"><button class="secondary">📄 Open inventory report</button></router-link>
  </div>

  <div class="card">
    <h2>QR stickers</h2>
    <p class="muted">Print the HomeHoard QR codes of your items, bins and locations on one sheet. There are
      three label sizes: standard (3 in a row), small (4 in a row) and large (2 in a row).</p>
    <router-link to="/labels/print"><button class="secondary">🖨️ Print QR stickers</button></router-link>
  </div>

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
