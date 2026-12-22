<script setup>
import { ref, computed } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api'
import { useAuth } from '../stores/auth'
import { money, loadCurrency } from '../format'
import { useUI } from '../stores/ui'
import ItemCard from '../components/ItemCard.vue'
import EmptyState from '../components/EmptyState.vue'
import ErrorState from '../components/ErrorState.vue'
import GettingStartedChecklist from '../components/GettingStartedChecklist.vue'
import { useLoader } from '../components/useLoader'

const router = useRouter()
const auth = useAuth()
const ui = useUI()
const stats = ref(null)
const recent = ref([])
const locations = ref([])
// useLoader gives this view the standard skeleton -> error+retry -> content flow.
// The dashboard is the landing page, so a silent failure here reads as "the app
// is broken" rather than "one request failed".
const attention = ref(null)
const hiddenRows = ref([])
const showHidden = ref(false)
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
    hiddenAttention: ha.hiddenAttention || {},
  }
})

// How many rows the household has set aside (acked / snoozed) — the "Show N
// acknowledged" toggle's number, summed over the alert families the summary counts.
const hiddenCount = computed(() =>
  Object.values(attention.value?.hiddenAttention || {})
    .reduce((n, c) => n + (Number(c) || 0), 0))

// The live attention rows the strip offers Acknowledge / Snooze on, one per underlying
// alert: overdue checkouts, overdue maintenance, running-low consumables, warranties
// expiring soon. Same payload the strip already counted from, so the buttons and the
// counts cannot drift apart.
const attentionRows = computed(() => {
  const a = attention.value
  if (!a) return []
  const rows = []
  const startOfToday = new Date()
  startOfToday.setHours(0, 0, 0, 0)
  const DAY = 86400000
  for (const i of a.overdueLends || []) {
    rows.push({
      key: 'checkout-' + i.id, kind: 'checkout', itemId: i.id, name: i.name,
      sub: i.to ? `out to ${i.to}` : 'still out', label: 'overdue', badge: 'danger', to: '/checkouts',
    })
  }
  for (const m of a.maintRows || []) {
    rows.push({
      key: 'maintenance-' + m.itemId, kind: 'maintenance', itemId: m.itemId, name: m.name,
      sub: m.scheduled ? `due ${m.scheduled}` : '', label: 'overdue', badge: 'danger', to: '/maintenance',
    })
  }
  for (const r of a.restockRows || []) {
    rows.push({
      key: 'restock-' + r.id, kind: 'restock', itemId: r.id, name: r.name,
      sub: `buy ${r.suggestedQuantity}`, label: 'low', badge: 'warn', to: '/restock',
    })
  }
  for (const w of a.warrantyRows || []) {
    const expires = new Date(String(w.expires || '').slice(0, 10) + 'T00:00:00')
    // The strip is the "expiring within 30 days" one, so keep rows to that window.
    if (expires.getTime() - startOfToday.getTime() > 30 * DAY) continue
    rows.push({
      key: 'warranty-' + w.id, kind: 'warranty', itemId: w.id, name: w.name,
      sub: `expires ${w.expires}`, label: 'expiring', badge: 'warn', to: '/report',
    })
  }
  return rows
})

// Action metadata for a set-aside (acknowledged / snoozed) row behind the toggle.
const hiddenMeta = (kind) => ({
  checkout: { label: 'overdue', badge: 'danger', to: '/checkouts' },
  maintenance: { label: 'overdue', badge: 'danger', to: '/maintenance' },
  restock: { label: 'low', badge: 'warn', to: '/restock' },
  warranty: { label: 'expiring', badge: 'warn', to: '/report' },
}[kind] || { label: kind, badge: '', to: '' })

async function ackRow(r) {
  try {
    await api.post('/attention/ack', { kind: r.kind, itemId: r.itemId })
    await load()
  } catch (e) {
    ui.error(e.message || `Could not acknowledge “${r.name}”.`)
  }
}

async function snoozeRow(r, days = 3, reason = null) {
  try {
    await api.post('/attention/snooze', { kind: r.kind, itemId: r.itemId, days, reason })
    snoozeFor.value = null
    await load()
  } catch (e) {
    ui.error(e.message || `Could not snooze “${r.name}”.`)
  }
}

async function unAckRow(h) {
  try {
    await api.del(`/attention/ack/${h.kind}/${h.itemId}`)
    showHidden.value = false
    hiddenRows.value = []
    await load()
  } catch (e) {
    ui.error(e.message || `Could not clear the acknowledgement for “${h.name}”.`)
  }
}

async function toggleHidden() {
  showHidden.value = !showHidden.value
  if (showHidden.value) {
    hiddenRows.value = (await api.get('/attention/hidden')).items || []
  } else {
    hiddenRows.value = []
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
    <!-- First run: no items yet -> the checklist points at the next step.
         Once an item exists it stops rendering (itemCount > 0). -->
    <GettingStartedChecklist
      v-if="stats && stats.totalItems === 0"
      :item-count="stats.totalItems"
      :household-ready="!!auth.user?.groupId"
    />

    <!-- The briefing: only rendered when something needs attention, so a calm
         household gets a calm dashboard. Each line goes to where you act on it. -->
    <div v-if="attention?.any" class="card" style="margin-bottom:16px;border-left:3px solid var(--danger)">
      <h2 style="margin:0 0 8px">Needs attention</h2>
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
      </div>
    </div>

    <!-- Acknowledged / snoozed rows the household set aside, revealed on demand: the
         strip filters them out by default, this is how the user finds and clears them. -->
    <div v-if="hiddenCount" class="card" style="margin-bottom:16px">
      <h2 v-if="hiddenRows.length" style="margin:0 0 8px">Set aside</h2>
      <div class="stack" style="gap:6px">
        <div v-for="h in hiddenRows" :key="h.kind + ':' + h.itemId" class="row" style="gap:8px;align-items:center">
          <span class="badge" :class="hiddenMeta(h.kind).badge">{{ hiddenMeta(h.kind).label }}</span>
          <router-link :to="hiddenMeta(h.kind).to" class="grow" style="min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">{{ h.name }}</router-link>
          <span class="muted txt-sm" v-if="h.reason">“{{ h.reason }}”</span>
          <span class="muted txt-sm" v-if="h.untilDate">until {{ h.untilDate }}</span>
          <div class="grow"></div>
          <button class="secondary sm" :aria-label="'Un-acknowledge: ' + h.name" @click="unAckRow(h)">Un-ack</button>
        </div>
      </div>
      <div class="row" style="gap:8px;align-items:center;margin-top:12px">
        <div class="grow"></div>
        <button class="secondary sm" @click="toggleHidden()">{{ showHidden ? 'Hide acknowledged' : `Show ${hiddenCount} acknowledged` }}</button>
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
