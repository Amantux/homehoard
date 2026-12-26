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
  // notices tell what could not be put back as it was.
  async function restore(ids) {
    const done = []
    try {
      for (const id of ids) done.push(await api.post(`/trash/${id}/restore`, {}))
    } catch (e) {
      const why = e.status === 404 ? 'It is not in the Trash now.' : e.message
      ui.error(ids.length === 1 ? `Cannot restore this. ${why}`
        : `Restored ${done.length} of ${ids.length}, then an error stopped the action: ${why}`)
      return
    }
    const notices = [...new Set(done.flatMap((d) => d.notices || []))]
    const one = done.length === 1 ? done[0] : null
    const what = one ? `Restored “${one.name}”.` : `Restored ${done.length} items.`
    // With a button, a toast stays long enough to read the notices.
    const action = one ? { label: 'Open', run: () => router.push(PATHS[one.kind] + one.id) }
      : notices.length ? { label: 'OK', run: () => {} } : null
    ui.toast([what, ...notices].join(' '), 'success', { action })
  }

  // For the toast after a delete. Nothing to undo if the server gave no trash id.
  function undo(ids) {
    const known = ids.filter(Boolean)
    return known.length ? { label: 'Undo', run: () => restore(known) } : null
  }

  return { restore, undo }
}
