import { ref } from 'vue'
import { api } from '../api'
import { shortDate } from '../format'
import { useUI } from '../stores/ui'

// The snooze writes for one attention list (restock, checkouts, maintenance).
// `url(row)` is the row's snooze endpoint; `apply(row, snoozedUntil)` puts the
// server's answer on the row — a snoozed row is dimmed, never removed; and
// `onGone()` runs when the row turned out to be gone (404). `field` names the
// answer's key for THIS list's snooze (an item carries one per list: snoozedUntil
// for low stock, checkoutSnoozedUntil for a checkout). Snoozing toasts when the
// row comes back, with Undo; Undo and Clear are the same DELETE.
export function useSnooze({ url, apply, onGone = () => {}, field = 'snoozedUntil' }) {
  const ui = useUI()
  const snoozing = ref({}) // row id -> a snooze write for that row is pending

  async function write(row, method, body, done) {
    snoozing.value[row.id] = true
    try {
      const res = method === 'post' ? await api.post(url(row), body) : await api.del(url(row))
      apply(row, res[field])
      done(res)
    } catch (e) {
      if (e.status === 404) {
        ui.error(`“${row.name}” is no longer available.`)
        onGone()
      } else {
        ui.error(e.message || `Could not change the snooze for “${row.name}”.`)
      }
    } finally {
      delete snoozing.value[row.id]
    }
  }

  function clear(row) {
    return write(row, 'del', null, () => ui.toast(`“${row.name}” is no longer snoozed`))
  }

  function snooze(row, day) {
    return write(row, 'post', { until: day }, (res) => ui.toast(
      `“${row.name}” is snoozed — back ${shortDate(res[field])}`, 'success',
      { action: { label: 'Undo', run: () => clear(row) } }))
  }

  return { snoozing, snooze, clear }
}
