<script setup>
import { ref, computed, nextTick, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, apiUrl, getToken } from '../api'
import { money, shortDate, loadCurrency, assetIdText, expiryBadge } from '../format'
import { useUI } from '../stores/ui'
import { useConfirm } from '../composables/useConfirm'
import { useTrash } from '../composables/useTrash'
import Field from '../components/Field.vue'
import { useHidePassphrase } from '../composables/useHidePassphrase'
import { useVault } from '../stores/vault'
import QrPanel from '../components/QrPanel.vue'
import PhotoCapture from '../components/PhotoCapture.vue'
import FileImage from '../components/FileImage.vue'
import FileLink from '../components/FileLink.vue'
import FileVideo from '../components/FileVideo.vue'
import ErrorState from '../components/ErrorState.vue'
import TabBar from '../components/TabBar.vue'
import HeadMenu from '../components/HeadMenu.vue'
import ItemCheckout from '../components/ItemCheckout.vue'
import CheckoutSheet from '../components/CheckoutSheet.vue'
import VaultPassphraseModal from '../components/VaultPassphraseModal.vue'
import CheckoutHistory from '../components/CheckoutHistory.vue'
import ItemPlacements from '../components/ItemPlacements.vue'
import MaintenanceDone from '../components/MaintenanceDone.vue'
import { useLoader } from '../components/useLoader'
import { useCodeCheck } from '../composables/useCodeCheck'
import { useCheckIn } from '../composables/useCheckIn'
import { binLabel, locationOptions } from '../locationTree'
import { repeatError } from '../utils/repeat'
import { dateTime } from '../utils/stocktake'
import { severityLabel } from '../utils/severityLabels'

const route = useRoute()
const router = useRouter()
const ui = useUI()
const confirm = useConfirm()
const { undo } = useTrash()
const vault = useVault()
const { asking, answer, ensurePassphrase } = useHidePassphrase()
const id = route.params.id
const showCapture = ref(false)

const item = ref(null)
const binId = ref('')
const locationId = ref('')
const path = ref([])
const locations = ref([])
const bins = ref([])
const allLabels = ref([])
const maint = ref({ entries: [], costTotal: 0 })
const tab = ref('details')
const editing = ref(false)
const newMaint = ref({ name: '', cost: 0, scheduledDate: '', completedDate: '', recurMonths: null })
const recurInput = ref(null)
const recurError = ref('')
const doneFor = ref(null) // the maintenance job in the "Mark done" dialog
const plannedCost = computed(() =>
  maint.value.entries.filter((m) => !m.completedDate).reduce((sum, m) => sum + Number(m.cost || 0), 0))
const checkingOut = ref(false) // the check out sheet is open

const selectedLabels = computed({
  get: () => (item.value?.labels || []).map((l) => l.id),
  set: (ids) => { item.value.labels = allLabels.value.filter((l) => ids.includes(l.id)) },
})
function dateInput(v) { return v ? v.slice(0, 10) : '' }

// When an item is placed in a bin, its location is inherited from that bin.
function onBinChange() {
  const b = bins.value.find((x) => x.id === binId.value)
  if (b && b.location) locationId.value = b.location.id
}
const primaryImg = computed(() => {
  const a = item.value?.attachments?.find((x) => x.primary)
  return a ? '/documents/' + a.document.id : null
})

async function loadAll({ live = false } = {}) {
  const fresh = await api.get('/items/' + id)
  if (live && editing.value) return // Edit opened while this was on its way
  item.value = fresh
  binId.value = item.value.bin?.id || ''
  locationId.value = item.value.location?.id || ''
  ;[path.value, maint.value] = await Promise.all([
    api.get(`/items/${id}/path`),
    api.get(`/items/${id}/maintenance`),
  ])
}
const notFound = ref(false)
// The delete itself signals "data changed", which refreshes every open view. This
// one is about to close, and its item is gone (or hidden): a refresh would only get a 404.
let deleting = false
const { loading, error, reload } = useLoader(async () => {
  if (deleting) return
  notFound.value = false
  try {
    await loadCurrency()
    // A live refresh mid-edit would overwrite the form; the save reloads.
    if (editing.value) return
    await loadAll({ live: true })
    ;[locations.value, bins.value, allLabels.value] = await Promise.all([
      api.get('/locations'), api.get('/bins'), api.get('/labels'),
    ])
  } catch (e) {
    notFound.value = e.status === 404
    throw e
  }
})

// Edit goes to the first field; Save and Cancel go back to Edit.
const nameInput = ref(null)
const barcodeInput = ref(null)
const editButton = ref(null)
const restoreButton = ref(null)
const nameError = ref('')
let savedBarcode = ''
const { holder: codeHolder, stops: codeStops } = useCodeCheck(
  () => (editing.value ? item.value?.barcode : ''), { known: () => savedBarcode, ownId: () => id })
function startEdit() {
  savedBarcode = (item.value.barcode || '').trim()
  nameError.value = ''
  tab.value = 'details'
  editing.value = true
  nextTick(() => nameInput.value?.focus())
}
function endEdit() {
  editing.value = false
  nextTick(() => editButton.value?.focus())
}
async function cancelEdit() {
  endEdit()
  await loadAll()
}

const saveButton = ref(null)
// Enter must not go past a warning that has just come up. It goes to the button.
function onBarcodeEnter(e) {
  if (!codeHolder.value) return
  e.preventDefault()
  saveButton.value?.focus()
}
const saving = ref(false)
async function save() {
  if (saving.value) return
  const i = item.value
  if (!i.name.trim()) {
    nameError.value = 'Enter a name for the item.'
    tab.value = 'details'
    nextTick(() => nameInput.value?.focus())
    return
  }
  saving.value = true
  try {
    if (await codeStops()) {
      tab.value = 'details'
      await nextTick()
      barcodeInput.value?.focus()
      barcodeInput.value?.scrollIntoView?.({ block: 'center' }) // with the warning below it
      return
    }
    item.value = await api.put('/items/' + id, {
      name: i.name, description: i.description, notes: i.notes,
      // 0 is real (none left); a cleared field leaves the quantity as it is.
      quantity: i.quantity === '' || i.quantity == null ? undefined : Number(i.quantity), insured: i.insured, archived: i.archived,
      serialNumber: i.serialNumber, modelNumber: i.modelNumber, manufacturer: i.manufacturer,
      barcode: (i.barcode || '').trim(),
      purchaseFrom: i.purchaseFrom, purchasePrice: Number(i.purchasePrice) || 0,
      purchaseDate: i.purchaseDate || null, warrantyExpires: i.warrantyExpires || null,
      // A cleared date input ('') means "no expiry"; null clears it server-side.
      expiresOn: i.expiresOn || null,
      lifetimeWarranty: i.lifetimeWarranty, warrantyDetails: i.warrantyDetails,
      // '' (cleared field) and null both mean "stop tracking" — the server
      // treats a null as an explicit clear, unlike absent keys.
      minQuantity: i.minQuantity === '' || i.minQuantity == null ? null : Number(i.minQuantity),
      targetQuantity: i.targetQuantity === '' || i.targetQuantity == null ? null : Number(i.targetQuantity),
      binId: binId.value || null,
      locationId: binId.value ? null : (locationId.value || null),
      labelIds: i.labels.map((l) => l.id),
    })
    endEdit()
    ui.toast('Item saved')
    await loadAll()
  } catch (e) {
    ui.error(e.message)
  } finally {
    saving.value = false
  }
}

const acting = ref(false) // a check out or an archive is on its way: no second tap
// ── Vault: in and out ─────────────────────────────────────────────────────────
async function setHidden(hidden, message) {
  acting.value = true
  // With the vault locked the item is out of reach at once, for an Undo too.
  const leaving = hidden && vault.locked
  const here = route.path === '/items/' + id // an Undo can come when this page is closed
  deleting = leaving && here
  try {
    await api.patch('/items/' + id, { hidden })
    if (leaving) {
      ui.toast('The item is in the vault. To see it, unlock the vault.')
      if (here) router.push('/items')
      return
    }
    if (item.value) item.value.hidden = hidden
    ui.toast(message, 'success', { action: { label: 'Undo',
      run: () => setHidden(!hidden, hidden ? 'Removed from the vault' : 'Hidden in the vault') } })
  } catch (e) {
    deleting = false
    ui.error(e.message || 'Cannot change this item.')
  } finally {
    acting.value = false
  }
}
async function hide() {
  if (!(await confirm({ title: `Hide “${item.value.name}” in the vault?`, body: 'A hidden item does not show in any list, search or total until you unlock the vault with the passphrase. This does not delete it.', confirmLabel: 'Hide in vault' }))) return
  if (await ensurePassphrase()) await setHidden(true, 'Hidden in the vault')
}
// Locked while a hidden item is open: take it off the screen, an open edit form too.
watch(() => vault.locked, (locked) => {
  if (!locked || !item.value?.hidden) return
  editing.value = false
  checkingOut.value = false
  notFound.value = true
})
// Its jobs cannot be marked done: that would plan the next one for an item that is gone.
const jobsClosed = computed(() => !!(item.value?.archived || item.value?.soldDate))

// ── Archive: the item leaves the lists, its history stays ────────────────────
async function setArchived(archived, message) {
  acting.value = true
  try {
    const saved = await api.patch('/items/' + id, { archived })
    // An Undo can arrive while the edit form is open: keep what was typed.
    if (editing.value) item.value.archived = archived
    else {
      item.value = saved
      // The button that was pressed is gone; the one that takes this back is here.
      nextTick(() => (archived ? restoreButton : editButton).value?.focus())
    }
    ui.toast(message, 'success', { action: { label: 'Undo',
      run: () => setArchived(!archived, archived ? 'Item restored' : 'Item archived') } })
  } catch (e) {
    ui.error(e.message || 'Cannot change this item.')
  } finally {
    acting.value = false
  }
}
const expiry = computed(() => {
  const b = expiryBadge(item.value?.expiresOn)
  return b && { ...b, text: b.text[0].toUpperCase() + b.text.slice(1) }
})

function goToPlacements() {
  const title = document.getElementById('placements-title')
  title?.scrollIntoView({ block: 'start', behavior: 'smooth' })
  title?.focus({ preventScroll: true })
}

async function remove() {
  if (!(await confirm({ title: `Delete “${item.value.name}”?`, body: 'The item moves to the Trash for 30 days, with its photos and history. You can restore it from there. To keep the item and its history for longer, archive it instead.', confirmLabel: 'Delete item', danger: true }))) return
  let gone
  deleting = true
  try {
    gone = await api.del('/items/' + id)
  } catch (e) {
    deleting = false
    ui.error(e.message)
    return
  }
  ui.toast('Item moved to the Trash', 'success', { action: undo([gone?.trashId]) })
  router.push('/items')
}

// Units in several places: no single path or place is where the item is.
const split = computed(() => (item.value?.holdings?.length > 1 ? item.value.holdings : null))
const crumbs = computed(() => (split.value ? path.value.filter((p) => p.type === 'item') : path.value))
const restock = computed(() => {
  const { minQuantity: at, targetQuantity: to } = item.value
  if (at == null) return 'No reminder'
  return to != null && to > at ? `At ${at} or less, buy up to ${to}` : `At ${at} or less`
})

// Look this item up online (Ollama web search) → a short searchable description.
const describing = ref(false)
const described = ref(null)   // { description, sources }
async function describe() {
  describing.value = true; described.value = null
  try {
    const r = await api.post(`/items/${id}/describe`, {})
    // Only trust http(s) source links (guard against javascript:/data: URLs).
    const sources = (r.sources || []).filter((s) => /^https?:\/\//i.test(s))
    described.value = { description: r.description, sources }
    ui.toast('Description for search saved')
  } catch (e) {
    ui.error(e.message || 'Cannot describe this item.')
  } finally { describing.value = false }
}

const loan = ref(null) // the ItemCheckout card
async function onCheckedOut(updated) {
  checkingOut.value = false
  item.value = updated
  tab.value = 'details'
  ui.toast('Checked out')
  await nextTick()
  loan.value?.focus()
}
function onCheckout(updated) {
  if (!editing.value) { item.value = updated; return }
  // The edit form is open: show the new checkout state, and keep what was typed.
  for (const key of ['checkedOut', 'checkedOutTo', 'checkedOutAt', 'checkoutDue', 'overdue', 'dueSoon', 'checkoutHistory']) {
    item.value[key] = updated[key]
  }
}
const checkIn = useCheckIn(onCheckout)


// --- How-to videos -------------------------------------------------------
// Two placements: on the ITEM ("how this thing works") and on a single
// maintenance task ("how to do this job"), so the right clip is in front of you
// when a job comes due. A video is a link or an uploaded file; the server
// decides which links may be embedded — the UI never builds an embed URL.
const newVideoUrl = ref('')
const newVideoTitle = ref('')
const videoBusy = ref(false)
const videoError = ref('')
// Which maintenance row has its add-a-video form open.
const videoFor = ref(null)

const itemVideos = computed(() =>
  (item.value?.attachments || []).filter((a) => a.type === 'video'))
// A linked video is an attachment with no file: it has its own tab, and nothing to download.
const itemFiles = computed(() =>
  (item.value?.attachments || []).filter((a) => a.document))

function videoHost(url) {
  try { return new URL(url).hostname.replace(/^www\./, '') } catch { return 'the web' }
}

async function addVideo(entryId = null) {
  const url = newVideoUrl.value.trim()
  if (!url) return
  videoBusy.value = true
  videoError.value = ''
  const path = entryId
    ? `/items/${id}/maintenance/${entryId}/videos`
    : `/items/${id}/videos`
  try {
    await api.post(path, { url, title: newVideoTitle.value.trim() })
    newVideoUrl.value = ''
    newVideoTitle.value = ''
    await loadAll()
    ui.toast('Video added')
  } catch (e) {
    // Kept next to the field rather than a toast that vanishes: the message
    // says which part of the link is wrong.
    videoError.value = e.message || 'Cannot add the video.'
  } finally {
    videoBusy.value = false
  }
}

async function uploadVideo(ev, entryId = null) {
  const file = ev.target.files?.[0]
  if (!file) return
  videoBusy.value = true
  videoError.value = ''
  const form = new FormData()
  form.append('file', file)
  if (newVideoTitle.value.trim()) form.append('title', newVideoTitle.value.trim())
  const path = entryId
    ? `/items/${id}/maintenance/${entryId}/videos`
    : `/items/${id}/videos`
  try {
    await api.upload(path, form)
    newVideoTitle.value = ''
    await loadAll()
    ui.toast('Video uploaded')
  } catch (e) {
    videoError.value = e.message || 'Cannot upload the video.'
  } finally {
    videoBusy.value = false
    ev.target.value = ''
  }
}

const streamPath = (v) => v.streamUrl.replace('/api/v1', '')
// With sign-in on, a new tab cannot load an uploaded video: play it below the task.
const playing = ref(null)
function playHere(event, v) {
  if (v.url || !getToken()) return
  event.preventDefault()
  playing.value = playing.value === v.id ? null : v.id
}

async function removeVideo(v) {
  if (!(await confirm({ title: `Remove “${v.title || 'this video'}”?`, body: 'The item and its history do not change.', confirmLabel: 'Remove video', danger: true }))) return
  try {
    await api.del(`/videos/${v.id}`)
    await loadAll()
    ui.toast('Video removed')
  } catch (e) {
    ui.error(e.message || 'Cannot remove the video.')
  }
}

async function uploadFile(file) {
  if (!file) return
  const form = new FormData()
  form.append('file', file)
  form.append('type', file.type.startsWith('image') ? 'photo' : 'attachment')
  form.append('name', file.name)
  try {
    item.value = await api.upload(`/items/${id}/attachments`, form)
    ui.toast('File uploaded')
  } catch (e) {
    // Previously unhandled: an oversized or rejected upload threw into a void
    // and the user saw nothing happen at all.
    ui.error(e.message || 'Cannot upload the file.')
  }
}
function upload(e) { uploadFile(e.target.files[0]) }
function onCapture(file) { showCapture.value = false; uploadFile(file) }

const FILE_KINDS = { photo: 'Photo', receipt: 'Receipt', manual: 'Manual', warranty: 'Warranty', attachment: 'Other file' }
// Kinds that the app does not offer, but that a file can have.
const OTHER_KINDS = { wifi: 'Wi-Fi details' }
const isImage = (a) => a.type === 'photo' || /\.(jpe?g|png|gif|webp|avif|bmp)$/i.test(a.document.title || '')
// A file that is not an image cannot be a photo. The kind that a file has is always in the list.
const kindsFor = (a) => Object.entries({ [a.type]: OTHER_KINDS[a.type] || a.type, ...FILE_KINDS })
  .filter(([kind]) => kind !== 'photo' || isImage(a))
async function setKind(a, box) {
  try {
    item.value = await api.put(`/items/${id}/attachments/${a.id}`, { type: box.value })
    ui.toast(`Changed to ${FILE_KINDS[box.value] || box.value}`)
  } catch (e) {
    box.value = a.type
    ui.error(e.message || 'Cannot change the type of this file.')
  }
}
async function makeMain(a) {
  try {
    item.value = await api.put(`/items/${id}/attachments/${a.id}`, { primary: true })
    ui.toast('Main photo changed')
  } catch (e) {
    ui.error(e.message || 'Cannot change the main photo.')
  }
}

async function loadMaint() {
  try { maint.value = await api.get(`/items/${id}/maintenance`) } catch { /* the next refresh shows it */ }
}
async function addMaint() {
  if (!newMaint.value.name) return
  recurError.value = repeatError(newMaint.value.recurMonths, recurInput.value)
  if (recurError.value) { recurInput.value?.focus(); return }
  await api.post(`/items/${id}/maintenance`, newMaint.value)
  newMaint.value = { name: '', cost: 0, scheduledDate: '', completedDate: '', recurMonths: null }
  maint.value = await api.get(`/items/${id}/maintenance`)
  ui.toast('Maintenance added')
}

// ── History: the item's event log ───────────────────────────────────────────
// The log can hold 200 entries and most visits never open it, so it is fetched
// when the tab opens rather than with the page. The API sends it newest-first.
const events = ref([])
const eventsError = ref('')
const eventsLoading = ref(false)
let eventsReq = 0
async function loadEvents() {
  const req = ++eventsReq // a slower older fetch must not overwrite a newer one
  eventsLoading.value = true
  eventsError.value = ''
  try {
    const list = await api.get(`/items/${id}/events`)
    if (req === eventsReq) events.value = list
  } catch (e) {
    if (req === eventsReq) eventsError.value = e.message || 'Cannot load the history.'
  } finally {
    if (req === eventsReq) eventsLoading.value = false
  }
}
watch(tab, (t) => { if (t === 'history') loadEvents() })

// The fields as the edit form on this page names them, so the log reads like
// the form. The backend logs the field key; a kind from the future falls back
// to its plain-language token.
const EVENT_FIELDS = {
  name: 'Name', description: 'Description', notes: 'Notes',
  serialNumber: 'Serial #', modelNumber: 'Model #', manufacturer: 'Manufacturer',
  barcode: 'Barcode', purchaseFrom: 'Purchased from', soldTo: 'Sold to',
  soldNotes: 'Sold notes', warrantyDetails: 'Warranty details',
  quantity: 'Quantity', purchasePrice: 'Price', soldPrice: 'Sold price',
  minQuantity: 'Restock at', targetQuantity: 'Restock to',
  insured: 'Insured', archived: 'Archived', hidden: 'Hidden',
  syncChildLocations: 'Child locations', lifetimeWarranty: 'Lifetime warranty',
  purchaseDate: 'Purchase date', soldDate: 'Sold date',
  warrantyExpires: 'Warranty ends', expiresOn: 'Expiry',
  locationId: 'Location', binId: 'Bin', parentId: 'Parent', labelIds: 'Labels',
}
const EVENT_ICONS = {
  edit: '✏️', purchase: '🛒', restock: '📦', checkout: '📤',
  checkin: '📥', stocktake: '🧾', merge: '🔀',
}
// The log holds values as the write recorded them: flags as 'True'/'False',
// dates as YYYY-MM-DD, quantities as numbers. A flag reads Yes/No here.
const eventValue = (v) => (v == null || v === '' ? null : v === 'True' ? 'Yes' : v === 'False' ? 'No' : v)

function eventText(e) {
  if (e.kind === 'checkout') {
    if (e.oldValue && e.newValue) return `Checked out from ${e.oldValue} to ${e.newValue}`
    if (e.newValue) return `Checked out to ${e.newValue}`
    if (e.oldValue) return 'Holder cleared'
    return 'Checked out'
  }
  if (e.kind === 'checkin') return e.oldValue ? `Checked in from ${e.oldValue}` : 'Checked in'
  if (e.kind === 'merge') return e.newValue ? `Merged in “${e.newValue}”` : 'Merged'
  const field = EVENT_FIELDS[e.field] || e.field || severityLabel(e.kind) || 'Item'
  const old = eventValue(e.oldValue)
  const now = eventValue(e.newValue)
  let text
  if (old != null && now != null) text = `${field} ${old} -> ${now}`
  else if (now != null) text = `${field} set to ${now}`
  else if (old != null) text = `${field} cleared`
  else text = `${field} changed`
  const why = { purchase: 'bought', restock: 'restocked', stocktake: 'stocktake' }[e.kind]
  return why ? `${text} (${why})` : text
}
const eventBy = (e) =>
  [e.actor && 'by ' + e.actor, dateTime(e.createdAt)].filter(Boolean).join(' · ')
</script>

<template>
  <div v-if="loading" class="card"><div class="skeleton" style="height:300px"></div></div>
  <template v-else-if="notFound">
    <ErrorState message="This item was deleted or never existed." @retry="reload" />
    <div style="margin-top:12px"><router-link to="/items">Go to items</router-link></div>
  </template>
  <ErrorState v-else-if="error" :message="error" @retry="reload" />
  <div v-else-if="item">
    <div class="breadcrumb" style="margin-bottom:10px">
      <router-link to="/items">Items</router-link>
      <template v-for="p in crumbs" :key="p.id">
        <span class="sep">/</span>
        <router-link v-if="p.type === 'location'" :to="'/locations/' + p.id">{{ p.name }}</router-link>
        <span v-else>{{ p.name }}</span>
      </template>
    </div>

    <div class="page-head detail-head">
      <h1>{{ item.name }}</h1>
      <span v-if="assetIdText(item.assetId)" class="badge" title="Asset ID"><span class="sr-only">Asset ID </span>{{ item.assetId }}</span>
      <span v-if="item.archived" class="badge warn">Archived</span>
      <span v-if="item.hidden" class="badge">🔒 Hidden</span>
      <span v-if="item.checkedOut" class="badge danger">📤 Checked out</span>
      <span v-if="item.checkedOut && item.overdue" class="badge danger">Overdue</span>
      <span v-if="!item.checkedOut && !item.archived" class="badge ok">✅ Here</span>
      <span v-if="expiry && !editing" class="badge" :class="expiry.tone">{{ expiry.text }}</span>
      <div class="grow"></div>
      <template v-if="editing">
        <button class="secondary" @click="cancelEdit">Cancel</button>
        <button ref="saveButton" type="submit" form="item-edit" :disabled="saving">{{ codeHolder ? 'Save anyway' : 'Save' }}</button>
      </template>
      <div v-else class="head-actions">
        <button ref="editButton" @click="startEdit">Edit</button>
        <button v-if="!item.checkedOut && !item.archived" class="secondary" :disabled="acting" @click="checkingOut = true">Check out</button>
        <HeadMenu>
          <button class="secondary" :disabled="describing" @click="describe"
            title="Find this item online and save a description for search">
            {{ describing ? 'Searching…' : '✨ Describe' }}</button>
          <button v-if="!item.archived" class="secondary" :disabled="acting" @click="setArchived(true, 'Item archived')">Archive</button>
          <button v-if="item.hidden" class="secondary" :disabled="acting" @click="setHidden(false, 'Removed from the vault')">Remove from the vault</button>
          <button v-else class="secondary" :disabled="acting" @click="hide">Hide in vault</button>
          <button class="danger secondary" @click="remove">Delete</button>
        </HeadMenu>
      </div>
    </div>

    <div v-if="item.archived && !editing" class="card notice">
      <p><strong>This item is archived.</strong> It is not in your lists, but its history stays.</p>
      <button ref="restoreButton" :disabled="acting" @click="setArchived(false, 'Item restored')">Restore</button>
    </div>
    <div v-else-if="expiry?.tone === 'danger' && !editing" class="card notice">
      <p><strong>This item expired on {{ shortDate(item.expiresOn) }}.</strong>
        If you no longer have it, archive it. Its history stays.</p>
      <button class="secondary" :disabled="acting" @click="setArchived(true, 'Item archived')">Archive this item</button>
    </div>

    <div v-if="described" class="card" style="margin-bottom:12px">
      <p style="margin:0 0 4px">{{ described.description }}</p>
      <p v-if="described.sources.length" class="muted" style="font-size:0.8rem;margin:0">
        Sources: <a v-for="(s,i) in described.sources" :key="s" :href="s" target="_blank"
          rel="noopener noreferrer" style="margin-right:8px">[{{ i+1 }}]</a></p>
    </div>

    <TabBar>
      <button class="tab" :class="tab==='details'&&'active'" @click="tab='details'">Details</button>
      <button class="tab" :class="tab==='attachments'&&'active'" @click="tab='attachments'">
        Attachments <span class="badge" style="margin-left:4px">{{ itemFiles.length }}</span></button>
      <button class="tab" :class="tab==='maintenance'&&'active'" @click="tab='maintenance'">
        Maintenance <span class="badge" style="margin-left:4px">{{ maint.entries.length }}</span></button>
      <button class="tab" :class="tab==='videos'&&'active'" @click="tab='videos'">
        Videos <span class="badge" style="margin-left:4px">{{ itemVideos.length }}</span></button>
      <button class="tab" :class="tab==='history'&&'active'" @click="tab='history'">History</button>
      <button class="tab" :class="tab==='qr'&&'active'" @click="tab='qr'">QR codes</button>
    </TabBar>

    <!-- DETAILS -->
    <div v-show="tab==='details'">
      <ItemCheckout v-if="item.checkedOut" ref="loan" :item="item" :check-in="checkIn" @updated="onCheckout" />

      <div class="item-cols">
        <div class="card fill">
          <template v-if="!editing">
            <p v-if="item.description">{{ item.description }}</p>
            <dl class="kv">
              <!-- Linked: "where is it" is the question this app exists to
                   answer, and the answer was a dead end you had to re-navigate
                   to by hand. Matches the breadcrumb's existing link style. -->
              <template v-if="split">
                <dt>Places</dt>
                <dd><div v-for="h in split" :key="h.id">
                  <router-link v-if="h.bin" :to="'/bins/' + h.bin.id">{{ h.bin.name }}</router-link>{{ h.bin && h.location ? ' · ' : '' }}<router-link v-if="h.location" :to="'/locations/' + h.location.id">{{ h.location.name }}</router-link>{{ h.bin || h.location ? '' : 'No bin or location' }}: {{ h.quantity }}
                </div></dd>
              </template>
              <template v-else>
              <dt>Location</dt>
              <dd><router-link v-if="item.location" :to="'/locations/' + item.location.id">{{ item.location.name }}</router-link>
                  <template v-else>—</template></dd>
              <dt>Bin</dt>
              <dd><router-link v-if="item.bin" :to="'/bins/' + item.bin.id">{{ item.bin.name }}</router-link>
                  <template v-else>—</template></dd>
              </template>
              <dt>Quantity</dt><dd>{{ item.quantity }} ·
                <button type="button" class="linklike" @click="goToPlacements">
                  {{ item.placementCount > 1 ? `in ${item.placementCount} places` : 'move or add' }}</button></dd>
              <dt>Restock</dt><dd>{{ restock }}</dd>
              <dt>Manufacturer</dt><dd>{{ item.manufacturer || '—' }}</dd>
              <dt>Model #</dt><dd>{{ item.modelNumber || '—' }}</dd>
              <dt>Serial #</dt><dd>{{ item.serialNumber || '—' }}</dd>
              <dt>Barcode</dt><dd>{{ item.barcode || '—' }}</dd>
              <dt>Purchase price</dt><dd>{{ money(item.purchasePrice) }}</dd>
              <dt>Purchased from</dt><dd>{{ item.purchaseFrom || '—' }}</dd>
              <dt>Purchase date</dt><dd>{{ shortDate(item.purchaseDate) }}</dd>
              <dt>Warranty ends</dt><dd>
                <span v-if="item.lifetimeWarranty" class="badge ok">Lifetime</span>
                <span v-else>{{ shortDate(item.warrantyExpires) }}</span></dd>
              <dt>Item expires</dt><dd>{{ shortDate(item.expiresOn) }}</dd>
              <dt>Insured</dt><dd>{{ item.insured ? 'Yes' : 'No' }}</dd>
            </dl>
            <div v-if="item.labels.length" style="margin-top:14px">
              <span v-for="l in item.labels" :key="l.id" class="chip"
                :style="l.color ? { background: l.color+'22', color: l.color } : {}">{{ l.name }}</span>
            </div>
            <div v-if="item.notes" class="divider"></div>
            <p v-if="item.notes" class="muted" style="white-space:pre-wrap">{{ item.notes }}</p>

            <!-- Placements: this item's quantity across bins/locations -->
            <div class="divider"></div>
            <ItemPlacements :item="item" :bins="bins" :locations="locations" @changed="loadAll" />
          </template>

          <!-- EDIT FORM -->
          <form v-else id="item-edit" novalidate @submit.prevent="save">
            <Field label="Name" :error="nameError"><input ref="nameInput" v-model="item.name" aria-required="true"
                   :aria-invalid="nameError ? 'true' : undefined" @input="nameError = ''" /></Field>
            <label class="field"><span>Description</span><textarea v-model="item.description" rows="2"></textarea></label>
            <div class="row form-row">
              <label class="field fill"><span>Quantity</span><input type="number" v-model.number="item.quantity" /></label>
              <label class="field fill" title="If the quantity is at or below this number, the item shows on the Restock page. Leave this blank for no reminder.">
                <span>Restock at</span>
                <input type="number" min="0" v-model.number="item.minQuantity" placeholder="—" /></label>
              <label class="field fill" title="The Restock page tells you to buy enough to reach this number.">
                <span>Restock to</span>
                <input type="number" min="0" v-model.number="item.targetQuantity" placeholder="—" /></label>
              <label class="field fill"><span>Bin</span>
                <select v-model="binId" @change="onBinChange"><option value="">None</option>
                  <option v-for="b in bins" :key="b.id" :value="b.id">{{ binLabel(b) }}</option></select></label>
              <label class="field fill">
                <span>Location{{ binId ? ' (from bin)' : '' }}</span>
                <select v-model="locationId" :disabled="!!binId">
                  <option value="">None</option>
                  <option v-for="l in locationOptions(locations)" :key="l.id" :value="l.id">{{ l.path }}</option></select></label>
            </div>
            <label class="field"><span>Labels</span>
              <select multiple v-model="selectedLabels" size="4">
                <option v-for="l in allLabels" :key="l.id" :value="l.id">{{ l.name }}</option></select></label>
            <div class="row form-row">
              <label class="field fill"><span>Manufacturer</span><input v-model="item.manufacturer" /></label>
              <label class="field fill"><span>Model #</span><input v-model="item.modelNumber" /></label>
              <label class="field fill"><span>Serial #</span><input v-model="item.serialNumber" /></label>
            </div>
            <div class="row form-row">
              <label class="field fill"><span>Barcode</span>
                <input ref="barcodeInput" @keydown.enter="onBarcodeEnter" v-model="item.barcode" maxlength="64" placeholder="UPC / EAN" /></label>
            </div>
            <div role="status">
              <p v-if="codeHolder" class="warn-note">The {{ codeHolder.kind }} “{{ codeHolder.name }}” already has this
                barcode. A scan can open it, and not this item. Enter a different barcode, or select Save anyway.</p>
            </div>
            <div class="row form-row">
              <label class="field fill"><span>Purchased from</span><input v-model="item.purchaseFrom" /></label>
              <label class="field fill"><span>Price</span><input type="number" step="0.01" v-model="item.purchasePrice" /></label>
              <label class="field fill"><span>Purchase date</span>
                <input type="date" :value="dateInput(item.purchaseDate)" @input="item.purchaseDate=$event.target.value" /></label>
            </div>
            <div class="row form-row">
              <label class="field fill"><span>Warranty ends</span>
                <input type="date" :value="dateInput(item.warrantyExpires)" @input="item.warrantyExpires=$event.target.value" /></label>
              <label class="field fill" title="The date when this item expires. Clear it if there is no date."><span>Item expires</span>
                <input type="date" :value="dateInput(item.expiresOn)" @input="item.expiresOn=$event.target.value" /></label>
              <label class="row" style="gap:6px;margin-top:20px"><input type="checkbox" v-model="item.lifetimeWarranty" /> Lifetime</label>
              <label class="row" style="gap:6px;margin-top:20px"><input type="checkbox" v-model="item.insured" /> Insured</label>
              <label class="row" style="gap:6px;margin-top:20px"><input type="checkbox" v-model="item.archived" /> Archived</label>
            </div>
            <label class="field"><span>Notes</span><textarea v-model="item.notes" rows="3"></textarea></label>
          </form>
        </div>

        <div v-if="primaryImg || item.attachments.length" class="card item-photo">
          <div class="thumb" style="border-radius:10px;aspect-ratio:1;background:var(--surface-2);display:grid;place-items:center;overflow:hidden">
            <FileImage v-if="primaryImg" :path="primaryImg" :alt="item.name" style="width:100%;height:100%;object-fit:cover"><span style="font-size:48px">📦</span></FileImage>
            <span v-else style="font-size:48px">📦</span>
          </div>
        </div>
      </div>
      <CheckoutHistory v-if="item.checkoutHistory?.length && !editing" :entries="item.checkoutHistory" />
    </div>

    <!-- ATTACHMENTS -->
    <div v-show="tab==='attachments'" class="card">
      <div v-if="itemFiles.length" class="card-grid">
        <div v-for="a in itemFiles" :key="a.id" class="item-card" style="cursor:default">
          <div class="thumb">
            <FileImage v-if="isImage(a)" :path="'/documents/'+a.document.id" :alt="a.document.title || 'Attachment photo'"><span>📄</span></FileImage>
            <span v-else>📄</span>
          </div>
          <div class="body">
            <div class="title" style="font-size:0.9rem">{{ a.document.title }}</div>
            <div class="sub">
              <template v-if="a.type === 'video'">Video</template>
              <select v-else class="file-kind" :value="a.type" :aria-label="`Type of ${a.document.title}`"
                      @change="setKind(a, $event.target)">
                <option v-for="[kind, name] in kindsFor(a)" :key="kind" :value="kind">{{ name }}</option>
              </select>
              <span v-if="a.primary" class="badge ok">Main photo</span></div>
            <FileLink :path="'/documents/'+a.document.id" :name="a.document.title" class="sub" />
            <button v-if="a.type === 'photo' && !a.primary" type="button" class="secondary sm"
                    @click="makeMain(a)">Make main photo</button>
          </div>
        </div>
      </div>
      <p v-else class="muted">No attachments yet.</p>
      <div class="divider"></div>
      <div class="row" style="gap:8px;align-items:center;flex-wrap:wrap">
        <input type="file" @change="upload" aria-label="Upload a photo or file" />
        <button type="button" class="secondary sm" @click="showCapture = true">📷 Take photo</button>
      </div>
    </div>
    <PhotoCapture v-if="showCapture" @captured="onCapture" @close="showCapture = false" />

    <!-- MAINTENANCE -->
    <div v-show="tab==='maintenance'" class="card">
      <div class="row wrap" style="margin-bottom:12px">
        <h2 style="margin:0;flex:1">Log</h2>
        <span class="badge">Spent (completed): {{ money(maint.costTotal) }}</span>
        <span v-if="plannedCost" class="badge">Planned: {{ money(plannedCost) }}</span>
      </div>
      <div v-if="maint.entries.length" class="table-scroll" role="region" aria-label="Maintenance log" tabindex="0">
      <table>
        <thead><tr><th>Name</th><th>Scheduled</th><th>Completed</th><th>Cost</th></tr></thead>
        <tbody><tr v-for="m in maint.entries" :key="m.id">
          <td>{{ m.name }}
            <span v-if="m.recurMonths" class="badge" :title="`Repeats every ${m.recurMonths} months`">↻ {{ m.recurMonths }}mo</span>
            <div class="muted" style="font-size:0.8rem">{{ m.description }}</div>
            <div v-if="m.videos && m.videos.length" class="task-videos">
              <a v-for="v in m.videos" :key="v.id"
                 :href="v.url || apiUrl(streamPath(v))" @click="playHere($event, v)"
                 target="_blank" rel="noopener noreferrer" class="badge">▶ {{ v.title }}</a>
              <template v-for="v in m.videos" :key="v.id">
                <FileVideo v-if="playing === v.id" :path="streamPath(v)" :name="v.document.title" autoplay />
              </template>
            </div>
            <div class="row" style="gap:8px">
            <button v-if="!m.completedDate && !jobsClosed" class="secondary sm mt-6" :aria-label="`Mark ${m.name} done`"
                    @click="doneFor = m">Mark done</button>
            <button class="secondary sm mt-6"
                    @click="videoFor = (videoFor === m.id ? null : m.id)">
              {{ videoFor === m.id ? 'Cancel' : '+ Video' }}</button>
            </div>
            <div v-if="videoFor === m.id" class="row wrap" style="gap:6px;margin-top:6px">
              <input aria-label="Video URL" v-model="newVideoUrl" placeholder="https://youtu.be/…" style="min-width:160px" />
              <button :disabled="videoBusy" @click="addVideo(m.id); videoFor = null">Add</button>
              <label class="secondary btnlike sm">Upload
                <input type="file" accept="video/*" hidden :disabled="videoBusy"
                       @change="uploadVideo($event, m.id); videoFor = null" /></label>
            </div>
          </td>
          <td>{{ shortDate(m.scheduledDate) }}</td>
          <td>{{ shortDate(m.completedDate) }}</td>
          <td>{{ money(m.cost) }}</td>
        </tr></tbody>
      </table>
      </div>
      <p v-else class="muted">No maintenance yet.</p>
      <div class="divider"></div>
      <div class="row wrap" style="align-items:flex-end;gap:10px">
        <label class="field fill" style="margin:0;min-width:160px"><span>Task</span><input v-model="newMaint.name" placeholder="e.g. Oil change" /></label>
        <label class="field" style="margin:0;width:110px"><span>Cost</span><input type="number" step="0.01" v-model="newMaint.cost" /></label>
        <label class="field m-0"><span>Scheduled</span><input type="date" v-model="newMaint.scheduledDate" /></label>
        <label class="field m-0"><span>Completed</span><input type="date" v-model="newMaint.completedDate" /></label>
        <label class="field m-0" style="width:130px"><span>Repeat every N months</span><input ref="recurInput" type="number" min="1" step="1" v-model.number="newMaint.recurMonths" placeholder="—"
          :aria-invalid="recurError ? 'true' : undefined" aria-describedby="repeat-error" /></label>
        <button :disabled="!newMaint.name" @click="addMaint">Add</button>
      </div>
      <p v-if="recurError" id="repeat-error" class="field-error" role="alert">Repeat: {{ recurError }}</p>
    </div>

    <!-- VIDEOS -->
    <div v-show="tab==='videos'" class="card">
      <h2 style="margin:0 0 4px">How it works</h2>
      <p class="muted" style="margin:0 0 12px;font-size:0.85rem">
        Add videos about this item here. If a video is about one task, for example how to
        change a filter, add it to that task in Maintenance.
      </p>

      <div v-if="itemVideos.length" class="video-list">
        <div v-for="v in itemVideos" :key="v.id" class="video">
          <FileVideo v-if="v.streamUrl" :path="streamPath(v)" :name="v.document.title" />
          <iframe v-else-if="v.embedUrl" :src="v.embedUrl" loading="lazy"
                  allowfullscreen referrerpolicy="no-referrer" title="How-to video"></iframe>
          <a v-else :href="v.url" target="_blank" rel="noopener noreferrer" class="video-link">
            ▶ Watch on {{ videoHost(v.url) }} ↗</a>
          <div class="video-foot">
            <span class="fill">{{ v.title }}</span>
            <button class="secondary sm" @click="removeVideo(v)">Remove</button>
          </div>
        </div>
      </div>

      <p v-else class="muted" style="margin:0 0 12px">
        No videos yet. Paste a link or upload a video that shows how the item works.
      </p>

      <div class="row wrap" style="align-items:flex-end;gap:10px">
        <label class="field fill" style="margin:0;min-width:180px"><span>Video link</span>
          <input v-model="newVideoUrl" placeholder="https://youtu.be/…" @keyup.enter="addVideo()" /></label>
        <label class="field" style="margin:0;width:170px"><span>Title (optional)</span>
          <input v-model="newVideoTitle" placeholder="e.g. How to set it up" /></label>
        <button :disabled="videoBusy" @click="addVideo()">
          {{ videoBusy ? 'Adding…' : 'Add link' }}</button>
        <label class="secondary btnlike">
          {{ videoBusy ? 'Uploading…' : 'Upload a file' }}
          <input type="file" accept="video/*" hidden :disabled="videoBusy" @change="uploadVideo($event)" />
        </label>
      </div>
      <p v-if="videoError" class="err" style="margin:8px 0 0">{{ videoError }}</p>
    </div>

    <!-- HISTORY -->
    <div v-show="tab==='history'" class="card">
      <p class="muted" style="margin:0 0 12px;font-size:0.85rem">
        What has happened to this item, newest first. HomeHoard keeps the newest 200 entries.
      </p>
      <p v-if="eventsError" class="err" role="alert" style="margin:0">{{ eventsError }}</p>
      <p v-else-if="eventsLoading" class="muted" style="margin:0">Loading…</p>
      <ul v-else-if="events.length" class="event-list">
        <li v-for="e in events" :key="e.id">
          <span aria-hidden="true">{{ EVENT_ICONS[e.kind] || '•' }}</span>
          <span class="what"><strong>{{ eventText(e) }}</strong></span>
          <span class="muted txt-sm">{{ eventBy(e) }}</span>
        </li>
      </ul>
      <p v-else class="muted" style="margin:0">
        Nothing has happened to this item yet. Edits, purchases, checkouts and
        check-ins, stocktakes and merges will show up here.
      </p>
    </div>

    <!-- QR -->
    <!-- v-if so the panel's scan field can autofocus on open (see BinDetail). -->
    <div v-if="tab==='qr'">
      <QrPanel kind="item" :target-id="item.id" :barcode="item.barcode" />
    </div>
  </div>

  <CheckoutSheet v-if="checkingOut" :item="item" @close="checkingOut = false" @done="onCheckedOut" />
  <VaultPassphraseModal v-if="asking" mode="set" @close="answer(false)" @done="answer(true)" />
  <MaintenanceDone v-if="doneFor" :job="doneFor" @close="doneFor = null" @changed="loadMaint" />
</template>

<style scoped>
/* The photo stands beside the details, and above them on a phone. */
.item-cols { display: flex; gap: 16px; align-items: stretch; }
.item-cols > .fill { flex: 1; min-width: 0; }
.item-cols > .card { margin: 0; }
.item-photo { width: 280px; flex-shrink: 0; }
@media (max-width: 720px) {
  .item-cols { flex-direction: column-reverse; }
  .item-photo { width: 100%; }
  .item-photo > .thumb { max-width: 240px; margin: 0 auto; }
}
.notice { display: flex; flex-wrap: wrap; align-items: center; gap: 10px 16px; padding: 14px 16px;
  margin-bottom: 16px; border-color: var(--warning); }
.notice p { flex: 1 1 220px; margin: 0; }
/* The history log: one line per event, like the checkout history card. */
.event-list { list-style: none; margin: 0; padding: 0; }
.event-list li { display: flex; gap: 10px; align-items: baseline; padding: 8px 0;
  border-bottom: 1px solid var(--border); }
.event-list li:last-child { border-bottom: 0; }
.event-list .what { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.file-kind { width: auto; max-width: 100%; margin: 2px 0; }
@media (pointer: coarse) { .file-kind { min-height: 44px; } }
button.linklike { display: inline; padding: 0; border: 0; background: none; color: var(--accent); font-weight: 500; }
button.linklike:hover { background: none; text-decoration: underline; }
@media (pointer: coarse) { button.linklike { min-height: 44px; padding: 0 8px; margin: -11px 0; } }
</style>
