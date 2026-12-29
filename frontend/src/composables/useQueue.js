import { ref } from 'vue'
import { api } from '../api'
import { useUI } from '../stores/ui'

// Shopping-list queue writes for one item surface: queue the item, or take it
// off again. Both endpoints are idempotent — queueing twice is the same row,
// unqueueing an item that was never queued is a no-op — so a double tap is
// safe, and the response always states the queue's truth: `apply(item,
// queued)` puts that truth on whatever surface shows the flag. The write's own
// data-changed signal refreshes the lists behind the surface.
export function useQueue({ apply = () => {} } = {}) {
  const ui = useUI()
  const queueing = ref({}) // item id -> a queue write for that item is pending

  async function write(item, queued, done) {
    queueing.value[item.id] = true
    try {
      const res = queued
        ? await api.post(`/items/${item.id}/shopping-list`, {})
        : await api.del(`/items/${item.id}/shopping-list`)
      apply(item, res.queued)
      done(res)
    } catch (e) {
      if (e.status === 404) ui.error(`"${item.name}" is no longer available.`)
      else ui.error(e.message || `Cannot change the shopping list for "${item.name}".`)
    } finally {
      delete queueing.value[item.id]
    }
  }

  function queue(item) {
    if (queueing.value[item.id]) return
    return write(item, true, () =>
      ui.toast(`"${item.name}" is on your shopping list`, 'success',
        { action: { label: 'Undo', run: () => unqueue(item) } }))
  }

  function unqueue(item) {
    if (queueing.value[item.id]) return
    return write(item, false, () =>
      ui.toast(`"${item.name}" is off your shopping list`, 'success',
        { action: { label: 'Undo', run: () => queue(item) } }))
  }

  return { queueing, queue, unqueue }
}