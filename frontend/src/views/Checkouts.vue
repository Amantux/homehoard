<script setup>
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api'
import { shortDate } from '../format'
import EmptyState from '../components/EmptyState.vue'
import ErrorState from '../components/ErrorState.vue'
import SnoozeControl from '../components/SnoozeControl.vue'
import { useLoader } from '../components/useLoader'
import { useSnooze } from '../components/useSnooze'
import { useCheckIn } from '../composables/useCheckIn'
import BaseModal from '../components/BaseModal.vue'
import { useUI } from '../stores/ui'
import { isSnoozed, localToday } from '../utils/snooze'

const router = useRouter()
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

const doCheckIn = useCheckIn(() => load())
async function checkIn(row) {
  checkingIn.value = row.id
  await doCheckIn(row)
  checkingIn.value = ''
}

// A new due date without a trip to the item page. An empty one means "no due date".
const ui = useUI()
const dated = ref(null) // the row in the sheet
const due = ref('')
const saving = ref(false)
const dueError = ref('')
const dueOf = (row) => (row.checkoutDue || '').slice(0, 10)
function changeDue(row) {
  due.value = dueOf(row)
  dueError.value = ''
  dated.value = row
}
async function saveDue() {
  if (saving.value) return
  saving.value = true
  try {
    await api.patch(`/items/${dated.value.id}/checkout`, { due: due.value || null })
    ui.toast(due.value ? `“${dated.value.name}” is due on ${shortDate(due.value)}` : `“${dated.value.name}” has no due date now`)
    dated.value = null
    await load()
  } catch (e) {
    dueError.value = e.message || 'Cannot save the due date. Try again.'
  } finally {
    saving.value = false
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
            <span v-if="r.hidden" class="badge">🔒 Hidden</span>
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
            <button class="ghost sm" :aria-label="`Change due date: ${r.name}`" @click="changeDue(r)">Change due date</button>
          </td>
        </tr>
      </tbody>
    </table>
  </div>

  <BaseModal v-if="dated" :title="`Due date of “${dated.name}”`" width="380px" :dirty="due !== dueOf(dated)"
             @close="dated = null" v-slot="{ close }">
    <form @submit.prevent="saveDue">
      <label class="field"><span>Due back</span>
        <input v-model="due" type="date" autofocus />
        <small v-if="due && due < localToday()" class="muted" role="status">This date is in the past.</small></label>
      <p v-if="dueError" class="field-error" role="alert">{{ dueError }}</p>
      <div class="due-buttons">
        <button type="button" class="secondary" @click="close">Cancel</button>
        <button type="submit" :disabled="saving">{{ saving ? 'Saving…' : 'Save' }}</button>
      </div>
    </form>
  </BaseModal>
</template>

<style scoped>
.lent-out { container-type: inline-size; }
.act { text-align: right; }
.due-buttons { display: flex; justify-content: flex-end; gap: 8px; }
.due-buttons button { min-height: 44px; }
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
