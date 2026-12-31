<script setup>
import { ref, watch, computed, nextTick, onBeforeUnmount } from 'vue'
import { isNavigationFailure, NavigationFailureType, useRoute, useRouter } from 'vue-router'
import { api } from '../api'
import { ITEM_VIEW } from '../storageKeys'
import { money, expiryBadge, assetIdText } from '../format'
import { COMPLETENESS_LABELS } from '../completeness'
import { useUI } from '../stores/ui'
import { useConfirm } from '../composables/useConfirm'
import { useHidePassphrase } from '../composables/useHidePassphrase'
import { useTrash } from '../composables/useTrash'
import { useQueue } from '../composables/useQueue'
import { useVault } from '../stores/vault'
import ItemCard from '../components/ItemCard.vue'
import BulkBar from '../components/BulkBar.vue'
import VaultPassphraseModal from '../components/VaultPassphraseModal.vue'
import EmptyState from '../components/EmptyState.vue'
import ErrorState from '../components/ErrorState.vue'
import { useLoader } from '../components/useLoader'
import { locationOptions } from '../locationTree'

const route = useRoute()
const router = useRouter()
const ui = useUI()
const confirm = useConfirm()
const { asking, answer, ensurePassphrase } = useHidePassphrase()
const trash = useTrash()

const items = ref([])
const total = ref(0)
const locations = ref([])
const bins = ref([])
const labels = ref([])

// The shopping-list queue toggle on the row: the server's answer lands on the
// row itself, and the write's own data-changed signal refreshes the list.
const { queueing, queue, unqueue } = useQueue({
  apply: (item, queued) => {
    const row = items.value.find((x) => x.id === item.id)
    if (row) row.queued = queued
  },
})

// The search, filters, sort, page and view all live in the URL query, so Back,
// a reload and a shared link show the same list. readQuery() is the one reader
// and toQuery() the one writer. A value at its default stays out of the URL.
const SORTS = ['name', 'createdAt', 'updatedAt', 'purchasePrice', 'expiresOn']
const q = ref('')
// Data-completeness gap filter (?missing=<gap> from the Report's completeness
// card): narrows the list to the items lacking that key fact.
const missing = ref('')
// ?expiring=true (the dashboard's "expired or expiring" row): only items that
// have expired or expire within 30 days, soonest first.
const expiring = ref(false)
// ?createdFrom=&createdTo= (the link after a CSV import): only what was added then.
const createdFrom = ref('')
const createdTo = ref('')
const locationFilter = ref('')
const labelFilter = ref('')
// The dropdown always says how the list is sorted, and that is always what is
// sent: the expiring filter starts on "Expiry date" (soonest first), and
// picking "Name" there really sorts by name.
const orderBy = ref('name')
const includeArchived = ref(false)
const view = ref('grid')
const page = ref(1)
const defaultSort = () => (expiring.value ? 'expiresOn' : 'name')

function readQuery(query) {
  const text = (v) => String((Array.isArray(v) ? v[0] : v) || '')
  q.value = text(query.q)
  missing.value = text(query.missing)
  expiring.value = query.expiring === 'true'
  createdFrom.value = text(query.createdFrom)
  createdTo.value = text(query.createdTo)
  locationFilter.value = text(query.location)
  labelFilter.value = text(query.label)
  includeArchived.value = query.archived === 'true'
  const sort = text(query.sort)
  orderBy.value = SORTS.includes(sort) && (sort !== 'expiresOn' || expiring.value) ? sort : defaultSort()
  view.value = text(query.view) || localStorage.getItem(ITEM_VIEW) || 'grid'
  page.value = Math.max(1, parseInt(text(query.page), 10) || 1)
}
function toQuery() {
  const out = {}
  if (q.value) out.q = q.value
  if (missing.value) out.missing = missing.value
  if (expiring.value) out.expiring = 'true'
  if (createdFrom.value) out.createdFrom = createdFrom.value
  if (createdTo.value) out.createdTo = createdTo.value
  if (locationFilter.value) out.location = locationFilter.value
  if (labelFilter.value) out.label = labelFilter.value
  if (includeArchived.value) out.archived = 'true'
  if (orderBy.value !== defaultSort()) out.sort = orderBy.value
  // Grid is the default, but say it when the URL said something else before.
  if (view.value !== 'grid' || route.query.view) out.view = view.value
  if (page.value > 1) out.page = String(page.value)
  return out
}
readQuery(route.query)

// True when nothing matched the search text, so the list shows near matches.
const similar = ref(false)
const vault = useVault()
const isOwner = ref(false)
const pageSize = 24

const pages = computed(() => Math.max(1, Math.ceil(total.value / pageSize)))
const hasFilters = computed(
  () => !!(q.value || locationFilter.value || labelFilter.value || includeArchived.value || missing.value
    || expiring.value || createdFrom.value || createdTo.value),
)
// The active completeness gap (?missing= from a Report link), if any — shown
// next to the list so the filter is never implicit.
const missingLabel = computed(() => COMPLETENESS_LABELS[missing.value] || missing.value)

const addedText = computed(() => {
  const d = new Date(createdFrom.value || createdTo.value)
  return isNaN(d) ? 'Added at one time' : 'Added ' + d.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })
})

// "expired" / "expires in Nd" badge for a list row; null when there is no
// expiry or it is more than 30 days out.
const expiry = (i) => expiryBadge(i.expiresOn)

// --- Bulk selection -------------------------------------------------------
// Selection is scoped to the items currently loaded (this page). A filter
// change clears it (the user changed scope); every reload, including a quiet
// live refresh, prunes it to ids still in the list, so a bulk action can never
// touch an item the user can't see and a refresh never wipes a selection.
const selected = ref(new Set())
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
  syncUrl()
}

function resetFilters() {
  q.value = ''
  missing.value = ''
  expiring.value = false
  createdFrom.value = ''
  createdTo.value = ''
  locationFilter.value = ''
  labelFilter.value = ''
  includeArchived.value = false
}

async function fetchItems() {
  const params = new URLSearchParams()
  if (q.value) {
    params.set('q', q.value)
    params.set('similar', 'true')
  }
  if (missing.value) params.set('missing', missing.value)
  if (expiring.value) params.set('expiring', 'true')
  if (createdFrom.value) params.set('createdFrom', createdFrom.value)
  if (createdTo.value) params.set('createdTo', createdTo.value)
  if (locationFilter.value) {
    params.set('locations', locationFilter.value)
    params.set('includeSubLocations', 'true') // as the location page and the reports do
  }
  if (labelFilter.value) params.set('labels', labelFilter.value)
  if (includeArchived.value) params.set('includeArchived', 'true')
  params.set('orderBy', orderBy.value)
  params.set('page', page.value)
  params.set('pageSize', pageSize)
  const res = await api.get('/items?' + params.toString())
  items.value = res.items
  total.value = res.total
  similar.value = !!res.similar
  // The list got shorter (or a link named a page that is gone): show the last page.
  if (!res.items.length && res.total && page.value > 1) {
    page.value = pages.value
    syncUrl()
    return fetchItems()
  }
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
  restoreScroll()
})

// Back: the router restores the position before the items are here, when the page
// is still too short to scroll that far. Do it once more when the list shows.
let savedScroll = window.history.state?.scroll
async function restoreScroll() {
  const to = savedScroll
  savedScroll = null
  if (!to?.top) return
  await nextTick()
  await nextTick()
  window.scrollTo(to.left || 0, to.top)
}

// --- Bulk actions ---------------------------------------------------------
// The API has no batch endpoint; at home-inventory scale a handful of
// sequential PATCH/DELETE calls is fine. We run them in order, then reload.
// `undo(targets)` returns the action that puts the items back. It adds Undo to the toast.
async function runBulk(label, fn, undo = () => null, targets = selectedItems.value) {
  if (!targets.length || busy.value) return
  busy.value = true
  busyLabel.value = label
  let ok = 0
  try {
    for (const it of targets) {
      await fn(it)
      ok++
    }
    ui.toast(`${label} ${ok} item${ok === 1 ? '' : 's'}`, 'success', { action: undo(targets) })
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

// The page can be gone when Undo is selected (the toast outlives it), so this
// touches only the API and the shared refresh signal.
const undoPatch = (before, done = 'Restored') => (targets) => ({ label: 'Undo', run: () => undoBulk(targets, before, done) })
async function undoBulk(targets, before, done) {
  let ok = 0
  try {
    for (const it of targets) {
      await api.patch('/items/' + it.id, before(it))
      ok++
    }
    ui.toast(`${done} ${ok} item${ok === 1 ? '' : 's'}`)
  } catch (e) {
    ui.error(`${done} ${ok} of ${targets.length} items, then an error stopped the action: ${e.message}`)
  }
  ui.dataChanged()
}

async function moveSelected(val) {
  const [kind, id] = val.split(':')
  const dest = (kind === 'bin' ? bins.value : locations.value).find((x) => x.id === id)
  const name = dest?.name || 'destination'
  const patch = kind === 'bin' ? { binId: id } : { binId: null, locationId: id }
  const prefix = kind === 'bin' ? '🗃️ ' : '📍 '
  await runBulk(`Moved to ${prefix}${name}:`, (it) => api.patch('/items/' + it.id, patch))
}

async function labelSelected(id) {
  const name = labels.value.find((l) => l.id === id)?.name || 'label'
  await runBulk(`Added label “${name}”:`, (it) => {
    const ids = Array.from(new Set([...(it.labels || []).map((l) => l.id), id]))
    return api.patch('/items/' + it.id, { labelIds: ids })
  })
}

async function archiveSelected() {
  const n = selectedItems.value.length
  if (!await confirm({ confirmLabel: 'Archive', title: `Archive ${n} item${n === 1 ? '' : 's'}?`, body: 'Archived items do not show in the list unless you turn on Include archived. This does not delete them.' }))
    return
  await runBulk('Archived', (it) => api.patch('/items/' + it.id, { archived: true }),
    undoPatch((it) => ({ archived: !!it.archived })))
}

async function insureSelected() {
  await runBulk('Marked as insured:', (it) => api.patch('/items/' + it.id, { insured: true }),
    undoPatch((it) => ({ insured: !!it.insured })))
}

async function hideSelected() {
  // What the user agrees to, whatever reloads meanwhile.
  const targets = selectedItems.value.filter((i) => !i.hidden)
  const n = targets.length
  if (!await confirm({ confirmLabel: 'Hide in vault', title: `Hide ${n} item${n === 1 ? '' : 's'} in the vault?`, body: 'Hidden items do not show in any list, search or total until you unlock the vault with the passphrase. This does not delete them.' }))
    return
  if (!await ensurePassphrase()) return
  await runBulk('Hidden', (it) => api.patch('/items/' + it.id, { hidden: true }), undefined, targets)
  await loadVault()
}

async function unhideSelected() {
  await runBulk('Removed from the vault:', (it) => api.patch('/items/' + it.id, { hidden: false }),
    undoPatch(() => ({ hidden: true }), 'Hidden again:'), selectedItems.value.filter((i) => i.hidden))
}

// The escape hatch: without this a misfired hide would only be recoverable by
// asking the agent, which is a bad place for the sole recovery path to live.
// No vault yet? The same button offers to create one, or the flow dead-ends on
// "no passphrase is set" with nowhere in the app to set it.
const passphraseMode = ref('') // '', 'unlock', 'set' or 'change': the open dialog
async function passphraseDone() {
  passphraseMode.value = ''
  await loadVault(); await load()
}

// Forgot the passphrase: the way back, at the price of what's inside. The server's preview
// says what goes, but not how many: this session cannot open the vault, so neither the
// dialog nor the toast may tell it that there is something in it.
const hiddenItems = (n) => `${n} hidden item${n === 1 ? '' : 's'}`
async function resetVault() {
  try {
    // No count while the vault is locked: n is null then, and the confirm sends it back.
    const { willDestroy: n, points, details } = await api.post('/vault/reset', {})
    if (!await confirm({
      title: 'Reset the vault and delete all hidden items?',
      points, details,
      confirmLabel: 'Reset vault',
      danger: true,
    })) return
    const done = await api.post('/vault/reset', { confirm: true, willDestroy: n })
    if (done.confirmed !== true) {
      ui.error('HomeHoard did not reset the vault. It deleted nothing.')
    } else {
      ui.toast('Vault reset. You can set a new passphrase.')
    }
    if (done.filesLeft) {
      ui.error(`HomeHoard cannot delete ${done.filesLeft === 1 ? '1 file' : `${done.filesLeft} files`} from the disk. Backups made here do not include them. The person who runs the server can delete them. The log names them.`)
    }
  } catch (e) {
    ui.error(e.status === 429 ? 'Too many attempts. Wait an hour, then try again.'
      : e.status === 409 ? 'The vault changed before you confirmed, so HomeHoard deleted nothing. Select Reset vault again.'
      : (e.message || 'Cannot reset the vault.'))
  }
  await loadVault(); await load()
}

async function loadVault() {
  // Non-fatal for the list, but say so: a stale vault state hides the lock/unlock controls.
  try { await vault.load() } catch (e) {
    ui.error('Cannot load the vault status. ' + (e.message || 'Load the page again.'))
  }
}

async function deleteSelected() {
  const n = selectedItems.value.length
  // Name what is about to go: up to 5 items, then a count of the rest.
  const names = selectedItems.value.slice(0, 5).map((i) => i.name).join(', ')
  const more = n > 5 ? ` and ${n - 5} more` : ''
  if (!(await confirm({ title: `Delete ${n} item${n === 1 ? '' : 's'}?`, body: `${names}${more}. The items move to the Trash for 30 days, with their photos and history. You can restore them from there.`, confirmLabel: 'Delete', danger: true }))) return
  const gone = []
  await runBulk('Deleted', async (it) => gone.push((await api.del('/items/' + it.id))?.trashId), () => trash.undo(gone))
}

// The URL follows the state with replace, so typing adds no history entries. Both
// wait for the same pause: browsers limit how often a page may do this.
let timer = null
// The URL as it is, not toQuery(): with a saved table view they differ, and a sheet that
// opens (it pushes the same URL) would then read as a link to a new list.
let syncedQuery = JSON.stringify(route.query)
const home = route.path
function syncUrl() {
  if (route.path !== home) return
  // An open sheet has a history entry of its own on this URL, and a new URL now would
  // close it (useSheetHistory). So wait until it closes.
  if (document.querySelector('[aria-modal="true"]')) {
    stopTimer()
    timer = setTimeout(syncUrl, 250)
    return
  }
  const query = toQuery()
  syncedQuery = JSON.stringify(query)
  router.replace({ path: home, query, hash: route.hash })
}
function stopTimer() {
  clearTimeout(timer)
  timer = null
}
const filterKey = () => JSON.stringify([q.value, missing.value, expiring.value, locationFilter.value,
  labelFilter.value, orderBy.value, includeArchived.value, createdFrom.value, createdTo.value])
let appliedKey = filterKey()
watch(filterKey, (key) => {
  if (key === appliedKey) return // readQuery() set these, and loads them itself
  appliedKey = key
  clearSelection()
  page.value = 1
  stopTimer()
  timer = setTimeout(() => {
    timer = null
    syncUrl()
    load()
  }, 250)
})
function goToPage(n) {
  page.value = n
  syncUrl()
  load()
}
// The query changed from outside: a link to Items while Items is open. Our own
// replace comes back here too, and must not overwrite what was typed since.
watch(() => route.query, (query) => {
  if (route.path === home && JSON.stringify(query) !== syncedQuery) applyQuery(query)
})
function applyQuery(query) {
  stopTimer()
  readQuery(query)
  syncedQuery = JSON.stringify(query)
  appliedKey = filterKey()
  clearSelection()
  load()
}
// The same search again, from the search sheet, while the field was changed but the URL
// was not yet: the router calls that a duplicate and changes nothing, so apply it here.
const offSame = router.afterEach((to, from, failure) => {
  if (to.path === home && isNavigationFailure(failure, NavigationFailureType.duplicated)
      && JSON.stringify(toQuery()) !== JSON.stringify(to.query)) applyQuery(to.query)
})
// A replace during a navigation would cancel it, so leaving drops a waiting one.
const offLeave = router.beforeEach((to) => { if (to.path !== home) stopTimer() })
onBeforeUnmount(() => { offLeave(); offSame(); stopTimer() })

loadVault()
// Hides what only an owner can do; the server enforces it either way.
api.get('/me').then((me) => { isOwner.value = !!me.isOwner }).catch(() => {})
// "Expiry date" is offered only with the expiring filter (every row then has a
// date): turning the filter off falls back from a sort that is no longer offered.
watch(expiring, (on) => {
  if (!on && orderBy.value === 'expiresOn') orderBy.value = 'name'
})

</script>

<template>
  <div class="page-head items-head">
    <h1>Items</h1>
    <span class="badge">{{ total }}</span>
    <div class="grow"></div>
    <div class="row view-switch" role="group" aria-label="View">
      <button class="sm" :class="view === 'grid' ? '' : 'ghost'" title="Grid view"
              aria-label="Grid view" :aria-pressed="view === 'grid'" @click="setView('grid')">▦</button>
      <button class="sm" :class="view !== 'grid' ? '' : 'ghost'" title="Table view"
              aria-label="Table view" :aria-pressed="view !== 'grid'" @click="setView('table')">☰</button>
    </div>
    <button @click="ui.openCreate('item')">＋ New item</button>
  </div>

  <div class="toolbar items-toolbar">
    <div class="search-box">
      <input v-model="q" type="search" placeholder="Search…" aria-label="Search items" />
    </div>
    <select v-model="locationFilter" aria-label="Filter by location">
      <option value="">All locations</option>
      <option v-for="l in locationOptions(locations)" :key="l.id" :value="l.id">{{ l.path }}</option>
    </select>
    <select v-model="labelFilter" aria-label="Filter by label">
      <option value="">All labels</option>
      <option v-for="l in labels" :key="l.id" :value="l.id">{{ l.name }}</option>
    </select>
    <select v-model="orderBy" aria-label="Sort by">
      <option value="name">Name</option>
      <option value="createdAt">Newest</option>
      <option value="updatedAt">Recently updated</option>
      <option value="purchasePrice">Price</option>
      <option v-if="expiring" value="expiresOn">Expiry date</option>
    </select>
    <label class="row archived">
      <input type="checkbox" v-model="includeArchived" /> Include archived
    </label>
    <span v-if="expiring" class="chip" title="The list shows only items that expired or that expire within 30 days">Expired or expiring</span>
    <span v-if="missing" class="chip" :title="`The list shows only items without this information`">{{ missingLabel }}</span>
    <span v-if="createdFrom || createdTo" class="chip" title="The list shows only the items of one import">{{ addedText }}</span>
    <button v-if="hasFilters" class="ghost sm" @click="resetFilters">Clear filters</button>
  </div>

  <!-- Items hidden before a passphrase was necessary: setting one is the way back. -->
  <div v-if="!vault.configured && vault.hiddenCount" class="card" role="status" style="margin-bottom:12px">
    {{ hiddenItems(vault.hiddenCount) }} cannot be shown, because there is no vault passphrase.
    {{ isOwner ? 'Select 🔑 Set vault passphrase, then unlock the vault.' : 'Ask a household owner to set one on the Items page.' }}
  </div>

  <!-- The same with items in the vault or not: while it is locked, nothing may tell.
       Its own line, not a filter among filters. VaultBanner locks an open vault. -->
  <div v-if="vault.hiddenCount || vault.configured || isOwner" class="vault-row">
    <button v-if="vault.locked" class="secondary sm"
            @click="passphraseMode = vault.configured ? 'unlock' : 'set'">
      {{ vault.configured ? '🔒 Unlock vault' : '🔑 Set vault passphrase' }}
    </button>
    <button v-if="vault.configured" class="ghost sm" title="Change the vault passphrase"
            @click="passphraseMode = 'change'">Change passphrase</button>
    <button v-if="isOwner && vault.locked && vault.configured" class="ghost sm"
            title="Use this if you forgot the passphrase. It deletes the hidden items."
            @click="resetVault">Reset vault</button>
    <span v-if="!vault.configured" class="muted">The vault hides items from all lists and totals until you unlock it.</span>
  </div>
  <VaultPassphraseModal v-if="asking" mode="set" @close="answer(false)" @done="answer(true)" />
  <VaultPassphraseModal v-if="passphraseMode" :mode="passphraseMode"
                        @close="passphraseMode = ''" @done="passphraseDone" />

  <div v-if="loading && !items.length" class="card-grid">
    <div v-for="i in 8" :key="i" class="skeleton" style="height:190px"></div>
  </div>

  <ErrorState v-else-if="error" :message="error" @retry="load" />

  <template v-else-if="items.length">
    <p v-if="similar" class="similar" role="status">No exact match. Similar items:</p>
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
        <ItemCard :item="i">
          <span v-if="expiry(i)" class="badge" :class="expiry(i).tone">{{ expiry(i).text }}</span>
          <!-- An archived item never rides the queue (the feed drops it), so the
               toggle does not offer it. On a phone card this button keeps its
               shape as the glyph alone (see the styles below). -->
          <button v-if="!i.archived" class="secondary sm queue-toggle" :class="{ queued: i.queued }"
                  :disabled="!!queueing[i.id]"
                  :aria-label="i.queued ? `Remove ${i.name} from the shopping list` : `Add ${i.name} to the shopping list`"
                  :title="i.queued ? 'On your shopping list — click to take it off' : 'Put on your shopping list'"
                  @click.stop="i.queued ? unqueue(i) : queue(i)">
            <span v-if="queueing[i.id]">…</span>
            <template v-else>
              <span>{{ i.queued ? '🛒' : '＋' }}</span><span class="queue-label">{{ i.queued ? 'Queued' : 'Queue' }}</span>
            </template>
          </button>
        </ItemCard>
      </div>
    </div>

    <div v-else class="card card-flush items-table">
      <table>
        <thead>
          <tr>
            <th style="width:34px">
              <input type="checkbox" :checked="allOnPageSelected"
                     :indeterminate.prop="someSelected"
                     aria-label="Select all on page" @change="toggleAll" />
            </th>
            <th>Name</th><th>Location</th><th class="wide-only">Labels</th><th>Qty</th><th class="wide-only">Price</th><th class="wide-only">Asset ID</th>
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
              <span v-if="i.archived" class="badge warn row-badge">Archived</span>
              <span v-if="i.hidden" class="badge row-badge">🔒 Hidden</span>
              <span v-if="expiry(i)" class="badge row-badge" :class="expiry(i).tone">{{ expiry(i).text }}</span>
              <button v-if="!i.archived" class="secondary sm queue-toggle" :class="{ queued: i.queued }"
                      :disabled="!!queueing[i.id]"
                      :aria-label="i.queued ? `Remove ${i.name} from the shopping list` : `Add ${i.name} to the shopping list`"
                      :title="i.queued ? 'On your shopping list — click to take it off' : 'Put on your shopping list'"
                      @click.stop="i.queued ? unqueue(i) : queue(i)">
                <span v-if="queueing[i.id]">…</span>
                <template v-else>
                  <span>{{ i.queued ? '🛒' : '＋' }}</span><span class="queue-label">{{ i.queued ? 'Queued' : 'Queue' }}</span>
                </template>
              </button>
              <div class="muted" style="font-size:0.8rem">{{ i.description }}</div>
            </td>
            <!-- @click.stop like the checkbox cell: the ROW navigates to the
                 item, so without it clicking the place would open the item
                 instead of the place. -->
            <td @click.stop>
              <router-link v-if="i.bin" :to="'/bins/' + i.bin.id">🗃️ {{ i.bin.name }}</router-link>
              <router-link v-else-if="i.location" :to="'/locations/' + i.location.id">{{ i.location.name }}</router-link>
              <span v-else class="muted">No location</span>
            </td>
            <td class="wide-only"><span v-for="l in i.labels" :key="l.id" class="chip"
                :style="l.color ? { background: l.color+'22', color: l.color } : {}">{{ l.name }}</span></td>
            <td>{{ i.quantity }}</td>
            <td class="wide-only">{{ money(i.purchasePrice) }}</td>
            <td class="muted wide-only">{{ assetIdText(i.assetId) || '—' }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-if="pages > 1" class="row" style="justify-content:center;margin-top:20px;gap:10px">
      <button class="secondary sm" :disabled="page <= 1" @click="goToPage(page - 1)">← Prev</button>
      <span class="muted">Page {{ page }} / {{ pages }}</span>
      <button class="secondary sm" :disabled="page >= pages" @click="goToPage(page + 1)">Next →</button>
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

  <!-- After the list, so it cannot move a row under the finger -->
  <BulkBar v-if="selected.size" :count="selected.size" :hidden="selectedItems.filter((i) => i.hidden).length" :busy="busy" :busy-label="busyLabel"
           :bins="bins" :locations="locations" :labels="labels"
           @clear="clearSelection" @move="moveSelected" @label="labelSelected"
           @archive="archiveSelected" @insure="insureSelected" @hide="hideSelected" @unhide="unhideSelected"
           @delete="deleteSelected" />
</template>

<style scoped>
.view-switch { gap: 2px; border: 1px solid var(--border); border-radius: 9px; padding: 2px; }
.search-box { flex: 1; min-width: 200px; max-width: 340px; }
.items-toolbar { margin-bottom: 12px; }
.items-toolbar select { width: auto; }
.archived { gap: 6px; font-size: 0.85rem; }
.row-badge { margin-left: 6px; white-space: nowrap; }
.vault-row { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; margin-bottom: 14px; font-size: 0.82rem; }
.vault-row .muted { flex: 1 1 180px; }
.similar { margin: 0 0 8px; font-weight: 600; }

@media (max-width: 720px) {
  .items-head { gap: 8px; margin-bottom: 12px; }
  .items-head .grow { display: none; }
  .items-head button { min-height: 44px; padding: 0 12px; }
  .view-switch { margin-left: auto; }
  .view-switch { padding: 0; }
  .view-switch button { min-width: 44px; justify-content: center; }
  .items-toolbar { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; margin-bottom: 8px; }
  .items-toolbar > * { min-height: 44px; }
  .items-toolbar .search-box { grid-column: 1 / -1; max-width: none; min-width: 0; }
  .items-toolbar .search-box input, .items-toolbar select { width: 100%; height: 44px; }
  .items-toolbar .archived { padding: 0 4px; }
  .items-toolbar .chip { min-height: 0; justify-self: start; align-self: center; }
  .vault-row { margin-bottom: 4px; gap: 6px; }
  .vault-row button { min-height: 44px; }
  .vault-row .muted { flex-basis: 110px; font-size: 0.75rem; line-height: 1.35; }
  .select-all { min-height: 44px; margin-bottom: 0; }

  /* The checkbox gets a column of its own: 44px wide, as high as the row. */
  .select-wrap { padding-left: 40px; }
  .select-wrap .select-check {
    top: 0; bottom: 0; left: -8px; width: 48px; height: auto;
    background: none; border: none; box-shadow: none;
  }
  .select-wrap .select-check input { width: 18px; height: 18px; }

  .items-table .wide-only { display: none; }
  .items-table th, .items-table td { padding: 11px 8px; }
}
@media (max-width: 374px) {
  .items-table th, .items-table td { padding: 11px 4px; }
}
</style>
