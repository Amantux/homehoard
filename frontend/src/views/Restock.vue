<script setup>
import { computed, nextTick, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api'
import { expiryBadge } from '../format'
import { useUI } from '../stores/ui'
import EmptyState from '../components/EmptyState.vue'
import ErrorState from '../components/ErrorState.vue'
import RowReason from '../components/RowReason.vue'
import SnoozeControl from '../components/SnoozeControl.vue'
import { headerFor } from '../utils/reason'
import { useLoader } from '../components/useLoader'
import { useSnooze } from '../components/useSnooze'
import { isSnoozed } from '../utils/snooze'

// One tap writes stock with no confirmation, so the row under the pointer must be
// the row the user aimed at. A list that moved on every tap put the NEXT item under
// the second click of a double-click, and under the pointer of someone working down
// the list. So while it is being worked through, rows keep their slots: a bought row
// stays where it was, offering Undo, and nothing re-sorts.
const HOLD_MS = 60000 // this long after the last tap, a refresh may rearrange the list
// Clicks on one row this close together are one gesture (double-click, double-tap,
// key repeat), and a click this soon after rows did move was aimed at what was there.
const SETTLE_MS = 600

const router = useRouter()
const ui = useUI()
const heading = ref(null)
const rows = ref([])
const busy = ref({})        // item id -> the label its button shows while a write is pending
const bought = ref({})      // item id -> { res, before }: POST response + row as it was, while held
const amounts = ref({})     // item id -> the amount the user entered, as text, until it is bought
const multiPlaced = ref({}) // item id -> true once the server refused a tap (several placements)
const lastClick = {}        // item id -> when its button was last clicked
let lastTap = 0             // when a tap or Undo last started
let rowsMovedAt = 0         // when a row last changed slot
let writesDone = 0          // purchases and Undos this page has seen land
const { loading, error, reload: load, refresh } = useLoader(async () => {
  const before = writesDone
  const { items } = await api.get('/restock')
  // A list fetched before a write landed shows the old count, which would look like
  // someone else's change. Each write asks for a newer list, so skip this one.
  if (before === writesDone) await placeRows(items)
})

// Can't buy it this week? Snooze it: the digest, Home Assistant's to-do list and
// the Dashboard go quiet on it, this list keeps it, dimmed and still buyable —
// buying it ends the snooze on the server. The row keeps its slot either way.
const { snoozing, snooze, clear } = useSnooze({
  url: (r) => `/items/${r.id}/snooze`,
  apply: (r, until) => { rows.value = rows.value.map((x) => (x.id === r.id ? { ...x, snoozedUntil: until } : x)) },
  onGone: () => refresh(),
})

const lowCount = computed(() => rows.value.filter((r) => !r.queued && !bought.value[r.id]).length)
const queuedCount = computed(() => rows.value.filter((r) => r.queued && !bought.value[r.id]).length)
// The "What counts here" line, phrased from the rules the rows actually carry;
// null (no header) while the list is loading, empty, or reason-free.
const header = computed(() => headerFor(rows.value))
// The row the "Queued" header sits above: the first queued row, -1 when nothing
// is queued. placeRows keeps queued rows together at the end, so one header
// covers the whole block.
const firstQueued = computed(() => rows.value.findIndex((r) => r.queued))
// How many a tap records: the suggestion, until the user enters another amount.
// A queued row has no threshold, hence no suggestion: it buys 1 unless changed.
const amountText = (r) => amounts.value[r.id] ?? String(r.suggestedQuantity ?? 1)
// null when it is not a purchase: blank, zero or less, or finer than the 3 decimals
// the server keeps.
function amountOf(r) {
  const text = amountText(r).trim()
  const n = Number(text)
  return text && n > 0 && Number.isFinite(n) && Math.round(n * 1000) / 1000 === n ? n : null
}
const buttonLabel = (r) => busy.value[r.id] || (bought.value[r.id] ? 'Undo' : `Bought ${amountOf(r) ?? ''}`.trim())
// The server flags the rows also expiring soon (same window as the digest), low
// or queued alike, so the badge and the row flag share that one answer.
const expiry = (r) => (r.isExpiringSoon ? expiryBadge(r.expiresOn) : null)

// The server's list, fitted to the slots on screen: numbers update, newly low items
// join at the end, and a row only leaves if something else took it off the list. A
// held row stays until its count moves in a way this page didn't do.
function fitToSlots(fresh) {
  const latest = new Map(fresh.map((r) => [r.id, r]))
  const shown = new Set(rows.value.map((r) => r.id))
  const kept = rows.value.flatMap((r) => {
    const now = latest.get(r.id)
    const hold = bought.value[r.id]
    if (busy.value[r.id] || (hold && (!now || now.onHand === hold.res.onHand))) return [r]
    if (hold) delete bought.value[r.id]
    return now ? [now] : []
  })
  return [...kept, ...fresh.filter((r) => !shown.has(r.id))]
}

async function placeRows(fresh) {
  let next = fresh
  if (Date.now() - lastTap < HOLD_MS) next = fitToSlots(fresh)
  else bought.value = {}
  // Queued rows always render under the Queued header: a low row that turns up
  // during a held gesture joins the low block instead of landing under it.
  // Stable within each block, so held rows keep their order.
  next = [...next.filter((r) => !r.queued), ...next.filter((r) => r.queued)]
  if (rows.value.some((r, i) => next[i]?.id !== r.id)) rowsMovedAt = Date.now()

  // A row that leaves takes keyboard focus with it, and moving one can drop it too:
  // hand focus back, to whatever now sits in that slot if the row is gone. Slots
  // count data rows only — the Queued header row is not one.
  const focused = document.activeElement
  const row = focused?.closest('.restock-table tbody tr')
  const slot = row ? [...row.parentElement.querySelectorAll('tr[data-slot]')].indexOf(row) : -1
  rows.value = next
  if (slot < 0) return
  await nextTick()
  const actions = document.querySelectorAll('.restock-table tbody tr[data-slot] td:last-child > *')
  const target = focused.isConnected ? focused : actions[slot] ?? actions[actions.length - 1] ?? heading.value
  target?.focus()
}

function tapRow(r) {
  const now = Date.now()
  const sameGesture = now - (lastClick[r.id] ?? 0) < SETTLE_MS
  lastClick[r.id] = now
  if (sameGesture || now - rowsMovedAt < SETTLE_MS || busy.value[r.id]) return
  if (!bought.value[r.id] && amountOf(r) === null) {
    ui.error(`Enter how many of “${r.name}” you bought. Use a number more than 0, with 3 decimals or less.`)
    document.getElementById(`amount-${r.id}`)?.focus()
    return
  }
  lastTap = now
  if (bought.value[r.id]) undoBought(r)
  else markBought(r)
}

// Enter in the amount field buys that amount. Focus goes to the button first: the
// field leaves the row when the purchase lands, and would take the focus with it.
function enterAmount(r, event) {
  event.target.closest('tr').querySelector('td:last-child button')?.focus()
  tapRow(r)
}

async function markBought(r) {
  busy.value[r.id] = 'Adding…'
  try {
    // The number on the button, not "whatever you suggest by now": the tap says
    // "I bought this many", and another client may have moved the suggestion.
    const res = await api.post(`/restock/${r.id}/restocked`, { quantity: amountOf(r) })
    writesDone++
    delete amounts.value[r.id]
    refresh()
    // The response IS the row's new state, and no refresh can move it. So the
    // confirmation doesn't depend on that refresh ever coming back. A queued row
    // keeps its place under the Queued header while held: the entry the purchase
    // cleared is gone from the server, but the row on screen is still the one
    // that was queued, and Undo puts the count back.
    bought.value[r.id] = { res, before: r }
    rows.value = rows.value.map((x) => (x.id === r.id ? { ...res, queued: r.queued } : x))
    // Buying the suggestion clears an item, so this means a smaller amount, or that
    // someone used some since the list loaded.
    const stillLow = res.isLow ? ', which is still at or below its minimum' : ''
    ui.toast(`Added ${res.bought}. You now have ${res.onHand} of “${res.name}”${stillLow}`)
  } catch (e) {
    if (e.status === 409) {
      multiPlaced.value[r.id] = true
      ui.toast(`“${r.name}” is in more than one place. Edit its placements to record where you put the new stock.`, 'info')
      await nextTick()
      document.getElementById(`placements-${r.id}`)?.focus() // the button it replaced had focus
    } else {
      ui.error(e.status === 404 ? `“${r.name}” is no longer available.` : e.message || `Cannot record the purchase of “${r.name}”.`)
      refresh() // a 404 or 422 means this row is out of date
    }
  } finally {
    delete busy.value[r.id]
  }
}

async function undoBought(r) {
  const { res, before } = bought.value[r.id]
  busy.value[r.id] = 'Undoing…'
  try {
    // PUT writes an absolute count, so put it back only if nothing has moved since
    // the tap: otherwise Undo would wipe out someone else's change. And PUT quietly
    // ignores quantity once an item has several placements, so the count it reports
    // decides, not the 200.
    const now = await api.get(`/items/${r.id}`)
    const after = now.quantity === res.onHand
      ? await api.put(`/items/${r.id}`, { quantity: res.previousOnHand })
      : now
    writesDone++
    if (after.quantity === res.previousOnHand) {
      rows.value = rows.value.map((x) => (x.id === r.id ? { ...before, onHand: res.previousOnHand } : x))
      ui.toast(`Purchase undone. You have ${res.previousOnHand} of “${res.name}”`)
    } else {
      ui.error(`Cannot undo: the quantity of “${res.name}” changed after that (now ${after.quantity}). Change it on the item page.`)
    }
    delete bought.value[r.id]
  } catch (e) {
    // Deleted, or hidden by a vault that locked meanwhile: the purchase may well
    // stand, so don't claim it is gone. A failure keeps the row, so Undo can be retried.
    if (e.status === 404) {
      delete bought.value[r.id]
      ui.toast(`“${res.name}” is no longer available here, so you cannot undo this.`, 'info')
    } else {
      ui.error(e.message || `Cannot undo the purchase of “${res.name}”.`)
    }
  } finally {
    delete busy.value[r.id]
  }
  refresh()
}
</script>

<template>
  <div class="page-head">
    <h1 ref="heading" tabindex="-1">Restock</h1>
    <span v-if="lowCount" class="badge warn">{{ lowCount }} low</span>
    <span v-if="queuedCount" class="badge">{{ queuedCount }} queued</span>
    <div class="grow"></div>
  </div>
  <p v-if="header" class="muted counts-header">{{ header }}</p>
  <p v-if="!loading && !error && rows.length" class="muted counts-header">
    Bought adds the amount to your stock. If you bought a different amount, change the number first.</p>

  <div v-if="loading" class="card"><div class="skeleton" style="height:200px"></div></div>
  <ErrorState v-else-if="error" :message="error" @retry="load" />
  <EmptyState v-else-if="!rows.length" icon="🛒" title="Nothing is running low"
              hint="Edit an item and enter a number for “Restock at”. When the quantity is at or below that number, the item shows here with the amount to buy. Items you add to your shopping list show here too, under Queued." />

  <div v-else class="card card-flush restock-table">
    <table>
      <thead><tr><th>Item</th><th>On hand</th><th>Restock at</th><th>Buy</th><th><span class="visually-hidden">Record purchase</span></th></tr></thead>
      <tbody>
        <template v-for="(r, i) in rows" :key="r.id">
          <!-- The Queued header sits above the first queued row: queued rows are
               kept together at the end (placeRows), so one header covers them. -->
          <tr v-if="i === firstQueued" class="section-row"><td colspan="5">Queued</td></tr>
          <tr class="clickable" :data-slot="i"
              :class="{ done: bought[r.id], expiring: r.isExpiringSoon, snoozed: isSnoozed(r.snoozedUntil) }"
              @click="router.push('/items/' + r.id)">
            <td class="what">
              <router-link :to="'/items/' + r.id" @click.stop><strong>{{ r.name }}</strong></router-link>
              <span v-if="expiry(r)" class="badge" :class="expiry(r).tone" style="margin-left:6px">{{ expiry(r).text }}</span>
              <span v-if="r.hidden" class="badge" style="margin-left:6px">🔒 Hidden</span>
              <RowReason :reason="r.reason" :row="r" />
              <span v-if="expiry(r)?.tone === 'danger'" class="old-stock">The {{ r.onHand }} on hand
                {{ Number(r.onHand) === 1 ? 'is' : 'are' }} expired. After you buy new stock, change the expiry date on the item page.</span>
              <!-- In the name cell, not beside the one-tap button: that cell is
                   the row's single action (the focus hand-off counts on it).
                   @click.stop: acting must not also navigate. -->
              <div v-if="!bought[r.id]" @click.stop>
                <SnoozeControl :item="r.name" :snoozed-until="r.snoozedUntil" :busy="!!snoozing[r.id]"
                               @snooze="snooze(r, $event)" @clear="clear(r)" />
              </div>
            </td>
            <td data-label="On hand">{{ r.onHand }}</td>
            <!-- A queued row has no threshold: nothing to restock AT, just something to buy. -->
            <td data-label="Restock at">{{ r.threshold ?? '—' }}</td>
            <!-- @click.stop: a tap in the field must not open the item. -->
            <td class="buy" @click.stop>
              <span v-if="bought[r.id]" class="badge ok">Added {{ bought[r.id].res.bought }}</span>
              <span v-else-if="multiPlaced[r.id]" class="badge warn">＋{{ r.suggestedQuantity ?? 1 }}</span>
              <input v-else :id="'amount-' + r.id" type="number" inputmode="decimal" min="0" step="any"
                     :value="amountText(r)" :readonly="!!busy[r.id]" :aria-label="`Amount bought of ${r.name}`"
                     @input="amounts[r.id] = $event.target.value" @focus="$event.target.select()"
                     @keydown.enter.prevent="enterAmount(r, $event)" />
            </td>
            <!-- @click.stop like every action inside a clickable row: without it,
                 recording a purchase would ALSO navigate to the item. -->
            <td class="act" @click.stop>
              <router-link v-if="multiPlaced[r.id]" :id="'placements-' + r.id" :to="'/items/' + r.id">Edit placements</router-link>
              <!-- aria-disabled, not disabled: a disabled button drops keyboard focus,
                   and one element for every state keeps it through Bought, Adding, Undo. -->
              <button v-else class="secondary sm" :aria-disabled="!!busy[r.id]"
                      :aria-label="`${buttonLabel(r)}: ${r.name}`" @click="tapRow(r)">
                {{ buttonLabel(r) }}
              </button>
            </td>
          </tr>
        </template>
      </tbody>
    </table>
  </div>
</template>

<style scoped>
/* The one-tap button must stay on screen, not behind a sideways scroll: when there
   is no room each row becomes a card, with the amount and the button on one line
   that is as wide as the card. A container query because the sidebar, not just the screen, sets the width.
   The bottom margin clears the chat button (fixed, 24px up and 56px tall), which
   would otherwise sit on the last row's button at full scroll. */
.restock-table { container-type: inline-size; margin-bottom: 80px; }
/* The header line sits tight under the title and above the list. */
.counts-header { margin: -14px 0 14px; }
.restock-table .badge { white-space: nowrap; }
.buy input { width: 84px; min-height: 36px; text-align: center; font-variant-numeric: tabular-nums; }
.act { text-align: right; }
.old-stock { display: block; font-size: 0.82rem; }
.restock-table tr.done td { color: var(--muted); }
/* The Queued header: a full-width divider above the first queued row, so the
   block reads as one list, not as rows that leaked past the low ones. */
.restock-table tr.section-row td {
  background: var(--surface-2); color: var(--muted);
  font-size: 0.82rem; font-weight: 600; letter-spacing: 0.03em;
}
/* Low AND expiring: a warning edge on the row's first cell — the same visual
   language as the dashboard's "Needs attention" cards. The server's isExpiringSoon
   flag is the whole condition, low rows and queued rows alike. */
.restock-table tr.expiring td:first-child { border-left: 3px solid var(--warning); }
/* No double-tap zoom on the button: two quick taps must stay two taps on it. */
.restock-table button { touch-action: manipulation; min-width: 5.5em; justify-content: center; }
.restock-table button[aria-disabled="true"] { opacity: 0.5; cursor: not-allowed; }
@container (max-width: 560px) {
  thead { display: none; }
  table, tbody { display: block; }
  tr[data-slot] { display: grid; grid-template-columns: repeat(2, auto) 1fr; gap: 0 20px; padding: 14px 16px;
    border-bottom: 1px solid var(--border); }
  tr[data-slot]:last-child { border-bottom: none; }
  /* The Queued header is not a data row: it stays a block strip, not a card. */
  tr.section-row { display: block; padding: 10px 16px; border-bottom: 1px solid var(--border); }
  td { padding: 3px 0; border: none; }
  td[data-label]::before { content: attr(data-label) " "; color: var(--muted); font-size: 0.82rem; }
  .what { grid-column: 1 / -1; overflow-wrap: anywhere; }
  .buy, .act { padding-top: 10px; align-self: center; }
  .buy { grid-column: 1; }
  .act { grid-column: 2 / -1; }
  .buy input { min-height: 44px; }
  .act button { width: 100%; min-height: 44px; }
  .restock-table tr.expiring { border-left: 3px solid var(--warning); }
  .restock-table tr.expiring td:first-child { border-left: none; }
}
</style>
