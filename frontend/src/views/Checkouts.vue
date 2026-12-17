<script setup>
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api'
import { shortDate } from '../format'
import { useUI } from '../stores/ui'
import EmptyState from '../components/EmptyState.vue'
import ErrorState from '../components/ErrorState.vue'
import SnoozeControl from '../components/SnoozeControl.vue'
import { isSnoozed, snoozeUntilLabel } from '../utils/snooze'
import { useLoader } from '../components/useLoader'

const router = useRouter()
const ui = useUI()
const rows = ref([])
const checkingIn = ref('') // item id with a pending check-in, so its button shows state
const snoozing = ref({})   // item id -> a snooze write for that row is pending

const { loading, error, reload: load } = useLoader(async () => {
  rows.value = (await api.get('/checkouts')).items
})

// Overdue first — that is what someone opens this page to see.
const sorted = computed(() =>
  [...rows.value].sort((a, b) => (b.overdue ? 1 : 0) - (a.overdue ? 1 : 0)))
const overdueCount = computed(() => rows.value.filter((r) => r.overdue).length)

async function checkIn(row) {
  checkingIn.value = row.id
  try {
    await api.post(`/items/${row.id}/checkin`, {})
    ui.toast(`${row.name} is back`)
    await load()
  } catch (e) {
    ui.error(e.message || `Could not check ${row.name} in.`)
  } finally {
    checkingIn.value = ''
  }
}

// Both snooze actions answer with the item, which IS the row's new snooze
// state: the row takes snoozedUntil from the response and stays on the list —
// a snoozed row is dimmed, not gone. Checking in clears the snooze server-side.
function applySnooze(r, res) {
  rows.value = rows.value.map((x) => (x.id === r.id ? { ...x, snoozedUntil: res.snoozedUntil } : x))
}

async function snoozeRow(r, until) {
  snoozing.value[r.id] = true
  try {
    const res = await api.post(`/items/${r.id}/snooze`, { until })
    applySnooze(r, res)
    ui.toast(`${r.name} is snoozed until ${snoozeUntilLabel(res.snoozedUntil)}`)
  } catch (e) {
    ui.error(e.message || `Could not snooze ${r.name}.`)
  } finally {
    delete snoozing.value[r.id]
  }
}

async function clearSnooze(r) {
  snoozing.value[r.id] = true
  try {
    const res = await api.del(`/items/${r.id}/snooze`)
    applySnooze(r, res)
    ui.toast(`${r.name} is no longer snoozed`)
  } catch (e) {
    ui.error(e.message || `Could not clear the snooze for ${r.name}.`)
  } finally {
    delete snoozing.value[r.id]
  }
}
</script>

<template>
  <div class="page-head">
    <h1>Checked out</h1>
    <span v-if="overdueCount" class="badge danger">{{ overdueCount }} overdue</span>
    <div class="grow"></div>
  </div>

  <div v-if="loading" class="card"><div class="skeleton" style="height:200px"></div></div>
  <ErrorState v-else-if="error" :message="error" @retry="load" />
  <EmptyState v-else-if="!rows.length" icon="📤" title="Nothing is checked out"
              hint="Lend something out from its item page — who has it and a due date are optional. It shows up here until it comes back." />

  <div v-else class="card card-flush">
    <table>
      <thead>
        <tr><th>Item</th><th>Who</th><th>Since</th><th>Due</th><th></th></tr>
      </thead>
      <tbody>
        <tr v-for="r in sorted" :key="r.id" class="clickable" :class="{ snoozed: isSnoozed(r.snoozedUntil) }"
            @click="router.push('/items/' + r.id)">
          <td><router-link :to="'/items/' + r.id" @click.stop><strong>{{ r.name }}</strong></router-link></td>
          <td>{{ r.checkedOutTo || '—' }}</td>
          <td>{{ shortDate(r.checkedOutAt) }}</td>
          <td>
            <!-- Independent v-ifs, not an else-chain: the server guarantees
                 overdue/dueSoon are mutually exclusive, and the plain due date
                 shows only when neither badge is. -->
            <span v-if="r.overdue" class="badge danger">Overdue · {{ shortDate(r.checkoutDue) }}</span>
            <span v-if="r.dueSoon" class="badge warn">Due soon · {{ shortDate(r.checkoutDue) }}</span>
            <template v-if="!r.overdue && !r.dueSoon">{{ r.checkoutDue ? shortDate(r.checkoutDue) : '—' }}</template>
          </td>
          <!-- @click.stop like every action inside a clickable row: without it,
               checking in would ALSO navigate to the item. -->
          <td @click.stop style="text-align:right">
            <SnoozeControl v-if="r.overdue || isSnoozed(r.snoozedUntil)" :item="r.name"
                           :snoozed-until="r.snoozedUntil" :busy="!!snoozing[r.id]"
                           @snooze="snoozeRow(r, $event)" @clear="clearSnooze(r)" />
            <button class="secondary sm" :disabled="checkingIn === r.id" @click="checkIn(r)">
              {{ checkingIn === r.id ? 'Checking in…' : '📥 Check in' }}
            </button>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<style scoped>
/* A snoozed row is dimmed, not gone: it stays tappable and still offers
   Check in — checking in clears the snooze server-side. */
tr.snoozed td { color: var(--muted); }
</style>
