// Who already has the code that is typed? The scan lookup answers, so this names the
// record that a scan opens, and a hidden item's code reads as free while the vault is locked.
import { computed, onUnmounted, ref, watch } from 'vue'
import { api } from '../api'

// code(): the text of the field. known(): the code the record has already. ownId(): its id.
export function useCodeCheck(code, { known = () => '', ownId = () => '' } = {}) {
  const answer = ref({ code: '', holder: null })
  const typed = () => (code() || '').trim()
  // { kind, name } while the text in the field is a code that something else has.
  const holder = computed(() => {
    const c = typed()
    return c !== known() && c === answer.value.code ? answer.value.holder : null
  })

  async function look() {
    const c = typed()
    if (!c || c === known()) return
    try {
      const r = await api.get('/barcode/' + encodeURIComponent(c))
      const taken = (r.status === 'item' || r.status === 'registered') && r.targetId !== ownId()
      if (c === typed()) answer.value = { code: c, holder: taken ? { kind: r.kind || 'item', name: r.target.name } : null }
    } catch { /* a check only: the save itself says what is wrong */ }
  }

  let timer
  watch(typed, () => { clearTimeout(timer); timer = setTimeout(look, 300) })
  onUnmounted(() => clearTimeout(timer))

  // Before a save: true if there is a warning that was not on the screen yet. A hardware
  // scanner types and presses Enter at once, faster than the check above. An old "free"
  // answer does not count: the last save can have used the code.
  async function stops() {
    if (holder.value) return false
    await look()
    return !!holder.value
  }
  return { holder, stops }
}
