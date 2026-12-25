<script setup>
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api'
import { shortDate } from '../format'
import { useUI } from '../stores/ui'
import EmptyState from '../components/EmptyState.vue'
import ErrorState from '../components/ErrorState.vue'
import SnoozeControl from '../components/SnoozeControl.vue'
import { useLoader } from '../components/useLoader'
import { useSnooze } from '../components/useSnooze'
import { isSnoozed } from '../utils/snooze'

const router = useRouter()
const ui = useUI()
const rows = ref([])
const checkingIn = ref('') // item id with a pending check-in, so its button shows state

const { loading, error, reload: load } = useLoader(async () => {
  rows.value = (await api.get('/checkouts')).items
})
// An overdue lend you can't chase today (the borrower is away) can be snoozed:
// the digest and Home Assistant go quiet on it, this list keeps it, dimmed.
// Checking it in ends the snooze on the server. The checkout's own snooze: it
// never quiets the item's low stock (that one lives on the Restock page).
const { snoozing, snooze, clear } = useSnooze({
  url: (r) => `/items/${r.id}/checkout/snooze`,
  field: 'checkoutSnoozedUntil',
  apply: (r, until) => { rows.value = rows.value.map((x) => (x.id === r.id ? { ...x, snoozedUntil: until } : x)) },
  onGone: () => load(),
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
          <td>
            <router-link :to="'/items/' + r.id" @click.stop><strong>{{ r.name }}</strong></router-link>
            <!-- Only an overdue lend nags, so only it (or one already snoozed)
                 offers a snooze. @click.stop: acting must not also navigate. -->
            <div v-if="r.overdue || isSnoozed(r.snoozedUntil)" @click.stop>
              <SnoozeControl :item="r.name" :snoozed-until="r.snoozedUntil" :busy="!!snoozing[r.id]"
                             @snooze="snooze(r, $event)" @clear="clear(r)" />
            </div>
          </td>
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
            <button class="secondary sm" :disabled="checkingIn === r.id" @click="checkIn(r)">
              {{ checkingIn === r.id ? 'Checking in…' : '📥 Check in' }}
            </button>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>
