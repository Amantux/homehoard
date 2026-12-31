<script setup>
import { ref, onMounted, onUnmounted, computed, watch, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, apiUrl } from '../api'
import { useUI } from '../stores/ui'
import { shortDate } from '../format'
import { COMPLETENESS_LABELS } from '../completeness'
import { loadReport, downloadReportCsv, reportEnvelope } from '../utils/report'
import { severityLabel } from '../utils/severityLabels'
import { indexById, pathString } from '../locationTree'
import EmptyState from '../components/EmptyState.vue'
import RowReason from '../components/RowReason.vue'

const ui = useUI()
const route = useRoute()
const router = useRouter()
const report = ref(null)
const loading = ref(true)
const error = ref('')

// The report is whatever the registry names for the id: /report is the household
// inventory, /reports/<id> is a chosen registered report. The backend builds it
// from the registry, so the frontend just asks for the id it was given.
const reportId = computed(() => route.params.id || 'inventory')

// Only the report about missing information can be narrowed to one gap.
const canFilterGaps = computed(() => reportId.value === 'completeness')

// The filters live in the URL, so a filtered report can be linked and reloaded.
// The backend applies them, to the page and the CSV alike.
const filters = computed(() => {
  const out = {}
  for (const key of canFilterGaps.value ? ['location', 'label', 'missing'] : ['location', 'label']) if (route.query[key]) out[key] = String(route.query[key])
  return out
})
const filtered = computed(() => Object.keys(filters.value).length > 0)
const query = computed(() => (filtered.value ? '?' + new URLSearchParams(filters.value) : ''))
function setFilter(key, value) {
  const next = { ...route.query }
  if (value) next[key] = value
  else delete next[key]
  router.replace({ path: route.path, query: next })
}
function clearFilters() { router.replace({ path: route.path }) }

let seq = 0
async function load({ quiet = false } = {}) {
  const mine = ++seq // a newer filter choice wins over a slow older answer
  if (!quiet) { loading.value = true; error.value = '' }
  try {
    const next = await loadReport(reportId.value, query.value)
    if (mine !== seq) return
    report.value = next
    if (next.title) document.title = next.title + ' · HomeHoard'
    if (next.filterable) loadFilterOptions()
  } catch (e) {
    if (mine !== seq) return
    if (quiet) ui.error('Cannot load the report again. ' + (e.message || 'Try again.'))
    else error.value = e.message || 'Try again.'
  } finally {
    if (mine === seq) loading.value = false
  }
}
onMounted(load)
watch(query, () => load())

const locations = ref([])
const labels = ref([])
let optionsAsked = false
async function loadFilterOptions() {
  if (optionsAsked) return
  optionsAsked = true
  try {
    const [locs, labs] = await Promise.all([api.get('/locations'), api.get('/labels')])
    const byId = indexById(locs)
    locations.value = locs.map((l) => ({ id: l.id, name: pathString(l, byId) }))
      .sort((a, b) => a.name.localeCompare(b.name))
    labels.value = labs
  } catch (e) {
    optionsAsked = false
    ui.error('Cannot load the filters. ' + (e.message || 'Try again.'))
  }
}
const title = computed(() => report.value?.title || 'Report')
// What the numbers cover, also on paper, where the filter fields do not print.
const filterText = computed(() => {
  const f = report.value?.filters || {}
  return [f.location && `Location: ${f.location.name}, with its sub-locations`,
    f.label && `Label: ${f.label.name}`, f.missing && COMPLETENESS_LABELS[f.missing.id]].filter(Boolean).join(' · ')
})

const env = computed(() => reportEnvelope(report.value))
const cur = computed(() => (env.value.currency || 'usd').toUpperCase())
function money(v) {
  try { return new Intl.NumberFormat(undefined, { style: 'currency', currency: cur.value }).format(v || 0) }
  catch (e) { return (v || 0).toFixed(2) }
}
// The report's overall completeness / severity, phrased for the polite
// live region that announces it as soon as the report loads.
const reportDigest = computed(() => {
  const s = report.value?.summary
  const w = s?.warranty || {}
  const total = (w.lifetime || 0) + (w.active || 0) + (w.expiring || 0) + (w.expired || 0) + (w.none || 0)
  const attention = (w.expiring || 0) + (w.expired || 0)
  if (!s || total === 0) return 'Inventory report: nothing needs attention'
  const plural = attention === 1 ? 'warranty needs' : 'warranties need'
  return `Inventory report: ${attention} ${plural} attention`
})

// Labels for the needs-attention list. The backend sends kind warranty /
// checkoutDue and bucket expired / thisWeek / thisMonth; anything unknown
// falls back to the raw value rather than blanking the cell.
const KIND_LABEL = { warranty: 'Warranty', checkoutDue: 'Lent out' }
const BUCKET_LABEL = { expired: 'Expired', thisWeek: 'This week', thisMonth: 'This month' }
// A loan past its date is overdue, as on the dashboard; only a warranty expires.
function dueLabel(e) {
  if (e.kind === 'checkoutDue' && e.bucket === 'expired') return severityLabel('overdue')
  return BUCKET_LABEL[e.bucket] || e.bucket
}

// The expiring section is newer than some payloads; read its counts through
// optional chaining so an older report still renders. The total decides
// between the due table and the single "Nothing due" line.
const expiringTotal = computed(() => {
  const c = report.value?.expiring?.counts
  return (c?.expired ?? 0) + (c?.thisWeek ?? 0) + (c?.thisMonth ?? 0)
})

const generated = computed(() => {
  const d = env.value.generatedAt
  return d ? new Date(d).toLocaleString() : ''
})
const photoItems = computed(() => (report.value?.items || []).filter((i) => i.imageId))
// Only the inventory report carries the valuation payload shape (summary with the
// value/insured/warranty numbers plus item rows). The other reports ship their table
// (``columns`` + ``rows``, the same as their CSV), drawn below; so a chosen report that is not the household inventory must not run the
// valuation template over them. The check keys on the valuation numbers
// (``summary.totalValue``) rather than merely having a ``summary`` + ``items``,
// because the narrower reports also ship a ``summary`` with their own fields.
const isInventory = computed(() => !!(report.value?.summary && typeof report.value.summary.totalValue === 'number' && Array.isArray(report.value.items)))

// Data-completeness: the key facts the report treats as the shape of a complete
// item, plus the missing-field counts the backend already computed. A field with
// no missing entries simply isn't listed; the card's empty state covers the
// nothing-missing case. The vocabulary itself lives in ../completeness so the
// item-list filter and this card can never drift apart.
const missingFields = computed(() => {
  const comp = report.value?.summary?.completeness || {}
  const out = []
  for (const key of Object.keys(COMPLETENESS_LABELS)) {
    const entry = comp[key] || {}
    const count = entry.count || 0
    if (!count) continue
    out.push({ key, label: COMPLETENESS_LABELS[key], count })
  }
  return out
})

// Attention: the ranked rows the backend puts in the report summary — one per
// item whose warranty lapsed/approaches, that is still checked out past its due
// date, or whose key facts are missing. The backend orders them expired, then
// expiring, then overdue/incomplete, due date within a level; we only render.
// Items that only lack information are not alerts: in a new household that is nearly
// every item. The Missing information card counts them.
const SEV_CLASS = { expired: 'sev-danger', overdue: 'sev-danger', expiring: 'sev-expiring' }
const allAttention = computed(() => report.value?.summary?.attention || [])
const attention = computed(() => allAttention.value.filter((r) => r.severity !== 'incomplete'))
function sevClass(s) { return SEV_CLASS[s] || 'sev-incomplete' }
const gapsLink = (extra) => ({ path: '/reports/completeness', query: { ...filters.value, ...extra } })
// The item list has no sub-location filter, so a report for a location links to the
// filtered report about gaps instead.
function gapLink(key) {
  const { location, label } = filters.value
  return location ? gapsLink({ missing: key }) : { path: '/items', query: { missing: key, ...(label && { label }) } }
}

// One cell of a generic report table, as text.
function cell(value, kind) {
  if (kind === 'list') return (value || []).join(', ') || '—'
  if (kind === 'money') return money(value)
  if (kind === 'date') return shortDate(value)
  return value === '' || value === null || value === undefined ? '—' : String(value)
}
// The first column names the row; it is the heading of its card on a phone.
const otherColumns = computed(() => (report.value?.columns || []).slice(1))
const nameKey = computed(() => report.value?.columns?.[0]?.key)

let closed = false
onUnmounted(() => { closed = true })

// ── Mark as insured ──────────────────────────────────────────────────────────
const itemList = ref(null)
const saving = new Set() // the ids on their way: no second tap
function goToItemList() {
  itemList.value?.scrollIntoView({ block: 'start' })
  itemList.value?.focus({ preventScroll: true })
}
// `box` is the checkbox, which shows the new state before the server has agreed.
async function setInsured(it, insured, box = null) {
  if (saving.has(it.id)) { if (box) box.checked = !insured; return }
  saving.add(it.id)
  try {
    await api.patch('/items/' + it.id, { insured })
    const what = insured ? 'marked as insured' : 'marked as not insured'
    ui.toast(`${it.name}: ${what}`, 'success', box
      ? { action: { label: 'Undo', run: () => setInsured(it, !insured) } } : {})
    // The totals are the server's. The toast can outlive the page.
    if (!closed) await load({ quiet: true })
  } catch (e) {
    if (box) box.checked = !insured
    ui.error('Cannot change this item. ' + (e.message || 'Try again.'))
  } finally {
    saving.delete(it.id)
  }
}

// ── Used it up: one tap on the digest's expiring rows ───────────────────────
// The digest report's expiringSoon section — food and medicine expiry — is the
// one place a report row knows how much stock an expiring item has. The
// flattened table row does not carry the count and gains no field for this, so
// the tap reads it from the section. Only that section names expiry rows:
// warranty expiry lives in warrantyExpiringSoon and the stale report, and the
// inventory report's expiring section is warranty and checkout dues — none of
// them get the action, because consuming warranty stock is not what this is.
const expiringSoonById = computed(() => {
  const out = {}
  for (const r of report.value?.expiringSoon || []) out[r.id] = r
  return out
})
const consuming = new Set() // the ids on their way: no second tap (the saving pattern above)
const multiPlaced = ref({}) // item id -> true once the server refused a tap (409), as in Restock.vue

async function useItUp(row) {
  if (consuming.has(row.id)) return
  consuming.add(row.id)
  try {
    // The row carries the number the tap posts; the endpoint does the
    // arithmetic. The report reloads as a whole — the used-up row is gone from
    // the digest, and the totals are the server's.
    await api.post('/items/' + row.id + '/consume', { quantity: row.quantity })
    ui.toast(`${row.name}: used it up`, 'success')
    // The totals are the server's. The toast can outlive the page.
    if (!closed) await load({ quiet: true })
  } catch (e) {
    if (e.status === 409) {
      // Several placements: the row falls back to its link to the item page,
      // exactly as the restock rows do.
      multiPlaced.value[row.id] = true
      ui.toast(`"${row.name}" is in more than one place. Edit its placements to change the quantity.`, 'info')
      await nextTick()
      document.getElementById(`placements-${row.id}`)?.focus() // the button it replaced had focus
    } else {
      ui.error('Cannot use this item. ' + (e.message || 'Try again.'))
    }
  } finally {
    consuming.delete(row.id)
  }
}

function printPage() { window.print() }
async function downloadCsv() {
  try { await downloadReportCsv(reportId.value, query.value) }
  catch (e) { ui.error('Cannot download the CSV file.') }
}
</script>

<template>
  <div class="page-head">
    <h1>{{ title }}</h1>
    <div class="grow"></div>
    <div class="no-print" style="display:flex;flex-wrap:wrap;gap:8px">
      <button class="secondary" @click="downloadCsv">⬇️ CSV</button>
      <button @click="printPage">🖨️ Print / Save as PDF</button>
    </div>
  </div>

  <p v-if="report?.description" class="muted" style="margin:-8px 0 16px">{{ report.description }}</p>

  <div v-if="report?.filterable || filtered" class="toolbar no-print">
    <label class="field report-filter">
      <span>Location (with sub-locations)</span>
      <select :value="filters.location || ''" @change="setFilter('location', $event.target.value)">
        <option value="">All locations</option>
        <option v-for="l in locations" :key="l.id" :value="l.id">{{ l.name }}</option>
      </select>
    </label>
    <label class="field report-filter">
      <span>Label</span>
      <select :value="filters.label || ''" @change="setFilter('label', $event.target.value)">
        <option value="">All labels</option>
        <option v-for="l in labels" :key="l.id" :value="l.id">{{ l.name }}</option>
      </select>
    </label>
    <label v-if="canFilterGaps" class="field report-filter">
      <span>Missing information</span>
      <select :value="filters.missing || ''" @change="setFilter('missing', $event.target.value)">
        <option value="">Any</option>
        <option v-for="(name, key) in COMPLETENESS_LABELS" :key="key" :value="key">{{ name }}</option>
      </select>
    </label>
    <button v-if="filtered" class="secondary" @click="clearFilters">Clear filters</button>
  </div>
  <p v-if="filterText && !loading && !error" class="filter-text"><strong>{{ filterText }}</strong></p>

  <div v-if="loading" class="card muted">Loading the report…</div>

  <div v-else-if="error" class="card" style="border-color:var(--danger)">
    <strong>Cannot load the report.</strong> <span class="muted">{{ error }}</span>
    <button class="secondary sm no-print" style="margin-left:8px" @click="load()">Retry</button>
  </div>

  <div v-else-if="filtered && report && isInventory && report.summary.totalItems === 0" class="card">
    <EmptyState icon="🔍" title="No items here" hint="No item has this location and label. Change or clear the filters." />
  </div>

  <div v-else-if="report && isInventory && report.summary.totalItems === 0" class="card">
    <h2>No items yet</h2>
    <p class="muted">Add items with a purchase price. The report then shows their value for your insurer.</p>
    <router-link to="/items" class="no-print"><button>Go to items</button></router-link>
  </div>

  <div v-else-if="report && isInventory" class="report">
    <p class="muted" style="margin-top:-4px">Value = purchase price × quantity · created {{ generated }}</p>

    <!-- Polite live region: screen readers announce the report's overall
         completeness / severity as soon as it loads. -->
    <p class="visually-hidden" aria-live="polite">{{ reportDigest }}</p>

    <!-- Summary -->
    <div class="sum-grid">
      <div class="sum"><div class="v">{{ money(report.summary.totalValue) }}</div><div class="l">Total value</div></div>
      <div class="sum"><div class="v">{{ money(report.summary.insuredValue) }}</div><div class="l">Insured ({{ report.summary.insuredCount }} items)</div></div>
      <div class="sum"><div class="v">{{ money(report.summary.uninsuredValue) }}</div><div class="l">Not insured</div></div>
      <div class="sum"><div class="v">{{ report.summary.totalItems }}</div><div class="l">Items</div></div>
    </div>
    <p v-if="report.summary.completeness?.value?.count" class="muted no-print">
      {{ report.summary.completeness.value.count === 1 ? '1 item has' : `${report.summary.completeness.value.count} items have` }} no value,
      so the total value is too low.
      <router-link :to="gapLink('value')">Add prices</router-link>
    </p>
    <p v-if="!report.summary.insuredCount" class="muted no-print">
      No item is marked as insured. To mark items, select Insured in the
      <button type="button" class="linklike" @click="goToItemList">list of items</button>.
    </p>

    <div class="duo">
      <div class="card">
        <strong>Warranty:</strong>
        <span class="chip">{{ report.summary.warranty.active + report.summary.warranty.lifetime }} covered by a warranty</span>
        <span class="chip">{{ report.summary.warranty.expiring }} expiring soon</span>
        <span class="chip">{{ report.summary.warranty.expired }} expired</span>
        <span class="chip">{{ report.summary.warranty.none }} with no warranty date</span>
      </div>

      <div class="card">
        <strong>Missing information:</strong>
        <span v-if="!missingFields.length" class="chip">✓ No information missing</span>
        <div v-if="missingFields.length" class="gap-links">
          <router-link v-for="f in missingFields" :key="f.key" :to="gapLink(f.key)"
                       :class="{ first: f.key === 'value' }">{{ f.label }}: {{ f.count }}</router-link>
        </div>
      </div>
    </div>

    <!-- "Hidden" marks do not print: a report on paper goes to other people. -->
    <!-- Attention: what needs the household's eye right now, most urgent first -->
    <div class="card">
      <h2>Needs attention</h2>
      <div v-if="!attention.length" class="muted">Nothing needs attention.</div>
      <ul v-else class="attention-list">
        <li v-for="r in attention" :key="r.id" class="row attention-row">
          <span class="chip" :class="sevClass(r.severity)">{{ severityLabel(r.severity) }}</span>
          <router-link :to="'/items/' + r.id">{{ r.name }}</router-link>
          <span v-if="r.hidden" class="badge no-print">🔒 Hidden</span>
          <span class="muted">{{ r.gap }}</span>
        </li>
      </ul>
    </div>

    <!-- Warranties about to lapse and loans about to fall due -->
    <div class="card needs-attention">
      <h2>Due dates</h2>
      <div class="sum-grid">
        <div class="sum"><div class="v">{{ report.expiring?.counts?.expired ?? 0 }}</div><div class="l">Expired or overdue</div></div>
        <div class="sum"><div class="v">{{ report.expiring?.counts?.thisWeek ?? 0 }}</div><div class="l">This week</div></div>
        <div class="sum"><div class="v">{{ report.expiring?.counts?.thisMonth ?? 0 }}</div><div class="l">This month</div></div>
      </div>
      <div v-if="expiringTotal > 0" class="table-scroll" role="region" aria-label="Due dates" tabindex="0">
        <table class="phone-cards">
          <thead><tr><th>Item</th><th>Kind</th><th>Date</th><th>State</th></tr></thead>
          <tbody>
            <tr v-for="e in report.expiring?.items || []" :key="`${e.kind}-${e.id}-${e.due}`">
              <td><router-link :to="`/items/${e.id}`">{{ e.name }}</router-link> <span v-if="e.hidden" class="badge no-print">🔒 Hidden</span></td>
              <td data-label="Kind">{{ KIND_LABEL[e.kind] || e.kind }}</td>
              <td data-label="Date">{{ shortDate(e.due) }}</td>
              <td data-label="State">{{ dueLabel(e) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-else class="muted">Nothing due</p>
    </div>

    <!-- Breakdowns -->
    <div class="cols">
      <div class="card">
        <h2>By location</h2>
        <div v-if="report.byLocation.length" class="table-scroll" role="region" aria-label="By location" tabindex="0">
          <table>
            <thead><tr><th>Location</th><th class="num">Items</th><th class="num">Value</th></tr></thead>
            <tbody>
              <tr v-for="b in report.byLocation" :key="b.id || b.name"><td>{{ b.name }}</td><td class="num">{{ b.count }}</td><td class="num">{{ money(b.value) }}</td></tr>
            </tbody>
          </table>
        </div>
        <p v-else class="muted">No items have a location.</p>
      </div>
      <div class="card">
        <h2>By label</h2>
        <div v-if="report.byLabel.length" class="table-scroll" role="region" aria-label="By label" tabindex="0">
          <table>
            <thead><tr><th>Label</th><th class="num">Items</th><th class="num">Value</th></tr></thead>
            <tbody>
              <tr v-for="b in report.byLabel" :key="b.name"><td>{{ b.name }}</td><td class="num">{{ b.count }}</td><td class="num">{{ money(b.value) }}</td></tr>
            </tbody>
          </table>
        </div>
        <p v-else class="muted">No items have a label.</p>
      </div>
    </div>

    <!-- Full item list -->
    <div class="card">
      <h2 ref="itemList" tabindex="-1">Items ({{ report.items.length }})</h2>
      <div class="table-scroll" role="region" aria-label="Items" tabindex="0">
        <table class="items phone-cards">
          <thead><tr>
            <th>Item</th><th>Location</th><th>Serial</th><th>Purchased</th>
            <th class="num">Qty</th><th class="num">Unit</th><th class="num">Value</th><th>Insured</th><th>Warranty</th>
          </tr></thead>
          <tbody>
            <tr v-for="it in report.items" :key="it.id">
              <td>
                <strong>{{ it.name }}</strong> <span v-if="it.hidden" class="badge no-print">🔒 Hidden</span>
                <RowReason :reason="it.reason" :row="it" />
              </td>
              <td data-label="Location" class="txt">{{ it.locationPath || it.location || '—' }}</td>
              <td data-label="Serial" class="muted txt">{{ it.serialNumber || '—' }}</td>
              <td data-label="Purchased">{{ shortDate(it.purchaseDate) }}</td>
              <td data-label="Quantity" class="num">{{ it.quantity }}</td>
              <td data-label="Unit price" class="num">{{ money(it.purchasePrice) }}</td>
              <td data-label="Value" class="num">{{ money(it.lineValue) }}</td>
              <td data-label="Insured">
                <label class="insured">
                  <input type="checkbox" class="no-print" :checked="it.insured"
                         :aria-label="`${it.name} is insured`" @change="setInsured(it, $event.target.checked, $event.target)" />
                  <span aria-hidden="true">{{ it.insured ? 'Yes' : 'No' }}</span>
                </label>
              </td>
              <td data-label="Warranty"><span>{{ severityLabel(it.warrantyStatus) }}</span></td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- Photo appendix -->
    <div class="card" v-if="photoItems.length">
      <h2>Photos ({{ photoItems.length }})</h2>
      <div class="photos">
        <figure v-for="it in photoItems" :key="it.id">
          <img :src="apiUrl('/documents/' + it.imageId)" alt="" loading="lazy"
            @error="$event.target.style.display='none'" />
          <figcaption>{{ it.name }} <span v-if="it.hidden" class="badge no-print">🔒 Hidden</span> · {{ money(it.lineValue) }}</figcaption>
        </figure>
      </div>
    </div>
  </div>

  <div v-else-if="!report?.rows?.length" class="card">
    <EmptyState v-if="filtered" icon="🔍" title="Nothing to show" hint="No item in this report matches these filters. Change or clear the filters." />
    <EmptyState v-else icon="✨" title="Nothing to show" hint="No item belongs in this report now." />
  </div>

  <!-- Every other report: its own table, the same columns and rows as its CSV. -->
  <div v-else class="card report">
    <p class="muted" style="margin-top:0">{{ report.rows.length }} row{{ report.rows.length === 1 ? '' : 's' }} · created {{ generated }}</p>
    <div class="table-scroll" role="region" :aria-label="title" tabindex="0">
      <table class="phone-cards">
        <thead><tr>
          <th v-for="c in report.columns" :key="c.key" :class="{ num: c.kind === 'money' }">{{ c.label }}</th>
        </tr></thead>
        <tbody>
          <tr v-for="(row, n) in report.rows" :key="n">
            <td>
              <router-link v-if="row.itemId" :to="'/items/' + row.itemId"><strong>{{ row[nameKey] }}</strong></router-link>
              <strong v-else>{{ row[nameKey] }}</strong>
              <span v-if="row.hidden" class="badge no-print">🔒 Hidden</span>
              <!-- The digest's expiringSoon rows (food and medicine expiry): one
                   tap uses up the stock, and the row leaves the report on the
                   reload. The row's link to the item stays; a refused tap (409)
                   swaps the button for a link to the placements, exactly as the
                   restock rows do. Warranty rows never reach here. -->
              <template v-if="expiringSoonById[row.itemId]">
                <router-link v-if="multiPlaced[row.itemId]" :id="'placements-' + row.itemId" class="no-print"
                             :to="'/items/' + row.itemId">Edit placements</router-link>
                <button v-else type="button" class="secondary sm no-print row-use"
                        :aria-label="`Used it up: all ${expiringSoonById[row.itemId].quantity} of ${row[nameKey]}`"
                        @click="useItUp(expiringSoonById[row.itemId])">Used it up</button>
              </template>
            </td>
            <td v-for="c in otherColumns" :key="c.key" :data-label="c.label" :class="{ num: c.kind === 'money', txt: c.kind === 'text' || c.kind === 'list' }">{{ cell(row[c.key], c.kind) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<style scoped>
.sum-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr)); gap:12px; margin-bottom:14px; }
.sum { border:1px solid var(--border); border-radius:8px; padding:14px 16px; background:var(--surface-2); }
.sum .v { font-size:clamp(1rem,4vw,1.5rem); overflow-wrap:anywhere; font-weight:650; font-variant-numeric:tabular-nums; }
.sum .l { color:var(--muted,#777); font-size:0.82rem; margin-top:2px; }
.cols { margin-top:16px; display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:14px; margin-bottom:16px; }
.cols > .card { margin-top:0; }
@media screen and (max-width:640px){ .cols{ grid-template-columns:minmax(0,1fr); } }
.duo { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:14px; margin-bottom:16px; }
.duo > .card { margin-top:0; }
@media screen and (max-width:640px){ .duo{ grid-template-columns:minmax(0,1fr); } }
table { width:100%; border-collapse:collapse; font-size:0.9rem; }
th, td { text-align:left; padding:5px 8px; border-bottom:1px solid var(--border,#eee); }
/* Long names break; a short word or a date in another column does not. */
td:first-child, td.txt, .attention-row > * { overflow-wrap:anywhere; }
td.txt { min-width:90px; }
td:first-child { min-width:120px; }
.cols td:first-child { min-width:60px; }
@media screen and (max-width:374px) { .cols th, .cols td { padding:5px 4px; } }
/* A wide table is a list of cards on a phone: each cell is a "Label  value" line. */
@media screen and (max-width:640px) {
  .phone-cards, .phone-cards tbody, .phone-cards tr { display:block; }
  .phone-cards thead { position:absolute; width:1px; height:1px; overflow:hidden; clip-path:inset(50%); }
  .phone-cards tr { padding:10px 0; border-bottom:1px solid var(--border); }
  .phone-cards tr:last-child { border-bottom:none; }
  .phone-cards td { display:flex; justify-content:space-between; gap:12px; padding:3px 0; border:none; text-align:right; overflow-wrap:anywhere; min-width:0; }
  .phone-cards td:first-child { display:block; text-align:left; font-size:1rem; }
  .phone-cards td:first-child a { display:flex; align-items:center; min-height:44px; }
  .phone-cards td::before { content:attr(data-label); color:var(--muted); text-align:left; flex:none; }
  .phone-cards td:first-child::before { content:none; }
}
.report-filter { margin:0; flex:1 1 200px; max-width:320px; min-width:0; }
.toolbar { align-items:flex-end; }
.filter-text { margin:0 0 12px; overflow-wrap:anywhere; }
.gap-links { display:flex; flex-wrap:wrap; gap:0 18px; margin-top:6px; }
.gap-links a { white-space:nowrap; display:inline-flex; align-items:center; min-height:32px; }
/* The 'used it up' tap lives in the row's name cell, beside its link. */
.row-use { margin-left:6px; }
@media (pointer:coarse) { .page-head button, .toolbar button, .toolbar select, .row-use { min-height:44px; } .gap-links a, .attention-row > a { display:inline-flex; align-items:center; min-height:44px; } }
.gap-links .first { flex-basis:100%; font-weight:600; }
.linklike { display:inline; padding:0; border:none; background:none; color:var(--accent); font:inherit; }
.linklike:hover { background:none; text-decoration:underline; }
.insured { display:inline-flex; align-items:center; gap:6px; min-height:32px; cursor:pointer; }
.insured input { width:18px; height:18px; margin:0; }
@media (pointer:coarse) { .insured { min-height:44px; } .linklike { min-height:44px; } }
.num { text-align:right; font-variant-numeric:tabular-nums; }
.chip { display:inline-block; margin-right:6px; padding:2px 8px; border-radius:999px; background:var(--surface-2); font-size:0.8rem; }
.chip.sev-danger { background: var(--danger); color: #fff; }
.chip.sev-expiring { background: var(--warning); color: #fff; }
.chip.sev-incomplete { background: var(--surface-2); color: var(--muted); border:1px solid var(--border); }
.attention-list { list-style:none; margin:10px 0 0; padding:0; }
.attention-row { flex-wrap:wrap; gap:4px 10px; padding:4px 0; }
.photos { display:grid; grid-template-columns:repeat(auto-fill,minmax(150px,1fr)); gap:12px; }
.photos figure { margin:0; }
.photos img { width:100%; height:120px; object-fit:cover; border-radius:6px; border:1px solid var(--border); }
.photos figcaption { font-size:0.78rem; color:var(--muted,#777); margin-top:4px; }
</style>
