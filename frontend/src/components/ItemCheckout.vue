<script setup>
// The card of an item that is checked out: who has it, since when, until when.
// Person, due date and notes can change at any time. After a one-tap check out
// (`ask`) the same form opens by itself, with Skip.
import { computed, nextTick, ref, watch } from 'vue'
import { api } from '../api'
import { shortDate } from '../format'
import { useUI } from '../stores/ui'

const props = defineProps({
  item: { type: Object, required: true },
  // useCheckIn of the page: its Undo runs when this card is already gone.
  checkIn: { type: Function, required: true },
  ask: { type: Boolean, default: false }, // just checked out: ask for the details
})
const emit = defineEmits(['updated', 'asked'])
const ui = useUI()

const open = ref(false)
const busy = ref(false)
const form = ref({ person: '', due: '', notes: '' })
const heading = ref(null)
const lastOut = computed(() => props.item.checkoutHistory?.find((h) => h.action === 'out'))

async function edit() {
  form.value = {
    person: props.item.checkedOutTo || '',
    due: (props.item.checkoutDue || '').slice(0, 10),
    notes: lastOut.value?.notes || '',
  }
  open.value = true
  // The heading, not the first field: on a phone a field opens the keyboard over
  // a form that is optional.
  await nextTick()
  heading.value?.focus()
}
function close() { open.value = false; emit('asked') }
watch(() => props.ask, (ask) => { if (ask) edit() }, { immediate: true })

async function save() {
  if (busy.value) return
  busy.value = true
  try {
    emit('updated', await api.patch(`/items/${props.item.id}/checkout`, {
      person: form.value.person, due: form.value.due || null, notes: form.value.notes,
    }))
    close()
    ui.toast('Checkout details saved')
  } catch (e) {
    ui.error(e.message || 'Cannot save the details.')
  } finally {
    busy.value = false
  }
}

async function takeBack() {
  busy.value = true
  await props.checkIn(props.item)
  busy.value = false
}
</script>

<template>
  <div class="card checkout" :class="{ asking: ask && open }">
    <div class="row checkout-head">
      <div class="who">
        <strong>📤 Checked out{{ item.checkedOutTo ? ' to ' + item.checkedOutTo : '' }}</strong>
        <div class="muted txt-sm">
          Since {{ shortDate(item.checkedOutAt) }} · {{ item.checkoutDue ? 'due ' + shortDate(item.checkoutDue) : 'no due date' }}
        </div>
        <div v-if="lastOut?.notes" class="muted txt-sm">{{ lastOut.notes }}</div>
      </div>
      <button v-if="!open" type="button" class="secondary" @click="edit">Change details</button>
      <button type="button" :disabled="busy" @click="takeBack">Check in</button>
    </div>

    <form v-if="open" class="details" @submit.prevent="save">
      <h2 ref="heading" tabindex="-1">{{ ask ? 'Who has it, and until when?' : 'Change the checkout details' }}</h2>
      <p v-if="ask" class="muted txt-sm">The item is checked out. These details are optional.</p>
      <div class="row wrap fields">
        <label class="field who-field"><span>Who has it?</span>
          <input v-model="form.person" maxlength="255" placeholder="e.g. Alex, the garage, work" /></label>
        <label class="field"><span>Due back</span>
          <input v-model="form.due" type="date" /></label>
      </div>
      <label class="field"><span>Notes</span>
        <input v-model="form.notes" placeholder="e.g. lent for the weekend" /></label>
      <div class="row buttons">
        <button type="button" class="secondary" @click="close">{{ ask ? 'Skip' : 'Cancel' }}</button>
        <button type="submit" :disabled="busy">Save details</button>
      </div>
    </form>
  </div>
</template>

<style scoped>
.checkout { margin-bottom: 16px; }
.checkout.asking { border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent), var(--shadow); }
.checkout-head { flex-wrap: wrap; }
.who { flex: 1; min-width: 180px; overflow-wrap: anywhere; }
.details { margin-top: 14px; padding-top: 14px; border-top: 1px solid var(--border); }
.details h2 { margin-bottom: 8px; }
.details h2:focus { outline: none; }
.details p { margin: 0 0 10px; }
.fields { align-items: flex-end; column-gap: 12px; row-gap: 0; }
.who-field { flex: 1; min-width: 160px; }
.buttons { justify-content: flex-end; }
@media (pointer: coarse) { button { min-height: 44px; } }
</style>
