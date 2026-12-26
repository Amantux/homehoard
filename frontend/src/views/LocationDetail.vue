<script setup>
import { ref, computed, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api'
import { money, loadCurrency } from '../format'
import { useUI } from '../stores/ui'
import { useConfirm } from '../composables/useConfirm'
import { useTrash } from '../composables/useTrash'
import { startStocktake } from '../composables/useStocktake'
import ItemCard from '../components/ItemCard.vue'
import QrPanel from '../components/QrPanel.vue'
import { locationOptions } from '../locationTree'
import ErrorState from '../components/ErrorState.vue'
import TabBar from '../components/TabBar.vue'
import HeadMenu from '../components/HeadMenu.vue'
import Combobox from '../components/Combobox.vue'
import { useLoader } from '../components/useLoader'

const route = useRoute()
const router = useRouter()
const ui = useUI()
const confirm = useConfirm()
const { undo } = useTrash()
const id = route.params.id
const loc = ref(null)
const path = ref([])
const allLocations = ref([])
const below = ref({ itemCount: 0, groups: [], onDelete: { items: 0, bins: 0, locations: 0 } }) // GET /locations/<id>/below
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
  // Filtered after the paths are built: a path needs every ancestor in the list.
  locationOptions(allLocations.value).filter((o) => !descendantIds.value.has(o.id)),
)

async function load() {
  ;[loc.value, path.value, below.value] = await Promise.all([
    api.get('/locations/' + id), api.get(`/locations/${id}/path`), api.get(`/locations/${id}/below`)])
}
// The delete itself signals "data changed", which refreshes every open view. This
// one is about to close, and its location is gone: a refresh would only get a 404.
let deleting = false
const notFound = ref(false)
const { loading, error, reload } = useLoader(async () => {
  if (deleting) return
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
  nextTick(() => nameInput.value?.focus())
}
// Edit goes to the first field; Save and Cancel go back to Edit.
const nameInput = ref(null)
const editButton = ref(null)
function endEdit() {
  editing.value = false
  nextTick(() => editButton.value?.focus())
}
async function cancelEdit() {
  endEdit()
  await load()
}

const saving = ref(false)
async function save() {
  if (saving.value) return
  saving.value = true
  try {
    await api.put('/locations/' + id, {
      name: loc.value.name, description: loc.value.description,
      parentId: editParentId.value || null,
    })
    endEdit()
    ui.toast('Saved')
    await load()
  } catch (e) {
    ui.error(e.message)
  } finally {
    saving.value = false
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
const nOf = (n, one) => `${n} ${one}${n === 1 ? '' : 's'}`
// Counts are of what this session may see. The last sentence is always there, so
// the text for a location with only vault items is the text for an empty one.
function deleteText() {
  const { items, bins, locations } = below.value.onDelete
  const inside = [locations && nOf(locations, 'sub-location'), bins && nOf(bins, 'bin')].filter(Boolean)
  return [
    `The location moves to the Trash for 30 days${inside.length ? `, with ${inside.join(' and ')}` : ''}.`,
    items ? `${nOf(items, 'item')} will lose ${items === 1 ? 'its' : 'their'} place.` : '',
    'HomeHoard does not delete items. Items in this location stay, but lose their location.',
  ].filter(Boolean).join(' ')
}
async function remove() {
  if (!(await confirm({ title: `Delete location “${loc.value.name}”?`, body: deleteText(), confirmLabel: 'Delete location', danger: true }))) return
  let gone
  deleting = true
  try {
    gone = await api.del('/locations/' + id)
  } catch (e) {
    deleting = false
    ui.error(e.message)
    return
  }
  ui.toast('Location moved to the Trash', 'success', { action: undo([gone?.trashId]) })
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
      <span class="badge">{{ money(loc.totalPrice) }}{{ loc.children?.length ? ' here, without sub-locations' : '' }}</span>
      <div class="grow"></div>
      <template v-if="editing">
        <button class="secondary" @click="cancelEdit">Cancel</button>
        <button type="submit" form="location-edit" :disabled="saving">Save</button>
      </template>
      <div v-else class="head-actions">
        <button ref="editButton" @click="startEdit">Edit</button>
        <button class="secondary" :disabled="counting" @click="countHere">{{ counting ? 'Opening…' : 'Count this location' }}</button>
        <HeadMenu>
          <router-link class="btn secondary" :to="{ path: '/reports/inventory', query: { location: loc.id } }">Report</router-link>
          <button class="danger secondary" @click="remove">Delete</button>
        </HeadMenu>
      </div>
    </div>

    <form v-if="editing" id="location-edit" class="card" style="margin-bottom:16px" @submit.prevent="save">
      <label class="field"><span>Name</span><input ref="nameInput" v-model="loc.name" /></label>
      <label class="field"><span>Description</span><textarea v-model="loc.description" rows="2"></textarea></label>
      <label class="field"><span>Parent location</span>
        <select v-model="editParentId">
          <option value="">None (top level)</option>
          <option v-for="o in parentOptions" :key="o.id" :value="o.id">{{ o.path }}</option>
        </select></label>
    </form>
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
                    placeholder="Item to move…" aria-label="Move an existing item here"
                    @search="searchItems" />
        </div>
        <button class="secondary" :disabled="!addItemId && !addItemText.trim()" @click="addItem">Move here</button>
      </div>
      <div v-if="loc.items?.length" class="card-grid"><ItemCard v-for="i in loc.items" :key="i.id" :item="i" /></div>
      <div v-else class="card muted">There are no items {{ below.itemCount ? 'directly in this location' : 'here' }}.</div>

      <!-- Its own group: the count above stays the count of this location. -->
      <details v-if="below.itemCount" class="below" open>
        <summary>In sub-locations <span class="badge">{{ nOf(below.itemCount, 'item') }}</span></summary>
        <section v-for="g in below.groups" :key="g.id">
          <h3><router-link :to="'/locations/' + g.id">📍 {{ g.path }}</router-link>{{ ' ' }}
            <span class="badge">{{ nOf(g.itemCount, 'item') }}</span></h3>
          <div v-if="g.items.length" class="card-grid">
            <ItemCard v-for="i in g.items" :key="i.id" :item="i" />
          </div>
          <p v-if="g.items.length < g.itemCount" class="muted">
            This page shows {{ g.items.length }} of {{ g.itemCount }} items.
            <router-link :to="'/locations/' + g.id">Open {{ g.name }}</router-link> to see all of them.
          </p>
        </section>
      </details>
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

<style scoped>
.below { margin-top: 24px; }
.below > summary { cursor: pointer; font-weight: 650; min-height: 44px; padding: 11px 0; }
.below section + section { margin-top: 20px; }
.below h3 { margin-bottom: 8px; overflow-wrap: anywhere; }
.below h3 a { display: inline-block; padding: 11px 6px 11px 0; }
</style>
