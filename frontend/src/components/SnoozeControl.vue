<script setup>
// One snooze control for the three attention lists (restock, checkouts,
// maintenance). While the row is active: "Snooze" opens a 1-week shortcut or a
// "Back on" day. While it is snoozed: when it comes back, plus Clear. The views
// own the HTTP (each list snoozes through its own endpoint); this owns the
// gesture and the day it means. A snooze is a calendar day, so the control
// only ever emits YYYY-MM-DD — the day the row comes back on.
import { computed, ref } from 'vue'
import { shortDate } from '../format'
import { SNOOZE_MAX_DAYS, addDays, isSnoozed, localToday } from '../utils/snooze'

const props = defineProps({
  item: { type: String, required: true }, // the row's name, so the control says what it snoozes
  snoozedUntil: { type: String, default: null },
  busy: { type: Boolean, default: false },
})
const emit = defineEmits(['snooze', 'clear'])

const open = ref(false)
const day = ref('')
const tomorrow = computed(() => addDays(localToday(), 1))
// The server caps a snooze at a year (api/_validation.py SNOOZE_MAX_DAYS).
const latest = computed(() => addDays(localToday(), SNOOZE_MAX_DAYS))

function pick(d) {
  open.value = false
  day.value = ''
  emit('snooze', d)
}
</script>

<template>
  <span v-if="isSnoozed(props.snoozedUntil)" class="snooze">
    <span class="snooze-state">Snoozed · back {{ shortDate(props.snoozedUntil) }}</span>
    <button type="button" class="ghost sm" :disabled="busy"
            :aria-label="`Clear snooze for ${item}`" @click="emit('clear')">Clear</button>
  </span>
  <span v-else class="snooze">
    <button type="button" class="ghost sm" :aria-expanded="open"
            :aria-label="`Snooze ${item}`" @click="open = !open">Snooze</button>
    <span v-if="open" class="snooze-panel">
      <button type="button" class="secondary sm" :disabled="busy"
              @click="pick(addDays(localToday(), 7))">1 week</button>
      <label class="snooze-day">Back on
        <input v-model="day" type="date" :min="tomorrow" :max="latest" :disabled="busy">
      </label>
      <button type="button" class="secondary sm" :disabled="busy || !day || day < tomorrow || day > latest"
              @click="pick(day)">Set</button>
    </span>
  </span>
</template>

<style scoped>
.snooze { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; margin-top: 4px;
  font-size: 0.78rem; font-weight: 400; }
.snooze > button.ghost { color: var(--muted); padding: 2px 6px; }
.snooze-panel { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding-top: 4px; }
/* Stacks inside a narrow name cell, so opening the panel never widens the
   column and pushes the row's own action off a phone screen. */
.snooze-day { display: flex; flex-direction: column; gap: 2px; color: var(--muted); }
.snooze-day input { width: 100%; max-width: 8.5em; min-width: 0; padding: 4px 6px; font-size: 0.82rem; }
.snooze-state { color: var(--muted); font-weight: 600; }
</style>
