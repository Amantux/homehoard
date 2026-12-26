// The server hides nothing in a household with no vault passphrase, because nothing
// could show it again. So every hide control calls ensurePassphrase() first: an owner
// sets the passphrase as a step of the same action. It resolves true when the hide can go on.
// The caller renders <VaultPassphraseModal v-if="asking" mode="set" @close="answer(false)" @done="answer(true)" />.
import { onBeforeUnmount, ref } from 'vue'
import { api } from '../api'
import { useUI } from '../stores/ui'

export function useHidePassphrase() {
  const ui = useUI()
  const asking = ref(false)
  let settle = null
  let running = null // two hides at once share one question and its answer

  function answer(set) {
    asking.value = false
    settle?.(set)
    settle = null
  }
  function ensurePassphrase() {
    running ??= check().finally(() => { running = null })
    return running
  }
  async function check() {
    try {
      if ((await api.get('/vault/status')).configured) return true
      if (!(await api.get('/me')).isOwner) {
        ui.error('Nothing was hidden, because there is no vault passphrase. Ask a household owner to set one on the Items page.')
        return false
      }
    } catch (e) {
      ui.error('Nothing was hidden. ' + (e.message || 'Try again.'))
      return false
    }
    asking.value = true
    return new Promise((resolve) => { settle = resolve })
  }
  onBeforeUnmount(() => answer(false))
  return { asking, answer, ensurePassphrase }
}
