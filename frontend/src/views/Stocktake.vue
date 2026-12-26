<script setup>
// One count: walk the place marking rows, review what would change, apply it. The
// server keeps every tap, so leaving and coming back carries on where it was.
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api'
import { useUI } from '../stores/ui'
import { useConfirm } from '../composables/useConfirm'
import { startStocktake } from '../composables/useStocktake'
import { useCheckIn } from '../composables/useCheckIn'
import { someNames } from '../utils/names'
import { readDraft, writeDraft } from '../utils/stocktakeDrafts'
import { count as nOf, dateTime, difference, placeLink, placeName } from '../utils/stocktake'
import EmptyState from '../components/EmptyState.vue'
import ErrorState from '../components/ErrorState.vue'
import TabBar from '../components/TabBar.vue'
import StocktakeRow from '../components/StocktakeRow.vue'
import StocktakeScanner from '../components/StocktakeScanner.vue'
import { useLoader } from '../components/useLoader'

const route = useRoute()
const router = useRouter()
const ui = useUI()
const confirm = useConfirm()
const url = '/stocktakes/' + route.params.id

const data = ref(null)
const notFound = ref(false)
const busy = ref({})        // holdingId -> true while its write is pending
const working = ref(false)  // apply, discard or check-in under way
const tab = ref('todo')     // todo | done
const find = ref('')
const scanning = ref(false)
const said = ref(null)      // what the last scan came to
const scanned = ref([])     // holdingIds it matched

// ---- loading -----------------------------------------------------------------
// Each tap answers with its own row, so it must not refetch the page as well. Hence
// live: false, and a change from anywhere else is picked up below.
let writing = 0
let writes = 0
let missed = 0 // signals held back while writing, beyond the ones our own writes cause
async function load() {
  notFound.value = false
  const seen = writes
  let next
  try {
    next = await api.get(url)
  } catch (e) {
    notFound.value = e.status === 404
    throw e
  }
  // Read before a tap that has landed since: showing it would undo the tap on screen.
  if (data.value && (writing || writes !== seen)) {
    if (writing) missed += 1
    else refresh() // queued behind this one
    return
  }
  data.value = next
  hold()
}
const { loading, error, reload, refresh } = useLoader(load, { live: false })
watch(() => ui.dataVersion, () => { if (writing) missed += 1; else refresh() }, { flush: 'sync' })

async function write(fn) {
  writing += 1
  try {
    const result = await fn()
    missed -= 1 // a write that succeeds signals once itself (App.vue's write hook)
    return result
  } finally {
    writing -= 1
    writes += 1
    if (!writing) {
      if (missed > 0) refresh()
      missed = 0
    }
  }
}

// ---- the list ----------------------------------------------------------------
const step = computed(() => (route.query.step === 'review' ? 'review' : 'count'))
const open = computed(() => data.value?.status === 'open')
const rows = computed(() => data.value?.rows || [])
const here = computed(() => rows.value.filter((r) => !r.lentOut))
const lent = computed(() => rows.value.filter((r) => r.lentOut))
const done = computed(() => here.value.filter((r) => r.line))
const left = computed(() => here.value.filter((r) => !r.line))
const place = computed(() => data.value.place)

// A counted row keeps its slot in "To count" until the tab is opened again: if it
// left at once, the next item would slide under a thumb already on its way down.
const held = ref(new Set())
function hold(fresh = false) {
  const ids = left.value.map((r) => r.holdingId)
  held.value = new Set(fresh ? ids : [...held.value, ...ids])
}
function show(name) {
  tab.value = name
  hold(true)
}
const listed = computed(() => {
  const rowsHere = tab.value === 'done'
    ? done.value : here.value.filter((r) => !r.line || held.value.has(r.holdingId))
  const term = find.value.trim().toLowerCase()
  return term ? rowsHere.filter((r) => `${r.name} ${r.bin || ''}`.toLowerCase().includes(term)) : rowsHere
})
const matched = computed(() => here.value.filter((r) => scanned.value.includes(r.holdingId)))

// ---- counting ----------------------------------------------------------------
async function mark(row, body) {
  if (busy.value[row.holdingId]) return
  busy.value[row.holdingId] = true
  try {
    const line = await write(() => api.post(`${url}/lines`, {
      holdingId: row.holdingId, recorded: row.recorded, ...body }))
    setLine(row.holdingId, line)
    return true
  } catch (e) {
    ui.error(e.message)
    if (e.status === 404 || e.status === 409) await refresh() // moved, lent out or applied
  } finally {
    delete busy.value[row.holdingId]
  }
}
async function clear(row) {
  if (busy.value[row.holdingId]) return
  busy.value[row.holdingId] = true
  try {
    await write(() => api.del(`${url}/lines/${row.line.id}`))
    setLine(row.holdingId, null)
    if (tab.value === 'todo') hold()
  } catch (e) {
    ui.error(e.message)
    await refresh()
  } finally {
    delete busy.value[row.holdingId]
  }
}
function setLine(holdingId, line) {
  const row = rows.value.find((r) => r.holdingId === holdingId)
  if (!row) return
  row.line = line
  if (line) row.recorded = line.recorded
}

// Matched against the codes this page already has. So a code that isn't here gets
// one answer, whether it is unknown, somewhere else, or something hidden: the page
// doesn't know which, and never asks.
async function onScan(code) {
  const hits = rows.value.filter((r) => r.codes.includes(code))
  const countable = hits.filter((r) => !r.lentOut)
  scanned.value = countable.map((r) => r.holdingId)
  if (!hits.length) {
    said.value = { ok: false, text: 'That code is not in this count.' }
  } else if (!countable.length) {
    said.value = { ok: false, text: `${hits[0].name} is lent out. If it is back, check it in first.` }
  } else if (countable.length === 1 && countable[0].recorded === 1 && !countable[0].line) {
    const [row] = countable
    if (await mark(row, { outcome: 'found' })) said.value = { ok: true, text: `Found ${row.name}` }
  } else {
    said.value = { ok: true, text: countable[0].line ? `${countable[0].name} is already counted` : `How many ${countable[0].name} are here?` }
  }
}
function toggleScan() {
  scanning.value = !scanning.value
  said.value = null
  scanned.value = []
}

const doCheckIn = useCheckIn(() => refresh(), (name) => `“${name}” is back. Count it now.`)
async function checkIn(row) {
  working.value = true
  await write(() => doCheckIn({ id: row.itemId, name: row.name }))
  working.value = false
  await refresh()
}

// ---- review ------------------------------------------------------------------
// What would change is worked out by the server, on what is on record right now.
watch(step, () => { scanning.value = false; reload().then(() => show('todo')) })
const saving = computed(() => Object.keys(busy.value).length > 0) // a review must include the last tap
const countId = route.params.id
// A quantity still open in its field is in no review: say so before one is shown.
function review() {
  const unsaved = here.value.filter((r) => readDraft(countId, r.holdingId) !== null)
  if (unsaved.length) {
    ui.toast(`A quantity is not saved: ${someNames(unsaved.map((r) => r.name))}. Select Save or Cancel there, then review.`, 'info')
    return
  }
  router.push({ query: { step: 'review' } })
}
const back = () => router.push({ query: {} })

const changes = computed(() => data.value.changes)
const conflicts = computed(() => data.value.conflicts || [])
const matching = computed(() => done.value.length - changes.value.length
  - conflicts.value.filter((c) => done.value.some((r) => r.line.id === c.lineId)).length)

async function drop(conflict, again) {
  working.value = true
  try {
    await write(() => api.del(`${url}/lines/${conflict.lineId}`))
    if (again) await back()
    else await refresh()
  } catch (e) {
    ui.error(e.message)
    await refresh()
  } finally {
    working.value = false
  }
}

async function apply() {
  const n = changes.value.length
  const reviewed = data.value.revision
  const name = place.value.name
  const untouched = left.value.length
  const gone = changes.value.filter((c) => c.to === 0).map((c) => c.name)
  const fixed = changes.value.filter((c) => c.to !== 0).map((c) => `${c.name} (${c.from} → ${c.to})`)
  const points = [
    n ? '' : 'Your count matches the records, so no quantity changes.',
    gone.length ? `Quantity becomes 0 here: ${someNames(gone)}. HomeHoard does not delete ${gone.length === 1 ? 'it' : 'them'}.` : '',
    fixed.length ? `New quantity here: ${someNames(fixed)}.` : '',
    untouched ? `Not counted, no change: ${nOf(untouched, 'item')}.` : '',
    n ? 'You cannot undo this.' : '',
  ].filter(Boolean)
  const ok = await confirm({
    title: n ? `Apply ${nOf(n, 'change')} to ${name}?` : `Finish counting ${name}?`,
    points, confirmLabel: n ? `Apply ${nOf(n, 'change')}` : 'Finish count',
  })
  if (!ok) return
  working.value = true
  try {
    data.value = await write(() => api.post(`${url}/apply`, { revision: reviewed }))
    ui.toast(n ? `${nOf(n, 'quantity', 'quantities')} changed` : 'Count finished')
    window.scrollTo?.(0, 0)
  } catch (e) {
    ui.error(e.message)
    await refresh() // shows which rows changed, or that someone else applied it
  } finally {
    working.value = false
  }
}

async function discard() {
  if (!(await confirm({
    title: `Discard the count of ${place.value.name}?`,
    body: 'This deletes your count. No quantity changes.',
    confirmLabel: 'Discard count', danger: true,
  }))) return
  working.value = true
  try {
    await write(() => api.del(url))
  } catch (e) {
    ui.error(e.message)
    working.value = false
    await refresh()
    return
  }
  rows.value.forEach((r) => writeDraft(countId, r.holdingId, null))
  ui.toast('Count discarded. No quantity changed.')
  router.push('/stocktakes')
}

async function countOther(kind, id) {
  try {
    await startStocktake(router, kind, id)
  } catch (e) {
    ui.error(e.message)
  }
}
</script>

<template>
  <div v-if="loading" class="card"><div class="skeleton" style="height:240px"></div></div>
  <template v-else-if="notFound">
    <ErrorState message="This count was discarded or never existed." @retry="reload" />
    <div style="margin-top:12px"><router-link to="/stocktakes">Go to stocktake</router-link></div>
  </template>
  <ErrorState v-else-if="error" :message="error" @retry="reload" />
  <template v-else-if="data">
    <div class="breadcrumb" style="margin-bottom:10px">
      <router-link to="/stocktakes">Stocktake</router-link>
      <span class="sep">/</span>
      <router-link :to="placeLink(place)">{{ placeName(place) }}</router-link>
    </div>

    <!-- Finished -->
    <template v-if="!open">
      <div class="page-head">
        <h1>{{ place.name }} counted</h1>
        <span class="badge ok">Applied {{ dateTime(data.finishedAt) }}</span>
        <div class="grow"></div>
        <button class="secondary" @click="countOther(place.kind, place.id)">Count again</button>
        <router-link class="btn" :to="placeLink(place)">Open {{ place.kind }}</router-link>
      </div>
      <div class="card">
        <h2>{{ changes.length ? nOf(changes.length, 'quantity', 'quantities') + ' changed' : 'No quantity changed' }}</h2>
        <p class="muted" style="margin-top:0">{{ data.counted }} counted in total.</p>
        <ul class="changes">
          <li v-for="c in changes" :key="c.lineId">
            <span class="fill"><router-link :to="'/items/' + c.itemId">{{ c.name }}</router-link> <span v-if="c.hidden" class="badge">🔒 Hidden</span>
              <span v-if="c.bin" class="muted txt-sm"> · 🗃️ {{ c.bin }}</span></span>
            <span class="num">{{ c.from }} → <strong>{{ c.to }}</strong></span>
          </li>
        </ul>
      </div>
      <div v-if="data.skipped.length" class="card">
        <h2>{{ nOf(data.skipped.length, 'count') }} not applied</h2>
        <p class="muted" style="margin-top:0">These items were hidden from the person who applied this count, so their quantities did not change. Unlock the vault, then count again.</p>
        <ul class="changes">
          <li v-for="c in data.skipped" :key="c.lineId">
            <span class="fill"><router-link :to="'/items/' + c.itemId">{{ c.name }}</router-link> <span v-if="c.hidden" class="badge">🔒 Hidden</span></span>
            <span class="num">counted {{ c.to }}</span>
          </li>
        </ul>
      </div>
    </template>

    <!-- Review -->
    <template v-else-if="step === 'review'">
      <div class="page-head">
        <h1>Review {{ place.name }}</h1>
        <div class="grow"></div>
        <button class="secondary" @click="back">Back to counting</button>
      </div>

      <div v-if="conflicts.length" class="card conflicts" role="alert">
        <h2>{{ nOf(conflicts.length, 'item') }} changed since you counted</h2>
        <p class="muted" style="margin-top:0">First select what to do with each item. Then you can apply the count.</p>
        <ul class="changes">
          <li v-for="c in conflicts" :key="c.lineId">
            <span class="fill"><strong>{{ c.name }}</strong> <span v-if="c.hidden" class="badge">🔒 Hidden</span><span v-if="c.bin" class="muted txt-sm"> · 🗃️ {{ c.bin }}</span>
              <span class="muted txt-sm" style="display:block">{{ c.message }} You counted {{ c.to }}.</span></span>
            <span class="row settle">
              <button v-if="c.reason === 'changed'" class="secondary" :disabled="working"
                      :aria-label="`Count again: ${c.name}`" @click="drop(c, true)">Count again</button>
              <button class="ghost" :disabled="working" :aria-label="`Leave out: ${c.name}`"
                      @click="drop(c, false)">Leave out</button>
            </span>
          </li>
        </ul>
      </div>

      <div class="card">
        <h2>{{ changes.length ? nOf(changes.length, 'quantity', 'quantities') + ' will change' : 'No quantity will change' }}</h2>
        <p v-if="!changes.length" class="muted m-0">{{ done.length ? 'Your count matches the records.' : 'You have not counted any items yet.' }}</p>
        <ul class="changes">
          <li v-for="c in changes" :key="c.lineId">
            <span class="fill"><strong>{{ c.name }}</strong> <span v-if="c.hidden" class="badge">🔒 Hidden</span><span v-if="c.bin" class="muted txt-sm"> · 🗃️ {{ c.bin }}</span></span>
            <span class="badge" :class="c.to ? 'warn' : 'danger'">{{ c.to ? difference(c) : 'Missing' }}</span>
            <span class="num">{{ c.from }} → <strong>{{ c.to }}</strong></span>
          </li>
        </ul>
      </div>

      <div class="card">
        <h2>No change</h2>
        <p class="m-0">{{ matching }} counted as expected.</p>
        <details v-if="left.length">
          <summary>{{ nOf(left.length, 'item') }} not counted. HomeHoard does not treat {{ left.length === 1 ? 'it' : 'them' }} as missing.</summary>
          <ul class="names"><li v-for="r in left" :key="r.holdingId">{{ r.name }} <span v-if="r.hidden" class="badge">🔒 Hidden</span><span v-if="r.bin" class="muted"> · 🗃️ {{ r.bin }}</span></li></ul>
        </details>
        <p v-if="lent.length" class="m-0">{{ nOf(lent.length, 'item') }} lent out.</p>
      </div>

      <button class="apply" :disabled="working || !!conflicts.length || !done.length" @click="apply">
        {{ working ? 'Saving…' : changes.length ? `Apply ${nOf(changes.length, 'change')}` : 'Finish count' }}
      </button>
    </template>

    <!-- Counting -->
    <template v-else>
      <div class="page-head">
        <h1>Count {{ place.name }}</h1>
        <div class="grow"></div>
        <button class="secondary" :disabled="working" @click="discard">Discard</button>
      </div>

      <div v-if="place.subLocations?.length" class="card subs">
        <p>This count does not include {{ nOf(place.subLocations.length, 'sub-location') }}. Count each one separately:</p>
        <div class="row wrap">
          <button v-for="l in place.subLocations" :key="l.id" class="secondary" :aria-label="`Count ${l.name}`"
                  @click="countOther('location', l.id)">📍 {{ l.name }}</button>
        </div>
      </div>

      <EmptyState v-if="!rows.length" icon="📭" title="Nothing to count here"
                  hint="Put items here first, then count them.">
        <router-link class="btn" :to="placeLink(place)">Open {{ place.name }}</router-link>
      </EmptyState>
      <template v-else>
        <div class="progress">
          <div class="fill">
            <strong aria-live="polite">{{ done.length }} of {{ here.length }} counted</strong>
            <progress :value="done.length" :max="here.length || 1" aria-hidden="true"></progress>
          </div>
          <button class="secondary" :aria-expanded="scanning ? 'true' : 'false'" @click="toggleScan">📷 Scan</button>
          <button :disabled="!done.length || saving" @click="review">Review</button>
        </div>

        <StocktakeScanner v-if="scanning" :handle="onScan" :message="said" @close="toggleScan">
          <ul v-if="matched.length" class="list boxed">
            <StocktakeRow v-for="r in matched" :key="r.holdingId" :count-id="countId" :row="r" :busy="!!busy[r.holdingId]"
                          :mark="(body) => mark(r, body)" @clear="clear(r)" />
          </ul>
        </StocktakeScanner>

        <TabBar>
          <button class="tab" :class="tab === 'todo' && 'active'" @click="show('todo')">To count <span class="badge">{{ left.length }}</span></button>
          <button class="tab" :class="tab === 'done' && 'active'" @click="show('done')">Counted <span class="badge">{{ done.length }}</span></button>
        </TabBar>
        <input v-if="here.length > 15" v-model="find" type="search" class="find" aria-label="Find an item in this count"
               placeholder="Find an item in this count…" />

        <div v-if="listed.length" class="card card-flush">
          <ul class="list">
            <StocktakeRow v-for="r in listed" :key="r.holdingId" :count-id="countId" :row="r" :busy="!!busy[r.holdingId]"
                          :mark="(body) => mark(r, body)" @clear="clear(r)" />
          </ul>
        </div>
        <div v-else-if="find.trim()" class="card muted">Nothing here matches “{{ find.trim() }}”.</div>
        <div v-else-if="tab === 'done'" class="card muted">You have not counted any items yet. Go to To count and mark an item.</div>
        <div v-else-if="done.length" class="card muted">You counted every item here. Select Review to apply the changes.</div>

        <div v-if="lent.length" class="card lent">
          <h2>Lent out, not counted</h2>
          <ul class="changes">
            <li v-for="r in lent" :key="r.holdingId">
              <span class="fill"><strong>{{ r.name }}</strong>
                <span class="muted txt-sm" style="display:block">{{ r.lentTo ? `With ${r.lentTo}` : 'Checked out' }}</span></span>
              <button class="secondary" :disabled="working" :aria-label="`Check in: ${r.name}`" @click="checkIn(r)">Check in</button>
            </li>
          </ul>
        </div>
      </template>
    </template>
  </template>
</template>

<style scoped>
.progress {
  position: sticky; top: var(--topbar-h); z-index: 15;
  display: flex; align-items: center; gap: 10px; margin-bottom: 16px; padding: 10px 14px;
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-sm); box-shadow: var(--shadow);
}
.progress button { min-height: 44px; }
.fill { flex: 1; min-width: 0; overflow-wrap: anywhere; }
progress { display: block; width: 100%; height: 6px; margin-top: 4px; accent-color: var(--accent); }
.tab { min-height: 44px; }
.find { margin-bottom: 12px; min-height: 44px; }
ul { list-style: none; margin: 0; padding: 0; }
.list.boxed { border: 1px solid var(--border); border-radius: var(--radius-sm); margin-bottom: 12px; overflow: hidden; }
.changes li {
  display: flex; align-items: center; flex-wrap: wrap; gap: 6px 12px; min-height: 48px;
  padding: 8px 0; border-top: 1px solid var(--border);
}
.changes li:first-child { border-top: none; }
.changes button { min-height: 44px; }
.num { font-variant-numeric: tabular-nums; white-space: nowrap; }
.settle { gap: 6px; }
/* The reason needs the width: on a phone the two buttons go under it. */
.conflicts .fill { flex-basis: 240px; }
.conflicts { border-left: 3px solid var(--warning); }
.lent { margin-top: 16px; }
.subs { margin-bottom: 16px; padding: 12px 16px; }
.subs p { margin: 0 0 8px; }
.subs .row { gap: 8px; }
.subs button { min-height: 44px; white-space: normal; overflow-wrap: anywhere; }
summary { min-height: 44px; display: list-item; align-content: center; cursor: pointer; }
.names { padding: 0 0 8px 16px; }
.names li { padding: 4px 0; }
.apply { width: 100%; max-width: 420px; min-height: 48px; margin-top: 16px; justify-content: center; }
</style>
