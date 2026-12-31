<script setup>
import { ref, computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api'
import { useUI } from '../stores/ui'
import Combobox from '../components/Combobox.vue'
import CheckoutSheet from '../components/CheckoutSheet.vue'
import { binLabel, locationOptions } from '../locationTree'

const route = useRoute()
const router = useRouter()
const ui = useUI()

const state = ref('resolving') // resolving | unknown | action
const code = ref('')
const kind = ref('item')
const targetId = ref('')
const targetText = ref('') // typed, not selected yet
const targetBox = ref(null)
const targets = ref({ bin: [], location: [] })
// Items are searched server-side (no full preload): the list can exceed any page size.
const itemMatches = ref([])
let searchTimer = null
let searchSeq = 0
// Picked option is kept in the list so the combobox can still show it after a new search.
const itemOptions = computed(() => itemMatches.value
  .map((i) => ({ id: i.id, label: i.name, sublabel: i.bin?.name || i.location?.name || '', detail: `ID ${i.assetId}`, createdAt: i.createdAt })))
function searchItems(term) {
  clearTimeout(searchTimer)
  searchTimer = setTimeout(async () => {
    const seq = ++searchSeq
    const params = new URLSearchParams({ pageSize: '20' })
    if (term) params.set('q', term)
    try {
      const res = await api.get(`/items?${params}`)
      if (seq !== searchSeq) return // a newer search already answered
      const picked = kind.value === 'item' && itemMatches.value.find((i) => i.id === targetId.value)
      const next = res.items
      itemMatches.value = picked && !next.some((i) => i.id === picked.id) ? [picked, ...next] : next
    } catch (e) {
      if (seq === searchSeq) ui.error(e.message || 'Cannot search for items. Try again.')
    }
  }, 200)
}
const newName = ref('')
const newItemName = ref('')
const busy = ref(false)
// When the scan was launched in "check out / in" mode we act on the item
// instead of just opening it.
const action = ref(route.query.action || '')
const item = ref(null)
const container = ref(null)
const containerKind = ref('')

function dest(k, id) {
  return { item: '/items/' + id, bin: '/bins/' + id, location: '/locations/' + id }[k]
}

async function resolve() {
  code.value = decodeURIComponent(route.params.token)
  // Inventory-only check — no outbound lookups.
  const res = await api.get('/barcode/' + encodeURIComponent(code.value))
  if (res.status === 'registered') {
    // In an action-mode scan, show a quick card instead of navigating away.
    if (action.value && res.kind === 'item') {
      item.value = res.target
      state.value = 'action'
      return
    }
    // Bin / location scanned in action mode → glance at what's inside.
    if (action.value && (res.kind === 'bin' || res.kind === 'location')) {
      container.value = res.target
      containerKind.value = res.kind
      state.value = 'container'
      return
    }
    // Otherwise: item → its page; bin/location → its page listing what's inside.
    router.replace(dest(res.kind, res.targetId))
    return
  }
  state.value = 'unknown'
  const [bins, locs] = await Promise.all([api.get('/bins'), api.get('/locations')])
  targets.value = {
    bin: bins.map((b) => ({ id: b.id, name: binLabel(b) })),
    location: locationOptions(locs).map((l) => ({ id: l.id, name: l.path })),
  }
}

const checkingOut = ref(false) // the check out sheet is open
function onCheckedOut() {
  checkingOut.value = false
  ui.toast('Checked out ' + item.value.name)
  router.replace('/items/' + item.value.id)
}
async function checkIn() {
  busy.value = true
  try {
    await api.post(`/items/${item.value.id}/checkin`, {})
    ui.toast('Checked in ' + item.value.name)
    router.replace('/items/' + item.value.id)
  } catch (e) { ui.error(e.message); busy.value = false }
}

async function createAndLink() {
  if (!newName.value.trim()) return
  busy.value = true
  try {
    const item = await api.post('/items', { name: newName.value.trim() })
    await api.post('/qr-tags', {
      kind: 'item', targetId: item.id, source: 'external',
      code: code.value, codeFormat: 'barcode',
    })
    ui.toast('Item created and code linked')
    router.replace('/items/' + item.id)
  } catch (e) {
    ui.error(e.message)
    busy.value = false
  }
}

// Scanned a bin/location → drop a brand-new item straight into it.
async function addItemHere() {
  if (!newItemName.value.trim()) return
  busy.value = true
  try {
    const payload = { name: newItemName.value.trim() }
    if (containerKind.value === 'bin') payload.binId = container.value.id
    else payload.locationId = container.value.id
    const created = await api.post('/items', payload)
    container.value.items = [...(container.value.items || []), { id: created.id, name: created.name }]
    newItemName.value = ''
    ui.toast(`Added to ${container.value.name}`)
  } catch (e) {
    ui.error(e.message)
  } finally {
    busy.value = false
  }
}

async function linkExisting() {
  if (kind.value === 'item' && !targetBox.value.resolve()) return
  if (!targetId.value) return
  busy.value = true
  try {
    await api.post('/qr-tags', {
      kind: kind.value, targetId: targetId.value,
      source: 'external', code: code.value, codeFormat: 'barcode',
    })
    ui.toast('Code linked')
    router.replace(dest(kind.value, targetId.value))
  } catch (e) {
    ui.error(e.message)
    busy.value = false
  }
}

onMounted(resolve)
</script>

<template>
  <CheckoutSheet v-if="checkingOut" :item="item" @close="checkingOut = false" @done="onCheckedOut" />
  <div class="center-screen">
    <div class="card" style="width:460px;max-width:100%">
      <h1 class="visually-hidden">Scan result</h1>
      <template v-if="state === 'resolving'">
        <p class="muted" style="text-align:center">Looking for the code…</p>
      </template>

      <!-- Scan-to-checkout: act on the item right here. -->
      <template v-else-if="state === 'action'">
        <h2 style="margin-top:0">{{ item.name }}</h2>
        <p class="muted" style="margin-top:0">
          {{ item.bin?.name || item.location?.name || 'Unassigned' }}
          <span v-if="item.checkedOut" class="badge danger" style="margin-left:6px">📤 Checked out{{ item.checkedOutTo ? ' to ' + item.checkedOutTo : '' }}</span>
          <span v-else class="badge ok" style="margin-left:6px">✅ Here</span>
          <span v-if="item.hidden" class="badge" style="margin-left:6px">🔒 Hidden</span>
        </p>

        <div class="row" style="gap:8px">
          <button v-if="!item.checkedOut" :disabled="busy" @click="checkingOut = true">📤 Check out</button>
          <button v-else :disabled="busy" @click="checkIn">📥 {{ busy ? 'Checking in…' : 'Check in' }}</button>
          <button class="secondary" @click="router.replace('/items/' + item.id)">Open</button>
          <button class="ghost" @click="router.push('/')">Cancel</button>
        </div>
      </template>

      <!-- Scanned a bin / location: glance at what's inside. -->
      <template v-else-if="state === 'container'">
        <h2 style="margin-top:0">
          {{ containerKind === 'bin' ? '📦' : '📍' }} {{ container.name }}
        </h2>
        <p class="muted" style="margin-top:0">
          {{ (container.items || []).length }} item{{ (container.items || []).length === 1 ? '' : 's' }}
          <span v-if="containerKind === 'location' && (container.bins || []).length">
            · {{ container.bins.length }} bin{{ container.bins.length === 1 ? '' : 's' }}</span>
        </p>

        <ul v-if="(container.items || []).length" style="margin:0 0 12px;padding-left:18px;max-height:220px;overflow:auto">
          <li v-for="i in container.items" :key="i.id">
            {{ i.name }}<span v-if="i.checkedOut" class="badge danger" style="margin-left:6px">out</span>
            <span v-if="i.hidden" class="badge">🔒 Hidden</span>
          </li>
        </ul>
        <p v-else class="muted">There are no items here.</p>

        <div v-if="containerKind === 'location' && (container.bins || []).length" class="muted" style="font-size:0.85rem;margin-bottom:12px">
          Bins: <span v-for="(b, idx) in container.bins" :key="b.id">{{ b.name }} ({{ b.itemCount }}){{ idx < container.bins.length - 1 ? ', ' : '' }}</span>
        </div>

        <label class="field"><span>Add an item here</span>
          <div class="row" style="gap:8px">
            <input v-model="newItemName" style="flex:1" placeholder="Item name"
                   @keyup.enter="addItemHere" />
            <button :disabled="!newItemName.trim() || busy" @click="addItemHere">{{ busy ? 'Adding…' : '＋ Add' }}</button>
          </div>
        </label>

        <div class="row" style="gap:8px;margin-top:12px">
          <button class="secondary" @click="router.replace(dest(containerKind, container.id))">Open</button>
          <button class="ghost" @click="router.push('/')">Done</button>
        </div>
      </template>

      <template v-else>
        <h2>Not in inventory</h2>
        <p class="muted" style="margin-top:0">
          <code style="font-family:monospace">{{ code }}</code> is not linked to an item, bin or location.
        </p>

        <label class="field"><span>Create a new item &amp; link this code</span>
          <input v-model="newName" placeholder="Item name" @keyup.enter="createAndLink" /></label>
        <div class="row" style="justify-content:flex-end;margin-bottom:14px">
          <button :disabled="!newName.trim() || busy" @click="createAndLink">＋ Create &amp; link</button>
        </div>

        <div class="divider"></div>

        <p class="muted" style="font-size:0.85rem">Or link this code to something in the inventory:</p>
        <div class="row">
          <select aria-label="Record type" v-model="kind" @change="targetId=''; targetText=''" style="width:auto">
            <option value="item">Item</option>
            <option value="bin">Bin</option>
            <option value="location">Location</option>
          </select>
          <div v-if="kind === 'item'" style="flex:1;min-width:0">
            <Combobox ref="targetBox" v-model="targetId" v-model:text="targetText" :options="itemOptions" remote
                      placeholder="Search items…" aria-label="Record"
                      @search="searchItems" />
          </div>
          <select v-else aria-label="Record" v-model="targetId">
            <option value="">Select…</option>
            <option v-for="t in targets[kind]" :key="t.id" :value="t.id">{{ t.name }}</option>
          </select>
          <button class="secondary" :disabled="(!targetId && !targetText.trim()) || busy" @click="linkExisting">Link</button>
        </div>

        <div class="row" style="justify-content:flex-end;margin-top:14px">
          <button class="ghost" @click="router.push('/')">Cancel</button>
        </div>
      </template>
    </div>
  </div>
</template>
