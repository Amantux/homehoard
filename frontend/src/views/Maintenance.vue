<script setup>
import { ref, computed } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api'
import { money, shortDate, loadCurrency } from '../format'
import EmptyState from '../components/EmptyState.vue'
import ErrorState from '../components/ErrorState.vue'
import MaintenanceDone from '../components/MaintenanceDone.vue'
import SnoozeControl from '../components/SnoozeControl.vue'
import { useLoader } from '../components/useLoader'
import { useSnooze } from '../components/useSnooze'
import { isSnoozed } from '../utils/snooze'

const router = useRouter()
const data = ref({ entries: [], costTotal: 0 })
const filter = ref('both')

// useLoader: a failed load previously left `loading` true forever (the
// permanent-skeleton failure), and a thrown filter change did the same.
const { loading, error, reload: load, refresh } = useLoader(async () => {
  await loadCurrency()
  const p = filter.value === 'both' ? '' : '?status=' + filter.value
  data.value = await api.get('/maintenance' + p)
})

// An overdue job you can't get to yet can be snoozed: the digest and Home
// Assistant go quiet on it, this list keeps it, dimmed. Completing the job ends
// the snooze on the server.
const { snoozing, snooze, clear } = useSnooze({
  url: (m) => `/items/${m.itemId}/maintenance/${m.id}/snooze`,
  apply: (m, until) => {
    data.value.entries = data.value.entries.map((x) => (x.id === m.id ? { ...x, snoozedUntil: until } : x))
  },
  onGone: () => load(),
})
const canSnooze = (m) => m.status !== 'completed' && (m.overdue || isSnoozed(m.snoozedUntil))

// Each job shows once: open jobs under Upcoming, the soonest first and those with
// no date last; done jobs under Completed.
const scheduled = computed(() => data.value.entries.filter((e) => e.status === 'scheduled')
  .sort((a, b) => (a.scheduledDate || '9999').localeCompare(b.scheduledDate || '9999')))
const completed = computed(() => data.value.entries.filter((e) => e.status === 'completed'))
const doneFor = ref(null) // the job in the "Mark done" dialog
</script>

<template>
  <div class="page-head">
    <h1>Maintenance</h1>
    <div class="grow"></div>
    <span class="badge">Total spent: {{ money(data.costTotal) }}</span>
    <select aria-label="Filter" v-model="filter" style="width:auto" @change="load">
      <option value="both">All</option>
      <option value="scheduled">Scheduled</option>
      <option value="completed">Completed</option>
    </select>
  </div>

  <div v-if="loading" class="card"><div class="skeleton" style="height:200px"></div></div>
  <ErrorState v-else-if="error" :message="error" @retry="load" />
  <template v-else-if="data.entries.length">
    <div v-if="scheduled.length" class="card" style="margin-bottom:16px">
      <h2>Upcoming</h2>
      <ul class="jobs">
        <li v-for="m in scheduled" :key="m.id" :class="{ snoozed: isSnoozed(m.snoozedUntil) }">
          <div class="job">
            <router-link :to="'/items/' + m.itemId"><strong>{{ m.name }}</strong></router-link>
            <span v-if="m.recurMonths" class="badge" :title="`Repeats every ${m.recurMonths} months`">↻ {{ m.recurMonths }}mo</span>
            <div class="muted txt-sm">{{ m.itemName }}<template v-if="m.description"> · {{ m.description }}</template></div>
          </div>
          <div class="when">
            <span v-if="m.overdue" class="badge danger">Overdue</span>
            {{ m.scheduledDate ? shortDate(m.scheduledDate) : 'No date' }}
            <span v-if="m.cost" class="muted"> · {{ money(m.cost) }}</span>
            <!-- Only an overdue job nags, so only it (or one already snoozed)
                 offers a snooze. -->
            <SnoozeControl v-if="canSnooze(m)" :item="m.name" :snoozed-until="m.snoozedUntil" :busy="!!snoozing[m.id]"
                           @snooze="snooze(m, $event)" @clear="clear(m)" />
          </div>
          <span v-if="m.itemArchived || m.itemSold" class="badge">{{ m.itemArchived ? 'Item archived' : 'Item sold' }}</span>
          <button v-else class="secondary sm" :aria-label="`Mark ${m.name} done`" @click="doneFor = m">Mark done</button>
        </li>
      </ul>
    </div>

    <div v-if="completed.length" class="card card-flush">
      <h2 class="table-title">Completed</h2>
      <table>
        <thead><tr><th>Task</th><th>Item</th><th>Date</th><th>Cost</th></tr></thead>
        <tbody>
          <tr v-for="m in completed" :key="m.id" class="clickable" @click="router.push('/items/'+m.itemId)">
            <td><router-link :to="'/items/' + m.itemId" @click.stop><strong>{{ m.name }}</strong></router-link> <span v-if="m.recurMonths" class="badge" :title="`Repeats every ${m.recurMonths} months`">↻ {{ m.recurMonths }}mo</span><div class="muted" style="font-size:0.8rem">{{ m.description }}</div></td>
            <td>{{ m.itemName }}</td>
            <td>{{ shortDate(m.completedDate) }}</td>
            <td>{{ money(m.cost) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </template>
  <div v-else class="card">
    <EmptyState icon="🔧" title="No maintenance records"
                hint="To add maintenance, open an item and select its Maintenance tab." />
  </div>
  <MaintenanceDone v-if="doneFor" :job="doneFor" @close="doneFor = null" @changed="refresh" />
</template>

<style scoped>
.jobs { list-style: none; margin: 0; padding: 0; }
.jobs li { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 16px; padding: 12px 0; border-bottom: 1px solid var(--border); }
.jobs li:last-child { border-bottom: none; padding-bottom: 0; }
.jobs li.snoozed { color: var(--muted); }
.job { flex: 2 1 200px; min-width: 0; overflow-wrap: anywhere; }
.when { flex: 1 1 150px; min-width: 0; }
.table-title { margin: 0; padding: 16px 16px 4px; }
</style>
