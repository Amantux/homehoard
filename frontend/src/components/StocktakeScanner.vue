<script setup>
// The camera beside a count: a shortcut to a row, never the only way to it. The
// page decides what a code means and says so in `message`; the matching row goes
// in the slot, so its quantity can be set without putting the scanner away.
import { onMounted, ref } from 'vue'
import { LOAD_ERROR, useCameraScanner } from '../composables/useCameraScanner'

const props = defineProps({
  handle: { type: Function, required: true },
  message: { type: Object, default: null }, // { ok, text }
})
const emit = defineEmits(['close'])

const video = ref(null)
const manual = ref('')
const { status, error, start, onCode } = useCameraScanner({
  video, handle: (code) => props.handle(code), onError: () => {},
})
onMounted(start)
function submit() {
  onCode(manual.value)
  manual.value = ''
}
</script>

<template>
  <div class="card scan-card">
    <div class="row" style="margin-bottom:10px">
      <h2 class="fill m-0">Scan an item</h2>
      <button aria-label="Close scanner" class="ghost icon-btn" @click="emit('close')">✕</button>
    </div>
    <div class="view">
      <video ref="video" playsinline muted autoplay></video>
      <div v-if="status !== 'scanning'" class="off">
        <span v-if="status === 'starting'">Starting camera…</span>
        <template v-else>
          <span>{{ error }}</span>
          <button @click="start">{{ error === LOAD_ERROR ? 'Retry' : 'Start camera' }}</button>
        </template>
      </div>
    </div>
    <p role="status" class="said" :class="{ bad: message && !message.ok }">
      {{ message ? message.text : 'Point the camera at a barcode or QR code.' }}
    </p>
    <slot />
    <form class="row" @submit.prevent="submit">
      <input v-model="manual" aria-label="Code" placeholder="…or enter a code" />
      <button class="secondary" :disabled="!manual.trim()">Find</button>
    </form>
  </div>
</template>

<style scoped>
.scan-card { margin-bottom: 16px; }
.view { position: relative; height: 200px; border-radius: var(--radius-sm); overflow: hidden; background: #000; }
.view video { width: 100%; height: 100%; object-fit: cover; }
.off {
  position: absolute; inset: 0; display: flex; flex-direction: column; gap: 12px;
  align-items: center; justify-content: center; padding: 16px; text-align: center; color: #fff;
}
.said { margin: 10px 0; font-weight: 600; }
.said.bad { color: var(--danger-text); }
form button, form input { min-height: 44px; }
</style>
