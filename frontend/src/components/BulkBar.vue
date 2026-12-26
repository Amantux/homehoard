<script setup>
// Actions for the selected items. It sticks to the BOTTOM of the page, after the
// list, so it never moves a row that the user is about to tap. The actions that
// are hard to reverse are in the menu, away from the first tap.
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { binLabel, locationOptions } from '../locationTree'

const props = defineProps({
  count: { type: Number, required: true },
  hidden: { type: Number, default: 0 }, // how many of them are in the vault (it is open then)
  busy: Boolean,
  busyLabel: { type: String, default: '' },
  bins: { type: Array, default: () => [] },
  locations: { type: Array, default: () => [] },
  labels: { type: Array, default: () => [] },
})
const places = computed(() => locationOptions(props.locations))
const emit = defineEmits(['clear', 'move', 'label', 'archive', 'insure', 'hide', 'unhide', 'delete'])

const ARCHIVE_HELP = 'Archived items show only if you turn on Include archived.'
const menu = ref(false)
const root = ref(null)
const toggleBtn = ref(null)

function pick(e, name) {
  const value = e.target.value
  e.target.value = ''
  if (value) emit(name, value)
}
async function toggleMenu() {
  menu.value = !menu.value
  if (!menu.value) return
  await nextTick()
  // display:none (the Archive entry on a wide screen) is not focusable: skip it.
  for (const b of root.value.querySelectorAll('.bulk-menu button')) {
    b.focus({ preventScroll: true })
    if (document.activeElement === b) break
  }
}
function closeMenu(returnFocus) {
  if (!menu.value) return
  menu.value = false
  // Focus on a sticky element scrolls the page to its place at the end of the list.
  if (returnFocus) toggleBtn.value?.focus({ preventScroll: true })
}
function choose(name) {
  closeMenu(true) // before the dialog opens, so focus returns to a button that exists
  emit(name)
}
const onOutside = (e) => { if (!root.value?.contains(e.target)) closeMenu(false) }
onMounted(() => document.addEventListener('pointerdown', onOutside))
onBeforeUnmount(() => document.removeEventListener('pointerdown', onOutside))

const archiving = () => props.busy && props.busyLabel === 'Archived'
</script>

<template>
  <div ref="root" class="bulk-bar" role="region" aria-label="Bulk actions">
    <strong class="count" role="status">{{ count }}<span class="word"> selected</span></strong>
    <button class="ghost icon-btn" title="Clear selection" aria-label="Clear selection"
            @click="emit('clear')">✕</button>
    <div class="grow"></div>
    <select :disabled="busy" aria-label="Move selected to" @change="pick($event, 'move')">
      <option value="">Move…</option>
      <optgroup label="Bins">
        <option v-for="b in bins" :key="'b' + b.id" :value="'bin:' + b.id">🗃️ {{ binLabel(b) }}</option>
      </optgroup>
      <optgroup label="Locations">
        <option v-for="l in places" :key="'l' + l.id" :value="'loc:' + l.id">📍 {{ l.path }}</option>
      </optgroup>
    </select>
    <select :disabled="busy || !labels.length" aria-label="Add label to selected"
            @change="pick($event, 'label')">
      <option value="">Label…</option>
      <option v-for="l in labels" :key="l.id" :value="l.id">🏷️ {{ l.name }}</option>
    </select>
    <button class="secondary wide-only" :disabled="busy" :title="ARCHIVE_HELP"
            @click="emit('archive')">{{ archiving() ? 'Archiving…' : 'Archive' }}</button>
    <div class="dropdown" @keydown.esc.stop="closeMenu(true)">
      <button ref="toggleBtn" class="secondary more" :disabled="busy" aria-label="More actions"
              :aria-expanded="menu ? 'true' : 'false'" aria-controls="bulk-menu" @click="toggleMenu">
        <span class="more-word">{{ busy ? 'Please wait…' : 'More' }}</span><span aria-hidden="true">⋯</span>
      </button>
      <div v-if="menu" id="bulk-menu" class="dropdown-menu bulk-menu">
        <button class="phone-only" @click="choose('archive')">
          <span>Archive</span><small>{{ ARCHIVE_HELP }}</small></button>
        <button @click="choose('insure')">
          <span>Mark as insured</span><small>The reports count them as insured.</small></button>
        <button v-if="hidden" @click="choose('unhide')">
          <span>Remove from the vault</span><small>The items show again when the vault is locked.</small></button>
        <button v-if="hidden < count" @click="choose('hide')">
          <span>Hide in vault</span><small>Hidden items show only when you unlock the vault.</small></button>
        <button class="del" @click="choose('delete')">
          <span>Delete</span></button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.bulk-bar {
  position: sticky; bottom: calc(14px + env(safe-area-inset-bottom)); z-index: 15;
  display: flex; align-items: center; gap: 10px;
  /* Clear of the chat button in the corner. */
  margin: 16px 64px 0 0; padding: 8px 14px;
  background: var(--surface); border: 1px solid var(--accent);
  border-radius: var(--radius-sm); box-shadow: var(--shadow-lg);
}
.count { white-space: nowrap; }
.grow { flex: 1; }
.bulk-bar select { width: auto; min-width: 0; max-width: 190px; }
.bulk-bar > button, .bulk-bar select, .more { min-height: 40px; }
.dropdown-menu { top: auto; bottom: calc(100% + 14px); width: min(290px, calc(100vw - 28px)); }
.dropdown-menu button {
  flex-direction: column; align-items: flex-start; justify-content: center; gap: 1px;
  min-height: 48px; text-align: left; white-space: normal;
}
.dropdown-menu small { color: var(--muted); font-weight: 400; }
.dropdown-menu .del { color: var(--danger-text); border-top: 1px solid var(--border); border-radius: 0 0 8px 8px; }
.phone-only { display: none; }

@media (max-width: 720px) {
  .bulk-bar { margin-right: 0; padding: 6px 8px; gap: 6px; bottom: calc(10px + env(safe-area-inset-bottom)); }
  .grow, .wide-only { display: none; }
  .phone-only { display: inline-flex; }
  .count { min-width: 24px; text-align: center; }
  .word, .more-word { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0, 0, 0, 0); }
  .bulk-bar select { flex: 1 1 0; max-width: none; padding: 0 6px; font-size: 0.85rem; }
  .bulk-bar > button, .bulk-bar select, .more { height: 44px; min-width: 44px; }
  .more { justify-content: center; padding: 0; }
}
</style>

<style>
/* A message (with its Undo) stands above the bar, not on top of its buttons.
   Over a sheet, the place that style.css gives it is the right one. */
body:has(.bulk-bar):not(:has(.modal-backdrop)) .toast-wrap { bottom: calc(84px + env(safe-area-inset-bottom)); }
</style>
