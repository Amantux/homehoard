<script setup>
import { ref, onMounted } from 'vue'
import { api, apiUrl, getToken } from '../api'
import { useUI } from '../stores/ui'
import { useConfirm } from '../composables/useConfirm'
import { buildPrintHtml } from '../utils/html'

const props = defineProps({
  kind: { type: String, required: true },
  targetId: { type: String, required: true },
  barcode: { type: String, default: '' }, // the item's own Barcode field: a scan finds it too
})
const ui = useUI()
const confirm = useConfirm()
const tags = ref([])
const images = ref({})
const loading = ref(true)

// Linking a code you ALREADY have is the default and needs no mode choice —
// people arrive here holding a pre-printed label or a product barcode, and a
// hardware scanner types straight into a focused field. Generating a HomeHoard
// QR is the deliberate path, behind a disclosure.
const showGenerate = ref(false)
const codeField = ref(null)
const linking = ref(false)
const generating = ref(false)
const description = ref('')
const ownCode = ref('')
const ownFormat = ref('barcode')

// Autofocus for the walk-up-and-scan flow: a hardware scanner types like a
// keyboard, so focusing this field on tab-open makes scanning zero-touch. NOT
// on touch-primary devices — there, autofocus pops the on-screen keyboard over
// the code list for people who only came to look.
onMounted(() => {
  if (window.matchMedia && window.matchMedia('(pointer: fine)').matches) {
    codeField.value?.focus()
  }
})

async function load() {
  tags.value = await api.get(`/qr-tags?kind=${props.kind}&targetId=${props.targetId}`)
  loading.value = false
  for (const t of tags.value) if (t.source === 'generated') loadImage(t)
}
async function loadImage(t) {
  const res = await fetch(apiUrl(`/qr-tags/${t.id}/image`), {
    headers: getToken() ? { Authorization: getToken() } : {},
  })
  images.value[t.id] = URL.createObjectURL(await res.blob())
}

async function addGenerated() {
  if (generating.value) return
  generating.value = true
  try {
    await api.post('/qr-tags', { kind: props.kind, targetId: props.targetId, description: description.value })
    description.value = ''
    ui.toast('QR code added')
    await load()
  } catch (e) {
    ui.error(e.message || 'Cannot add the QR code.')
  } finally {
    generating.value = false
  }
}

async function addOwn() {
  if (!ownCode.value.trim() || linking.value) return
  linking.value = true
  try {
    await api.post('/qr-tags', {
      kind: props.kind, targetId: props.targetId, source: 'external',
      code: ownCode.value.trim(), codeFormat: ownFormat.value, description: description.value,
    })
    ownCode.value = ''
    description.value = ''
    ui.toast('Code linked')
    await load()
  } catch (e) {
    // The value is kept so a rejected code can be corrected, not retyped.
    // When the code is taken, the message names the record that has it.
    ui.error(e.message || 'Cannot link the code.')
  } finally {
    linking.value = false
  }
}

async function remove(t) {
  if (!(await confirm({ title: `Remove the code “${t.code}”?`, body: 'A scan of this code will no longer open this page.', confirmLabel: 'Remove code', danger: true }))) return
  await api.del('/qr-tags/' + t.id)
  await load()
}
function copyLink(t) { navigator.clipboard?.writeText(t.scanUrl); ui.toast('Link copied') }
function printTag(t) {
  const w = window.open('', '_blank')
  if (!w) { ui.error('The browser blocked the print window. Allow pop-ups for this page, then try again.'); return }
  w.document.write(buildPrintHtml({
    title: `QR ${t.token}`, imgSrc: images.value[t.id],
    heading: t.description || props.kind, caption: t.code || t.token,
  }))
  w.document.close()
}
onMounted(load)
</script>

<template>
  <div class="card">
    <div class="row" style="gap:8px">
      <h2 style="margin-bottom:6px">Codes <span class="badge">{{ tags.length }}</span></h2>
      <router-link to="/labels/print" style="margin-left:auto"><button class="ghost sm" title="Select and print QR codes">🖨️ Print QR stickers</button></router-link>
    </div>
    <p class="muted" style="font-size:0.85rem;margin-top:0">
      Print a HomeHoard QR code, or link your <strong>own</strong> QR codes and barcodes to this {{ kind }}.
    </p>

    <p v-if="barcode" style="font-size:0.85rem">
      <strong>Product barcode:</strong> <code>{{ barcode }}</code>
      <span class="muted"> · A scan of it finds this item. To change it, select Edit, then Barcode.</span>
    </p>

    <div v-if="loading" class="skeleton" style="height:120px"></div>
    <div v-else-if="tags.length" class="card-grid" style="grid-template-columns:repeat(auto-fill,minmax(150px,1fr))">
      <div v-for="t in tags" :key="t.id" class="card" style="text-align:center;padding:14px">
        <template v-if="t.source === 'generated'">
          <img v-if="images[t.id]" :src="images[t.id]" alt="QR"
               style="width:120px;height:120px;background:#fff;border-radius:8px;padding:6px" />
        </template>
        <div v-else style="height:120px;display:grid;place-items:center;background:var(--surface-2);border-radius:8px">
          <div>
            <div style="font-size:26px">🏷️</div>
            <div style="font-family:monospace;font-weight:600;word-break:break-all;font-size:0.8rem;padding:0 6px">{{ t.code }}</div>
          </div>
        </div>
        <div style="font-weight:600;margin-top:8px;font-size:0.88rem">{{ t.description || (t.source === 'external' ? t.codeFormat : '—') }}</div>
        <div class="muted" style="font-size:0.7rem;margin-bottom:8px">
          <span class="badge">{{ t.source === 'external' ? 'your code' : 'HomeHoard QR' }}</span>
        </div>
        <div class="row" style="gap:5px;justify-content:center">
          <button aria-label="Copy link" v-if="t.source === 'generated'" class="ghost sm" title="Copy link" @click="copyLink(t)">🔗</button>
          <button aria-label="Print" v-if="t.source === 'generated'" class="ghost sm" title="Print" @click="printTag(t)">🖨️</button>
          <button aria-label="Remove" class="ghost sm" title="Remove" @click="remove(t)">🗑️</button>
        </div>
      </div>
    </div>
    <p v-else class="muted" style="font-size:0.85rem">{{ barcode ? 'No other codes yet.' : 'No codes yet.' }}</p>

    <div class="divider"></div>

    <!-- Your own code, first and unconditional: no mode to pick before you can
         type or scan. A hardware scanner behaves like a keyboard, so landing in
         this field is all it takes. -->
    <div class="stack">
      <div class="row wrap" style="gap:10px">
        <label class="field" style="flex:2;min-width:180px">
          <span>Scan or enter your code</span>
          <input ref="codeField" v-model="ownCode" inputmode="text" autocomplete="off"
                 @keyup.enter="addOwn" />
        </label>
        <label class="field" style="width:auto">
          <span>Format</span>
          <select v-model="ownFormat">
            <option value="barcode">Barcode</option>
            <option value="ean13">EAN-13</option>
            <option value="upc">UPC</option>
            <option value="code128">Code 128</option>
            <option value="qr">QR</option>
            <option value="custom">Custom</option>
          </select>
        </label>
        <button :disabled="!ownCode.trim() || linking" @click="addOwn">
          {{ linking ? 'Linking…' : 'Link code' }}
        </button>
      </div>
      <p class="muted" style="font-size:0.8rem;margin:0">
        To scan with your camera, use the <strong>📷</strong> button in the top bar. If the code is new,
        you can then link it to an item, bin or location.
      </p>
    </div>

    <div class="divider"></div>

    <!-- Generating is the deliberate path: disclose, then add. -->
    <button v-if="!showGenerate" class="secondary sm" @click="showGenerate = true">
      Create a HomeHoard QR code…
    </button>
    <div v-else class="row wrap" style="gap:10px">
      <label class="field" style="flex:1;min-width:160px">
        <span>Description (optional, e.g. lid)</span>
        <input v-model="description" @keyup.enter="addGenerated" />
      </label>
      <button :disabled="generating" @click="addGenerated">
        {{ generating ? 'Adding…' : '＋ Add QR code' }}
      </button>
      <button class="ghost sm" @click="showGenerate = false">Cancel</button>
    </div>
  </div>
</template>
