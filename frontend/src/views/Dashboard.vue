<script setup>
import { ref, computed } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api'
import { money, loadCurrency, formatDateTime } from '../format'
import { useUI } from '../stores/ui'
import ItemCard from '../components/ItemCard.vue'
import EmptyState from '../components/EmptyState.vue'
import ErrorState from '../components/ErrorState.vue'
import { useLoader } from '../components/useLoader'

const router = useRouter()
const ui = useUI()
const stats = ref(null)
const recent = ref([])
const locations = ref([])
// useLoader gives this view the standard skeleton -> error+retry -> content flow.
// The dashboard is the landing page, so a silent failure here reads as "the app
// is broken" rather than "one request failed".
const attention = ref(null)
// The household's short "recently handled" feed — the digest payload's recentActions
// (newest first, undone actions already gone) — rendered as a compact section under
// the attention strip; undo drops an entry out of it optimistically.
const handledLog = ref([])
// Optimistic ack / snooze: rows the household just handled locally, keyed
// `${kind}:${itemId}`, until the write lands — or is undone. The "needs attention"
// strip reads this ledger to skip handled rows, so a click updates instantly; Undo
// is the way back.
const handled = ref({})
// The inline snooze prompt: which attention row is being deferred, and the optional
// short reason that goes with it.
const snoozeFor = ref(null)
const { loading, error, reload: load } = useLoader(async () => {
  await loadCurrency()
  const [s, r, l, ha] = await Promise.all([
    api.get('/groups/statistics'),
    api.get('/items?orderBy=createdAt&pageSize=6'),
    api.get('/locations'),
    // The HA summary already computes the "needs attention" set (overdue
    // checkouts, warranties expiring, overdue maintenance) for the HA sensors —
    // one endpoint, one policy, so the dashboard can never disagree with HA.
    api.get('/ha/summary'),
  ])
  stats.value = s
  recent.value = r.items
  locations.value = l
  const overdueLends = (ha.checkedOutItems || []).filter((i) => i.overdue)
  attention.value = {
    overdueLends,
    warranty30: ha.warrantiesExpiring?.days30 || 0,
    maintOverdue: ha.maintenance?.overdue || 0,
    restock: ha.restock?.count || 0,
    any: overdueLends.length || (ha.warrantiesExpiring?.days30 || 0)
      || (ha.maintenance?.overdue || 0) || (ha.restock?.count || 0),
    // The per-row sources the strip's Ack / Snooze actions render (same payload, same
    // filters: acked / snoozed rows are already gone from these lists).
    maintRows: (ha.maintenance?.entries || []).filter((m) => m.overdue),
    restockRows: ha.restock?.items || [],
    warrantyRows: ha.warrantiesExpiring?.items || [],
    // The digest's snoozedAttention section — the rows the household set aside on
    // a snooze, each with the date it comes back (soonest first). A row on an
    // active snooze is hidden from the row lists above, so this section is the
    // strip's only window onto it.
    snoozedAttention: ha.snoozedAttention || [],
  }
  // The digest payload's acknowledgement / snooze log — the household's "Recently
  // handled" feed, newest first, undone actions already gone (the ack/snooze records
  // the attention strip's rows are keyed off).
  handledLog.value = ha.recentActions || []
  // Rows whose snooze ran out are back in the lists above — announce them.
  announceResurfaces()
})

// The live attention rows the strip offers Acknowledge / Snooze on, one per underlying
// alert: overdue checkouts, overdue maintenance, running-low consumables, warranties
// expiring soon. Optimistically-handled rows are skipped, so an ack / snooze updates
// the view before the server confirms — Undo is the way back.
const attentionRows = computed(() => {
  const a = attention.value
  if (!a) return []
  const rows = []
  const startOfToday = new Date()
  startOfToday.setHours(0, 0, 0, 0)
  const DAY = 86400000
  const offer = (r) => { if (!handled.value[r.kind + ':' + r.itemId]) rows.push(r) }
  for (const i of a.overdueLends || []) {
    offer({ key: 'checkout-' + i.id, kind: 'checkout', itemId: i.id, name: i.name, sub: i.to ? `out to ${i.to}` : 'still out', label: 'overdue', badge: 'danger', to: '/checkouts', snoozedUntil: i.snoozedUntil })
  }
  for (const m of a.maintRows || []) {
    offer({ key: 'maintenance-' + m.itemId, kind: 'maintenance', itemId: m.itemId, name: m.name, sub: m.scheduled ? `due ${m.scheduled}` : '', label: 'overdue', badge: 'danger', to: '/maintenance', snoozedUntil: m.snoozedUntil })
  }
  for (const r of a.restockRows || []) {
    offer({ key: 'restock-' + r.id, kind: 'restock', itemId: r.id, name: r.name, sub: `buy ${r.suggestedQuantity}`, label: 'low', badge: 'warn', to: '/restock', snoozedUntil: r.snoozedUntil })
  }
  for (const w of a.warrantyRows || []) {
    const expires = new Date(String(w.expires || '').slice(0, 10) + 'T00:00:00')
    // The strip is the "expiring within 30 days" one, so keep rows to that window.
    if (expires.getTime() - startOfToday.getTime() > 30 * DAY) continue
    offer({ key: 'warranty-' + w.id, kind: 'warranty', itemId: w.id, name: w.name, sub: `expires ${w.expires}`, label: 'expiring', badge: 'warn', to: '/report', snoozedUntil: w.snoozedUntil })
  }
  return rows
})

// Where each alert family's snoozed row links to — the same destinations the
// live rows use, so a snoozed row goes where its alert is acted on.
const snoozeDest = {
  checkout: '/checkouts',
  maintenance: '/maintenance',
  restock: '/restock',
  warranty: '/report',
}
// The rows to badge "resurfaces <date>" on: the digest's snoozedAttention
// section, re-checked client-side for an ACTIVE (future) snooze — the same
// strictly-future rule the backend hides the row by, so a stale payload (or a
// page left open past the resurface date) never badges a row that is already
// due again. Purely presentational: no ack/snooze state is read or written here.
const snoozedRows = computed(() => {
  const a = attention.value
  if (!a) return []
  const now = new Date()
  return (a.snoozedAttention || []).filter(
    (s) => s.snoozedUntil && new Date(s.snoozedUntil + 'T00:00:00') > now)
})

// The mirror of the rule above, read from the other side: a row whose snooze
// has RUN OUT is back in the live lists, carrying its (past) `snoozedUntil` —
// the payload's signal that the row is due again. Announce each resurfaced
// row once per dashboard session with a "<item> is due again" toast: the
// live refresh that follows every write anywhere in the app must not re-toast
// a row the household has already been told about. Purely presentational,
// derived from the payload — and that is also why Undo can never announce a
// resurface: undoing clears the snooze record, so the row comes back with no
// `snoozedUntil` at all.
const announcedResurfaces = new Set()

function announceResurfaces() {
  const now = new Date()
  for (const r of attentionRows.value) {
    if (!r.snoozedUntil) continue
    // A date that is not in the future means the snooze ran out.
    if (new Date(r.snoozedUntil + 'T00:00:00') > now) continue
    // Keyed by the snooze date: a row snoozed again that comes due again
    // later is a new resurface, announced again.
    const id = r.key + '|' + r.snoozedUntil
    if (announcedResurfaces.has(id)) continue
    announcedResurfaces.add(id)
    ui.toast(`${r.name} is due again`, 'info')
  }
}

async function ackRow(r) {
  const key = r.kind + ':' + r.itemId
  // Optimistic: the row steps aside before the write resolves.
  handled.value[key] = { action: 'ack', name: r.name }
  ui.toast(`Acknowledged ${r.name}`, 'success', { action: { label: 'Undo', run: () => undoAck(r) } })
  try {
    await api.post('/attention/ack', { kind: r.kind, itemId: r.itemId })
    // The write landed: the server truth (its ack) takes over from the optimistic state.
    await load()
  } catch (e) {
    // Roll the optimistic update back: the row goes straight back to needs-attention.
    delete handled.value[key]
    const stale = ui.toasts[ui.toasts.length - 1]
    if (stale) ui.dismiss(stale.id)
    ui.error(e.message || `Could not acknowledge “${r.name}”.`)
  }
}

async function snoozeRow(r, days = 3, reason = null) {
  const key = r.kind + ':' + r.itemId
  handled.value[key] = { action: 'snooze', name: r.name }
  ui.toast(`Snoozed ${r.name}`, 'success', { action: { label: 'Undo', run: () => undoAck(r) } })
  try {
    await api.post('/attention/snooze', { kind: r.kind, itemId: r.itemId, days, reason })
    snoozeFor.value = null
    // The write landed: the server truth (its snooze) takes over from the optimistic state.
    await load()
  } catch (e) {
    delete handled.value[key]
    snoozeFor.value = null
    const stale = ui.toasts[ui.toasts.length - 1]
    if (stale) ui.dismiss(stale.id)
    ui.error(e.message || `Could not snooze “${r.name}”.`)
  }
}

async function undoAck(r) {
  const key = r.kind + ':' + r.itemId
  const idx = handledLog.value.findIndex((a) => a.kind + ':' + a.itemId === key)
  const entry = idx >= 0 ? handledLog.value[idx] : null
  // Optimistic: undoing means the action is no longer "recently handled", so its feed
  // entry steps out before the write resolves — Undo is the way back if it fails.
  if (entry) handledLog.value.splice(idx, 1)
  try {
    await api.post('/attention/undo', { kind: r.kind, itemId: r.itemId })
    // Undo IS clearing the ack: the row goes back to being live.
    delete handled.value[key]
    await load()
    ui.toast(`Undone — ${r.name} is back on the list`)
  } catch (e) {
    // Roll the optimistic update back: the action is handled again, so its feed entry
    // re-enters the list (and the row goes straight back to needs-attention).
    if (entry) handledLog.value.splice(idx, 0, entry)
    ui.error(e.message || `Could not undo that for “${r.name}”.`)
  }
}

function openSnooze(r) {
  snoozeFor.value = { kind: r.kind, itemId: r.itemId, name: r.name, days: 3, reason: '' }
}

const tiles = () => [
  { icon: '📦', label: 'Items', value: stats.value.totalItems, to: '/items' },
  { icon: '📍', label: 'Locations', value: stats.value.totalLocations, to: '/locations' },
  { icon: '🏷️', label: 'Labels', value: stats.value.totalLabels, to: '/labels' },
  { icon: '🛡️', label: 'Under warranty', value: stats.value.totalWithWarranty },
  { icon: '💰', label: 'Total value', value: money(stats.value.totalItemPrice) },
]
</script>

<template>
  <div class="page-head">
    <h1>Dashboard</h1>
  </div>

  <div v-if="loading" class="stat-grid">
    <div v-for="i in 5" :key="i" class="skeleton" style="height:110px"></div>
  </div>

  <ErrorState v-else-if="error" :message="error" @retry="load" />

  <template v-else>
    <!-- The briefing: only rendered when something needs attention — live or set
         aside on a snooze — so a calm household gets a calm dashboard. Each line
         goes to where you act on it. -->
    <div v-if="attentionRows.length || snoozedRows.length" class="card" style="margin-bottom:16px;border-left:3px solid var(--danger)">
      <h2 style="margin:0 0 8px">Needs attention
        <span v-if="snoozedRows.length" class="chip">{{ snoozedRows.length }} snoozed</span>
      </h2>
      <div class="stack" style="gap:6px">
        <div v-for="r in attentionRows" :key="r.key" class="row" style="gap:8px;align-items:center">
          <span class="badge" :class="r.badge">{{ r.label }}</span>
          <router-link :to="r.to" class="grow" style="min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">{{ r.name }}{{ r.sub ? ` — ${r.sub}` : '' }}</router-link>
          <button class="secondary sm" :aria-label="'Acknowledge: ' + r.name" @click="ackRow(r)">✓ Ack</button>
          <template v-if="snoozeFor && snoozeFor.kind === r.kind && snoozeFor.itemId === r.itemId">
            <input class="input-block" style="max-width:220px" v-model="snoozeFor.reason" placeholder="Reason (optional)" />
            <button class="secondary sm" @click="snoozeFor = null">Cancel</button>
            <button class="sm" @click="snoozeRow(r, snoozeFor.days, snoozeFor.reason)">Snooze {{ snoozeFor.days }}d</button>
          </template>
          <button v-if="!(snoozeFor && snoozeFor.kind === r.kind && snoozeFor.itemId === r.itemId)" class="secondary sm" :aria-label="'Snooze: ' + r.name" @click="openSnooze(r)">Snooze</button>
        </div>
        <!-- The rows set aside on a snooze: hidden from the live list above while
             the snooze is live, badged here with the date each one comes back. -->
        <div v-for="s in snoozedRows" :key="'snoozed-' + s.kind + ':' + s.itemId" class="row" style="gap:8px;align-items:center">
          <span class="badge warn">resurfaces {{ s.snoozedUntil }}</span>
          <router-link :to="snoozeDest[s.kind] || '/report'" class="grow" style="min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">{{ s.name }}</router-link>
        </div>
      </div>
    </div>

    <!-- The household's short memory of what it just handled: the digest payload's
         recentActions, newest first, with the snooze's resurface date. -->
    <div v-if="handledLog.length" class="card" style="margin-bottom:16px">
      <h2 style="margin:0 0 8px">Recently handled</h2>
      <div class="stack" style="gap:6px">
        <div v-for="a in handledLog" :key="a.kind + ':' + a.itemId" class="row" style="gap:8px;align-items:center">
          <span class="badge" :class="a.action === 'snooze' ? 'warn' : 'ok'">{{ a.action }}</span>
          <span class="grow" style="min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">{{ a.name }}</span>
          <span class="muted txt-sm">{{ formatDateTime(a.timestamp) }}</span>
          <span v-if="a.action === 'snooze' && a.untilDate" class="muted txt-sm">resurfaces {{ a.untilDate }}</span>
          <button class="secondary sm" :aria-label="'Undo: ' + a.name" @click="undoAck(a)">Undo</button>
        </div>
      </div>
    </div>

    <div class="stat-grid">
      <component :is="t.to ? 'router-link' : 'div'" v-for="t in tiles()" :key="t.label"
                 class="stat" :to="t.to || undefined">
        <div class="stat-ico">{{ t.icon }}</div>
        <div class="value">{{ t.value }}</div>
        <div class="label">{{ t.label }}</div>
      </component>
    </div>

    <div class="page-head" style="margin:30px 0 16px">
      <h2 style="margin:0">Recently added</h2>
      <div class="grow"></div>
      <router-link to="/items">View all →</router-link>
    </div>
    <div v-if="recent.length" class="card-grid">
      <ItemCard v-for="i in recent" :key="i.id" :item="i" />
    </div>
    <div v-else class="card">
      <EmptyState icon="📦" title="No items yet"
                  hint="Create your first item to start tracking your inventory.">
        <button @click="router.push('/items')">Go to items</button>
      </EmptyState>
    </div>

    <div v-if="locations.length" class="page-head" style="margin:30px 0 16px">
      <h2 style="margin:0">Locations</h2>
      <div class="grow"></div>
      <router-link to="/locations">Manage →</router-link>
    </div>
    <div v-if="locations.length" class="card-grid">
      <div v-for="l in locations.slice(0, 8)" :key="l.id" class="item-card">
        <div class="body">
          <router-link class="title stretched-link" :to="'/locations/' + l.id">📍 {{ l.name }}</router-link>
          <div class="sub">{{ (l.bins?.length || 0) }} bins</div>
        </div>
      </div>
    </div>
  </template>
</template>
