<script setup>
import { ref, computed } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api'
import { money, shortDate, loadCurrency } from '../format'
import { useUI } from '../stores/ui'
import EmptyState from '../components/EmptyState.vue'
import ErrorState from '../components/ErrorState.vue'
import SnoozeControl from '../components/SnoozeControl.vue'
import { isSnoozed, snoozeUntilLabel } from '../utils/snooze'
import { useLoader } from '../components/useLoader'

const router = useRouter()
const ui = useUI()
const data = ref({ entries: [], costTotal: 0 })
const filter = ref('both')
const snoozing = ref({})   // entry id -> a snooze write for that row is pending

// useLoader: a failed load previously left `loading` true forever (the
// permanent-skeleton failure), and a thrown filter change did the same.
const { loading, error, reload: load } = useLoader(async () => {
  await loadCurrency()
  const p = filter.value === 'both' ? '' : '?status=' + filter.value
  data.value = await api.get('/maintenance' + p)
})

const scheduled = computed(() => data.value.entries.filter((e) => e.status === 'scheduled'))
// Say the status in words; the badge colour alone doesn't convey "overdue".
function statusLabel(m) {
  if (m.status === 'completed') return 'Done'
  if (m.overdue) return 'Overdue'
  return m.status === 'scheduled' ? 'Scheduled' : m.status
}

// Both snooze actions answer with the entry, which IS the row's new snooze
// state: the row takes snoozedUntil from the response and stays on the list —
// a snoozed row is dimmed, not gone. Completing a job clears the snooze
// server-side.
function applySnooze(m, res) {
  data.value.entries = data.value.entries.map((x) => (x.id === m.id ? { ...x, snoozedUntil: res.snoozedUntil } : x))
}

async function snoozeEntry(m, until) {
  snoozing.value[m.id] = true
  try {
    const res = await api.post(`/items/${m.itemId}/maintenance/${m.id}/snooze`, { until })
    applySnooze(m, res)
    ui.toast(`${m.name} is snoozed until ${snoozeUntilLabel(res.snoozedUntil)}`)
  } catch (e) {
    ui.error(e.message || `Could not snooze ${m.name}.`)
  } finally {
    delete snoozing.value[m.id]
  }
}

async function clearSnooze(m) {
  snoozing.value[m.id] = true
  try {
    const res = await api.del(`/items/${m.itemId}/maintenance/${m.id}/snooze`)
    applySnooze(m, res)
    ui.toast(`${m.name} is no longer snoozed`)
  } catch (e) {
    ui.error(e.message || `Could not clear the snooze for ${m.name}.`)
  } finally {
    delete snoozing.value[m.id]
  }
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
      <table><tbody>
        <tr v-for="m in scheduled" :key="m.id" class="clickable" :class="{ snoozed: isSnoozed(m.snoozedUntil) }" @click="router.push('/items/'+m.itemId)">
          <td><router-link :to="'/items/' + m.itemId" @click.stop><strong>{{ m.name }}</strong></router-link> <span v-if="m.recurMonths" class="badge" :title="`Repeats every ${m.recurMonths} months`">↻ {{ m.recurMonths }}mo</span></td>
          <td>{{ m.itemName }}</td>
          <td><span v-if="m.overdue" class="badge danger">Overdue</span> {{ shortDate(m.scheduledDate) }}</td>
          <td>{{ money(m.cost) }}</td>
          <!-- @click.stop like every action inside a clickable row: without it,
               snoozing would ALSO navigate to the item. -->
          <td @click.stop style="text-align:right">
            <SnoozeControl :item="m.name" :snoozed-until="m.snoozedUntil" :busy="!!snoozing[m.id]"
                           @snooze="snoozeEntry(m, $event)" @clear="clearSnooze(m)" />
          </td>
        </tr>
      </tbody></table>
    </div>

    <div class="card card-flush">
      <table>
        <thead><tr><th>Task</th><th>Item</th><th>Status</th><th>Date</th><th>Cost</th><th><span class="visually-hidden">Snooze</span></th></tr></thead>
        <tbody>
          <tr v-for="m in data.entries" :key="m.id" class="clickable" :class="{ snoozed: isSnoozed(m.snoozedUntil) }" @click="router.push('/items/'+m.itemId)">
            <td><router-link :to="'/items/' + m.itemId" @click.stop><strong>{{ m.name }}</strong></router-link> <span v-if="m.recurMonths" class="badge" :title="`Repeats every ${m.recurMonths} months`">↻ {{ m.recurMonths }}mo</span><div class="muted" style="font-size:0.8rem">{{ m.description }}</div></td>
            <td>{{ m.itemName }}</td>
            <td><span class="badge" :class="m.status==='completed'?'ok':(m.overdue?'danger':'')">{{ statusLabel(m) }}</span></td>
            <td>{{ shortDate(m.completedDate || m.scheduledDate) }}</td>
            <td>{{ money(m.cost) }}</td>
            <!-- @click.stop like every action inside a clickable row: without it,
                 snoozing would ALSO navigate to the item. Completed jobs are not
                 nags; they get no control. -->
            <td @click.stop style="text-align:right">
              <SnoozeControl v-if="m.status !== 'completed'" :item="m.name" :snoozed-until="m.snoozedUntil"
                             :busy="!!snoozing[m.id]"
                             @snooze="snoozeEntry(m, $event)" @clear="clearSnooze(m)" />
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </template>
  <div v-else class="card">
    <EmptyState icon="🔧" title="No maintenance records"
                hint="Log maintenance from any item's Maintenance tab." />
  </div>
</template>

<style scoped>
/* A snoozed row is dimmed, not gone: it stays tappable and still offers its
   Done path — completing a job clears the snooze server-side. */
tr.snoozed td { color: var(--muted); }
</style>
