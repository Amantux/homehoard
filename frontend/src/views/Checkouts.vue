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
    ui.toast(`Checked in ${row.name}`)
    await load()
  } catch (e) {
    ui.error(e.message || `Cannot check in ${row.name}.`)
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
              hint="To lend an item, check it out on its page. It shows here until you check it in." />

  <div v-else class="card card-flush lent-out">
    <table>
      <thead>
        <tr><th>Item</th><th>Who</th><th>Since</th><th>Due</th><th></th></tr>
      </thead>
      <tbody>
        <tr v-for="r in sorted" :key="r.id" class="clickable" :class="{ snoozed: isSnoozed(r.snoozedUntil) }"
            @click="router.push('/items/' + r.id)">
          <td class="what">
            <router-link :to="'/items/' + r.id" @click.stop><strong>{{ r.name }}</strong></router-link>
            <!-- Only an overdue lend nags, so only it (or one already snoozed)
                 offers a snooze. @click.stop: acting must not also navigate. -->
            <div v-if="r.overdue || isSnoozed(r.snoozedUntil)" @click.stop>
              <SnoozeControl :item="r.name" :snoozed-until="r.snoozedUntil" :busy="!!snoozing[r.id]"
                             @snooze="snooze(r, $event)" @clear="clear(r)" />
            </div>
          </td>
          <td data-label="Who">{{ r.checkedOutTo || '—' }}</td>
          <td data-label="Since">{{ shortDate(r.checkedOutAt) }}</td>
          <td data-label="Due">
            <!-- Independent v-ifs, not an else-chain: the server guarantees
                 overdue/dueSoon are mutually exclusive, and the plain due date
                 shows only when neither badge is. -->
            <span v-if="r.overdue" class="badge danger">Overdue · {{ shortDate(r.checkoutDue) }}</span>
            <span v-if="r.dueSoon" class="badge warn">Due soon · {{ shortDate(r.checkoutDue) }}</span>
            <template v-if="!r.overdue && !r.dueSoon">{{ r.checkoutDue ? shortDate(r.checkoutDue) : '—' }}</template>
          </td>
          <!-- @click.stop like every action inside a clickable row: without it,
               checking in would ALSO navigate to the item. -->
          <td class="act" @click.stop>
            <button class="secondary sm" :aria-label="`Check in ${r.name}`" :disabled="checkingIn === r.id" @click="checkIn(r)">
              {{ checkingIn === r.id ? 'Checking in…' : '📥 Check in' }}
            </button>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<style scoped>
.lent-out { container-type: inline-size; }
.act { text-align: right; }
/* No room for five columns: each row becomes a card with every value on it and a
   full-width Check in, instead of a table that hides Due and the button behind a
   sideways scroll. A container query because the sidebar sets the width too. The
   header row goes, so each value shows its own label. */
@container (max-width: 640px) {
  thead { display: none; }
  table, tbody { display: block; }
  tr { display: block; padding: 14px 16px; border-bottom: 1px solid var(--border); }
  tr:last-child { border-bottom: none; }
  td { display: flex; gap: 12px; align-items: baseline; padding: 3px 0; border: none; overflow-wrap: anywhere; }
  td[data-label]::before { content: attr(data-label); flex: 0 0 56px; color: var(--muted); font-size: 0.82rem; }
  .what { justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 0 12px; }
  .act { padding-top: 10px; }
  .act button { flex: 1; min-height: 44px; justify-content: center; }
}
</style>
