<script>
// Open modals, innermost last: only the top one answers Esc / Tab, so a
// PhotoCapture opened over QuickCreate closes alone.
const openStack = []
</script>

<script setup>
// Shared modal shell: dialog semantics, Esc / backdrop close, focus trap,
// initial focus and focus restore. Content modals keep their own .modal-head
// markup and put `:id="titleId"` (from the default slot) on their heading;
// or pass `title` and BaseModal renders the head itself.
import { ref, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { focusableIn, trapTab } from '../utils/focusTrap.js'
import { useConfirm } from '../composables/useConfirm'
import { useSheetHistory } from '../composables/useSheetHistory'
import { useUI } from '../stores/ui'

const props = defineProps({
  title: String,
  width: String,
  ariaLabel: String,
  cardStyle: [String, Object],
  backdropStyle: [String, Object],
  // Typed data that closing would lose: every way out asks first.
  dirty: Boolean,
  discardTitle: { type: String, default: 'Discard your changes?' },
  // Back closes the modal. Off only for ConfirmDialog, which any navigation cancels.
  history: { type: Boolean, default: true },
})
const emit = defineEmits(['close'])

const token = {}
const titleId = `modal-title-${Math.random().toString(36).slice(2, 10)}`
const dialog = ref(null)
let previouslyFocused = null

// Esc, backdrop, Back, and (through the slot) the modal's own Close / Cancel.
let asking = false
async function requestClose() {
  if (asking) { // Back, while the question is open, means "keep editing"
    useUI().resolveConfirm(false)
    return false
  }
  if (props.dirty) {
    asking = true
    const discard = await useConfirm()({
      title: props.discardTitle, body: 'HomeHoard did not save this. If you discard it, you cannot get it back.',
      confirmLabel: 'Discard', cancelLabel: 'Keep editing', danger: true,
    })
    asking = false
    if (!discard) return false
  }
  emit('close')
  return true
}
if (props.history) {
  useSheetHistory({ isDirty: () => props.dirty, requestClose, close: () => emit('close') })
}

function onKeydown(e) {
  if (openStack[openStack.length - 1] !== token) return
  if (e.key === 'Escape') {
    e.stopPropagation()
    requestClose()
  } else if (e.key === 'Tab') {
    trapTab(e, dialog.value)
  }
}

onMounted(async () => {
  previouslyFocused = document.activeElement
  openStack.push(token)
  document.addEventListener('keydown', onKeydown)
  await nextTick()
  const root = dialog.value
  if (!root || root.contains(document.activeElement)) return
  const target = root.querySelector('[autofocus]') || focusableIn(root)[0] || root
  target.focus()
})

onBeforeUnmount(() => {
  document.removeEventListener('keydown', onKeydown)
  openStack.splice(openStack.indexOf(token), 1)
  if (previouslyFocused && typeof previouslyFocused.focus === 'function') previouslyFocused.focus({ preventScroll: true })
})
</script>

<template>
  <div class="modal-backdrop" :style="backdropStyle" @click.self="requestClose">
    <div ref="dialog" class="card modal" role="dialog" aria-modal="true" tabindex="-1"
         :aria-labelledby="ariaLabel ? undefined : titleId" :aria-label="ariaLabel"
         :style="[width ? { width, maxWidth: 'calc(100vw - 24px)' } : null, cardStyle]">
      <div v-if="props.title || $slots.title" class="modal-head">
        <h2 :id="titleId"><slot name="title">{{ props.title }}</slot></h2>
      </div>
      <slot :title-id="titleId" :close="requestClose" />
      <slot name="footer" />
    </div>
  </div>
</template>
