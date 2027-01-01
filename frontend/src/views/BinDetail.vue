<script setup>
import { ref, computed, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api'
import { money, loadCurrency } from '../format'
import { useUI } from '../stores/ui'
import { useConfirm } from '../composables/useConfirm'
import { useTrash } from '../composables/useTrash'
import { startStocktake } from '../composables/useStocktake'
import QrPanel from '../components/QrPanel.vue'
import { findDuplicates } from '../composables/useDuplicateCheck'
import PhotoCapture from '../components/PhotoCapture.vue'
import FileImage from '../components/FileImage.vue'
import FileLink from '../components/FileLink.vue'
import ErrorState from '../components/ErrorState.vue'
import TabBar from '../components/TabBar.vue'
import HeadMenu from '../components/HeadMenu.vue'
import Combobox from '../components/Combobox.vue'
import { useLoader } from '../components/useLoader'
import { locationOptions } from '../locationTree'
import { binTwin, twinText } from '../utils/binTwin'

const route = useRoute()
const router = useRouter()
const ui = useUI()
const confirm = useConfirm()
const { undo } = useTrash()
const id = route.params.id
const showCapture = ref(false)
// The camera serves two things on this page — the BIN's own photo and a photo
// for the item about to be created — so it needs a target, or capturing for a
// new item would silently replace the bin's picture.
const captureTarget = ref('bin')
const newItemPhoto = ref(null)      // staged File, uploaded after the item exists
const newItemPreview = ref('')      // object URL for the thumbnail
const creating = ref(false)
const bin = ref(null)
const locations = ref([])
const places = computed(() => locationOptions(locations.value))
const placePath = computed(() => places.value.find((l) => l.id === bin.value?.location?.id)?.path || bin.value?.location?.name)
const addItemId = ref('')
const addItemText = ref('') // typed, not selected yet
const addItemBox = ref(null)
const itemMatches = ref([])         // server search results for the "add existing" picker
let searchTimer = null
let searchSeq = 0
// Picked option is kept in the list so the combobox can still show it after a new search.
const addItemOptions = computed(() => {
  const inBin = new Set((bin.value?.items || []).map((i) => i.id))
  return itemMatches.value
    .filter((i) => !inBin.has(i.id))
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
const newItemLabels = ref([])   // picked label ids for the item being created
const labels = ref([])
const tab = ref('items')
const editing = ref(false)

const primaryImg = computed(() => {
  const a = bin.value?.attachments?.find((x) => x.primary)
  return a ? '/documents/' + a.document.id : null
})

async function load() { bin.value = await api.get('/bins/' + id) }

async function uploadPhotoFile(file) {
  if (!file) return
  const form = new FormData()
  form.append('file', file)
  form.append('type', file.type.startsWith('image') ? 'photo' : 'attachment')
  form.append('name', file.name)
  bin.value = await api.upload(`/bins/${id}/attachments`, form)
  ui.toast('Photo added')
}
async function uploadPhoto(e) { await uploadPhotoFile(e.target.files[0]); e.target.value = '' }
function onCapture(file) {
  showCapture.value = false
  if (captureTarget.value === 'newItem') stageItemPhoto(file)
  else uploadPhotoFile(file)
}

// Staged rather than uploaded on capture: an attachment needs an item id, and
// creating a throwaway item just to hold a photo would litter the bin if the
// user changed their mind. Shoot first or name first — either order works.
function stageItemPhoto(file) {
  if (!file) return
  if (newItemPreview.value) URL.revokeObjectURL(newItemPreview.value)
  newItemPhoto.value = file
  newItemPreview.value = URL.createObjectURL(file)
}
function clearItemPhoto() {
  if (newItemPreview.value) URL.revokeObjectURL(newItemPreview.value)
  newItemPhoto.value = null
  newItemPreview.value = ''
}
async function removeAttachment(a) {
  try {
    await api.del(`/bins/${id}/attachments/${a.id}`)
    await load()
  } catch (e) {
    ui.error(e.message)
  }
}
const notFound = ref(false)
// The delete itself signals "data changed", which refreshes every open view. This
// one is about to close, and its bin is gone: a refresh would only get a 404.
let deleting = false
const { loading, error, reload } = useLoader(async () => {
  if (deleting) return
  notFound.value = false
  try {
    await loadCurrency()
    await load()
    locations.value = await api.get('/locations')
    labels.value = await api.get('/labels')
  } catch (e) {
    notFound.value = e.status === 404
    throw e
  }
})

// Edit goes to the first field; Save and Cancel go back to Edit.
const nameInput = ref(null)
const editButton = ref(null)
const otherBins = ref([])
let was = '' // the name and place before the edit: a twin from before is no news
let binsLoaded = Promise.resolve()
const twin = computed(() => (editing.value && was !== nameAndPlace()
  ? binTwin(otherBins.value, bin.value.name, bin.value.locationId, id) : null))
const nameAndPlace = () => [bin.value.name, bin.value.locationId || ''].join('\n')
function startEdit() {
  was = nameAndPlace()
  binsLoaded = api.get('/bins').then((list) => { otherBins.value = list }, () => {})
  editing.value = true
  nextTick(() => nameInput.value?.focus())
}
function endEdit() {
  editing.value = false
  nextTick(() => editButton.value?.focus())
}
async function cancelEdit() {
  endEdit()
  await load()
}

const saveButton = ref(null)
// Enter must not go past a warning that has just come up. It goes to the button.
function onEnter(e) {
  if (!twin.value) return
  e.preventDefault()
  saveButton.value?.focus()
}
const saving = ref(false)
async function save() {
  if (saving.value) return
  const shown = !!twin.value
  saving.value = true
  try {
    await binsLoaded
    if (twin.value && !shown) return // it says so now; the next Save goes on
    bin.value = await api.put('/bins/' + id, {
      name: bin.value.name, description: bin.value.description,
      locationId: bin.value.locationId || null,
    })
    endEdit()
    ui.toast('Saved')
  } catch (e) {
    ui.error(e.message)
  } finally {
    saving.value = false
  }
}
async function addItem() {
  if (!addItemBox.value.resolve() || !addItemId.value) return
  try {
    await api.put(`/bins/${id}/items/${addItemId.value}`)
    addItemId.value = ''
    ui.toast('Item added to bin')
    await load()
  } catch (e) {
    ui.error(e.message)
  }
}
function pickLabel(e) {
  const lid = e.target.value
  e.target.value = ''
  if (lid && !newItemLabels.value.includes(lid)) newItemLabels.value.push(lid)
}
function labelName(lid) { return labels.value.find((l) => l.id === lid)?.name || '' }

async function createItemHere() {
  if (!newItemName.value.trim() || creating.value) return
  const name = newItemName.value.trim()
  creating.value = true
  let created
  try {
    created = await api.post('/items', {
      name, quantity: Number(newItemQty.value) || 1, binId: id,
      labelIds: newItemLabels.value,
    })
  } catch (e) {
    // Values are preserved so the user can retry without retyping.
    ui.error(e.message || `Cannot create “${name}”.`)
    creating.value = false
    return
  }

  // The photo is a SECOND request, so it can fail on its own. Say exactly what
  // happened rather than a bare error: the item does exist, and the user needs
  // to know that before they try again and end up with two.
  let photoFailed = false
  if (newItemPhoto.value) {
    const form = new FormData()
    form.append('file', newItemPhoto.value)
    form.append('type', 'photo')
    form.append('name', newItemPhoto.value.name || 'photo.jpg')
    try {
      await api.upload(`/items/${created.id}/attachments`, form)
    } catch (e) {
      photoFailed = true
      ui.error(`HomeHoard created “${name}”, but cannot upload the photo (${e.message || 'error'}). Open the item to add the photo.`)
    }
  }

  newItemName.value = ''
  newItemQty.value = 1
  newItemLabels.value = []
  clearItemPhoto()
  creating.value = false
  if (!photoFailed) ui.toast(newItemPhoto.value ? 'Item created with photo' : 'Item created in bin')
  // Passive awareness, never a gate: if this name now exists more than once,
  // point at the page that resolves it.
  findDuplicates(name).then((dupes) => {
    if (dupes.length > 1) ui.toast(`“${name}” is the name of ${dupes.length} items. To merge them, open Duplicates.`, 'info')
  })
  await load()
}
async function removeItem(item) {
  try {
    await api.del(`/bins/${id}/items/${item.id}`)
    await load()
  } catch (e) {
    ui.error(e.message)
  }
}
const counting = ref(false)
async function countHere() {
  counting.value = true
  try {
    await startStocktake(router, 'bin', id)
  } catch (e) {
    ui.error(e.message)
  } finally {
    counting.value = false
  }
}
async function remove() {
  if (!(await confirm({ title: `Delete bin “${bin.value.name}”?`,
    // The same text for every bin. A bin with only vault items looks empty while the
    // vault is locked, and a text that changed for it would tell that they are there.
    body: 'The bin moves to the Trash for 30 days, with its photos. HomeHoard does not delete items. Items in this bin stay, but lose their bin.',
    confirmLabel: 'Delete bin', danger: true }))) return
  let gone
  deleting = true
  try {
    gone = await api.del('/bins/' + id)
  } catch (e) {
    deleting = false
    ui.error(e.message)
    return
  }
  ui.toast('Bin moved to the Trash', 'success', { action: undo([gone?.trashId]) })
  router.push('/bins')
}
</script>

<template>
  <div v-if="loading" class="card"><div class="skeleton" style="height:240px"></div></div>
  <template v-else-if="notFound">
    <ErrorState message="This bin was deleted or never existed." @retry="reload" />
    <div style="margin-top:12px"><router-link to="/bins">Go to bins</router-link></div>
  </template>
  <ErrorState v-else-if="error" :message="error" @retry="reload" />
  <div v-else-if="bin">
    <div class="breadcrumb" style="margin-bottom:10px">
      <router-link to="/bins">Bins</router-link>
      <template v-if="bin.location"><span class="sep">/</span>
        <router-link :to="'/locations/'+bin.location.id">{{ placePath }}</router-link></template>
      <span class="sep">/</span><span>{{ bin.name }}</span>
    </div>

    <div class="page-head detail-head">
      <FileImage v-if="primaryImg" :path="primaryImg" alt=""
           style="width:44px;height:44px;border-radius:10px;object-fit:cover;border:1px solid var(--border)" />
      <h1>🗃️ {{ bin.name }}</h1>
      <span class="badge">{{ money(bin.totalPrice) }}</span>
      <div class="grow"></div>
      <template v-if="editing">
        <button class="secondary" @click="cancelEdit">Cancel</button>
        <button ref="saveButton" type="submit" form="bin-edit" :disabled="saving">{{ twin ? 'Save anyway' : 'Save' }}</button>
      </template>
      <div v-else class="head-actions">
        <button ref="editButton" @click="startEdit">Edit</button>
        <button class="secondary" :disabled="counting" @click="countHere">{{ counting ? 'Opening…' : 'Count this bin' }}</button>
        <HeadMenu><button class="danger secondary" @click="remove">Delete</button></HeadMenu>
      </div>
    </div>

    <form v-if="editing" id="bin-edit" class="card" style="margin-bottom:16px" @submit.prevent="save">
      <label class="field"><span>Name</span><input ref="nameInput" v-model="bin.name" @keydown.enter="onEnter" /></label>
      <div role="status">
        <p v-if="twin" class="warn-note">{{ twinText(twin, places.find((l) => l.id === twin.locationId)?.path, 'Save anyway') }}</p>
      </div>
      <label class="field"><span>Description</span><textarea v-model="bin.description" rows="2"></textarea></label>
      <label class="field"><span>Location</span>
        <select v-model="bin.locationId"><option value="">None</option>
          <option v-for="l in places" :key="l.id" :value="l.id">{{ l.path }}</option></select></label>
    </form>
    <p v-else-if="bin.description" class="muted">{{ bin.description }}</p>

    <TabBar>
      <button class="tab" :class="tab==='items'&&'active'" @click="tab='items'">Items <span class="badge">{{ bin.itemCount }}</span></button>
      <button class="tab" :class="tab==='photos'&&'active'" @click="tab='photos'">Photos <span class="badge">{{ bin.attachments.length }}</span></button>
      <button class="tab" :class="tab==='qr'&&'active'" @click="tab='qr'">QR codes</button>
    </TabBar>

    <div v-show="tab==='items'">
      <div class="toolbar" style="flex-wrap:wrap;gap:8px">
        <input v-model="newItemName" style="max-width:200px" placeholder="New item name…"
               aria-label="New item name" @keyup.enter="createItemHere" />
        <input type="number" min="1" v-model.number="newItemQty" style="max-width:76px"
               title="Quantity" aria-label="Quantity" @keyup.enter="createItemHere" />

        <!-- Photo before the item exists: staged here, uploaded once it does.
             The camera is the primary path (this is used on a phone, in front
             of the thing); the file input is the fallback on desktop. -->
        <button v-if="!newItemPhoto" type="button" class="secondary sm"
                title="Take a photo for this item" @click="captureTarget = 'newItem'; showCapture = true">
          📷 Photo
        </button>
        <span v-else class="row" style="gap:6px;align-items:center">
          <img :src="newItemPreview" alt="Photo for the new item"
               style="height:32px;width:32px;object-fit:cover;border-radius:var(--radius)" />
          <button aria-label="Remove this photo" type="button" class="ghost sm" title="Remove this photo"
                  @click="clearItemPhoto">✕</button>
        </span>

        <!-- Labels ride the create (labelIds goes through _apply) — before
             this, a labelled item still needed the open-item detour even
             though QuickCreate couldn't assign labels either. -->
        <select v-if="labels.length" style="max-width:150px" aria-label="Add a label to the new item"
                @change="pickLabel">
          <option value="">＋ Label…</option>
          <option v-for="l in labels" :key="l.id" :value="l.id">🏷️ {{ l.name }}</option>
        </select>
        <span v-for="lid in newItemLabels" :key="lid" class="chip">
          {{ labelName(lid) }}
          <button type="button" class="ghost sm" style="padding:0 4px" title="Remove label"
                  @click="newItemLabels = newItemLabels.filter((x) => x !== lid)">✕</button>
        </span>

        <button :disabled="!newItemName.trim() || creating" @click="createItemHere">
          {{ creating ? 'Creating…' : (newItemPhoto ? '＋ Create with photo' : '＋ Create here') }}
        </button>
        <span class="muted" style="align-self:center">or</span>
        <div style="max-width:240px;flex:1 1 180px">
          <Combobox ref="addItemBox" v-model="addItemId" v-model:text="addItemText" :options="addItemOptions" remote
                    placeholder="Item to add…" aria-label="Add an existing item"
                    @search="searchItems" />
        </div>
        <button class="secondary" :disabled="!addItemId && !addItemText.trim()" @click="addItem">Add to bin</button>
      </div>
      <div v-if="bin.items.length" class="card-grid">
        <div v-for="i in bin.items" :key="i.id" class="item-card">
          <div class="body">
            <router-link class="title" :to="'/items/'+i.id">{{ i.name }}</router-link>
            <div class="sub">{{ i.placementCount > 1 ? `Qty here: ${i.quantityHere} of ${i.quantity}` : `Qty: ${i.quantity}` }}</div>
            <div class="labels"><span v-if="i.archived" class="badge warn">Archived</span>
              <span v-if="i.hidden" class="badge">🔒 Hidden</span>
              <button class="secondary sm" @click.stop="removeItem(i)">Remove</button></div>
          </div>
        </div>
      </div>
      <div v-else class="card muted">There are no items to show in this bin.</div>
    </div>

    <div v-show="tab==='photos'" class="card">
      <div v-if="bin.attachments.length" class="card-grid">
        <div v-for="a in bin.attachments" :key="a.id" class="item-card" style="cursor:default">
          <div class="thumb">
            <FileImage v-if="a.type==='photo'" :path="'/documents/'+a.document.id" :alt="a.document.title || 'Attachment photo'"><span>📄</span></FileImage>
            <span v-else>📄</span>
          </div>
          <div class="body">
            <div class="title" style="font-size:0.9rem">{{ a.document.title }}</div>
            <div class="sub">Photo <span v-if="a.primary" class="badge ok">Main photo</span></div>
            <div class="labels">
              <FileLink :path="'/documents/'+a.document.id" :name="a.document.title" class="sub" />
              <button class="secondary sm" @click="removeAttachment(a)">Remove</button>
            </div>
          </div>
        </div>
      </div>
      <p v-else class="muted">No photos yet.</p>
      <div class="divider"></div>
      <div class="row" style="gap:8px;align-items:center;flex-wrap:wrap">
        <input type="file" accept="image/*" @change="uploadPhoto" aria-label="Upload a photo" />
        <button type="button" class="secondary sm"
                @click="captureTarget = 'bin'; showCapture = true">📷 Take photo</button>
      </div>
    </div>

    <!-- v-if, not v-show: the panel autofocuses its code field for hardware
         scanners, and an always-mounted panel would steal the caret on page
         load. Mounting on open makes "open tab, scan" the whole flow. -->
    <div v-if="tab==='qr'"><QrPanel kind="bin" :target-id="bin.id" /></div>
    <PhotoCapture v-if="showCapture" @captured="onCapture" @close="showCapture = false" />
  </div>
</template>
