<script setup>
// The less common actions of a page header. On a wide screen they sit in the row;
// on a phone or a tablet, where they do not fit beside the title, they go behind one
// "⋯" button. Delete is never next to Edit.
import { onBeforeUnmount, onMounted, ref } from 'vue'

const open = ref(false)
const root = ref(null)
const toggle = ref(null)

// On a phone the menu closes and takes the focus with it, so a dialog that an action
// opens could not give the focus back. Runs before the action (capture): a dialog notes
// at once where the focus is.
function onAction() {
  open.value = false
  if (toggle.value?.offsetParent) toggle.value.focus()
}
function onPointer(e) { if (open.value && !root.value?.contains(e.target)) open.value = false }
function onKey(e) {
  if (e.key !== 'Escape' || !open.value) return
  open.value = false
  toggle.value?.focus()
}
onMounted(() => {
  document.addEventListener('pointerdown', onPointer)
  document.addEventListener('keydown', onKey)
})
onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onPointer)
  document.removeEventListener('keydown', onKey)
})
</script>

<template>
  <div ref="root" class="head-menu">
    <button ref="toggle" type="button" class="secondary icon-btn head-menu-toggle"
            aria-label="More actions" :aria-expanded="open" @click="open = !open">⋯</button>
    <div class="head-menu-items" :class="{ open }" @click.capture="onAction"><slot /></div>
  </div>
</template>

<style scoped>
.head-menu { position: relative; }
.head-menu-toggle { display: none; }
.head-menu-items { display: flex; gap: 14px; align-items: center; }
.head-menu-items > :slotted(.danger) { margin-left: 18px; }
@media (max-width: 1100px) {
  .head-menu-toggle { display: inline-flex; width: 44px; height: 44px; }
  .head-menu-items { display: none; }
  .head-menu-items.open {
    display: flex; flex-direction: column; align-items: stretch; gap: 0;
    position: absolute; right: 0; top: calc(100% + 6px); z-index: 30; min-width: 210px; padding: 6px;
    background: var(--surface); border: 1px solid var(--border);
    border-radius: var(--radius-sm); box-shadow: var(--shadow-lg);
  }
  .head-menu-items > :slotted(button), .head-menu-items > :slotted(.btn) {
    min-height: 44px; border-color: transparent; background: none; color: var(--text);
  }
  .head-menu-items > :slotted(button.danger) {
    margin: 6px 0 0; border-color: var(--border) transparent transparent; border-radius: 0; color: var(--danger-text);
  }
}
</style>
