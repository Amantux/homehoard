<script setup>
// "Mark done" for one open maintenance job, on the Maintenance page and on the item
// page. The server completes the job and adds the next one when the job repeats;
// Undo in the toast takes both back.
import { ref } from 'vue'
import { api } from '../api'
import { shortDate } from '../format'
import { useUI } from '../stores/ui'
import { localToday } from '../utils/snooze'
import BaseModal from './BaseModal.vue'

const props = defineProps({ job: { type: Object, required: true } })
const emit = defineEmits(['close', 'changed'])
const ui = useUI()
const today = localToday()
const day = ref(today)
const busy = ref(false)

async function undo(url, name, nextId) {
  try {
    await api.post(`${url}/reopen`, { nextId })
    ui.toast(`“${name}” is open again`)
  } catch (e) {
    ui.error(e.message || `Cannot undo “${name}”.`)
  }
  emit('changed')
}

async function save() {
  if (!day.value || busy.value) return
  busy.value = true
  const { itemId, id, name } = props.job
  const url = `/items/${itemId}/maintenance/${id}`
  try {
    // onlyIfOpen: someone else can have done the job since this page loaded.
    const done = await api.put(url, { completedDate: day.value, onlyIfOpen: true })
    ui.toast(`“${name}” is done${done.nextId ? '. HomeHoard added the next job' : ''}`, 'success',
      { action: { label: 'Undo', run: () => undo(url, name, done.nextId) } })
  } catch (e) {
    ui.error(e.message || `Cannot mark “${name}” as done.`)
  } finally {
    busy.value = false
  }
  emit('changed')
  emit('close')
}
</script>

<template>
  <BaseModal :title="`Mark “${job.name}” done`" width="420px" :dirty="day !== today"
             @close="emit('close')" v-slot="{ close }">
    <form @submit.prevent="save">
      <p v-if="job.scheduledDate" class="muted">Scheduled for {{ shortDate(job.scheduledDate) }}.</p>
      <label class="field"><span>Completed on</span>
        <input v-model="day" type="date" :max="today" required /></label>
      <p v-if="job.recurMonths" class="muted">
        This job repeats. HomeHoard schedules the next one {{ job.recurMonths }}
        {{ job.recurMonths === 1 ? 'month' : 'months' }} after this date.</p>
      <div class="row buttons">
        <button type="button" class="secondary" @click="close">Cancel</button>
        <button type="submit" autofocus :disabled="!day || day > today || busy">{{ busy ? 'Saving…' : 'Mark done' }}</button>
      </div>
    </form>
  </BaseModal>
</template>

<style scoped>
p { margin: 0 0 12px; }
.buttons { justify-content: flex-end; }
@media (pointer: coarse) { button { min-height: 44px; } }
</style>
