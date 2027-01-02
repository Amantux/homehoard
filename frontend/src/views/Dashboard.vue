<script setup>
import { ref, computed } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api'
import { useAuth } from '../stores/auth'
import { money, loadCurrency } from '../format'
import { someNames } from '../utils/names'
import { severityLabel } from '../utils/severityLabels'
import ItemCard from '../components/ItemCard.vue'
import EmptyState from '../components/EmptyState.vue'
import ErrorState from '../components/ErrorState.vue'
import GettingStartedChecklist from '../components/GettingStartedChecklist.vue'
import RowReason from '../components/RowReason.vue'
import { useLoader } from '../components/useLoader'

const router = useRouter()
const auth = useAuth()
const stats = ref(null)
const recent = ref([])
const locations = ref([])
// useLoader gives this view the standard skeleton -> error+retry -> content flow.
// The dashboard is the landing page, so a silent failure here reads as "the app
// is broken" rather than "one request failed".
const attention = ref(null)
const { loading, error, reload: load } = useLoader(async () => {
  await loadCurrency()
  const [s, r, l, ha] = await Promise.all([
    api.get('/groups/statistics'),
    api.get('/items?orderBy=createdAt&pageSize=6'),
    api.get('/locations'),
    // The HA summary already computes the "needs attention" set (overdue
    // checkouts, warranties expiring, items expiring, overdue maintenance) for
    // the HA sensors — one endpoint, one policy, so the dashboard can never
    // disagree with HA.
    api.get('/ha/summary'),
  ])
  stats.value = s
  recent.value = r.items
  locations.value = l
  const overdueLends = (ha.checkedOutItems || []).filter((i) => i.overdue)
  attention.value = {
    overdueLends,
    warranty30: ha.warrantiesExpiring?.days30 || 0,
    expiringSoon: ha.expiringSoon?.count || 0,
    expired: ha.expiringSoon?.expired || 0,
    // The rows themselves (id, name, expires, expired, reason): each one names
    // why it is here, the same rule the digest and HA summary flagged it by.
    expiringItems: ha.expiringSoon?.items || [],
    maintOverdue: ha.maintenance?.overdue || 0,
    restock: ha.restock?.count || 0,
    // Up to 3 names per line. The warranty rows are the soonest of 90 days, first ones first.
    maintNames: (ha.maintenance?.entries || []).filter((m) => m.overdue)
      .map((m) => (m.itemName ? `${m.itemName} (${m.name})` : m.name)),
    restockNames: (ha.restock?.items || []).map((i) => i.name),
    warrantyNames: (ha.warrantiesExpiring?.items || []).slice(0, ha.warrantiesExpiring?.days30 || 0).map((i) => i.name),
    any: overdueLends.length || (ha.warrantiesExpiring?.days30 || 0)
      || (ha.expiringSoon?.count || 0)
      || (ha.maintenance?.overdue || 0) || (ha.restock?.count || 0),
  }
})

// The attention digest's overall status, phrased for the polite live region that
// announces it as soon as the digest loads.
const attentionDigest = computed(() => {
  const a = attention.value || {}
  const overdue = (a.overdueLends || []).length
  const expiring = a.warranty30 || 0
  const maintenanceOverdue = a.maintOverdue || 0
  const low = a.restock || 0
  const goingOff = a.expiringSoon || 0
  const total = overdue + expiring + maintenanceOverdue + low + goingOff
  if (!total) {
    return 'Attention digest: nothing needs attention'
  }
  const noun = total === 1 ? 'item needs' : 'items need'
  return `Attention digest: ${total} ${noun} attention`
})

// The summary sends the first 20 rows, soonest first; the counts are complete.
const expiryGroups = computed(() => {
  const a = attention.value || {}
  const items = a.expiringItems || []
  const expired = a.expired || 0
  return [
    { key: 'expired', tone: 'danger', count: expired, items: items.filter((i) => i.expired) },
    { key: 'expiringSoon', tone: 'warn', count: (a.expiringSoon || 0) - expired, items: items.filter((i) => !i.expired) },
  ].filter((g) => g.count > 0)
})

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
      :joined="auth.user?.isOwner === false"
      :household-name="auth.user?.groupName || ''"
    />

    <!-- Polite live region: screen readers announce the attention digest's
         overall status as soon as it loads. -->
    <p class="visually-hidden" aria-live="polite">{{ attentionDigest }}</p>

    <!-- The briefing: only rendered when something needs attention, so a calm
         household gets a calm dashboard. Each line goes to where you act on it. -->
    <div v-if="attention?.any" class="card" style="margin-bottom:16px;border-left:3px solid var(--danger)">
      <h2 style="margin:0 0 8px">Needs attention</h2>
      <div class="stack brief" style="gap:6px">
        <router-link v-if="attention.overdueLends.length" to="/checkouts" class="row" style="gap:8px;align-items:flex-start">
          <span class="badge danger">{{ attention.overdueLends.length }} {{ severityLabel('overdue') }}</span>
          <!-- Each lend names who has it and, under it, the rule that flagged it
               ("Overdue by 4 days"). No "What counts here" header on this card:
               its other lines are bare counts, so a header phrased from the lends
               alone would describe a quarter of the card. -->
          <span>
            <span v-for="i in attention.overdueLends.slice(0, 3)" :key="i.id" style="display:block">
              {{ i.to ? `${i.name} (${i.to})` : i.name }}
              <RowReason :reason="i.reason" :row="i" />
            </span>
            <span v-if="attention.overdueLends.length > 3">and {{ attention.overdueLends.length - 3 }} more</span>
          </span>
        </router-link>
        <router-link v-if="attention.maintOverdue" to="/maintenance" class="row" style="gap:8px;align-items:center">
          <span class="badge danger">{{ severityLabel('maintenanceOverdue') }}</span>
          <span>Maintenance: {{ someNames(attention.maintNames, attention.maintOverdue) }}</span>
        </router-link>
        <router-link v-if="attention.restock" to="/restock" class="row" style="gap:8px;align-items:center">
          <span class="badge warn">{{ severityLabel('runningLow') }}</span>
          <span>{{ someNames(attention.restockNames, attention.restock) }}</span>
        </router-link>
        <router-link v-if="attention.warranty30" to="/report" class="row" style="gap:8px;align-items:center">
          <span class="badge warn">{{ severityLabel('warrantyExpiringSoon') }}</span>
          <span>Warranty: {{ someNames(attention.warrantyNames, attention.warranty30) }}</span>
        </router-link>
        <!-- Two groups, so an item that expires later never stands under "Expired".
             Like the lends above: each named item carries, under it, the rule that
             flagged it ("Expired 2 days ago", "Expires in 3 days (within 30-day
             window)"). -->
        <router-link v-for="g in expiryGroups" :key="g.key" to="/items?expiring=true"
                     class="row" style="gap:8px;align-items:flex-start">
          <span class="badge" :class="g.tone">{{ severityLabel(g.key) }}</span>
          <span>
            <span v-for="i in g.items.slice(0, 3)" :key="i.id" style="display:block">
              {{ i.name }}
              <RowReason :reason="i.reason" :row="i" />
            </span>
            <span v-if="!g.items.length">{{ g.count }} item{{ g.count === 1 ? '' : 's' }}</span>
            <span v-else-if="g.count > 3">and {{ g.count - 3 }} more</span>
          </span>
        </router-link>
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

    <p v-if="stats.itemsWithoutValue" class="muted price-hint">
      {{ stats.itemsWithoutValue === 1 ? '1 item has' : `${stats.itemsWithoutValue} items have` }} no value,
      so the total value is too low.
      <router-link to="/items?missing=value">Add prices</router-link>
    </p>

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
                  hint="Add an item to start your inventory.">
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

<style scoped>
/* A long name wraps beside its badge; it must not widen the page. */
.brief a > .badge { flex: none; }
.brief a > span:last-child { min-width: 0; overflow-wrap: anywhere; }
.price-hint { margin: 10px 0 0; }
.price-hint a { padding: 12px 0; } /* a larger tap area; the line keeps its height */
/* A five-figure total must fit half a phone screen. */
@media (max-width: 480px) { .stat .value { font-size: 1.35rem; } }
</style>
