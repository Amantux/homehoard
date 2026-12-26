<script setup>
// Under a model box: the saved model is being shut down. The button only fills the box
// (v-model); saving stays with the person.
import { nextTick, ref } from 'vue'

defineProps({ notice: Object })        // { text, use } from the server, or null
const model = defineModel()
const line = ref(null)

async function fill(use) {
  model.value = use
  await nextTick()
  line.value?.focus()                  // the button is gone: keep the keyboard's place
}
</script>

<template>
  <p v-if="notice" ref="line" tabindex="-1" class="model-notice">
    <template v-if="model === notice.use">Now select Save to use {{ notice.use }}.</template>
    <template v-else>{{ notice.text }}
      <button type="button" class="secondary sm" @click="fill(notice.use)">Use {{ notice.use }}</button></template>
  </p>
</template>

<style scoped>
.model-notice { margin: 6px 0 10px; font-size: .85rem; color: var(--danger-text); }
button { display: block; margin-top: 6px; }
</style>
