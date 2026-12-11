<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { api } from '../api'
import { useUI } from '../stores/ui'
import { useLoader } from '../components/useLoader'
import { useConfirm } from '../composables/useConfirm'
import { useCameraScanner, tokenFromText, LOAD_ERROR } from '../composables/useCameraScanner'
import ErrorState from '../components/ErrorState.vue'

// A stocktake counts one bin or location, then writes the differences back.
// The backend owns every invariant (one open session per group, the expected
// set, the guarded apply); this view forwards raw scan text to
// POST /stocktakes/<id>/entries and renders the progress it answers with.
// Scanning marks an item found — a count is optional and entered per scan,
// because the entries endpoint addresses items by code and a scan is the one
// moment the code is at hand. "Mark missing"/"Mark found" on the checklist
// resolves the item's own code (QR tag first, then product barcode).

const ui = useUI()
const confirm = useConfirm()

const session = ref(null)     // the progress payload, or null for the scope picker
let writesDone = 0            // writes this page has seen land (stale-fetch guard)
const { loading, error, reload: load, refresh } = useLoader(async () => {
  const before = writesDone
  const { sessions } = await api.get('/stocktakes')
  if (writesDone !== before) return // a write landed mid-fetch; its response is newer
  // Resume the open session if there is one (one open session per group).
  const open = sessions.find((s) => s.status === 'open')
  if (open) {
    const fresh = await api.get(`/stocktakes/${open.id}`)
    if (writesDone === before) session.value = fresh
    return
  }
  // Nothing open: show the picker, unless a finished session is on screen
  // (read-only) — it stays until "New stocktake" clears it.
  if (!session.value || session.value.status === 'open') session.value = null
})

const isOpen = computed(() => !!session.value && session.value.status === 'open')
const deltaText = computed(() => {
  const d = session.value?.discrepancies || []
  if (!d.length) return 'none'
  const net = Math.round(d.reduce((s, x) => s + Number(x.delta || 0), 0) * 1000) / 1000
  return `${net > 0 ? '+' : ''}${net} across ${d.length} item${d.length === 1 ? '' : 's'}`
})

/* ---------- scope picker ---------- */

const picker = ref({ bins: null, locations: null })
const pickerError = ref('')
const selected = ref('')
const starting = ref(false)
const startError = ref('')
const hasScopes = computed(
  () => (picker.value.bins?.length || 0) + (picker.value.locations?.length || 0) > 0,
)

async function loadPickerData() {
  pickerError.value = ''
  try {
    const [bs, ls] = await Promise.all([api.get('/bins'), api.get('/locations')])
    picker.value = { bins: bs, locations: ls }
  } catch (e) {
    pickerError.value = "Couldn't load bins and locations."
  }
}
// The picker is the landing state whenever no session is open; its lists are
// fetched the first time it becomes visible, not on every refresh.
watch(
  () => !loading.value && !error.value && !session.value,
  (show) => { if (show && !picker.value.bins && !pickerError.value) loadPickerData() },
)

async function startSession() {
  if (!selected.value || starting.value) return
  starting.value = true
  startError.value = ''
  try {
    const [kind, id] = selected.value.split(':')
    const res = await api.post('/stocktakes', kind === 'bin' ? { binId: id } : { locationId: id })
    writesDone++
    resetForSession()
    session.value = res
    ui.toast(`Stocktake started — ${res.scope?.name || ''}`.trim())
  } catch (e) {
    startError.value = e.message || 'Could not start the stocktake'
    // 409: one is already open (perhaps started elsewhere) — the refresh
    // discovers it and the view switches to resuming it.
    if (e.status === 409) refresh()
  } finally {
    starting.value = false
  }
}

/* ---------- scanning ---------- */

const feedback = ref(null)    // { ok, text } — the last scan's outcome, as text
const qtyPrompt = ref(null)   // { code, name, value } — optional count for the last scan
const manual = ref('')
const posting = ref(false)

const { video, status: camStatus, error: camError, engine, start: startCam, stop: stopCam } =
  useCameraScanner(submitCode)

// The camera runs while an open session is on screen and stops for anything
// else (finished session, picker, unmount). Keyed on id+status so applying or
// cancelling — same id — also stops it.
watch(
  () => (session.value ? `${session.value.id}:${session.value.status}` : ''),
  async (key, old) => {
    const s = session.value
    if (!s || s.status !== 'open') { stopCam(); return }
    if (!old && camStatus.value === 'off') {
      await nextTick()
      if (session.value === s && s.status === 'open' && camStatus.value === 'off') startCam()
    }
  },
)

function resetForSession() {
  feedback.value = null
  qtyPrompt.value = null
  manual.value = ''
  codeCache.clear()
}

// Which item a progress response says changed — the scan's feedback name.
function findChanged(before, after) {
  const prev = new Map(before.items.map((i) => [i.id, i]))
  return after.items.find((it) => {
    if (it.outcome !== 'found') return false
    const was = prev.get(it.id)
    return !was || was.outcome !== 'found' || was.countedQuantity !== it.countedQuantity
  }) || null
}

// One scanned (or typed) code: forward it raw — the entries endpoint resolves
// it and validates it; the response IS the new progress.
async function submitCode(code) {
  if (!isOpen.value || posting.value) return
  posting.value = true
  feedback.value = null
  qtyPrompt.value = null
  const before = session.value
  try {
    const res = await api.post(`/stocktakes/${before.id}/entries`, { code, outcome: 'found' })
    writesDone++
    session.value = res
    const changed = findChanged(before, res)
    feedback.value = { ok: true, text: changed ? `✓ Found: ${changed.name}` : '✓ Scan recorded' }
    try { if (navigator.vibrate) navigator.vibrate(40) } catch (e) { /* noop */ }
    if (changed) qtyPrompt.value = { code, name: changed.name, value: changed.countedQuantity ?? '' }
  } catch (e) {
    feedback.value = { ok: false, text: `✗ ${e.message || 'Could not record that scan'}` }
    if (e.status === 409) { ui.error(e.message); refresh() } // closed elsewhere
  } finally {
    posting.value = false
  }
}

function submitManual() {
  const text = manual.value.trim()
  if (!text || posting.value) return
  manual.value = ''
  submitCode(tokenFromText(text))
}

// The optional count for the scan that just landed. The code is at hand, so
// no lookup is needed; the backend re-validates the quantity (422s surface).
async function saveCount() {
  const p = qtyPrompt.value
  const text = String(p?.value ?? '').trim()
  if (!p || !text || posting.value) return
  posting.value = true
  try {
    const res = await api.post(`/stocktakes/${session.value.id}/entries`,
      { code: p.code, outcome: 'found', countedQuantity: Number(text) })
    writesDone++
    session.value = res
    feedback.value = { ok: true, text: `✓ Count saved for ${p.name}` }
    qtyPrompt.value = null
  } catch (e) {
    feedback.value = { ok: false, text: `✗ ${e.message || 'Could not save that count'}` }
    if (e.status === 409) { ui.error(e.message); refresh() }
  } finally {
    posting.value = false
  }
}

/* ---------- checklist actions ---------- */

const busyItems = ref({}) // item id -> true while its mark-missing/found write runs

// The entries endpoint addresses items by code, and progress rows don't carry
// one — so resolve it on demand: the item's QR tags first (unique to the
// item), then its product barcode (which can name an older duplicate item,
// so it comes second). Cached per view; the backend's own regex decides what
// a recordable code looks like.
const SCANNABLE = /^[0-9A-Za-z-]{1,64}$/
const codeCache = new Map()

function codeForItem(item) {
  const hit = codeCache.get(item.id)
  if (hit) return hit
  const p = (async () => {
    const [tags, detail] = await Promise.all([
      api.get(`/qr-tags?kind=item&targetId=${encodeURIComponent(item.id)}`),
      api.get(`/items/${encodeURIComponent(item.id)}`),
      ])
    const candidates = [...tags.map((t) => t.code || t.token), detail?.barcode].filter(Boolean)
    return candidates.find((c) => SCANNABLE.test(c)) || null
  })()
  codeCache.set(item.id, p)
  // Forget failures and "no code" answers so the next attempt retries — a code
  // added elsewhere shouldn't stay invisible for the rest of the session.
  p.then((code) => { if (!code) codeCache.delete(item.id) })
   .catch(() => codeCache.delete(item.id))
  return p
}

async function markItem(item, outcome) {
  if (busyItems.value[item.id] || posting.value) return
  busyItems.value[item.id] = true
  try {
    const code = await codeForItem(item)
    if (!code) {
      ui.error(`“${item.name}” has no scannable code, so the checklist can't record it — ` +
        'add a barcode or QR tag on its item page, or scan it.')
      return
    }
    const res = await api.post(`/stocktakes/${session.value.id}/entries`, { code, outcome })
    writesDone++
    session.value = res
    ui.toast(outcome === 'missing'
      ? `Marked “${item.name}” missing`
      : `Marked “${item.name}” found`)
  } catch (e) {
    if (e.status === 409) { ui.error(e.message); refresh() }
    else if (e.status === 404) { ui.error(`“${item.name}” is no longer available.`); refresh() }
    else ui.error(e.message || 'Could not record that')
  } finally {
    delete busyItems.value[item.id]
  }
}

/* ---------- apply / cancel ---------- */

const closing = ref(false)

async function applySession() {
  const s = session.value
  const counted = s.items.filter((i) => i.outcome === 'found' && i.countedQuantity !== null).length
  const diffs = s.discrepancies.length
  const ok = await confirm({
    title: 'Apply corrections',
    body: `Write ${counted} counted quantit${counted === 1 ? 'y' : 'ies'} from “${s.scope?.name || 'this stocktake'}” ` +
      `to the items and close the stocktake. ${diffs ? `${diffs} item${diffs === 1 ? '' : 's'} counted differently.` : 'No counted quantity differs from the recorded one.'} ` +
      'Items marked missing are not changed.',
    confirmLabel: 'Apply',
  })
  if (!ok || closing.value) return
  closing.value = true
  try {
    const res = await api.post(`/stocktakes/${s.id}/apply`, {})
    writesDone++
    session.value = res
    ui.toast('Stocktake applied — counted quantities written')
  } catch (e) {
    if (e.status === 409) { ui.error(e.message); refresh() }
    else ui.error(e.message || 'Could not apply the stocktake')
  } finally {
    closing.value = false
  }
}

async function cancelSession() {
  const ok = await confirm({
    title: 'Cancel stocktake',
    body: `Close the stocktake for “${session.value?.scope?.name || 'this scope'}” without writing any quantities.`,
    confirmLabel: 'Cancel stocktake',
    danger: true,
  })
  if (!ok || closing.value) return
  closing.value = true
  try {
    const res = await api.post(`/stocktakes/${session.value.id}/cancel`, {})
    writesDone++
    session.value = res
    ui.toast('Stocktake cancelled — nothing was written')
  } catch (e) {
    if (e.status === 409) { ui.error(e.message); refresh() }
    else ui.error(e.message || 'Could not cancel the stocktake')
  } finally {
    closing.value = false
  }
}
</script>

<template>
  <div class="page-head">
    <h1 tabindex="-1">Stocktake</h1>
    <template v-if="session">
      <span class="badge" :class="{ ok: session.status === 'applied', danger: session.status === 'cancelled' }">
        {{ session.status === 'open' ? 'Open' : session.status === 'applied' ? 'Applied' : 'Cancelled' }}
      </span>
      <span class="muted">{{ session.scope?.kind === 'bin' ? '🗃️' : '📍' }} {{ session.scope?.name || '—' }}</span>
    </template>
    <div class="grow"></div>
    <button v-if="session && !isOpen" class="secondary" @click="session = null">New stocktake</button>
  </div>

  <div v-if="loading" class="card"><div class="skeleton" style="height:200px"></div></div>
  <ErrorState v-else-if="error" :message="error" @retry="load" />

  <!-- Scope picker: no open session on screen -->
  <div v-else-if="!session" class="card" style="max-width:540px">
    <h2 style="margin-top:0">Start a stocktake</h2>
    <p class="muted">Count what is physically in one bin or location, then apply the
      differences. You can leave and come back — an open session resumes here.</p>
    <p v-if="pickerError" role="alert" style="color:var(--danger)">
      {{ pickerError }} <button class="ghost sm" @click="loadPickerData">Retry</button>
    </p>
    <template v-else>
      <label class="field">
        <span>Scope</span>
        <select v-model="selected" :disabled="starting">
          <option value="" disabled>Pick a bin or location…</option>
          <optgroup label="Bins">
            <option v-for="b in picker.bins || []" :key="b.id" :value="'bin:' + b.id">🗃️ {{ b.name }}</option>
          </optgroup>
          <optgroup label="Locations">
            <option v-for="l in picker.locations || []" :key="l.id" :value="'loc:' + l.id">📍 {{ l.name }}</option>
          </optgroup>
        </select>
      </label>
      <p v-if="startError" role="alert" style="color:var(--danger);margin:8px 0 0">{{ startError }}</p>
      <button style="margin-top:12px" :disabled="!selected || starting" @click="startSession">
        {{ starting ? 'Starting…' : 'Start stocktake' }}
      </button>
      <p v-if="picker.bins && !hasScopes" class="muted" style="margin-top:10px">
        There are no bins or locations yet — create one first.
      </p>
    </template>
  </div>

  <!-- Session -->
  <template v-else>
    <div v-if="!isOpen" class="card" style="border-left:4px solid var(--border)">
      <p style="margin:0">
        <template v-if="session.status === 'applied'">✓ Applied — the counted quantities were written to the items.</template>
        <template v-else>✕ Cancelled — no quantities were written.</template>
        Shown read-only.
      </p>
    </div>

    <!-- Discrepancy summary -->
    <div class="card">
      <div class="sum-grid">
        <div class="sum"><span class="muted">Expected</span><strong>{{ session.counts.expected }}</strong></div>
        <div class="sum"><span class="muted">Found</span><strong>{{ session.counts.found }}</strong></div>
        <div class="sum"><span class="muted">Missing</span><strong>{{ session.counts.missing }}</strong></div>
        <div class="sum"><span class="muted">Not scanned</span><strong>{{ session.counts.notScanned }}</strong></div>
        <div class="sum"><span class="muted">Quantity delta</span><strong>{{ deltaText }}</strong></div>
      </div>
    </div>

    <!-- Scanner -->
    <div v-if="isOpen" class="card">
      <div class="cam-wrap">
        <video ref="video" playsinline muted autoplay></video>
        <div v-if="camStatus !== 'scanning'" class="cam-overlay">
          <div>
            <p v-if="camStatus === 'starting'">Starting camera…</p>
            <template v-else>
              <p style="margin-bottom:12px">{{ camError || 'Camera is off.' }}</p>
              <button @click="startCam">{{ camError === LOAD_ERROR ? 'Retry' : 'Start camera' }}</button>
            </template>
          </div>
        </div>
      </div>
      <div class="row" style="margin-top:10px;flex-wrap:wrap">
        <p class="muted" style="margin:0;font-size:0.85rem;flex:1">
          Keep scanning — each code marks that item found.
          <span v-if="engine" class="badge" style="margin-left:4px">{{ engine === 'native' ? 'fast scanner' : 'compatibility scanner' }}</span>
        </p>
        <button v-if="camStatus === 'scanning'" class="ghost sm" @click="stopCam">Stop camera</button>
      </div>
      <!-- Always in the DOM so screen readers announce each scan's outcome. -->
      <p role="status" class="fb" :class="{ ok: feedback?.ok, bad: !!feedback && !feedback.ok }">
        {{ feedback ? feedback.text : '' }}
      </p>
      <div v-if="qtyPrompt" class="row" style="gap:8px;flex-wrap:wrap">
        <label class="field" style="flex:1;margin:0">
          <span>Count for {{ qtyPrompt.name }} — optional, blank leaves it uncounted</span>
          <input type="number" inputmode="decimal" step="any" min="0" v-model="qtyPrompt.value"
                 :disabled="posting" @keyup.enter="saveCount" />
        </label>
        <button :disabled="posting || String(qtyPrompt.value ?? '').trim() === ''" @click="saveCount">
          Save count
        </button>
      </div>
      <div class="divider"></div>
      <div class="row">
        <input aria-label="Code" v-model="manual" placeholder="…or type / paste a code"
               :disabled="posting" @keyup.enter="submitManual" />
        <button :disabled="!manual.trim() || posting" @click="submitManual">Record</button>
      </div>
    </div>

    <!-- Checklist -->
    <div class="card card-flush checklist">
      <table>
        <thead>
          <tr>
            <th>Item</th>
            <th>Status</th>
            <th>Recorded</th>
            <th>Counted</th>
            <th v-if="isOpen"><span class="visually-hidden">Actions</span></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="it in session.items" :key="it.id">
            <td><router-link :to="'/items/' + it.id"><strong>{{ it.name }}</strong></router-link></td>
            <td>
              <span v-if="it.outcome === 'found'" class="badge ok">Found</span>
              <span v-else-if="it.outcome === 'missing'" class="badge danger">Missing</span>
              <span v-else class="badge">Not scanned</span>
            </td>
            <td>{{ it.recorded }}</td>
            <td>
              {{ it.countedQuantity ?? '—' }}
              <span v-if="it.outcome === 'found' && it.countedQuantity !== null && it.countedQuantity !== it.recorded"
                    class="badge warn">
                {{ it.countedQuantity > it.recorded ? '+' : '' }}{{ it.countedQuantity - it.recorded }}
              </span>
            </td>
            <td v-if="isOpen" style="text-align:right">
              <button class="ghost sm" :aria-disabled="!!busyItems[it.id]"
                      :aria-label="`${it.outcome === 'missing' ? 'Mark found' : 'Mark missing'}: ${it.name}`"
                      @click="markItem(it, it.outcome === 'missing' ? 'found' : 'missing')">
                {{ busyItems[it.id] ? '…' : (it.outcome === 'missing' ? 'Mark found' : 'Mark missing') }}
              </button>
            </td>
          </tr>
        </tbody>
      </table>
      <p v-if="!session.items.length" class="muted" style="padding:16px;margin:0">
        Nothing is expected in this scope right now.
      </p>
    </div>

    <div v-if="isOpen" class="row" style="margin-top:16px;flex-wrap:wrap">
      <button :disabled="closing" @click="applySession">Apply corrections</button>
      <button class="danger" :disabled="closing" @click="cancelSession">Cancel stocktake</button>
    </div>
  </template>
</template>

<style scoped>
.sum-grid { display: flex; flex-wrap: wrap; gap: 10px 28px; }
.sum { display: flex; flex-direction: column; gap: 2px; }
.sum strong { font-size: 1.15rem; }
.cam-wrap {
  border-radius: 12px; overflow: hidden; background: #000;
  aspect-ratio: 1; position: relative; max-width: 380px;
}
.cam-wrap video { width: 100%; height: 100%; object-fit: cover; }
.cam-overlay {
  position: absolute; inset: 0; display: grid; place-items: center;
  color: #fff; text-align: center; padding: 20px;
}
.fb { min-height: 1.5em; margin: 10px 0 0; font-weight: 600; }
.fb.ok { color: var(--success); }
.fb.bad { color: var(--danger); }
.checklist { margin-bottom: 0; }
.checklist .badge { white-space: nowrap; }
</style>