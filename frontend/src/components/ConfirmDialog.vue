<script setup>
// The app's one confirmation dialog, driven by ui.confirmRequest (useConfirm).
import { onBeforeUnmount } from 'vue'
import { useRouter } from 'vue-router'
import { useUI } from '../stores/ui'
import BaseModal from './BaseModal.vue'

const ui = useUI()
// A completed navigation cancels any open confirmation: the page that asked is
// gone, so the dialog must not linger over the next one. A sheet's own history
// entry (useSheetHistory) stays on the same page and does not count.
const off = useRouter().afterEach((to, from, failure) => {
  if (!failure && to.fullPath !== from.fullPath) ui.resolveConfirm(false)
})
// If the dialog unmounts while a request is open (template swap on a 401
// redirect) the awaiting caller must still settle.
onBeforeUnmount(() => { off(); ui.resolveConfirm(false) })
</script>

<template>
  <BaseModal v-if="ui.confirmRequest" :title="ui.confirmRequest.title" width="420px" :history="false"
             @close="ui.resolveConfirm(false)">
    <p v-if="ui.confirmRequest.body" style="margin:0 0 16px">{{ ui.confirmRequest.body }}</p>
    <ul v-if="ui.confirmRequest.points" class="points">
      <li v-for="p in ui.confirmRequest.points" :key="p">{{ p }}</li>
    </ul>
    <details v-if="ui.confirmRequest.details" class="details">
      <summary>Details</summary>
      <p>{{ ui.confirmRequest.details }}</p>
    </details>
    <template #footer>
      <div class="confirm-buttons">
        <button class="secondary" :autofocus="ui.confirmRequest.danger || undefined"
                @click="ui.resolveConfirm(false)">{{ ui.confirmRequest.cancelLabel }}</button>
        <button :class="{ danger: ui.confirmRequest.danger }" :autofocus="!ui.confirmRequest.danger || undefined"
                @click="ui.resolveConfirm(true)">{{ ui.confirmRequest.confirmLabel }}</button>
      </div>
    </template>
  </BaseModal>
</template>

<style scoped>
.points { margin: 0 0 8px; padding-left: 20px; }
.points li + li { margin-top: 8px; }
.details { margin-bottom: 12px; }
.details summary { min-height: 44px; padding: 11px 0; cursor: pointer; }
.details p { margin: 0; }
.confirm-buttons { display: flex; flex-wrap: wrap; gap: 8px; justify-content: flex-end; }
.confirm-buttons button { min-height: 44px; white-space: normal; }
</style>
