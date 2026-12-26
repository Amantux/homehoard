<script setup>
import { ref, onMounted, computed } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api'
import { useUI } from '../stores/ui'
import { LOAD_ERROR, useCameraScanner } from '../composables/useCameraScanner'
import BaseModal from './BaseModal.vue'
import { binLabel, locationOptions } from '../locationTree'
import { binTwin } from '../utils/binTwin'

const props = defineProps({ initialMode: { type: String, default: '' } })
const emit = defineEmits(['close'])
const router = useRouter()
const ui = useUI()

const video = ref(null)
const manual = ref('')
// open | checkout | checkin | onboard — what to do with each code as it comes in
const mode = ref(props.initialMode || 'open')

// onboard state
const bins = ref([])
const locations = ref([])
const targetKind = ref('')   // 'bin' | 'location'
const targetId = ref('')
const targetName = ref('')
const nextName = ref('')      // optional name for the next scanned/added item
const added = ref([])         // running session list: [{id, name}]

const banner = ref(null)      // { ok, text } transient feedback
let bannerTID = null

let navigating = false
// The camera, its engines and the debounce are shared with the stocktake page.
const { status, error, engine, start, stop: stopCamera, onCode } = useCameraScanner({
  video,
  handle,
  onError: (e) => flash(false, e.message || 'An error occurred. Try again.'),
})
const linkError = ref('')

const MODES = [
  { id: 'open', label: 'Look up' },
  { id: 'checkout', label: 'Check out' },
  { id: 'checkin', label: 'Check in' },
  { id: 'onboard', label: 'Add to…' },
  { id: 'newbin', label: 'New bin' },
]

function flash(ok, text) {
  banner.value = { ok, text }
  try { if (ok && navigator.vibrate) navigator.vibrate(40) } catch (e) { /* noop */ }
  if (bannerTID) clearTimeout(bannerTID)
  bannerTID = setTimeout(() => { banner.value = null }, 3000)
}

function close() {
  stopCamera()
  emit('close')
}

// 1D symbologies carry a product barcode (UPC/EAN/…); 2D codes (QR/DataMatrix)
// carry an arbitrary token (a URL, someone's own QR) — never a product barcode.
const ONE_D = ['ean_13', 'ean_8', 'upc_a', 'upc_e', 'code_128', 'code_39',
  'code_93', 'codabar', 'itf']

async function handle(code, format) {
  if (navigating) return
  // Look-up mode is a single jump to whatever the code points at.
  if (mode.value === 'open') {
    navigating = true
    close()
    router.push('/t/' + encodeURIComponent(code))
    return
  }

  // New-bin mode: label a physical bin by scanning a barcode. Creates a bin that
  // resolves to this code, then drops into onboard mode so you can fill it.
  if (mode.value === 'newbin') {
    try {
      // Codes of one series can end the same; two bins must not get one name.
      const short = `Bin ${code.slice(-5)}`
      const bin = await api.post('/bins',
        { name: binTwin(bins.value, short, '') ? `Bin ${code}` : short, code, codeFormat: format || 'barcode' })
      bins.value.push(bin)
      setTarget('bin', bin.id, bin.name)
      mode.value = 'onboard'
      flash(true, `🗃️ Created ${bin.name}. Scan the items to put in it.`)
    } catch (e) {
      flash(false, e.message || 'That code is already in use.')
    }
    return
  }

  const res = await api.get('/barcode/' + encodeURIComponent(code))
  // Either a registered QR/asset tag pointing at an item, OR an item that already
  // carries this product barcode (status: 'item').
  const isItem = (res.status === 'registered' && res.kind === 'item') || res.status === 'item'

  if (mode.value === 'checkout' || mode.value === 'checkin') {
    if (!isItem) {
      flash(false, res.kind ? `This code is for a ${res.kind}, not an item.` : 'This code is not in the inventory.')
      return
    }
    const it = await api.post(`/items/${res.targetId}/${mode.value}`, {})
    flash(true, `${mode.value === 'checkout' ? '📤 Checked out' : '📥 Checked in'}: ${it.name || res.target.name}`)
    return
  }

  // onboard: scanning a bin/location sets the target; scanning items fills it.
  if (res.status === 'registered' && (res.kind === 'bin' || res.kind === 'location')) {
    setTarget(res.kind, res.targetId, res.target.name)
    flash(true, `📦 Items now go into ${res.target.name}`)
    return
  }
  if (!targetId.value) {
    flash(false, 'Scan or select a bin or location first.')
    return
  }
  if (isItem) {
    await placeExisting(res.targetId)
    added.value.unshift({ id: res.targetId, name: res.target.name })
    flash(true, `➡️ Moved ${res.target.name} into ${targetName.value}`)
    return
  }
  // Unknown code → create the item, place it, and remember the code. A 1D product
  // barcode (format unknown, e.g. typed/ZXing → treat short codes as 1D) goes on
  // the item and drives online identification; a 2D token is kept as an external
  // QR tag (Item.barcode is only 64 chars — a QR URL would overflow it).
  const is1D = format ? ONE_D.includes(format) : code.length <= 64
  const suggestion = is1D ? await identifyProduct(code) : null
  const name = nextName.value.trim() || suggestion?.name || `Item ${code.slice(-5)}`
  const created = await createInTarget(name, is1D ? code : '')
  nextName.value = ''
  if (!is1D) {
    api.post('/qr-tags', {
      kind: 'item', targetId: created.id, source: 'external', code, codeFormat: 'qr',
    }).catch(() => { /* code already linked elsewhere — item still created */ })
  }
  added.value.unshift({ id: created.id, name: created.name })
  // A web-search-derived name is a lower-confidence guess — nudge the user to check.
  flash(true, suggestion?.source === 'websearch'
    ? `✓ Added ${created.name} — the name is from the web. Check it.`
    : `✓ Added ${created.name}`)
}

function setTarget(kind, id, name) {
  targetKind.value = kind
  targetId.value = id
  targetName.value = name
}
async function createInTarget(name, barcode) {
  const payload = { name }
  if (barcode) payload.barcode = barcode
  if (targetKind.value === 'bin') payload.binId = targetId.value
  else payload.locationId = targetId.value
  return api.post('/items', payload)
}
// Best-effort product identification for an unknown 1D code. Off/no-match → null;
// never blocks the create flow (a rejected/disabled endpoint just means no prefill).
async function identifyProduct(code) {
  try {
    const r = await api.get('/items/identify/' + encodeURIComponent(code))
    return r.status === 'suggestion' ? r.suggestion : null
  } catch { return null }
}
async function placeExisting(itemId) {
  if (targetKind.value === 'bin') return api.put(`/bins/${targetId.value}/items/${itemId}`)
  return api.patch(`/items/${itemId}`, { locationId: targetId.value, binId: null })
}
async function renameAdded(entry) {
  try { await api.patch('/items/' + entry.id, { name: entry.name }) } catch (e) { ui.error(e.message) }
}
// Add an item by name only (no barcode) — for things that aren't labelled.
async function addByName() {
  if (!nextName.value.trim() || !targetId.value) return
  const created = await createInTarget(nextName.value.trim())
  nextName.value = ''
  added.value.unshift({ id: created.id, name: created.name })
  flash(true, `✓ Added ${created.name}`)
}

const targetSel = computed({
  get: () => (targetId.value ? `${targetKind.value === 'bin' ? 'bin' : 'loc'}:${targetId.value}` : ''),
  set: (v) => {
    if (!v) return setTarget('', '', '')
    const [k, id] = v.split(':')
    const kind = k === 'bin' ? 'bin' : 'location'
    const found = (kind === 'bin' ? bins.value : locations.value).find((x) => x.id === id)
    setTarget(kind, id, found ? found.name : '')
  },
})

onMounted(async () => {
  start()
  try {
    const [bs, ls] = await Promise.all([api.get('/bins'), api.get('/locations')])
    bins.value = bs
    locations.value = ls
  } catch (e) {
    linkError.value = 'Cannot load the bins and locations. Close the scanner, then try again.'
  }
})
</script>

<template>
  <BaseModal width="460px" :dirty="!!(nextName.trim() || manual.trim())" discard-title="Discard what you typed?"
             @close="close" v-slot="{ titleId, close: askClose }">
      <div class="modal-head">
        <h2 :id="titleId" style="flex:1">📷 Scan</h2>
        <button aria-label="Close scanner" class="ghost icon-btn" @click="askClose">✕</button>
      </div>

      <div class="row wrap" style="gap:6px;margin-bottom:10px">
        <button v-for="m in MODES" :key="m.id" class="sm" :class="mode === m.id ? '' : 'ghost'"
                @click="mode = m.id">{{ m.label }}</button>
      </div>

      <!-- Onboard target -->
      <div v-if="mode === 'onboard'" class="card" style="padding:10px;margin-bottom:10px;background:var(--surface-2)">
        <p v-if="linkError" role="alert" style="color:var(--danger-text);font-size:0.85rem;margin:0 0 8px">{{ linkError }}</p>
        <label class="field" style="margin:0"><span>Add items to</span>
          <select v-model="targetSel">
            <option value="">Scan or select a bin or location…</option>
            <optgroup label="Bins">
              <option v-for="b in bins" :key="b.id" :value="'bin:'+b.id">🗃️ {{ binLabel(b) }}</option>
            </optgroup>
            <optgroup label="Locations">
              <option v-for="l in locationOptions(locations)" :key="l.id" :value="'loc:'+l.id">📍 {{ l.path }}</option>
            </optgroup>
          </select>
        </label>
        <p v-if="!targetId" class="muted" style="font-size:0.8rem;margin:8px 0 0">
          Scan the QR code of a bin or location. Then scan the items to put there.
        </p>
      </div>

      <div style="border-radius:12px;overflow:hidden;background:#000;aspect-ratio:1;position:relative">
        <video ref="video" playsinline muted autoplay
               style="width:100%;height:100%;object-fit:cover"></video>
        <!-- transient result banner -->
        <div v-if="banner" class="scan-banner"
             :style="{ background: banner.ok ? 'rgba(22,130,70,.92)' : 'rgba(160,40,40,.92)' }">
          {{ banner.text }}
        </div>
        <div v-if="status !== 'scanning'"
             style="position:absolute;inset:0;display:grid;place-items:center;color:#fff;text-align:center;padding:20px">
          <div>
            <p v-if="status === 'starting'">Starting camera…</p>
            <template v-else>
              <p style="margin-bottom:12px">{{ error || 'Camera is off.' }}</p>
              <button @click="start">{{ error === LOAD_ERROR ? 'Retry' : 'Start camera' }}</button>
            </template>
          </div>
        </div>
      </div>

      <p class="muted" style="margin-top:10px;font-size:0.85rem">
        <template v-if="mode === 'onboard'">Scan items one after another. Each item goes into <strong>{{ targetName || '(select a place)' }}</strong>.</template>
        <template v-else-if="mode === 'open'">Point the camera at a code to open it.</template>
        <template v-else-if="mode === 'newbin'">Scan a barcode or QR code to create a bin with that code. Then scan the items to put in it.</template>
        <template v-else>Scan item codes one after another to {{ mode === 'checkout' ? 'check the items out' : 'check the items in' }}.</template>
        <span v-if="engine" class="badge" style="margin-left:4px">{{ engine === 'native' ? 'fast scanner' : 'compatibility scanner' }}</span>
      </p>

      <!-- Onboard: name-first add + session list -->
      <template v-if="mode === 'onboard'">
        <div class="row" style="gap:8px;margin-top:6px">
          <input aria-label="Name for the next item" v-model="nextName" style="flex:1" placeholder="Name for the next item (optional)"
                 @keyup.enter="addByName" />
          <button class="secondary" :disabled="!nextName.trim() || !targetId" @click="addByName">＋ Add</button>
        </div>
        <div v-if="added.length" style="margin-top:12px">
          <div class="muted" style="font-size:0.82rem;margin-bottom:6px">Added now ({{ added.length }}). You can change the names:</div>
          <div style="max-height:180px;overflow:auto;display:flex;flex-direction:column;gap:6px">
            <div v-for="a in added" :key="a.id" class="row" style="gap:6px">
              <input aria-label="Item name" v-model="a.name" style="flex:1" @change="renameAdded(a)" @keyup.enter="renameAdded(a)" />
              <button class="ghost sm" @click="router.push('/items/' + a.id)">Open</button>
            </div>
          </div>
        </div>
      </template>

      <div class="divider"></div>
      <div class="row">
        <input aria-label="Code" v-model="manual" placeholder="…or enter a code" @keyup.enter="onCode(manual); manual=''" />
        <button :disabled="!manual" @click="onCode(manual); manual=''">Go</button>
      </div>
  </BaseModal>
</template>

<style scoped>
.scan-banner {
  position: absolute; left: 0; right: 0; bottom: 0;
  padding: 10px 12px; color: #fff; font-weight: 600; text-align: center;
  font-size: 0.95rem;
}
</style>
