<script setup>
import { ref, computed } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api'
import { useAuth } from '../stores/auth'
import { money, loadCurrency } from '../format'
import { severityLabel } from '../utils/severityLabels'
import ItemCard from '../components/ItemCard.vue'
import EmptyState from '../components/EmptyState.vue'
import ErrorState from '../components/ErrorState.vue'
import GettingStartedChecklist from '../components/GettingStartedChecklist.vue'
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
    // Per-entry views of the same alerts — the strip's rows deep-link to the
    // record that needs attention, mirroring the digest payload's per-entry
    // 'link' (overdue lends / expiring warranties / overdue maintenance /
    // running-low consumables).
    expiring: ha.warrantiesExpiring?.items || [],
    maintEntries: (ha.maintenance?.entries || []).filter((e) => e.overdue),
    lowItems: ha.restock?.items || [],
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
  const total = overdue + expiring + maintenanceOverdue + low
  if (!total) {
    return 'Attention digest: nothing needs attention'
  }
  const noun = total === 1 ? 'item needs' : 'items need'
  return `Attention digest: ${total} ${noun} attention`
})

// Deep link for one "needs attention" row: prefer the entry's own 'link' (the
// per-entry deep link the digest payload carries), else build the per-entry
// path from the record's id, else fall back to the section-level route when
// there is no record to point at. The row is the tap-through to where the
// operator acts next.
const lendDeepLink = (i) => (i && i.id) ? (i.link || `/items/${i.id}`) : '/checkouts'
const warrantyDeepLink = (w) => (w && w.id) ? (w.link || `/items/${w.id}`) : '/report'
const maintDeepLink = (m) => (m && m.itemId) ? (m.link || `/items/${m.itemId}`) : '/maintenance'
const lowDeepLink = (r) => (r && r.id) ? (r.link || `/items/${r.id}`) : '/restock'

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

    <!-- Polite live region: screen readers announce the attention digest's
         overall status as soon as it loads. -->
    <p class="visually-hidden" aria-live="polite">{{ attentionDigest }}</p>

    <!-- The briefing: only rendered when something needs attention, so a calm
         household gets a calm dashboard. Each line goes to where you act on it. -->
    <div v-if="attention?.any" class="card" style="margin-bottom:16px;border-left:3px solid var(--danger)">
      <h2 style="margin:0 0 8px">Needs attention</h2>
      <div class="stack" style="gap:6px">
        <router-link v-if="attention.overdueLends.length" :to="lendDeepLink(attention.overdueLends[0])" class="row" style="gap:8px;align-items:center">
          <span class="badge danger">{{ attention.overdueLends.length }} {{ severityLabel('overdue') }}</span>
          <span>{{ attention.overdueLends.map((i) => i.to ? `${i.name} (${i.to})` : i.name).slice(0, 3).join(', ') }}{{ attention.overdueLends.length > 3 ? '…' : '' }} still out</span>
        </router-link>
        <router-link v-if="attention.maintOverdue" :to="maintDeepLink(attention.maintEntries[0])" class="row" style="gap:8px;align-items:center">
          <span class="badge danger">{{ severityLabel('maintenanceOverdue') }}</span>
          <span>maintenance job{{ attention.maintOverdue === 1 ? '' : 's' }} overdue</span>
        </router-link>
        <router-link v-if="attention.restock" :to="lowDeepLink(attention.lowItems[0])" class="row" style="gap:8px;align-items:center">
          <span class="badge warn">{{ severityLabel('runningLow') }}</span>
          <span>consumable{{ attention.restock === 1 ? '' : 's' }} running low</span>
        </router-link>
        <router-link v-if="attention.warranty30" :to="warrantyDeepLink(attention.expiring[0])" class="row" style="gap:8px;align-items:center">
          <span class="badge warn">{{ severityLabel('warrantyExpiringSoon') }}</span>
          <span>warrant{{ attention.warranty30 === 1 ? 'y expires' : 'ies expire' }} within 30 days</span>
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
