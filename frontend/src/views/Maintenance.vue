<script setup>
import { ref, computed } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api'
import { money, shortDate, loadCurrency } from '../format'
import EmptyState from '../components/EmptyState.vue'
import ErrorState from '../components/ErrorState.vue'
import SnoozeControl from '../components/SnoozeControl.vue'
import { useLoader } from '../components/useLoader'
import { useSnooze } from '../components/useSnooze'
import { isSnoozed } from '../utils/snooze'

const router = useRouter()
const data = ref({ entries: [], costTotal: 0 })
const filter = ref('both')

// useLoader: a failed load previously left `loading` true forever (the
// permanent-skeleton failure), and a thrown filter change did the same.
const { loading, error, reload: load } = useLoader(async () => {
  await loadCurrency()
  const p = filter.value === 'both' ? '' : '?status=' + filter.value
  data.value = await api.get('/maintenance' + p)
})

// An overdue job you can't get to yet can be snoozed: the digest and Home
// Assistant go quiet on it, this list keeps it, dimmed. Completing the job ends
// the snooze on the server. Both tables show the same entry objects.
const { snoozing, snooze, clear } = useSnooze({
  url: (m) => `/items/${m.itemId}/maintenance/${m.id}/snooze`,
  apply: (m, until) => {
    data.value.entries = data.value.entries.map((x) => (x.id === m.id ? { ...x, snoozedUntil: until } : x))
  },
  onGone: () => load(),
})
const canSnooze = (m) => m.status !== 'completed' && (m.overdue || isSnoozed(m.snoozedUntil))

const scheduled = computed(() => data.value.entries.filter((e) => e.status === 'scheduled'))
// Say the status in words; the badge colour alone doesn't convey "overdue".
function statusLabel(m) {
  if (m.status === 'completed') return 'Done'
  if (m.overdue) return 'Overdue'
  return m.status === 'scheduled' ? 'Scheduled' : m.status
}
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
      <div class="table-scroll" role="region" aria-label="Upcoming maintenance" tabindex="0">
      <table><tbody>
        <tr v-for="m in scheduled" :key="m.id" class="clickable" :class="{ snoozed: isSnoozed(m.snoozedUntil) }" @click="router.push('/items/'+m.itemId)">
          <td><router-link :to="'/items/' + m.itemId" @click.stop><strong>{{ m.name }}</strong></router-link> <span v-if="m.recurMonths" class="badge" :title="`Repeats every ${m.recurMonths} months`">↻ {{ m.recurMonths }}mo</span></td>
          <td>{{ m.itemName }}</td>
          <td><span v-if="m.overdue" class="badge danger">Overdue</span> {{ shortDate(m.scheduledDate) }}
            <!-- Only an overdue job nags, so only it (or one already snoozed)
                 offers a snooze — under its date, the widest cell, so a phone
                 keeps the table on screen. @click.stop: acting must not also
                 navigate. -->
            <div v-if="canSnooze(m)" @click.stop>
              <SnoozeControl :item="m.name" :snoozed-until="m.snoozedUntil" :busy="!!snoozing[m.id]"
                             @snooze="snooze(m, $event)" @clear="clear(m)" />
            </div>
          </td>
          <td>{{ money(m.cost) }}</td>
        </tr>
      </tbody></table>
      </div>
    </div>

    <div class="card card-flush">
      <table>
        <thead><tr><th>Task</th><th>Item</th><th>Status</th><th>Date</th><th>Cost</th></tr></thead>
        <tbody>
          <tr v-for="m in data.entries" :key="m.id" class="clickable" :class="{ snoozed: isSnoozed(m.snoozedUntil) }" @click="router.push('/items/'+m.itemId)">
            <td><router-link :to="'/items/' + m.itemId" @click.stop><strong>{{ m.name }}</strong></router-link> <span v-if="m.recurMonths" class="badge" :title="`Repeats every ${m.recurMonths} months`">↻ {{ m.recurMonths }}mo</span><div class="muted" style="font-size:0.8rem">{{ m.description }}</div></td>
            <td>{{ m.itemName }}</td>
            <td><span class="badge" :class="m.status==='completed'?'ok':(m.overdue?'danger':'')">{{ statusLabel(m) }}</span></td>
            <td>{{ shortDate(m.completedDate || m.scheduledDate) }}</td>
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
</template>
