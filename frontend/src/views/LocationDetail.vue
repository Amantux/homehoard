<script setup>
import { ref, computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api'
import { money, loadCurrency } from '../format'
import { useUI } from '../stores/ui'
import { useConfirm } from '../composables/useConfirm'
import { startStocktake } from '../composables/useStocktake'
import ItemCard from '../components/ItemCard.vue'
import QrPanel from '../components/QrPanel.vue'
import { indexById, pathString } from '../locationTree'
import ErrorState from '../components/ErrorState.vue'
import TabBar from '../components/TabBar.vue'
import HeadMenu from '../components/HeadMenu.vue'
import Combobox from '../components/Combobox.vue'
import { useLoader } from '../components/useLoader'

const route = useRoute()
const router = useRouter()
const ui = useUI()
const confirm = useConfirm()
const id = route.params.id
const loc = ref(null)
const path = ref([])
const allLocations = ref([])
const addItemId = ref('')
const addItemText = ref('') // typed, not selected yet
const addItemBox = ref(null)
const itemMatches = ref([])         // server search results for the "move here" picker
let searchTimer = null
let searchSeq = 0
// Picked option is kept in the list so the combobox can still show it after a new search.
const addItemOptions = computed(() => {
  const here = new Set((loc.value?.items || []).map((i) => i.id))
  return itemMatches.value
    .filter((i) => !here.has(i.id))
    .map((i) => ({ id: i.id, label: i.name, sublabel: i.bin?.name || i.location?.name || '', detail: `ID ${i.assetId}`, createdAt: i.createdAt }))
})
function searchItems(term) {
  clearTimeout(searchTimer)
  searchTimer = setTimeout(async () => {
    const seq = ++searchSeq
    const params = new URLSearchParams({ pageSize: '20' })
    if (term) params.set('q', term)
    try {
      const res = await api.get(`/items?${params}`)
      if (seq !== searchSeq) return // a newer search already answered
      const picked = itemMatches.value.find((i) => i.id === addItemId.value)
      const next = res.items
      itemMatches.value = picked && !next.some((i) => i.id === picked.id) ? [picked, ...next] : next
    } catch (e) {
      if (seq === searchSeq) ui.error(e.message || 'Cannot search for items. Try again.')
    }
  }, 200)
}
const newItemName = ref('')
const newItemQty = ref(1)
const tab = ref('items')
const editing = ref(false)

const byId = computed(() => indexById(allLocations.value))

// Valid parents = everything except this location and its descendants (moving a
// location under its own descendant would be a cycle — the API rejects it too).
const descendantIds = computed(() => {
  const out = new Set([id])
  let added = true
  while (added) {
    added = false
    for (const l of allLocations.value) {
      if (l.parent?.id && out.has(l.parent.id) && !out.has(l.id)) {
        out.add(l.id)
        added = true
      }
    }
  }
  return out
})
const parentOptions = computed(() =>
  allLocations.value
    .filter((l) => !descendantIds.value.has(l.id))
    .map((l) => ({ id: l.id, path: pathString(l, byId.value) }))
    .sort((a, b) => a.path.localeCompare(b.path)),
)

async function load() {
  loc.value = await api.get('/locations/' + id)
  path.value = await api.get(`/locations/${id}/path`)
}
const notFound = ref(false)
const { loading, error, reload } = useLoader(async () => {
  notFound.value = false
  try {
    await loadCurrency()
    await load()
    allLocations.value = await api.get('/locations')
  } catch (e) {
    notFound.value = e.status === 404
    throw e
  }
})

async function createItemHere() {
  if (!newItemName.value.trim()) return
  try {
    await api.post('/items', {
      name: newItemName.value.trim(), quantity: Number(newItemQty.value) || 1, locationId: id,
    })
    newItemName.value = ''
    newItemQty.value = 1
    ui.toast('Item created here')
    await load()
  } catch (e) {
    ui.error(e.message)
  }
}
async function addItem() {
  if (!addItemBox.value.resolve() || !addItemId.value) return
  // Directly in a location means it's not in a bin.
  try {
    await api.patch('/items/' + addItemId.value, { locationId: id, binId: null })
    addItemId.value = ''
    ui.toast('Item moved here')
    await load()
  } catch (e) {
    ui.error(e.message)
  }
}

const editParentId = ref('')
function startEdit() {
  editParentId.value = loc.value.parent?.id || ''
  editing.value = true
}

async function save() {
  try {
    await api.put('/locations/' + id, {
      name: loc.value.name, description: loc.value.description,
      parentId: editParentId.value || null,
    })
    editing.value = false
    ui.toast('Saved')
    await load()
  } catch (e) {
    ui.error(e.message)
  }
}
const counting = ref(false)
async function countHere() {
  counting.value = true
  try {
    await startStocktake(router, 'location', id)
  } catch (e) {
    ui.error(e.message)
  } finally {
    counting.value = false
  }
}
async function remove() {
  if (!(await confirm({ title: `Delete location “${loc.value.name}”?`, body: 'This also deletes its sub-locations and bins. It does not delete the items in them, but they will have no location.', confirmLabel: 'Delete location', danger: true }))) return
  try {
    await api.del('/locations/' + id)
  } catch (e) {
    ui.error(e.message)
    return
  }
  ui.toast('Location deleted')
  router.push('/locations')
}
</script>

<template>
  <div v-if="loading" class="card"><div class="skeleton" style="height:240px"></div></div>
  <template v-else-if="notFound">
    <ErrorState message="This location was deleted or never existed." @retry="reload" />
    <div style="margin-top:12px"><router-link to="/locations">Go to locations</router-link></div>
  </template>
  <ErrorState v-else-if="error" :message="error" @retry="reload" />
  <div v-else-if="loc">
    <div class="breadcrumb" style="margin-bottom:10px">
      <router-link to="/locations">Locations</router-link>
      <template v-for="(p, idx) in path" :key="p.id">
        <span class="sep">/</span>
        <router-link v-if="idx < path.length - 1" :to="'/locations/' + p.id">{{ p.name }}</router-link>
        <span v-else>{{ p.name }}</span>
      </template>
    </div>

    <div class="page-head detail-head">
      <h1>📍 {{ loc.name }}</h1>
      <span class="badge">{{ money(loc.totalPrice) }}</span>
      <div class="grow"></div>
      <template v-if="editing">
        <button class="secondary" @click="editing=false;load()">Cancel</button>
        <button @click="save">Save</button>
      </template>
      <div v-else class="head-actions">
        <button @click="startEdit">Edit</button>
        <button class="secondary" :disabled="counting" @click="countHere">{{ counting ? 'Opening…' : 'Count this location' }}</button>
        <HeadMenu>
          <router-link class="btn secondary" :to="{ path: '/reports/inventory', query: { location: loc.id } }">Report</router-link>
          <button class="danger secondary" @click="remove">Delete</button>
        </HeadMenu>
      </div>
    </div>

    <div v-if="editing" class="card">
      <label class="field"><span>Name</span><input v-model="loc.name" /></label>
      <label class="field"><span>Description</span><textarea v-model="loc.description" rows="2"></textarea></label>
      <label class="field"><span>Parent location</span>
        <select v-model="editParentId">
          <option value="">None (top level)</option>
          <option v-for="o in parentOptions" :key="o.id" :value="o.id">{{ o.path }}</option>
        </select></label>
    </div>
    <p v-else-if="loc.description" class="muted">{{ loc.description }}</p>

    <TabBar>
      <button class="tab" :class="tab==='items'&&'active'" @click="tab='items'">Items <span class="badge">{{ loc.items?.length||0 }}</span></button>
      <button class="tab" :class="tab==='bins'&&'active'" @click="tab='bins'">Bins <span class="badge">{{ loc.bins?.length||0 }}</span></button>
      <button class="tab" :class="tab==='sub'&&'active'" @click="tab='sub'">Sub-locations <span class="badge">{{ loc.children?.length||0 }}</span></button>
      <button class="tab" :class="tab==='qr'&&'active'" @click="tab='qr'">QR codes</button>
    </TabBar>

    <div v-show="tab==='items'">
      <div class="toolbar" style="flex-wrap:wrap;gap:8px">
        <input aria-label="New item name" v-model="newItemName" style="max-width:200px" placeholder="New item name…"
               @keyup.enter="createItemHere" />
        <input aria-label="Quantity" type="number" min="1" v-model.number="newItemQty" style="max-width:76px"
               title="Quantity" @keyup.enter="createItemHere" />
        <button :disabled="!newItemName.trim()" @click="createItemHere">＋ Create here</button>
        <span class="muted" style="align-self:center">or</span>
        <div style="max-width:240px;flex:1 1 180px">
          <Combobox ref="addItemBox" v-model="addItemId" v-model:text="addItemText" :options="addItemOptions" remote
                    placeholder="Move an existing item here…" aria-label="Move an existing item here"
                    @search="searchItems" />
        </div>
        <button class="secondary" :disabled="!addItemId && !addItemText.trim()" @click="addItem">Move here</button>
      </div>
      <div v-if="loc.items?.length" class="card-grid"><ItemCard v-for="i in loc.items" :key="i.id" :item="i" /></div>
      <div v-else class="card muted">There are no items here.</div>
    </div>
    <div v-show="tab==='bins'">
      <div v-if="loc.bins?.length" class="card-grid">
        <div v-for="b in loc.bins" :key="b.id" class="item-card">
          <div class="body"><router-link class="title stretched-link" :to="'/bins/'+b.id">🗃️ {{ b.name }}</router-link>
            <div class="labels"><span class="badge">{{ b.itemCount }} items</span></div></div>
        </div>
      </div>
      <div v-else class="card muted">There are no bins here.</div>
    </div>
    <div v-show="tab==='sub'">
      <div v-if="loc.children?.length" class="card-grid">
        <div v-for="c in loc.children" :key="c.id" class="item-card">
          <div class="body"><router-link class="title stretched-link" :to="'/locations/'+c.id">📍 {{ c.name }}</router-link></div>
        </div>
      </div>
      <div v-else class="card muted">No sub-locations.</div>
    </div>
    <!-- v-if so the panel's scan field can autofocus on open (see BinDetail). -->
    <div v-if="tab==='qr'"><QrPanel kind="location" :target-id="loc.id" /></div>
  </div>
</template>
