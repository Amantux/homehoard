// Check an item in, with Undo in the toast. Undo puts back the person, the date
// and the due date; the server refuses it if the item changed in the meantime.
// `onChange(item)` runs with the item after the check in and after the undo.
import { api } from '../api'
import { useUI } from '../stores/ui'

export function useCheckIn(onChange, message = (name) => `Checked in “${name}”`) {
  const ui = useUI()

  async function undo(item) {
    try {
      const back = await api.post(`/items/${item.id}/checkin/undo`, { entryId: item.checkoutHistory?.[0]?.id })
      await onChange(back)
      ui.toast(`“${item.name}” is checked out again`)
    } catch (e) {
      ui.error(e.message || `Cannot undo the check in of “${item.name}”.`)
    }
  }

  return async function checkIn({ id, name }) {
    try {
      const item = await api.post(`/items/${id}/checkin`, {})
      ui.toast(message(name), 'success',
        { action: { label: 'Undo', run: () => undo({ ...item, id, name }) } })
      await onChange(item)
    } catch (e) {
      ui.error(e.message || `Cannot check in “${name}”.`)
    }
  }
}
