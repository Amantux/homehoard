<script setup>
// The card of an item that is checked out: who has it, since when, until when.
// Person, due date and notes can change at any time.
import { computed, nextTick, ref } from 'vue'
import { api } from '../api'
import { shortDate } from '../format'
import { useUI } from '../stores/ui'
import CheckoutFields from './CheckoutFields.vue'

const props = defineProps({
  item: { type: Object, required: true },
  // useCheckIn of the page: its Undo runs when this card is already gone.
  checkIn: { type: Function, required: true },
})
const emit = defineEmits(['updated'])
const ui = useUI()

const open = ref(false)
const busy = ref(false)
const form = ref({ person: '', due: '', notes: '' })
const heading = ref(null)
const title = ref(null)
// For the page, after a check out: the button that had the focus is gone.
defineExpose({ focus: () => title.value?.focus({ preventScroll: true }) })
const lastOut = computed(() => props.item.checkoutHistory?.find((h) => h.action === 'out'))

async function edit() {
  form.value = {
    person: props.item.checkedOutTo || '',
    due: (props.item.checkoutDue || '').slice(0, 10),
    notes: lastOut.value?.notes || '',
  }
  open.value = true
  // The heading, not the first field: on a phone a field opens the keyboard over the form.
  await nextTick()
  heading.value?.focus()
}

async function save() {
  if (busy.value) return
  busy.value = true
  try {
    emit('updated', await api.patch(`/items/${props.item.id}/checkout`, {
      person: form.value.person, due: form.value.due || null, notes: form.value.notes,
    }))
    open.value = false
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
  <div class="card checkout">
    <div class="row checkout-head">
      <div class="who">
        <strong ref="title" tabindex="-1">📤 Checked out{{ item.checkedOutTo ? ' to ' + item.checkedOutTo : '' }}</strong>
        <div class="muted txt-sm">
          Since {{ shortDate(item.checkedOutAt) }} ·
          <span v-if="item.overdue" class="badge danger">Overdue · {{ shortDate(item.checkoutDue) }}</span>
          <span v-else-if="item.dueSoon" class="badge warn">Due soon · {{ shortDate(item.checkoutDue) }}</span>
          <template v-else>{{ item.checkoutDue ? 'due ' + shortDate(item.checkoutDue) : 'no due date' }}</template>
        </div>
        <div v-if="lastOut?.notes" class="muted txt-sm">{{ lastOut.notes }}</div>
      </div>
      <button v-if="!open" type="button" class="secondary" @click="edit">Change details</button>
      <button type="button" :disabled="busy" @click="takeBack">Check in</button>
    </div>

    <form v-if="open" class="details" @submit.prevent="save">
      <h2 ref="heading" tabindex="-1">Change the checkout details</h2>
      <CheckoutFields v-model="form" />
      <div class="row buttons">
        <button type="button" class="secondary" @click="open = false">Cancel</button>
        <button type="submit" :disabled="busy">Save details</button>
      </div>
    </form>
  </div>
</template>

<style scoped>
.checkout { margin-bottom: 16px; }
.checkout-head { flex-wrap: wrap; }
.who { flex: 1; min-width: 180px; overflow-wrap: anywhere; }
.details { margin-top: 14px; padding-top: 14px; border-top: 1px solid var(--border); }
.details h2 { margin-bottom: 8px; }
.details h2:focus, .who strong:focus { outline: none; }
.buttons { justify-content: flex-end; }
@media (pointer: coarse) { button { min-height: 44px; } }
</style>
