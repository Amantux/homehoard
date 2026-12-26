<script setup>
import { ref, computed, watch, onMounted, onUnmounted, nextTick } from 'vue'
import { useRouter } from 'vue-router'
import { api, ApiError } from '../api'
import { useCodeCheck } from '../composables/useCodeCheck'
import { findDuplicates } from '../composables/useDuplicateCheck'
import { useUI } from '../stores/ui'
import Combobox from './Combobox.vue'
import PhotoCapture from './PhotoCapture.vue'
import { indexById, pathString } from '../locationTree'
import { itemCount } from '../utils/tellApart'
import { parseQuickAdd } from '../quickParse'
import { repeatError } from '../utils/repeat'
import { binTwin, twinText } from '../utils/binTwin'
import BaseModal from './BaseModal.vue'
import Field from './Field.vue'

const props = defineProps({ initialKind: { type: String, default: 'item' } })
const emit = defineEmits(['close', 'created'])
const router = useRouter()
const ui = useUI()

const kind = ref(props.initialKind)
const smart = ref('')
const name = ref('')
const fieldErrors = ref({})
const description = ref('')
const quantity = ref(1)
// The persona run's biggest measured friction: stocking 8 consumables cost 8
// open-the-item detours (3.2 requests/item vs 1.4) because Min/Target only
// existed on the item page. A toggle keeps the fast path uncluttered.
const trackConsumable = ref(false)
const allLabels = ref([])
const pickedLabels = ref([])
const minQuantity = ref(null)
const targetQuantity = ref(null)
const expiresOn = ref('') // ISO date from the date input; '' = no expiry
const locationId = ref('')
const binId = ref('')
// Text in the Bin / Location pickers that is not a selection yet. Kept here so
// it survives a change of kind; submit() stops until it is resolved.
const locationText = ref('')
const binText = ref('')
const locationBox = ref(null)
const binBox = ref(null)
const creatingPlace = ref(false)
const carriedPlace = ref(false) // the place is the last item's (Save & add another)
const code = ref('')
const locations = ref([])
const bins = ref([])
const busy = ref(false)
const sessionCount = ref(0)
const nameInput = ref(null)
const suggestions = ref([])
const parsedPlace = ref('') // free text from NL that didn't match anything yet
const parsedPlaceBox = ref(null)
const quickInput = ref(null)
const codeInput = ref(null)
const createButton = ref(null)
const fileInput = ref(null)
const photo = ref(null)     // captured/selected photo File — items & bins only
const photoPreview = ref('')
const showCapture = ref(false)

// With no camera API (plain http, old browser) the camera sheet could only show
// a file button. Go to the phone's own picker instead: it offers the camera too.
function addPhoto() {
  if (navigator.mediaDevices?.getUserMedia) showCapture.value = true
  else fileInput.value?.click()
}
function onFile(e) {
  const f = e.target.files?.[0]
  e.target.value = '' // the same file again must fire `change` again
  if (f) onCaptured(f)
}
function onCaptured(file) {
  photo.value = file
  if (photoPreview.value) URL.revokeObjectURL(photoPreview.value)
  photoPreview.value = URL.createObjectURL(file)
  showCapture.value = false
}
function removePhoto() {
  photo.value = null
  if (photoPreview.value) { URL.revokeObjectURL(photoPreview.value); photoPreview.value = '' }
}

async function loadPlaces() {
  const [locs, bs, labs] = await Promise.all([
    api.get('/locations'), api.get('/bins'), api.get('/labels')])
  locations.value = locs
  bins.value = bs
  allLabels.value = labs
}
onMounted(() => loadPlaces().catch((e) => ui.error(e.message)))
watch(() => props.initialKind, (k) => (kind.value = k))
watch(kind, () => (fieldErrors.value = {}))  // an item's field error isn't a bin's

// An item placed in a bin inherits that bin's location, so mirror it in the UI.
watch(binId, (id) => {
  if (id) locationText.value = '' // the bin replaces it, and its field is gone
  const b = bins.value.find((x) => x.id === id)
  if (b && b.location) locationId.value = b.location.id
})

const byId = computed(() => indexById(locations.value))
const locationOptions = computed(() =>
  locations.value
    .map((l) => ({ id: l.id, label: pathString(l, byId.value), name: l.name, detail: itemCount(l.itemCount), createdAt: l.createdAt }))
    .sort((a, b) => a.label.localeCompare(b.label)),
)
const binOptions = computed(() =>
  bins.value.map((b) => ({
    id: b.id, label: b.name, sublabel: b.location?.name || '', detail: itemCount(b.itemCount), createdAt: b.createdAt })),
)

// --- Create bins/locations on the fly from the comboboxes ------------------
function pickLabel(e) {
  const lid = e.target.value
  e.target.value = ''
  if (lid && !pickedLabels.value.includes(lid)) pickedLabels.value.push(lid)
}
function pickedName(lid) { return allLabels.value.find((l) => l.id === lid)?.name || '' }

// One at a time: a second tap must not make a second place. A failure leaves the
// typed text where it is. Returns whether the place was created.
async function createPlace(run) {
  if (creatingPlace.value) return false
  creatingPlace.value = true
  try {
    await run()
    return true
  } catch (e) {
    ui.error(e.message)
    return false
  } finally {
    creatingPlace.value = false
  }
}
function createLocation(newName) {
  return createPlace(async () => {
    const loc = await api.post('/locations', { name: newName })
    await loadPlaces()
    binId.value = ''
    locationId.value = loc.id
  })
}
function createBin(newName) {
  // A new bin lives in the currently-chosen location (if any).
  if (locationBox.value && !locationBox.value.resolve()) return
  return createPlace(async () => {
    const b = await api.post('/bins', { name: newName, locationId: locationId.value || null })
    await loadPlaces()
    binId.value = b.id
  })
}

// --- Natural-language quick add -------------------------------------------
function applySmart() {
  const parsed = parseQuickAdd(smart.value)
  name.value = parsed.name
  quantity.value = parsed.quantity || 1
  parsedPlace.value = ''
  if (!parsed.placeText) return
  const term = parsed.placeText.toLowerCase()
  // A place with this exact name comes before one that only contains it.
  const named = (p) => p.name.toLowerCase() === term
  const partBin = (b) => b.name.toLowerCase().includes(term)
  const partLoc = (l) => pathString(l, byId.value).toLowerCase().includes(term)
  let loc = locations.value.find(named)
  const bin = bins.value.find(named) || (!loc && bins.value.find(partBin))
  if (bin) { binId.value = bin.id; return }
  loc ||= locations.value.find(partLoc)
  if (loc) { binId.value = ''; locationId.value = loc.id; return }
  parsedPlace.value = parsed.placeText // no match → offer to create it
}
// Only the person knows if "the kitchen drawer" is a room, a shelf or a box.
async function createParsedPlace(create) {
  if (await create(parsedPlace.value)) skipPlace()
}
function skipPlace() {
  parsedPlace.value = ''
  quickInput.value?.focus() // the pressed button goes away; Enter here saves
}

// --- Suggested placement (where similar items already live) ----------------
let suggestTimer
watch([name, kind], () => {
  clearTimeout(suggestTimer)
  suggestions.value = []
  if (kind.value !== 'item' || !name.value.trim()) return
  suggestTimer = setTimeout(async () => {
    try {
      const res = await api.get(
        '/items/suggest-placement?limit=3&name=' + encodeURIComponent(name.value.trim()),
      )
      suggestions.value = res.suggestions || []
    } catch (e) { /* non-critical */ }
  }, 300)
})
onUnmounted(() => clearTimeout(suggestTimer))
function applySuggestion(s, event) {
  if (s.type === 'bin') binId.value = s.id
  else { binId.value = ''; locationId.value = s.id }
  binBox.value?.focus(event) // the suggestions go away
}
const chosenPlaceId = computed(() => binId.value || locationId.value)
watch(chosenPlaceId, () => (carriedPlace.value = false))
function clearPlace(event) {
  binId.value = ''
  locationId.value = ''
  binBox.value?.focus(event)
}

// --- Maintenance task: the one kind that belongs to an item ----------------
const taskItemId = ref('')
const taskItemText = ref('')
const taskItemBox = ref(null)
const scheduledDate = ref('')
const recurMonths = ref(null)
const recurInput = ref(null)
const itemMatches = ref([])
const taskItemOptions = computed(() => itemMatches.value.map((i) => (
  { id: i.id, label: i.name, sublabel: i.bin?.name || i.location?.name || '', detail: `ID ${i.assetId}`, createdAt: i.createdAt })))
let itemTimer
let itemSeq = 0
function searchItems(term) {
  clearTimeout(itemTimer)
  itemTimer = setTimeout(async () => {
    const seq = ++itemSeq
    const params = new URLSearchParams({ pageSize: '20' })
    if (term) params.set('q', term)
    try {
      const found = (await api.get(`/items?${params}`)).items || []
      if (seq !== itemSeq) return
      // Keep the selected item in the list, so the field can still show it.
      const picked = itemMatches.value.find((i) => i.id === taskItemId.value)
      itemMatches.value = picked && !found.some((i) => i.id === picked.id) ? [picked, ...found] : found
    } catch (e) {
      if (seq === itemSeq) ui.error(e.message)
    }
  }, 200)
}
onUnmounted(() => clearTimeout(itemTimer))

// Local calendar day, as the date input writes it.
const expiryIsPast = computed(() => {
  const d = new Date()
  const today = [d.getFullYear(), d.getMonth() + 1, d.getDate()].map((n) => String(n).padStart(2, '0')).join('-')
  return !!expiresOn.value && expiresOn.value < today
})

// Typed data that closing the sheet would lose. A selected place is not typed.
// Only the fields that this kind shows: a question about text that is not on the
// screen makes no sense.
const saved = ref(false)
const dirty = computed(() => {
  if (saved.value) return false
  const typed = [name.value, description.value]
  const k = kind.value
  if (k === 'item') typed.push(smart.value, expiresOn.value, binText.value, pickedLabels.value.join())
  if (k === 'item' || k === 'bin') typed.push(locationText.value, photo.value ? 'photo' : '')
  if (k === 'task') typed.push(taskItemText.value, scheduledDate.value)
  else if (k !== 'label') typed.push(code.value)
  return typed.some((t) => t.trim())
})

const kinds = [
  { id: 'item', label: 'Item', icon: '📦' },
  { id: 'bin', label: 'Bin', icon: '🗃️' },
  { id: 'location', label: 'Location', icon: '📍' },
  { id: 'label', label: 'Label', icon: '🏷️' },
  { id: 'task', label: 'Maintenance task', icon: '🔧' },
]
const noun = computed(() => (kind.value === 'task' ? 'maintenance task' : kind.value))


async function linkCode(kindName, targetId) {
  if (!code.value.trim()) return
  try {
    await api.post('/qr-tags', {
      kind: kindName, targetId, source: 'external',
      code: code.value.trim(), codeFormat: 'barcode',
    })
  } catch (e) {
    ui.error('HomeHoard created the record, but cannot link the code: ' + e.message)
  }
}

function resetPerItem() {
  smart.value = ''
  name.value = ''
  description.value = ''
  code.value = ''
  quantity.value = 1
  trackConsumable.value = false
  minQuantity.value = null
  targetQuantity.value = null
  expiresOn.value = ''
  scheduledDate.value = ''
  recurMonths.value = null
  pickedLabels.value = []
  suggestions.value = []
  parsedPlace.value = ''
  removePhoto()
}

// A message about a field goes when the field changes.
Object.entries({ name, quantity, minQuantity, targetQuantity, item: taskItemId })
  .forEach(([key, field]) => watch(field, () => { delete fieldErrors.value[key] }))

// Warnings that do not stop a save, but must be seen before it.
const { holder: codeHolder, stops: codeStops } = useCodeCheck(
  () => (['item', 'bin', 'location'].includes(kind.value) ? code.value : ''))
// A bin or location can only have a code that nothing else has; the server refuses it.
const codeRefused = computed(() => codeHolder.value && kind.value !== 'item')
const twin = computed(() => (kind.value === 'bin' ? binTwin(bins.value, name.value, locationId.value) : null))
const anyway = computed(() => !codeRefused.value && !!(codeHolder.value || twin.value))
const twinPlace = computed(() => locationOptions.value.find((l) => l.id === twin.value?.locationId)?.label)
// A warning, or suggestions that come in late and push the code field down, can end up
// below the pinned buttons.
const codeWarning = ref(null)
const twinWarning = ref(null)
function reveal(el) { el?.scrollIntoView?.({ block: 'nearest' }) }
watch(codeHolder, () => reveal(codeWarning.value), { flush: 'post' })
watch(twin, () => reveal(twinWarning.value), { flush: 'post' })
watch(suggestions, () => {
  if (document.activeElement === codeInput.value) reveal(codeWarning.value || codeInput.value)
}, { flush: 'post' })
// Enter must not go past a warning that has just come up. It goes to the button.
function enter() {
  if (anyway.value) createButton.value?.focus()
  else submit(true)
}

// stay = keep the modal open for the next item (bin/location stay selected).
const submitStay = ref(false) // which submit button is pending
// Why this cannot be saved yet, shown at the field; focus goes there. Typed text
// that names no place is one of these: it must never be dropped without a word.
function blocked() {
  fieldErrors.value = {}
  if (!name.value.trim()) {
    fieldErrors.value = { name: `Enter a name for the ${noun.value}.` }
    nameInput.value?.focus()
    return true
  }
  if (kind.value === 'item' && parsedPlace.value) {
    parsedPlaceBox.value?.querySelector('button')?.focus()
    return true
  }
  // Only the pickers on screen: with a bin selected, the location is the bin's.
  for (const box of [taskItemBox, binBox, locationBox]) {
    if (box.value && !box.value.resolve()) return true
  }
  if (kind.value === 'task' && !taskItemId.value) {
    fieldErrors.value = { item: 'Select the item that needs this task.' }
    taskItemBox.value?.focus()
    return true
  }
  const repeat = kind.value === 'task' && repeatError(recurMonths.value, recurInput.value)
  if (repeat) {
    fieldErrors.value = { recurMonths: repeat }
    recurInput.value?.focus()
    return true
  }
  return false
}
async function submit(stay = false) {
  const seen = !!twin.value
  if (busy.value || creatingPlace.value || blocked()) return
  if (twin.value && !seen) return // a typed location has just become the bin's place
  busy.value = true
  submitStay.value = stay
  fieldErrors.value = {}
  try {
    if (await codeStops() || codeRefused.value) {
      codeInput.value?.focus()
      await nextTick()
      reveal(codeWarning.value)
      return
    }
    let created
    let dest
    if (kind.value === 'item') {
      // The Barcode field of an item holds 64 characters. A longer code (a web address
      // in a QR code) is linked to the item instead.
      const barcode = code.value.trim()
      const codeIsBarcode = barcode.length <= 64
      created = await api.post('/items', {
        name: name.value, description: description.value,
        quantity: quantity.value === '' || quantity.value == null ? 1 : Number(quantity.value),
        labelIds: pickedLabels.value,
        minQuantity: trackConsumable.value && minQuantity.value !== '' ? Number(minQuantity.value) : null,
        targetQuantity: trackConsumable.value && targetQuantity.value !== '' ? Number(targetQuantity.value) : null,
        expiresOn: expiresOn.value || null,
        barcode: codeIsBarcode ? barcode : '',
        binId: binId.value || null,
        locationId: binId.value ? null : (locationId.value || null),
      })
      if (!codeIsBarcode) await linkCode('item', created.id)
      dest = '/items/' + created.id
    } else if (kind.value === 'bin') {
      created = await api.post('/bins', {
        name: name.value, description: description.value, locationId: locationId.value || null,
      })
      await linkCode('bin', created.id)
      dest = '/bins/' + created.id
    } else if (kind.value === 'location') {
      created = await api.post('/locations', { name: name.value, description: description.value })
      await linkCode('location', created.id)
      dest = '/locations'
    } else if (kind.value === 'task') {
      await api.post(`/items/${taskItemId.value}/maintenance`, {
        name: name.value, description: description.value, scheduledDate: scheduledDate.value || null,
        recurMonths: recurMonths.value || null,
      })
      dest = '/maintenance'
    } else {
      created = await api.post('/labels', { name: name.value, description: description.value })
      dest = '/labels'
    }
    // Attach the captured photo (items + bins support attachments). Never let a photo
    // hiccup lose the record the user just created.
    if (photo.value && created?.id && (kind.value === 'item' || kind.value === 'bin')) {
      try {
        const form = new FormData()
        form.append('file', photo.value)
        form.append('type', 'photo')
        await api.upload(`/${kind.value === 'item' ? 'items' : 'bins'}/${created.id}/attachments`, form)
      } catch (e) {
        ui.error('HomeHoard created the record, but cannot upload the photo: ' + e.message)
      }
    }
    sessionCount.value += 1
    ui.toast(`${name.value} created`)
    if (kind.value === 'item') {
      // Passive, post-create: never a gate on the common path.
      const created_name = name.value
      findDuplicates(created_name).then((dupes) => {
        if (dupes.length > 1) ui.toast(`“${created_name}” is the name of ${dupes.length} items. To merge them, open Duplicates.`, 'info')
      })
    }
    emit('created')
    if (stay) {
      // The next record can use this one, and must not repeat its name unseen.
      ({ bin: bins, location: locations, label: allLabels })[kind.value]?.value.push(created)
      resetPerItem()
      carriedPlace.value = kind.value === 'item' && !!chosenPlaceId.value
      await nextTick()
      nameInput.value?.focus()
    } else {
      saved.value = true // nothing left to lose: the navigation must not ask
      emit('close')
      await nextTick()
      router.push(dest)
    }
  } catch (e) {
    // Reference usage of ApiError.fields: field messages render inline under
    // the input; anything else (or a non-API failure) falls back to a toast.
    const fields = e instanceof ApiError ? e.fields : {}
    if (Object.keys(fields).length) {
      fieldErrors.value = fields
      nextTick(() => nameInput.value?.closest('.modal').querySelector('[aria-invalid="true"]')?.focus())
    } else ui.error(e.message)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <BaseModal :dirty="dirty" card-style="scroll-padding-bottom:84px" :discard-title="`Discard this ${noun}?`" @close="emit('close')" v-slot="{ titleId, close }">
      <div class="modal-head">
        <h2 :id="titleId">Create <span v-if="sessionCount" class="muted txt-sm added" role="status">{{ sessionCount }} added</span></h2>
        <button aria-label="Close" class="ghost icon-btn" @click="close">✕</button>
      </div>

      <div class="row wrap type-picker" style="gap:8px;margin-bottom:16px">
        <button v-for="k in kinds" :key="k.id"
                :class="kind === k.id ? '' : 'secondary'"
                class="sm" :aria-pressed="kind === k.id" @click="kind = k.id">
          {{ k.icon }} {{ k.label }}
        </button>
      </div>

      <!-- Item: natural-language quick add -->
      <template v-if="kind === 'item'">
        <label class="field"><span>Quick add <span class="muted" style="font-weight:400">— optional</span></span>
          <input ref="quickInput" v-model="smart" placeholder="e.g. 3 AA batteries in the kitchen drawer"
                 aria-label="Quick add" @input="applySmart" @keyup.enter="enter" /></label>
        <div v-if="parsedPlace" ref="parsedPlaceBox" class="place-note" role="status">
          <span>There is no place with the name “{{ parsedPlace }}”.</span>
          <button type="button" class="secondary sm" :disabled="creatingPlace" @click="createParsedPlace(createLocation)">Create location</button>
          <button type="button" class="secondary sm" :disabled="creatingPlace" @click="createParsedPlace(createBin)">Create bin</button>
          <button type="button" class="ghost sm" @click="skipPlace">Continue without it</button>
        </div>
      </template>

      <Field label="Name" :error="fieldErrors.name">
        <input aria-label="Name" ref="nameInput" v-model="name" autofocus :placeholder="kind === 'task' ? 'e.g. Change the filter' : 'e.g. Cordless Drill'"
               aria-required="true"
               :aria-invalid="fieldErrors.name ? 'true' : undefined"
               @keyup.enter="enter" /></Field>
      <div v-if="kind === 'bin'" role="status">
        <p v-if="twin" ref="twinWarning" class="warn-note twin">{{ twinText(twin, twinPlace, 'Create anyway') }}</p>
      </div>
      <label class="field"><span>Description</span>
        <textarea v-model="description" rows="2"></textarea></label>

      <Field v-if="kind === 'item'" label="Quantity" class="short" :error="fieldErrors.quantity">
        <input type="number" min="1" max="999999999" v-model.number="quantity"
               :aria-invalid="fieldErrors.quantity ? 'true' : undefined" @keyup.enter="enter" /></Field>

      <!-- Consumable tracking inline: without this, every consumable cost an
           open-the-item detour to set its threshold (measured: 3.2 req/item).
           The expiry date rides here for ANY item — it is not consumable-only,
           it just shares the row so the two date/number fields sit together. -->
      <label v-if="kind === 'item'" class="row restock-toggle">
        <input type="checkbox" v-model="trackConsumable" />
        Tell me when to restock this item
      </label>
      <div v-if="kind === 'item'" class="row wrap top" style="gap:0 10px">
        <Field v-if="trackConsumable" label="Restock at" class="short" :error="fieldErrors.minQuantity">
          <input type="number" min="0" max="999999999" v-model.number="minQuantity"
                 :aria-invalid="fieldErrors.minQuantity ? 'true' : undefined" /></Field>
        <Field v-if="trackConsumable" label="Restock to" class="short" :error="fieldErrors.targetQuantity">
          <input type="number" min="0" max="999999999" v-model.number="targetQuantity"
                 :aria-invalid="fieldErrors.targetQuantity ? 'true' : undefined" /></Field>
        <label class="field" style="max-width:170px"
               title="The date when this item expires. HomeHoard warns you in the last 30 days.">
          <span>Expires on</span>
          <input type="date" v-model="expiresOn" />
          <small v-if="expiryIsPast" class="date-note" role="status">This date is in the past.</small></label>
      </div>

      <!-- Labels ride the create; both create flows previously required the
           open-item detour to label anything. -->
      <div v-if="kind === 'item' && allLabels.length" class="row wrap" style="gap:6px;margin-bottom:14px">
        <select style="max-width:170px" aria-label="Add a label" @change="pickLabel">
          <option value="">＋ Label…</option>
          <option v-for="l in allLabels" :key="l.id" :value="l.id">🏷️ {{ l.name }}</option>
        </select>
        <span v-for="lid in pickedLabels" :key="lid" class="chip">
          {{ pickedName(lid) }}
          <button type="button" class="ghost sm" style="padding:0 4px" title="Remove label"
                  @click="pickedLabels = pickedLabels.filter((x) => x !== lid)">✕</button>
        </span>
      </div>

      <!-- Item: bin (location follows) or a bare location, both free-text -->
      <div v-if="kind === 'item'" class="row wrap top places">
        <label class="field"><span>Bin</span>
          <Combobox ref="binBox" v-model="binId" v-model:text="binText" :options="binOptions"
                    allow-create create-noun="bin" :creating="creatingPlace"
                    aria-label="Bin" placeholder="Search or create a bin…" @create="createBin" />
        </label>
        <label class="field">
          <span>Location{{ binId ? ' (from bin)' : '' }}</span>
          <Combobox v-if="!binId" ref="locationBox" v-model="locationId" v-model:text="locationText"
                    :options="locationOptions" :creating="creatingPlace"
                    allow-create create-noun="location" aria-label="Location"
                    placeholder="Search or create a location…" @create="createLocation" />
          <input v-else :value="bins.find(b => b.id === binId)?.location?.name || '—'" disabled />
        </label>
        <div v-if="carriedPlace" class="place-note" role="status">
          <span>This is the same place as the last item.</span>
          <button type="button" class="secondary sm" @click="clearPlace">Clear place</button>
        </div>
        <p v-else class="muted place-help">A location is a room or a shelf. A bin is a box or a drawer.</p>
      </div>

      <!-- Item: one-tap suggested placements -->
      <div v-if="kind === 'item' && suggestions.length && !chosenPlaceId && !binText && !locationText"
           class="suggest-row">
        <span class="muted" style="font-size:0.82rem">Suggested place:</span>
        <button v-for="s in suggestions" :key="s.type + s.id" type="button"
                class="chip suggest-chip" @click="applySuggestion(s, $event)">
          {{ s.type === 'bin' ? '🗃️' : '📍' }} {{ s.name }}
          <span class="muted" v-if="s.basis === 'similar'">· {{ s.count }} similar</span>
        </button>
      </div>

      <!-- Bin: choose its location (free-text) -->
      <label v-if="kind === 'bin'" class="field"><span>Location</span>
        <Combobox ref="locationBox" v-model="locationId" v-model:text="locationText"
                  :options="locationOptions" allow-create :creating="creatingPlace"
                  create-noun="location" aria-label="Location"
                  placeholder="Search or create a location…" @create="createLocation" />
      </label>

      <!-- Maintenance task: which item, and when -->
      <template v-if="kind === 'task'">
        <Field label="Item" :error="fieldErrors.item">
          <Combobox ref="taskItemBox" v-model="taskItemId" v-model:text="taskItemText" :options="taskItemOptions"
                    remote aria-label="Item" placeholder="Search items…" @search="searchItems" /></Field>
        <div class="row wrap top" style="gap:0 10px">
          <label class="field" style="max-width:170px"><span>Scheduled</span>
            <input type="date" v-model="scheduledDate" /></label>
          <Field label="Repeat every N months" :error="fieldErrors.recurMonths" style="max-width:170px">
            <input ref="recurInput" type="number" min="1" step="1" inputmode="numeric" v-model.number="recurMonths"
                   placeholder="Does not repeat" :aria-invalid="fieldErrors.recurMonths ? 'true' : undefined" /></Field>
        </div>
      </template>

      <!-- Barcode / QR — attach a code you can scan later -->
      <label v-if="kind !== 'label' && kind !== 'task'" class="field"><span>Barcode / QR code (optional)</span>
        <input ref="codeInput" v-model="code" placeholder="Scan or enter a code"
               @keyup.enter="enter" /></label>
      <!-- Always present, so a screen reader announces the text when it comes up. -->
      <div role="status">
        <p v-if="codeHolder" ref="codeWarning" class="warn-note">The {{ codeHolder.kind }} “{{ codeHolder.name }}” already has this code.
          <template v-if="codeRefused">Enter a different code, or clear the field.</template>
          <template v-else>A scan can open it, and not the new item. Enter a different code, or select Create anyway.</template></p>
      </div>

      <!-- Photo — items & bins support attachments; capture uploads after create -->
      <div v-if="kind === 'item' || kind === 'bin'" class="field">
        <span>Photo <span class="muted" style="font-weight:400">— optional</span></span>
        <div class="row" style="gap:10px;align-items:center">
          <button type="button" class="secondary sm" @click="addPhoto">
            📷 {{ photo ? 'Change photo' : 'Add photo' }}</button>
          <input ref="fileInput" type="file" accept="image/*" hidden @change="onFile" />
          <div v-if="photoPreview" class="photo-thumb">
            <img :src="photoPreview" alt="Photo preview" />
            <button type="button" class="ghost icon-btn sm" aria-label="Remove photo"
                    @click="removePhoto">✕</button>
          </div>
        </div>
      </div>

      <div class="create-foot">
          <button class="secondary" @click="close">{{ sessionCount ? 'Done' : 'Cancel' }}</button>
          <button class="secondary" :disabled="busy" @click="submit(true)">{{ busy && submitStay ? 'Saving…' : 'Save &amp; add another' }}</button>
          <button ref="createButton" :disabled="busy" @click="submit(false)">{{ busy && !submitStay ? 'Creating…' : anyway ? 'Create anyway' : 'Create ' + (kind === 'task' ? 'task' : kind) }}</button>
      </div>
  </BaseModal>

  <PhotoCapture v-if="showCapture" @captured="onCaptured" @close="showCapture = false" />
</template>

<style scoped>
.short { max-width: 130px; }
.restock-toggle { gap: 8px; font-size: 0.9rem; margin-bottom: 12px; min-height: 24px; }
.date-note { display: block; margin-top: 4px; color: var(--warning); }
.places > .field { flex: 1 1 200px; min-width: 0; margin-bottom: 0; }
.places { margin-bottom: 14px; }
.place-help { flex: 1 1 100%; margin: 0; font-size: 0.82rem; }
.place-note { flex: 1 1 100%; display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; font-size: 0.85rem; color: var(--muted); }
.field + .place-note { margin: -8px 0 12px; }
.places > .place-note { margin: 0; }
/* Always on the screen, at the lower edge of the sheet. */
.create-foot {
  display: flex; flex-wrap: wrap; justify-content: flex-end; align-items: center; gap: 8px;
  position: sticky; bottom: -20px; margin: 6px -20px -20px; padding: 12px 20px;
  background: var(--surface); border-top: 1px solid var(--border);
}
.added { font-weight: 400; }
@media (max-width: 720px) {
  .restock-toggle { min-height: 44px; }
  /* One row at every width, so the fields keep the space: a long label wraps in its button. */
  .create-foot { flex-wrap: nowrap; bottom: -16px; margin: 6px -16px -16px; padding: 8px 16px; }
  .create-foot button { flex: 1 1 auto; min-height: 44px; padding: 4px 8px; justify-content: center;
    white-space: normal; line-height: 1.2; font-size: 0.88rem; }
}
@media (max-width: 374px) { .create-foot button { padding: 4px 6px; font-size: 0.82rem; } }
/* A phone on its side: no room for a footer that stays. */
@media (max-height: 420px) { .create-foot { position: static; } }
.suggest-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin: -4px 0 14px; }
.photo-thumb { position: relative; width: 46px; height: 46px; }
.photo-thumb img { width: 100%; height: 100%; object-fit: cover; border-radius: 8px; border: 1px solid var(--border); }
.photo-thumb .icon-btn { position: absolute; top: -8px; right: -8px; background: var(--surface); border: 1px solid var(--border); border-radius: 999px; line-height: 1; padding: 1px 5px; }
.suggest-chip { cursor: pointer; border: 1px solid var(--accent); background: var(--accent-soft); }
.suggest-chip:hover { background: var(--accent); color: var(--accent-fg); }
.suggest-chip:hover .muted { color: var(--accent-fg); }
</style>
