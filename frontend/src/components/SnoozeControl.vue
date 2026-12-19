<script setup>
// One snooze control for the three attention lists (restock, checkouts,
// maintenance): a "1 week" shortcut or a chosen until date while the row is
// active, "snoozed until …" plus Clear while it is snoozed. The views own the
// HTTP — each list snoozes through its own endpoint — this owns the gesture
// and the instant it means.
import { ref } from 'vue'
import { isSnoozed, snoozeUntilLabel } from '../utils/snooze'

defineProps({
  item: { type: String, required: true }, // the row's name, so the control says what it snoozes
  snoozedUntil: { type: String, default: null },
  busy: { type: Boolean, default: false },
})
const emit = defineEmits(['snooze', 'clear'])

const open = ref(false)
const date = ref('')

const WEEK_MS = 7 * 24 * 60 * 60 * 1000

// One week from the click, not from page load.
function snoozeWeek() {
  emit('snooze', new Date(Date.now() + WEEK_MS).toISOString())
}
// The chosen calendar day, ending at its last instant in UTC: "snooze until
// Dec 18" has to last through Dec 18 — midnight would make picking the day
// that has already begun a no-op.
function snoozeDate() {
  emit('snooze', new Date(`${date.value}T23:59:59Z`).toISOString())
}
</script>

<template>
  <span v-if="isSnoozed(snoozedUntil)" class="snooze-active">
    <span class="muted">Snoozed until {{ snoozeUntilLabel(snoozedUntil) }}</span>
    <button class="secondary sm" :disabled="busy"
            :aria-label="`Clear snooze for ${item}`" @click="emit('clear')">Clear</button>
  </span>
  <!-- summary is not a <button> and the panel is not in the DOM while closed,
       so a row keeps exactly one button per state for the lists' focus and
       click handling to find. -->
  <details v-else class="snooze-control" :open="open">
    <summary :aria-expanded="open" :aria-label="`Snooze ${item}`"
             @click.prevent="open = !open">Snooze</summary>
    <div v-if="open" class="snooze-panel">
      <button type="button" class="secondary sm" :disabled="busy" @click="snoozeWeek">1 week</button>
      <label>Until <input type="date" v-model="date" :disabled="busy"></label>
      <button type="button" class="secondary sm" :disabled="busy || !date" @click="snoozeDate">Set</button>
    </div>
  </details>
</template>

<style scoped>
.snooze-control, .snooze-active { display: inline-flex; align-items: center; gap: 0.4em; }
.snooze-control summary { cursor: pointer; }
.snooze-panel { display: flex; align-items: center; gap: 0.4em; padding: 0.4em 0; }
</style>