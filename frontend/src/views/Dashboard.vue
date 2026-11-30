<script setup>
import { ref, computed } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api'
import { money, loadCurrency } from '../format'
import ItemCard from '../components/ItemCard.vue'
import EmptyState from '../components/EmptyState.vue'
import ErrorState from '../components/ErrorState.vue'
import { useLoader } from '../components/useLoader'
import { useConfirm } from '../composables/useConfirm'

const router = useRouter()
const confirm = useConfirm()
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
    maintEntries: ha.maintenance?.entries || [],
    restock: ha.restock?.count || 0,
    restockItems: ha.restock?.items || [],
    any: overdueLends.length || (ha.warrantiesExpiring?.days30 || 0)
      || (ha.maintenance?.overdue || 0) || (ha.restock?.count || 0),
  }
})

// One-tap clears from the attention rows, keyed by row id. Set on tap so the row
// clears before the write lands; removed again on failure so it comes back. On
// success the /ha/summary reload re-renders the block from server truth.
const cleared = ref({})
// Row id -> what its pending write is doing, so a busy row can't fire twice.
const busy = ref({})
// Row id -> the failure, shown inline next to that row (never a global toast).
const rowErrors = ref({})

const overdueLends = computed(() => (attention.value?.overdueLends || []).filter((i) => !cleared.value[i.id]))
const maintRows = computed(() => (attention.value?.maintEntries || []).filter((e) => e.overdue && !cleared.value[e.id]))
const lowConsumables = computed(() => (attention.value?.restockItems || []).filter((r) => !cleared.value[r.id]))

// Optimistic clear -> existing mutation -> re-fetch /ha/summary. The row clears
// locally first (no refetch-driven state), and a failure restores it.
async function act(rowId, label, perform) {
  if (busy.value[rowId]) return
  cleared.value = { ...cleared.value, [rowId]: true }
  busy.value = { ...busy.value, [rowId]: label }
  try {
    await perform()
    await load()
  } catch (e) {
    const next = { ...cleared.value }
    delete next[rowId]
    cleared.value = next
    rowErrors.value = { ...rowErrors.value, [rowId]: e?.message || 'That didn’t go through.' }
  } finally {
    const next = { ...busy.value }
    delete next[rowId]
    busy.value = next
  }
}

async function checkIn(item) {
  // Closing an overdue loan is a household decision, not a foregone conclusion:
  // it goes through the confirm modal before the one-tap check-in runs.
  if (!(await confirm({
    title: `Check “${item.name}” back in?`,
    body: 'It was out past its due date — checking it in closes that loan.',
    confirmLabel: 'Check in',
    danger: false,
  }))) return
  await act(item.id, '📥 Checking in…', async () => {
    await api.post(`/items/${item.id}/checkin`, {})
  })
}

async function completeMaintenance(entry) {
  // "Done" closes a job that can only be closed once (the server refuses a re-do
  // with onlyIfOpen), so it asks before it closes the job out.
  if (!(await confirm({
    title: `Mark “${entry.name}” done?`,
    body: 'This closes the overdue maintenance job; it cannot be logged done again.',
    confirmLabel: 'Mark done',
    danger: true,
  }))) return
  await act(entry.id, '🔧 Marking done…', async () => {
    await api.put(`/items/${entry.itemId}/maintenance/${entry.id}`, {
      completedDate: new Date().toISOString().slice(0, 10),
      onlyIfOpen: true,
    })
  })
}

async function buyRestock(item) {
  // One tap records a purchase; a failed write keeps the row, and the Restock
  // page already offers Undo for a mistaken buy — same contract.
  await act(item.id, `🛒 Bought ${item.suggestedQuantity}`, async () => {
    await api.post(`/restock/${item.id}/restocked`, { quantity: item.suggestedQuantity })
  })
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
    <!-- The briefing: only rendered when something needs attention, so a calm
         household gets a calm dashboard. Each line goes to where you act on it. -->
    <div v-if="attention?.any" class="card" style="margin-bottom:16px;border-left:3px solid var(--danger)">
      <h2 style="margin:0 0 8px">Needs attention</h2>
      <div class="stack" style="gap:6px">
        <!-- Overdue checkouts: one row per lend still out. The check-in clears
             the row in place; the router-link beside the button is the context
             affordance (who has it). -->
        <div v-for="i in overdueLends" :key="'checkout-' + i.id" class="row" style="gap:8px;align-items:center">
          <span class="badge danger">Overdue</span>
          <router-link :to="'/checkouts'" class="fill">{{ i.name }}{{ i.to ? ' (to ' + i.to + ')' : '' }} still out</router-link>
          <button class="secondary sm" :disabled="!!busy[i.id]" @click="checkIn(i)">{{ busy[i.id] || '📥 Check in' }}</button>
          <span v-if="rowErrors[i.id]" class="row-error">{{ rowErrors[i.id] }}</span>
        </div>

        <!-- Overdue maintenance: one row per open job past its date. -->
        <div v-for="m in maintRows" :key="'maint-' + m.id" class="row" style="gap:8px;align-items:center">
          <span class="badge danger">Overdue</span>
          <router-link :to="'/maintenance'" class="fill">{{ m.name }}</router-link>
          <button class="secondary sm" :disabled="!!busy[m.id]" @click="completeMaintenance(m)">{{ busy[m.id] || '🔧 Mark done' }}</button>
          <span v-if="rowErrors[m.id]" class="row-error">{{ rowErrors[m.id] }}</span>
        </div>

        <!-- Consumables running low: one row per item. -->
        <div v-for="r in lowConsumables" :key="'restock-' + r.id" class="row" style="gap:8px;align-items:center">
          <span class="badge warn">Low</span>
          <router-link :to="'/restock'" class="fill">{{ r.name }} running low</router-link>
          <button class="secondary sm" :disabled="!!busy[r.id]" @click="buyRestock(r)">{{ busy[r.id] || '🛒 Bought it' }}</button>
          <span v-if="rowErrors[r.id]" class="row-error">{{ rowErrors[r.id] }}</span>
        </div>

        <!-- Warranties expiring within 30 days: no mutation maps to this yet, so
             it stays a link-only row. -->
        <router-link v-if="attention.warranty30" to="/report" class="row" style="gap:8px;align-items:center">
          <span class="badge warn">{{ attention.warranty30 }}</span>
          <span class="fill">warrant{{ attention.warranty30 === 1 ? 'y expires' : 'ies expire' }} within 30 days</span>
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

<style scoped>
/* An inline per-row error wraps under the action instead of stretching the row. */
.row { flex-wrap: wrap; }
.row-error { color: var(--danger); font-size: 0.85rem; }
</style>
