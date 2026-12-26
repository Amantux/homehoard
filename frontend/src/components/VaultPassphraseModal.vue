<script setup>
// The vault passphrase, in all three uses: `unlock` (this session), `set` (the
// first one) and `change`. Errors stay in the dialog, next to the field they are
// about, and what was typed is kept, so a typo costs one correction.
import { computed, nextTick, ref } from 'vue'
import { api } from '../api'
import { useUI } from '../stores/ui'
import BaseModal from './BaseModal.vue'
import Field from './Field.vue'

const props = defineProps({ mode: { type: String, required: true } })
const emit = defineEmits(['close', 'done'])
const ui = useUI()

const current = ref('')
const phrase = ref('')
const repeat = ref('')
const show = ref(false)
const busy = ref(false)
const errors = ref({})
const form = ref(null)
const refused = ref(false) // an unlock with a wrong passphrase: say what else there is to do

const type = computed(() => (show.value ? 'text' : 'password'))
const unlocking = computed(() => props.mode === 'unlock')
const changing = computed(() => props.mode === 'change')
const title = computed(() => (unlocking.value ? 'Unlock the vault'
  : changing.value ? 'Change the vault passphrase' : 'Set a vault passphrase'))
const action = computed(() => (unlocking.value ? ['Unlock', 'Unlocking…']
  : changing.value ? ['Change passphrase', 'Changing…'] : ['Set passphrase', 'Setting…']))

function check() {
  const e = {}
  if (changing.value && !current.value) e.current = 'Enter the current passphrase.'
  if (!phrase.value.trim()) e.phrase = unlocking.value ? 'Enter the passphrase.' : 'Enter a new passphrase.'
  else if (!unlocking.value && repeat.value !== phrase.value) {
    e.repeat = 'The two passphrases are not the same. Enter the new passphrase again.'
  }
  return e
}

function explain(e) {
  if (e.status === 429) return { form: 'Too many attempts. Wait, then try again.' }
  if (e.status === 403 && unlocking.value) return { phrase: 'The passphrase is not correct.' }
  // Both are 403 (a 401 would read as "signed out"); the server body tells a
  // wrong current passphrase apart from a non-owner.
  if (e.status === 403 && /passphrase/.test(e.message || '')) return { current: 'The current passphrase is not correct.' }
  if (e.status === 403) return { form: 'Only a household owner can set the vault passphrase.' }
  if (e.status === 422) return { phrase: e.message }
  return { form: e.message || 'Cannot reach the vault. Try again.' }
}

async function submit() {
  if (busy.value) return
  errors.value = check()
  if (Object.keys(errors.value).length) return
  busy.value = true
  try {
    if (unlocking.value) {
      await api.post('/vault/unlock', { phrase: phrase.value })
    } else {
      const body = { phrase: phrase.value }
      if (changing.value) body.currentPhrase = current.value
      await api.post('/vault/passphrase', body)
      ui.toast(changing.value
        ? 'Vault passphrase changed. The vault is now locked for everyone, you included.'
        : 'Vault passphrase set.')
    }
    emit('done')
  } catch (e) {
    errors.value = explain(e)
    refused.value = unlocking.value && e.status === 403
    // The wrong text stays, selected: the next key replaces it.
    await nextTick()
    form.value?.querySelector('[aria-invalid="true"]')?.select()
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <BaseModal width="420px" :dirty="!!(current || phrase || repeat)" discard-title="Discard what you typed?"
             @close="emit('close')" v-slot="{ titleId, close }">
    <div class="modal-head">
      <h2 :id="titleId">{{ title }}</h2>
      <button type="button" aria-label="Close" class="ghost icon-btn" @click="close">✕</button>
    </div>
    <p v-if="unlocking" class="muted txt-sm intro">Hidden items show for 12 hours, or until you lock the vault.</p>
    <template v-else>
      <p class="muted txt-sm intro">The vault hides items from all lists and totals until you unlock it.</p>
      <p class="txt-sm intro"><strong>If you forget this passphrase, you cannot get the hidden items back.</strong></p>
    </template>
    <form ref="form" novalidate @submit.prevent="submit">
      <Field v-if="changing" label="Current passphrase" :error="errors.current">
        <input v-model="current" :type="type" autocomplete="off" autofocus
               :aria-invalid="errors.current ? 'true' : undefined" /></Field>
      <Field :label="unlocking ? 'Passphrase' : 'New passphrase (8 characters or more)'" :error="errors.phrase">
        <input v-model="phrase" :type="type" :autocomplete="unlocking ? 'off' : 'new-password'"
               :autofocus="!changing || undefined"
               :aria-invalid="errors.phrase ? 'true' : undefined" /></Field>
      <Field v-if="!unlocking" label="New passphrase again" :error="errors.repeat">
        <input v-model="repeat" :type="type" autocomplete="new-password"
               :aria-invalid="errors.repeat ? 'true' : undefined" /></Field>
      <label class="show"><input v-model="show" type="checkbox" /> Show {{ unlocking ? 'passphrase' : 'passphrases' }}</label>
      <p v-if="refused" class="muted txt-sm intro">If you forgot the passphrase, a household owner can select
        Reset vault on the Items page. A reset deletes all hidden items.</p>
      <p v-if="errors.form" class="field-error" role="alert">{{ errors.form }}</p>
      <div class="actions">
        <button type="button" class="secondary" @click="close">Cancel</button>
        <button type="submit" :disabled="busy">{{ action[busy ? 1 : 0] }}</button>
      </div>
    </form>
  </BaseModal>
</template>

<style scoped>
.intro { margin: 0 0 12px; }
.show { display: inline-flex; align-items: center; gap: 8px; min-height: 44px; font-size: 0.85rem; cursor: pointer; }
.actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 8px; margin-top: 6px; }
.actions button { min-height: 44px; }
</style>
