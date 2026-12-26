<script setup>
import { ref, onMounted, computed } from 'vue'
import { useRoute } from 'vue-router'
import { apiUrl } from '../api'
import { useUI } from '../stores/ui'
import { shortDate } from '../format'
import { COMPLETENESS_LABELS } from '../completeness'
import { loadReport, downloadReportCsv, reportEnvelope } from '../utils/report'
import { severityLabel } from '../utils/severityLabels'
import RowReason from '../components/RowReason.vue'

const ui = useUI()
const route = useRoute()
const report = ref(null)
const loading = ref(true)
const error = ref('')

// The report is whatever the registry names for the id: /report is the household
// inventory, /reports/<id> is a chosen registered report. The backend builds it
// from the registry, so the frontend just asks for the id it was given.
const reportId = computed(() => route.params.id || 'inventory')

async function load() {
  loading.value = true; error.value = ''
  try { report.value = await loadReport(reportId.value) }
  catch (e) { error.value = e.message || 'Cannot load the report.' }
  finally { loading.value = false }
}
onMounted(load)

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
const KIND_LABEL = { warranty: 'Warranty', checkoutDue: 'Checkout due' }
const BUCKET_LABEL = { expired: 'Expired', thisWeek: 'This week', thisMonth: 'This month' }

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
// value/insured/warranty numbers plus item rows). The attention / completeness /
// stale reports are narrower views over the same data and render through their own
// layouts, so a chosen report that is not the household inventory must not run the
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
// expiring, then stale/incomplete, due date within a level; we only render.
const SEV_CLASS = { expired: 'sev-expired', expiring: 'sev-expiring', stale: 'sev-stale', incomplete: 'sev-incomplete' }
const attention = computed(() => report.value?.summary?.attention || [])
function sevClass(s) { return SEV_CLASS[s] || 'sev-incomplete' }

function printPage() { window.print() }
async function downloadCsv() {
  try { await downloadReportCsv(reportId.value) }
  catch (e) { ui.error('Cannot download the CSV file.') }
}
</script>

<template>
  <div class="page-head">
    <h1>Inventory report</h1>
    <div class="grow"></div>
    <div class="no-print" style="display:flex;flex-wrap:wrap;gap:8px">
      <button class="secondary" @click="downloadCsv">⬇️ CSV</button>
      <button @click="printPage">🖨️ Print / Save as PDF</button>
    </div>
  </div>

  <div v-if="loading" class="card muted">Loading the report…</div>

  <div v-else-if="error" class="card" style="border-color:var(--danger)">
    <strong>Cannot load the report.</strong> <span class="muted">{{ error }}</span>
    <button class="secondary sm no-print" style="margin-left:8px" @click="load">Retry</button>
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
      <router-link :to="{ path: '/items', query: { missing: 'value' } }">Add prices</router-link>
    </p>
    <p v-if="!report.summary.insuredCount" class="muted no-print">
      No item is marked as insured. To mark items, select them in
      <router-link :to="{ path: '/items' }">Items</router-link>, then select More and Mark as insured.
    </p>

    <div class="duo">
      <div class="card">
        <strong>Warranty:</strong>
        <span class="chip">{{ report.summary.warranty.active + report.summary.warranty.lifetime }} covered</span>
        <span class="chip">{{ report.summary.warranty.expiring }} {{ severityLabel('expiringSoon') }}</span>
        <span class="chip">{{ report.summary.warranty.expired }} {{ severityLabel('expired') }}</span>
        <span class="chip">{{ report.summary.warranty.none }} {{ severityLabel('none') }}</span>
      </div>

      <div class="card">
        <strong>Data completeness:</strong>
        <span v-if="!missingFields.length" class="chip">✓ No information missing</span>
        <span v-for="f in missingFields" :key="f.key" class="chip">{{ f.label }}: {{ f.count }}</span>
        <div v-if="missingFields.length" class="row no-print">
          <router-link v-for="f in missingFields" :key="'fl-' + f.key" class="secondary sm"
            :to="{ path: '/items', query: { missing: f.key } }">{{ f.label }} →</router-link>
        </div>
      </div>
    </div>

    <!-- Attention: what needs the household's eye right now, most urgent first -->
    <div class="card">
      <strong>Attention:</strong>
      <div v-if="!attention.length" class="muted">Nothing needs attention.</div>
      <ul v-else class="attention-list">
        <li v-for="r in attention" :key="r.id" class="row attention-row">
          <span class="chip" :class="sevClass(r.severity)">{{ severityLabel(r.severity) }}</span>
          <router-link class="fill" :to="'/items/' + r.id">{{ r.name }}</router-link>
          <span class="muted">{{ r.gap }}</span>
          <span class="txt-sm muted">{{ r.due ? shortDate(r.due) : '—' }}</span>
        </li>
      </ul>
    </div>

    <!-- Needs attention: warranties about to lapse and checkouts about to fall due -->
    <div class="card needs-attention">
      <h2>Needs attention</h2>
      <div class="sum-grid">
        <div class="sum"><div class="v">{{ report.expiring?.counts?.expired ?? 0 }}</div><div class="l">Expired</div></div>
        <div class="sum"><div class="v">{{ report.expiring?.counts?.thisWeek ?? 0 }}</div><div class="l">This week</div></div>
        <div class="sum"><div class="v">{{ report.expiring?.counts?.thisMonth ?? 0 }}</div><div class="l">This month</div></div>
      </div>
      <div v-if="expiringTotal > 0" class="table-scroll" role="region" aria-label="Needs attention" tabindex="0">
        <table>
          <thead><tr><th>Item</th><th>Kind</th><th>Due date</th><th>Bucket</th></tr></thead>
          <tbody>
            <tr v-for="e in report.expiring?.items || []" :key="`${e.kind}-${e.id}-${e.due}`">
              <td><router-link :to="`/items/${e.id}`">{{ e.name }}</router-link></td>
              <td>{{ KIND_LABEL[e.kind] || e.kind }}</td>
              <td>{{ shortDate(e.due) }}</td>
              <td>{{ BUCKET_LABEL[e.bucket] || e.bucket }}</td>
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
              <tr v-for="b in report.byLocation" :key="b.name"><td>{{ b.name }}</td><td class="num">{{ b.count }}</td><td class="num">{{ money(b.value) }}</td></tr>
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
      <h2>Items ({{ report.items.length }})</h2>
      <div class="table-scroll" role="region" aria-label="Items" tabindex="0">
        <table class="items">
          <thead><tr>
            <th>Item</th><th>Location</th><th>Serial</th><th>Purchased</th>
            <th class="num">Qty</th><th class="num">Unit</th><th class="num">Value</th><th>Insured</th><th>Warranty</th>
          </tr></thead>
          <tbody>
            <tr v-for="it in report.items" :key="it.id">
              <td>
                <strong>{{ it.name }}</strong>
                <RowReason :reason="it.reason" :row="it" />
              </td>
              <td>{{ it.location || '—' }}</td>
              <td class="muted">{{ it.serialNumber || '—' }}</td>
              <td>{{ shortDate(it.purchaseDate) }}</td>
              <td class="num">{{ it.quantity }}</td>
              <td class="num">{{ money(it.purchasePrice) }}</td>
              <td class="num">{{ money(it.lineValue) }}</td>
              <td>{{ it.insured ? '✓' : '—' }}</td>
              <td><span>{{ severityLabel(it.warrantyStatus) }}</span></td>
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
          <figcaption>{{ it.name }} · {{ money(it.lineValue) }}</figcaption>
        </figure>
      </div>
    </div>
  </div>

  <div v-else class="card">
    <p class="muted">HomeHoard cannot show this report on a page yet.</p>
  </div>
</template>

<style scoped>
.sum-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr)); gap:12px; margin-bottom:14px; }
.sum { border:1px solid var(--border); border-radius:8px; padding:14px 16px; background:var(--surface-2); }
.sum .v { font-size:1.5rem; font-weight:650; font-variant-numeric:tabular-nums; }
.sum .l { color:var(--muted,#777); font-size:0.82rem; margin-top:2px; }
.cols { display:grid; grid-template-columns:1fr 1fr; gap:14px; }
@media (max-width:640px){ .cols{ grid-template-columns:1fr; } }
.duo { display:grid; grid-template-columns:1fr 1fr; gap:14px; }
@media (max-width:640px){ .duo{ grid-template-columns:1fr; } }
table { width:100%; border-collapse:collapse; font-size:0.9rem; }
th, td { text-align:left; padding:5px 8px; border-bottom:1px solid var(--border,#eee); }
@media (max-width:640px){ .items td:first-child{ min-width:150px; } } /* the name stays readable; the table scrolls */
.num { text-align:right; font-variant-numeric:tabular-nums; }
.chip { display:inline-block; margin-right:6px; padding:2px 8px; border-radius:999px; background:var(--surface-2); font-size:0.8rem; }
.chip.sev-expired { background: var(--danger); color: #fff; }
.chip.sev-expiring { background: var(--warning); color: #fff; }
.chip.sev-stale { background: var(--warning); color: #fff; }
.chip.sev-incomplete { background: var(--surface-2); color: var(--muted); border:1px solid var(--border); }
.attention-list { list-style:none; margin:10px 0 0; padding:0; }
.attention-row { flex-wrap:wrap; }
.photos { display:grid; grid-template-columns:repeat(auto-fill,minmax(150px,1fr)); gap:12px; }
.photos figure { margin:0; }
.photos img { width:100%; height:120px; object-fit:cover; border-radius:6px; border:1px solid var(--border); }
.photos figcaption { font-size:0.78rem; color:var(--muted,#777); margin-top:4px; }
</style>
