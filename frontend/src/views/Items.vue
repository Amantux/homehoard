<script setup>
import { ref, watch, computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api'
import { ITEM_VIEW } from '../storageKeys'
import { money, expiryBadge } from '../format'
import { COMPLETENESS_LABELS } from '../completeness'
import { useUI } from '../stores/ui'
import { useConfirm } from '../composables/useConfirm'
import ItemCard from '../components/ItemCard.vue'
import EmptyState from '../components/EmptyState.vue'
import ErrorState from '../components/ErrorState.vue'
import { useLoader } from '../components/useLoader'

const route = useRoute()
const router = useRouter()
const ui = useUI()
const confirm = useConfirm()

const items = ref([])
const total = ref(0)
const locations = ref([])
const bins = ref([])
const labels = ref([])

const q = ref(route.query.q || '')
// Data-completeness gap filter (?missing=<gap> from the Report's completeness
// card): narrows the list to the items lacking that key fact.
const missing = ref(route.query.missing || '')
// ?expiring=true (the dashboard's "expired or expiring" row): only items that
// have expired or expire within 30 days, soonest first.
const expiring = ref(route.query.expiring === 'true')
const locationFilter = ref('')
const labelFilter = ref('')
// The dropdown always says how the list is sorted, and that is always what is
// sent: the expiring filter starts on "Expiry date" (soonest first), and
// picking "Name" there really sorts by name.
const orderBy = ref(expiring.value ? 'expiresOn' : 'name')
const includeArchived = ref(false)
const vault = ref({ configured: false, locked: true, hiddenCount: 0 })
const isOwner = ref(false)
const view = ref(localStorage.getItem(ITEM_VIEW) || 'grid')
const page = ref(1)
const pageSize = 24

const pages = computed(() => Math.max(1, Math.ceil(total.value / pageSize)))
const hasFilters = computed(
  () => !!(q.value || locationFilter.value || labelFilter.value || includeArchived.value || missing.value
    || expiring.value),
)
// The active completeness gap (?missing= from a Report link), if any — shown
// next to the list so the filter is never implicit.
const missingLabel = computed(() => COMPLETENESS_LABELS[missing.value] || missing.value)

// "expired" / "expires in Nd" badge for a list row; null when there is no
// expiry or it is more than 30 days out.
const expiry = (i) => expiryBadge(i.expiresOn)

// --- Bulk selection -------------------------------------------------------
// Selection is scoped to the items currently loaded (this page). A filter
// change clears it (the user changed scope); every reload, including a quiet
// live refresh, prunes it to ids still in the list, so a bulk action can never
// touch an item the user can't see and a refresh never wipes a selection.
const selected = ref(new Set())
const moveTarget = ref('')
const labelTarget = ref('')
const busy = ref(false)
const busyLabel = ref('') // which bulk action is running, for the pending button label

const selectedItems = computed(() => items.value.filter((i) => selected.value.has(i.id)))
const allOnPageSelected = computed(
  () => items.value.length > 0 && items.value.every((i) => selected.value.has(i.id)),
)
const someSelected = computed(() => selected.value.size > 0 && !allOnPageSelected.value)

function isSelected(id) {
  return selected.value.has(id)
}
function toggle(id) {
  const next = new Set(selected.value)
  next.has(id) ? next.delete(id) : next.add(id)
  selected.value = next
}
function toggleAll() {
  selected.value = allOnPageSelected.value
    ? new Set()
    : new Set(items.value.map((i) => i.id))
}
function clearSelection() {
  selected.value = new Set()
}

function setView(v) {
  view.value = v
  localStorage.setItem(ITEM_VIEW, v)
}

function resetFilters() {
  q.value = ''
  missing.value = ''
  expiring.value = false
  locationFilter.value = ''
  labelFilter.value = ''
  includeArchived.value = false
}

async function fetchItems() {
  const params = new URLSearchParams()
  if (q.value) params.set('q', q.value)
  if (missing.value) params.set('missing', missing.value)
  if (expiring.value) params.set('expiring', 'true')
  if (locationFilter.value) params.set('locations', locationFilter.value)
  if (labelFilter.value) params.set('labels', labelFilter.value)
  if (includeArchived.value) params.set('includeArchived', 'true')
  params.set('orderBy', orderBy.value)
  params.set('page', page.value)
  params.set('pageSize', pageSize)
  const res = await api.get('/items?' + params.toString())
  items.value = res.items
  total.value = res.total
  const ids = new Set(res.items.map((i) => i.id))
  selected.value = new Set([...selected.value].filter((id) => ids.has(id)))
}

// Filter options are fetched once; item pages refetch on every filter/page change.
let facetsLoaded = false

// useLoader gives this view the standard skeleton -> error+retry -> content flow.
// A failed fetch used to leave the skeleton up forever with no way to retry.
const { loading, error, reload: load } = useLoader(async () => {
  if (!facetsLoaded) {
    ;[locations.value, labels.value, bins.value] = await Promise.all([
      api.get('/locations'),
      api.get('/labels'),
      api.get('/bins'),
    ])
    facetsLoaded = true
  }
  await fetchItems()
})

// --- Bulk actions ---------------------------------------------------------
// The API has no batch endpoint; at home-inventory scale a handful of
// sequential PATCH/DELETE calls is fine. We run them in order, then reload.
async function runBulk(label, fn) {
  const targets = selectedItems.value
  if (!targets.length || busy.value) return
  busy.value = true
  busyLabel.value = label
  let ok = 0
  try {
    for (const it of targets) {
      await fn(it)
      ok++
    }
    ui.toast(`${label} ${ok} item${ok === 1 ? '' : 's'}`)
  } catch (e) {
    // Persistent error toast (see ui.toast): names how many succeeded so a
    // partial failure can't be missed. Successful items are reflected by the
    // reload below; the rest keep their old state.
    ui.error(`${label} ${ok} of ${targets.length} items, then an error stopped the action: ${e.message}`)
  } finally {
    // Clear the selection and reload BEFORE re-enabling controls, so the
    // action bar can't re-fire against an already-applied selection.
    clearSelection()
    try {
      await load()
    } finally {
      busy.value = false
    }
  }
}

async function moveSelected() {
  const val = moveTarget.value
  moveTarget.value = ''
  if (!val) return
  const [kind, id] = val.split(':')
  const dest = (kind === 'bin' ? bins.value : locations.value).find((x) => x.id === id)
  const name = dest?.name || 'destination'
  const patch = kind === 'bin' ? { binId: id } : { binId: null, locationId: id }
  const prefix = kind === 'bin' ? '🗃️ ' : '📍 '
  await runBulk(`Moved to ${prefix}${name}:`, (it) => api.patch('/items/' + it.id, patch))
}

async function labelSelected() {
  const id = labelTarget.value
  labelTarget.value = ''
  if (!id) return
  const name = labels.value.find((l) => l.id === id)?.name || 'label'
  await runBulk(`Added label “${name}”:`, (it) => {
    const ids = Array.from(new Set([...(it.labels || []).map((l) => l.id), id]))
    return api.patch('/items/' + it.id, { labelIds: ids })
  })
}

async function archiveSelected() {
  const n = selectedItems.value.length
  if (!await confirm({ confirmLabel: 'Archive', title: `Archive ${n} item${n === 1 ? '' : 's'}?`, body: 'Archived items do not show in the list unless you turn on Archived. This does not delete them.' }))
    return
  await runBulk('Archived', (it) => api.patch('/items/' + it.id, { archived: true }))
}

async function hideSelected() {
  const n = selectedItems.value.length
  if (!await confirm({ confirmLabel: 'Hide in vault', title: `Hide ${n} item${n === 1 ? '' : 's'} in the vault?`, body: 'Hidden items do not show in any list, search or total until you unlock the vault with the passphrase. This does not delete them.' }))
    return
  // The server hides nothing without a passphrase, as nothing could show it again: an
  // owner sets one here, as a step of the same action.
  if (!vault.value.configured) await loadVault()
  if (!vault.value.configured) {
    if (!isOwner.value) {
      ui.error('Nothing was hidden, because there is no vault passphrase. Ask a household owner to set one on the Items page.')
      return
    }
    if (!await setVaultPassphrase({ hiding: true })) return
  }
  await runBulk('Hidden', (it) => api.patch('/items/' + it.id, { hidden: true }))
  await loadVault()
}

// The escape hatch: without this a misfired hide would only be recoverable by
// asking the agent, which is a bad place for the sole recovery path to live.
async function unlockVault() {
  // No vault yet? Offer to create one. Without this the flow dead-ends: the
  // prompt appears, the server answers "no passphrase is set", and there is
  // nowhere in the app to set one.
  if (!vault.value.configured) return setVaultPassphrase()
  const phrase = prompt('Enter the vault passphrase to show the hidden items:')
  if (!phrase) return
  try {
    await api.post('/vault/unlock', { phrase })
    await loadVault(); await load()
  } catch (e) {
    ui.error(e.status === 403 ? 'The passphrase is not correct.'
      : e.status === 429 ? 'Too many attempts. Wait, then try again.'
      : (e.message || 'Cannot unlock the vault.'))
  }
}

// hiding: a step of a hide, whose own toast follows; a count here would be out of date.
async function setVaultPassphrase({ hiding = false } = {}) {
  const changing = vault.value.configured
  const phrase = prompt(changing
    ? 'Enter the new vault passphrase:'
    : 'If you forget this passphrase, you cannot get the hidden items back. Enter a vault passphrase:')
  if (!phrase) return false
  if (prompt('Enter the passphrase again:') !== phrase) {
    ui.error('The two passphrases are not the same. Nothing changed.')
    return false
  }
  const body = { phrase }
  if (changing) {
    // The server requires this too; asking here just gives a clearer failure.
    body.currentPhrase = prompt('Enter the current passphrase:') || ''
  }
  try {
    await api.post('/vault/passphrase', body)
    await loadVault(); await load()
    const n = vault.value.hiddenCount
    ui.toast(changing ? 'Vault passphrase changed. The vault is now locked for everyone, you included.'
      : n && !hiding ? `Vault passphrase set. To see ${hiddenItems(n)}, select 🔒 ${n} hidden.` : 'Vault passphrase set.')
    return true
  } catch (e) {
    // Both are 403 (a 401 would read as "signed out"); the server body tells
    // a wrong current passphrase apart from a non-owner.
    ui.error(e.status === 403 && /passphrase/.test(e.message || '') ? 'The current passphrase is not correct.'
      : e.status === 403 ? 'Only a household owner can set the vault passphrase.'
      : (e.message || 'Cannot set the passphrase.'))
    return false
  }
}

// Forgot the passphrase: the way back, at the price of what's inside. The server's preview
// says what goes, as a count: it is the one thing a preview here can't name. The confirm
// repeats that count, so what goes is what was agreed to, and the toast says what went.
const hiddenItems = (n) => `${n} hidden item${n === 1 ? '' : 's'}`
async function resetVault() {
  try {
    const { willDestroy: n, warning } = await api.post('/vault/reset', {})
    if (!await confirm({
      title: n ? `Reset the vault and delete ${hiddenItems(n)}?` : 'Reset the vault?',
      body: warning,
      confirmLabel: n ? `Delete ${hiddenItems(n)}` : 'Reset vault',
      danger: true,
    })) return
    const done = await api.post('/vault/reset', { confirm: true, willDestroy: n })
    if (done.confirmed !== true) {
      ui.error('HomeHoard did not reset the vault. It deleted nothing.')
    } else {
      ui.toast(done.destroyed ? `Vault reset: ${hiddenItems(done.destroyed)} deleted.` : 'Vault reset.')
    }
    if (done.filesLeft) {
      ui.error(`HomeHoard cannot delete ${done.filesLeft} of their files from the disk. Backups made here do not include these files. The person who runs the server can delete them.`)
    }
  } catch (e) {
    ui.error(e.status === 429 ? 'Too many attempts. Wait an hour, then try again.'
      : e.status === 409 ? 'The hidden items changed before you confirmed, so HomeHoard deleted nothing. Select Reset vault again to see the new count.'
      : (e.message || 'Cannot reset the vault.'))
  }
  await loadVault(); await load()
}

async function lockVault() {
  await api.post('/vault/lock', {})
  await loadVault(); await load()
}

async function loadVault() {
  // Non-fatal for the list, but say so: a stale vault state hides the lock/unlock controls.
  try { vault.value = await api.get('/vault/status') } catch (e) {
    ui.error('Cannot load the vault status. ' + (e.message || 'Load the page again.'))
  }
}

async function deleteSelected() {
  const n = selectedItems.value.length
  // Name what is about to go: up to 5 items, then a count of the rest.
  const names = selectedItems.value.slice(0, 5).map((i) => i.name).join(', ')
  const more = n > 5 ? ` and ${n - 5} more` : ''
  if (!(await confirm({ title: `Delete ${n} item${n === 1 ? '' : 's'}?`, body: `${names}${more}. This also deletes their placements, photos, maintenance and checkout history. You cannot undo this.`, confirmLabel: 'Delete', danger: true }))) return
  await runBulk('Deleted', (it) => api.del('/items/' + it.id))
}

let timer
watch([q, missing, expiring, locationFilter, labelFilter, orderBy, includeArchived], () => {
  clearSelection()
  page.value = 1
  clearTimeout(timer)
  timer = setTimeout(load, 250)
})
loadVault()
// Hides what only an owner can do; the server enforces it either way.
api.get('/me').then((me) => { isOwner.value = !!me.isOwner }).catch(() => {})
watch(page, load)
watch(() => route.query.q, (v) => { if (v !== q.value) { q.value = v || '' } })
watch(() => route.query.missing, (v) => { if (v !== missing.value) { missing.value = v || '' } })
watch(() => route.query.expiring, (v) => { expiring.value = v === 'true' })
// "Expiry date" is offered only with the expiring filter (every row then has a
// date): turning the filter on starts it soonest first unless a sort was
// picked, and turning it off falls back from a sort that is no longer offered.
watch(expiring, (on) => {
  if (on && orderBy.value === 'name') orderBy.value = 'expiresOn'
  if (!on && orderBy.value === 'expiresOn') orderBy.value = 'name'
})

</script>

<template>
  <div class="page-head">
    <h1>Items</h1>
    <span class="badge">{{ total }}</span>
    <div class="grow"></div>
    <div class="row" style="gap:2px;border:1px solid var(--border);border-radius:9px;padding:2px">
      <button class="sm" :class="view === 'grid' ? '' : 'ghost'" title="Grid view"
              aria-label="Grid view" @click="setView('grid')">▦</button>
      <button class="sm" :class="view === 'table' ? '' : 'ghost'" title="Table view"
              aria-label="Table view" @click="setView('table')">☰</button>
    </div>
    <button @click="ui.openCreate('item')">＋ New item</button>
  </div>

  <div class="toolbar">
    <div style="position:relative;flex:1;min-width:200px;max-width:340px">
      <input v-model="q" placeholder="Search…" aria-label="Search items" />
    </div>
    <select v-model="locationFilter" style="width:auto" aria-label="Filter by location">
      <option value="">All locations</option>
      <option v-for="l in locations" :key="l.id" :value="l.id">{{ l.name }}</option>
    </select>
    <select v-model="labelFilter" style="width:auto" aria-label="Filter by label">
      <option value="">All labels</option>
      <option v-for="l in labels" :key="l.id" :value="l.id">{{ l.name }}</option>
    </select>
    <select v-model="orderBy" style="width:auto" aria-label="Sort by">
      <option value="name">Name</option>
      <option value="createdAt">Newest</option>
      <option value="updatedAt">Recently updated</option>
      <option value="purchasePrice">Price</option>
      <option v-if="expiring" value="expiresOn">Expiry date</option>
    </select>
    <label class="row" style="gap:6px;font-size:0.85rem">
      <input type="checkbox" v-model="includeArchived" /> Archived
    </label>
    <!-- Vault: a COUNT only. Showing that hidden items exist is what makes the
         feature discoverable; showing what they are would defeat it. -->
    <button v-if="vault.hiddenCount || !vault.locked || vault.configured || isOwner" class="ghost sm"
            :title="!vault.configured ? 'Set a passphrase to use the vault'
              : vault.locked ? 'Unlock the vault to show the hidden items' : 'Hidden items show for 12 hours, or until you lock the vault'"
            @click="vault.locked ? unlockVault() : lockVault()">
      {{ !vault.configured ? '🔑 Set vault passphrase'
         : vault.locked ? `🔒 ${vault.hiddenCount} hidden` : '🔓 Lock vault' }}
    </button>
    <button v-if="vault.configured" class="ghost sm" title="Change the vault passphrase"
            @click="setVaultPassphrase()">Change passphrase</button>
    <button v-if="isOwner && vault.locked && vault.configured" class="ghost sm"
            title="Use this if you forgot the passphrase. It deletes the hidden items."
            @click="resetVault">Reset vault</button>
    <span v-if="expiring" class="chip" title="The list shows only items that expired or that expire within 30 days">Expired or expiring</span>
    <span v-if="missing" class="chip" :title="`The list shows only items without this information`">{{ missingLabel }}</span>
    <button v-if="hasFilters" class="ghost sm" @click="resetFilters">Clear filters</button>
  </div>

  <!-- Items hidden before a passphrase was necessary: setting one is the way back. -->
  <div v-if="!vault.configured && vault.hiddenCount" class="card" role="status" style="margin-bottom:12px">
    {{ hiddenItems(vault.hiddenCount) }} cannot be shown, because there is no vault passphrase.
    {{ isOwner ? 'Select 🔑 Set vault passphrase, then unlock the vault.' : 'Ask a household owner to set one on the Items page.' }}
  </div>

  <!-- Bulk action bar: appears when one or more items are selected -->
  <div v-if="selected.size" class="bulk-bar" role="region" aria-label="Bulk actions">
    <button class="ghost icon-btn" title="Clear selection" aria-label="Clear selection"
            @click="clearSelection">✕</button>
    <strong>{{ selected.size }} selected</strong>
    <div class="grow"></div>
    <select v-model="moveTarget" :disabled="busy" aria-label="Move selected to"
            style="width:auto" @change="moveSelected">
      <option value="">Move to…</option>
      <optgroup label="Bins">
        <option v-for="b in bins" :key="'b' + b.id" :value="'bin:' + b.id">🗃️ {{ b.name }}</option>
      </optgroup>
      <optgroup label="Locations">
        <option v-for="l in locations" :key="'l' + l.id" :value="'loc:' + l.id">📍 {{ l.name }}</option>
      </optgroup>
    </select>
    <select v-model="labelTarget" :disabled="busy || !labels.length" aria-label="Add label to selected"
            style="width:auto" @change="labelSelected">
      <option value="">Add label…</option>
      <option v-for="l in labels" :key="l.id" :value="l.id">🏷️ {{ l.name }}</option>
    </select>
    <button class="secondary sm" :disabled="busy" @click="archiveSelected">{{ busy && busyLabel === 'Archived' ? 'Archiving…' : 'Archive' }}</button>
    <button class="secondary sm" :disabled="busy" @click="hideSelected">{{ busy && busyLabel === 'Hidden' ? 'Hiding…' : 'Hide' }}</button>
    <button class="danger secondary sm" :disabled="busy" @click="deleteSelected">{{ busy && busyLabel === 'Deleted' ? 'Deleting…' : 'Delete' }}</button>
  </div>

  <div v-if="loading && !items.length" class="card-grid">
    <div v-for="i in 8" :key="i" class="skeleton" style="height:190px"></div>
  </div>

  <ErrorState v-else-if="error" :message="error" @retry="load" />

  <template v-else-if="items.length">
    <!-- Select-all affordance -->
    <label class="select-all">
      <input type="checkbox" :checked="allOnPageSelected"
             :indeterminate.prop="someSelected" @change="toggleAll" />
      <span>{{ allOnPageSelected ? 'Clear' : 'Select' }} all {{ items.length }} on this page</span>
    </label>

    <div v-if="view === 'grid'" class="card-grid">
      <div v-for="i in items" :key="i.id" class="select-wrap" :class="{ selected: isSelected(i.id) }">
        <label class="select-check" @click.stop>
          <input type="checkbox" :checked="isSelected(i.id)"
                 :aria-label="'Select ' + i.name" @change="toggle(i.id)" />
        </label>
        <ItemCard :item="i" />
        <div v-if="expiry(i)" class="grid-expiry">
          <span class="badge" :class="expiry(i).tone">{{ expiry(i).text }}</span>
        </div>
      </div>
    </div>

    <div v-else class="card card-flush">
      <table>
        <thead>
          <tr>
            <th style="width:34px">
              <input type="checkbox" :checked="allOnPageSelected"
                     :indeterminate.prop="someSelected"
                     aria-label="Select all on page" @change="toggleAll" />
            </th>
            <th>Name</th><th>Location</th><th>Labels</th><th>Qty</th><th>Price</th><th>Asset</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="i in items" :key="i.id" class="clickable"
              :class="{ 'row-selected': isSelected(i.id) }"
              @click="router.push('/items/' + i.id)">
            <td @click.stop>
              <input type="checkbox" :checked="isSelected(i.id)"
                     :aria-label="'Select ' + i.name" @change="toggle(i.id)" />
            </td>
            <td>
              <router-link :to="'/items/' + i.id" @click.stop><strong>{{ i.name }}</strong></router-link>
              <span v-if="expiry(i)" class="badge" :class="expiry(i).tone" style="margin-left:6px;white-space:nowrap">{{ expiry(i).text }}</span>
              <div class="muted" style="font-size:0.8rem">{{ i.description }}</div>
            </td>
            <!-- @click.stop like the checkbox cell: the ROW navigates to the
                 item, so without it clicking the place would open the item
                 instead of the place. -->
            <td @click.stop>
              <router-link v-if="i.bin" :to="'/bins/' + i.bin.id">🗃️ {{ i.bin.name }}</router-link>
              <router-link v-else-if="i.location" :to="'/locations/' + i.location.id">{{ i.location.name }}</router-link>
              <template v-else>—</template>
            </td>
            <td><span v-for="l in i.labels" :key="l.id" class="chip"
                :style="l.color ? { background: l.color+'22', color: l.color } : {}">{{ l.name }}</span></td>
            <td>{{ i.quantity }}</td>
            <td>{{ money(i.purchasePrice) }}</td>
            <td class="muted">{{ i.assetId }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-if="pages > 1" class="row" style="justify-content:center;margin-top:20px;gap:10px">
      <button class="secondary sm" :disabled="page <= 1" @click="page--">← Prev</button>
      <span class="muted">Page {{ page }} / {{ pages }}</span>
      <button class="secondary sm" :disabled="page >= pages" @click="page++">Next →</button>
    </div>
  </template>

  <!-- Filtered-empty: matched nothing, but items exist -->
  <div v-else-if="hasFilters" class="card">
    <EmptyState icon="🔍" title="No items match these filters"
                hint="Change the search, or clear the filters to see all items.">
      <button class="secondary" @click="resetFilters">Clear filters</button>
    </EmptyState>
  </div>

  <!-- First-run: no items at all -->
  <div v-else class="card">
    <EmptyState icon="📦" title="No items yet"
                hint="An item is a thing that you own, for example a drill. Add an item to record where it is.">
      <button @click="ui.openCreate('item')">＋ Add your first item</button>
    </EmptyState>
  </div>
</template>

<style scoped>
/* The expiry badge rides under the grid card, clear of the select checkbox
   and the card's own link layer. */
.grid-expiry { margin-top: 6px; }
</style>
