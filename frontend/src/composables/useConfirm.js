// In-app replacement for window.confirm(): `await confirm({...})` -> boolean.
// `points` is a list under the body, `details` a text behind "Details".
// Cancel, Esc and backdrop click all resolve false. Rendered by the single
// <ConfirmDialog> mounted in App.vue.
import { useUI } from '../stores/ui'

export function useConfirm() {
  const ui = useUI()
  return ({ title, body, points, details, confirmLabel = 'Confirm', cancelLabel = 'Cancel', danger = false } = {}) =>
    ui.requestConfirm({ title, body, points, details, confirmLabel, cancelLabel, danger })
}
