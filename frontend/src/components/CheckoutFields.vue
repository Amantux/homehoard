<script setup>
// The three fields of a checkout, for a new one and for a change: { person, due, notes }.
import { computed } from 'vue'
import { localToday } from '../utils/snooze'

const form = defineModel({ type: Object, required: true })
defineProps({ focus: Boolean })
const past = computed(() => Boolean(form.value.due) && form.value.due < localToday())
</script>

<template>
  <div class="row wrap fields">
    <label class="field who"><span>Who has it?</span>
      <input v-model="form.person" maxlength="255" :autofocus="focus || undefined"
             placeholder="e.g. Alex, the garage, work" /></label>
    <label class="field"><span>Due back</span>
      <input v-model="form.due" type="date" />
      <small v-if="past" class="date-note" role="status">This date is in the past.</small></label>
  </div>
  <label class="field"><span>Notes</span>
    <input v-model="form.notes" placeholder="e.g. lent for the weekend" /></label>
</template>

<style scoped>
.fields { align-items: flex-start; column-gap: 12px; row-gap: 0; }
.who { flex: 1; min-width: 160px; }
.date-note { display: block; margin-top: 4px; }
</style>
