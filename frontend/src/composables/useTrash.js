// A delete moves things to the Trash (api/trash.py). This is the way back, shared by the
// Undo in the "deleted" toasts and by the Trash page.
import { useRouter } from 'vue-router'
import { api } from '../api'
import { useUI } from '../stores/ui'

const PATHS = { item: '/items/', bin: '/bins/', location: '/locations/' }

export function useTrash() {
  const ui = useUI()
  const router = useRouter()

  // Restore entries by trash id, one after the other, and say how it went: the server's
  // notices tell what could not be put back as it was. An entry that fails (purged, or
  // restored by someone else) does not hold back the rest. Without a server or a session
  // each one would fail, so then it stops.
  async function restore(ids) {
    const done = []
    const reasons = new Set()
    for (const id of ids) {
      try {
        done.push(await api.post(`/trash/${id}/restore`, {}))
      } catch (e) {
        reasons.add(e.status === 404 ? 'It is not in the Trash now.' : e.message)
        if (!e.status || e.status === 401) break
      }
    }
    const notices = [...new Set(done.flatMap((d) => d.notices || []))]
    if (reasons.size) {
      const why = [...reasons, ...notices].join(' ')
      ui.error(ids.length === 1 ? `Cannot restore this. ${why}`
        : `Restored ${done.length} of ${ids.length}. Cannot restore the rest: ${why}`)
      return
    }
    const one = done.length === 1 ? done[0] : null
    const what = one ? `Restored “${one.name}”.` : `Restored ${done.length} items.`
    // With a button, a toast stays long enough to read the notices.
    const action = one ? { label: 'Open', run: () => router.push(PATHS[one.kind] + one.id) }
      : notices.length ? { label: 'OK', run: () => {} } : null
    ui.toast([what, ...notices].join(' '), 'success', { action })
  }

  // For the toast after a delete. The last one deleted comes back first: each entry was
  // saved as things were at that moment, so an item goes back into the item it was in only
  // in the reverse order. Nothing to undo if the server gave no trash id.
  function undo(ids) {
    const known = ids.filter(Boolean)   // a copy
    return known.length ? { label: 'Undo', run: () => restore(known.reverse()) } : null
  }

  return { restore, undo }
}
