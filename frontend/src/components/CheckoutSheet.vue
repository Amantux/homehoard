<script setup>
// "Check out" opens this first. Every field is optional: Enter, or the main button,
// checks the item out. Nothing is recorded before that.
import { computed, ref } from 'vue'
import { api } from '../api'
import BaseModal from './BaseModal.vue'
import CheckoutFields from './CheckoutFields.vue'

const props = defineProps({ item: { type: Object, required: true } })
const emit = defineEmits(['close', 'done']) // done(item), as the server has it now

const form = ref({ person: '', due: '', notes: '' })
const dirty = computed(() => Object.values(form.value).some((v) => v.trim()))
const busy = ref(false)
const error = ref('')

async function submit() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    const { person, due, notes } = form.value
    emit('done', await api.post(`/items/${props.item.id}/checkout`,
      { person: person.trim(), due: due || null, notes: notes.trim() }))
  } catch (e) {
    error.value = e.message || 'Cannot check out this item. Try again.'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <BaseModal :title="`Check out “${item.name}”`" width="440px" :dirty="dirty"
             @close="emit('close')" v-slot="{ close }">
    <form @submit.prevent="submit">
      <p class="muted txt-sm intro">All fields are optional.</p>
      <CheckoutFields v-model="form" focus />
      <p v-if="error" class="field-error" role="alert">{{ error }}</p>
      <div class="buttons">
        <button type="button" class="secondary" @click="close">Cancel</button>
        <button type="submit" :disabled="busy">{{ busy ? 'Checking out…' : 'Check out' }}</button>
      </div>
    </form>
  </BaseModal>
</template>

<style scoped>
.intro { margin: 0 0 12px; }
.buttons { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 8px; margin-top: 6px; }
.buttons button { min-height: 44px; }
</style>
