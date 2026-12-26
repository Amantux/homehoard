<script setup>
// Type-to-find picker. Typed text is never dropped: on leaving the field, text
// that names exactly one option selects it; anything else stays in the field
// with a message that says what to do. A parent that submits calls resolve()
// first and stops when it returns false.
import { ref, computed, getCurrentInstance, nextTick, onBeforeUnmount, onMounted, watch } from 'vue'
import { tellApart } from '../utils/tellApart'

const uid = 'combo-' + getCurrentInstance().uid
const listId = uid + '-list'
const optId = (i) => `${uid}-opt-${i}`

const props = defineProps({
  modelValue: { type: String, default: '' },
  // [{ id, label, sublabel?, name?, detail?, createdAt? }] — `name` is what a
  // person would type when the label says more than that ("House › Kitchen" has
  // the name "Kitchen"). `detail` and `createdAt` show only on rows that would
  // otherwise look the same.
  options: { type: Array, default: () => [] },
  placeholder: { type: String, default: 'Search…' },
  allowCreate: { type: Boolean, default: false },
  createNoun: { type: String, default: 'item' },
  creating: { type: Boolean, default: false }, // the parent is saving a `create`
  ariaLabel: { type: String, default: '' },
  // Parent fetches matches itself (via the `search` event); skip the local label filter.
  remote: { type: Boolean, default: false },
})
const emit = defineEmits(['update:modelValue', 'create', 'search'])

// Text that is not (yet) a selection. A parent can bind it with v-model:text.
const typed = defineModel('text', { type: String, default: '' })
const root = ref(null)
const input = ref(null)
const open = ref(false)
const highlight = ref(-1)

const rows = computed(() => tellApart(props.options))
const selected = computed(() => rows.value.find((o) => o.id === props.modelValue) || null)
const display = computed(() => (selected.value ? selected.value.label : ''))

// Case and spaces do not matter: "tool box" is "Toolbox".
const norm = (s) => (s || '').toLowerCase().replace(/\s+/g, '')
// The exact match comes first, so Enter (which takes the first row) selects it.
function filterBy(text) {
  const term = norm(text)
  if (!term) return rows.value
  const exact = exactMatches(text)
  const found = props.remote ? rows.value : rows.value.filter((o) => norm(o.label).includes(term))
  return [...exact, ...found.filter((o) => !exact.includes(o))]
}
// Options that the text names exactly: by full label, else by name.
function exactMatches(text) {
  const term = norm(text)
  if (!term) return []
  const byLabel = rows.value.filter((o) => norm(o.label) === term)
  return byLabel.length ? byLabel : rows.value.filter((o) => norm(o.name) === term)
}

const filtered = computed(() => filterBy(typed.value))
const canCreate = computed(() => {
  const term = norm(typed.value)
  return props.allowCreate && !!term && !props.options.some((o) => norm(o.label) === term)
})
// "House › Kitchen" exists and the text is "Kitchen": a new one is possible, but it is a second one.
const nameTaken = computed(() => exactMatches(typed.value).length > 0)
// Rows = filtered options, then (optionally) the create row.
const rowCount = computed(() => filtered.value.length + (canCreate.value ? 1 : 0))

const pending = computed(() => (open.value ? '' : typed.value.trim()))
const pendingMessage = computed(() => {
  if (!pending.value) return ''
  if (exactMatches(pending.value).length > 1) {
    return `More than one ${props.createNoun} has the name “${pending.value}”. Select one from the list.`
  }
  if (canCreate.value) return `There is no ${props.createNoun} with the name “${pending.value}”.`
  return `“${pending.value}” is not in the list. Select one from the list.`
})

// Give the field the focus without opening its list: after a button in or near the
// field goes away. Not after a touch, where it would bring up the keyboard.
let quiet = false
function focus(event) {
  if (event?.detail && window.matchMedia?.('(pointer: coarse)').matches) return
  quiet = true
  input.value?.focus()
  quiet = false
}
function onFocus() {
  clearTimeout(blurTimer)
  if (quiet) return
  open.value = true
  highlight.value = typed.value ? 0 : -1
  // Only seed an empty list; refetching on every focus spams a remote parent.
  if (!props.options.length) emit('search', typed.value.trim())
}
function onInput(e) {
  const text = e.target.value
  typed.value = text
  open.value = true
  highlight.value = 0 // Enter creates only when nothing matches
  emit('search', text.trim())
}
function close() {
  open.value = false
  highlight.value = -1
}
function pick(option) {
  emit('update:modelValue', option.id)
  typed.value = ''
  close()
}
// Leaving the field, or the parent submits. On Tab this runs before the focus moves:
// a selected bin takes the Location field away, and the focus must not be in it. True when no text is left over.
function settle() {
  clearTimeout(blurTimer)
  close()
  const text = typed.value.trim()
  if (!text) { typed.value = ''; return true }
  const matches = exactMatches(text)
  if (matches.length === 1) { pick(matches[0]); return true }
  // The field no longer shows the old selection, so it must not be used.
  if (props.modelValue) emit('update:modelValue', '')
  return false
}
function resolve() {
  if (settle()) return true
  nextTick(() => {
    root.value?.scrollIntoView?.({ block: 'center' })
    const button = root.value?.querySelector('.combo-pending button')
    if (button) button.focus({ preventScroll: true })
    else focus()
  })
  return false
}
defineExpose({ resolve, focus })

// Options can arrive after the text (first load, remote search).
watch(() => props.options, () => { if (pending.value) settle() })
// A selection made elsewhere (a created place, a suggestion) replaces the text.
watch(() => props.modelValue, (id) => { if (id) typed.value = '' })
watch(open, (is) => {
  if (is) nextTick(() => root.value?.querySelector('.combo-list')?.scrollIntoView?.({ block: 'nearest' }))
})

// Delay on focus-out so a mousedown on an option still registers first.
// Stored so a quick refocus (or unmount) cancels the pending close.
// While a pointer is down, wait for its release: closing the list moves what is
// below it, and the click would miss the button that was pressed.
let blurTimer = null
let pressed = false
let leaving = false
const onPress = () => { pressed = true }
const onRelease = () => {
  pressed = false
  if (leaving) { leaving = false; blurTimer = setTimeout(settle, 0) }
}
function onFocusOut() {
  clearTimeout(blurTimer)
  if (pressed) leaving = true
  else blurTimer = setTimeout(settle, 120)
}
function onFocusIn() {
  leaving = false
  clearTimeout(blurTimer)
}
const POINTER = [['pointerdown', onPress], ['pointerup', onRelease], ['pointercancel', onRelease]]
onMounted(() => POINTER.forEach(([e, fn]) => document.addEventListener(e, fn, true)))
onBeforeUnmount(() => {
  clearTimeout(blurTimer)
  POINTER.forEach(([e, fn]) => document.removeEventListener(e, fn, true))
})

function doCreate() {
  if (props.creating) return
  // The text stays until the new place is selected, so a failed save loses nothing.
  emit('create', typed.value.trim())
  close()
}
// The button goes away when the new place is selected; the focus must not go with it.
function createPending(event) {
  doCreate()
  focus(event)
}
function clear() {
  if (props.modelValue) emit('update:modelValue', '')
  typed.value = ''
  input.value?.focus()
}
function onEnter() {
  if (highlight.value < 0) return
  if (highlight.value < filtered.value.length) pick(filtered.value[highlight.value])
  else if (canCreate.value) doCreate()
}
// Esc closes an open list only; the sheet around it stays.
function onEsc(e) {
  if (!open.value) return
  e.preventDefault()
  e.stopPropagation()
  close()
}
function move(delta) {
  if (!open.value) { open.value = true; return }
  const n = rowCount.value
  if (n === 0) return
  if (highlight.value < 0) highlight.value = delta > 0 ? 0 : n - 1
  else highlight.value = (highlight.value + delta + n) % n
  nextTick(() => root.value?.querySelector('.combo-opt.hi')?.scrollIntoView?.({ block: 'nearest' }))
}
</script>

<template>
  <div ref="root" class="combobox" @focusout="onFocusOut" @focusin="onFocusIn">
    <div class="combo-input">
      <input
        ref="input"
        :value="open || typed ? typed : display"
        :placeholder="placeholder"
        :aria-label="ariaLabel || placeholder"
        role="combobox"
        :aria-expanded="open"
        :aria-controls="listId"
        :aria-activedescendant="highlight >= 0 ? optId(highlight) : undefined"
        :aria-invalid="pendingMessage ? 'true' : undefined"
        :aria-describedby="pendingMessage ? uid + '-msg' : undefined"
        autocomplete="off"
        @focus="onFocus"
        @input="onInput"
        @keydown.down.prevent="move(1)"
        @keydown.up.prevent="move(-1)"
        @keydown.enter.prevent="onEnter"
        @keydown.esc="onEsc"
        @keydown.tab="settle"
      />
      <button v-if="(modelValue || typed) && !open" type="button" class="combo-clear"
              :aria-label="'Clear ' + createNoun" @click="clear">✕</button>
    </div>

    <div v-if="pendingMessage" class="combo-pending" role="alert">
      <span :id="uid + '-msg'">{{ pendingMessage }}</span>
      <button v-if="canCreate && !nameTaken" type="button" class="secondary sm" :disabled="creating" @click="createPending">
        {{ creating ? 'Creating…' : `Create “${pending}”` }}</button>
    </div>

    <!-- mousemove, not mouseenter: a list that opens under a resting pointer must
         not move the highlight, or Enter would take (or create) the wrong row. -->
    <!-- tabindex -1: a browser makes a list that scrolls a Tab stop, and Tab must go
         on to the next field. The arrow keys move in the list. -->
    <ul v-if="open && (filtered.length || canCreate)" :id="listId" class="combo-list" role="listbox" tabindex="-1">
      <li
        v-for="(o, i) in filtered"
        :key="o.id"
        :id="optId(i)"
        role="option"
        :aria-selected="o.id === modelValue"
        class="combo-opt"
        :class="{ hi: i === highlight, sel: o.id === modelValue }"
        @mousedown.prevent="pick(o)"
        @mousemove="highlight = i"
      >
        <span class="opt-label">{{ o.label }}</span>
        <span v-if="o.sublabel" class="opt-sub">{{ o.sublabel }}</span>
      </li>
      <li
        v-if="canCreate"
        :id="optId(filtered.length)"
        role="option"
        class="combo-opt combo-create"
        :class="{ hi: highlight === filtered.length, apart: filtered.length }"
        @mousedown.prevent="doCreate"
        @mousemove="highlight = filtered.length"
      >
        <span>＋ Create {{ nameTaken ? 'another ' : '' }}{{ createNoun }} “{{ typed.trim() }}”</span>
        <span class="opt-sub">New</span>
      </li>
    </ul>
  </div>
</template>

<style scoped>
.combobox { position: relative; }
.combo-input { position: relative; }
.combo-input input { width: 100%; padding-right: 30px; }
.combo-clear {
  position: absolute; right: 6px; top: 50%; transform: translateY(-50%);
  width: 22px; height: 22px; padding: 0; font-size: 0.72rem;
  background: none; border: none; color: var(--muted); cursor: pointer; border-radius: 5px;
}
/* Touch: a 44px target around the same small mark. */
@media (pointer: coarse) {
  .combo-input input { padding-right: 46px; }
  .combo-clear { right: 0; width: 44px; height: 44px; justify-content: center; }
  .combo-opt { min-height: 44px; align-items: center; }
}
.combo-clear:hover { background: var(--surface-2); color: var(--text); }
.combo-list {
  position: absolute; z-index: 60; left: 0; right: 0; top: calc(100% + 4px);
  margin: 0; padding: 4px; list-style: none; max-height: 240px; overflow-y: auto;
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-sm); box-shadow: var(--shadow-lg);
}
/* On a phone the list takes its own space, so it never covers the button below
   the field or runs off the bottom of a sheet. */
@media (max-width: 720px) {
  .combo-list { position: static; margin-top: 4px; box-shadow: none; }
}
.combo-pending {
  display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px;
  margin-top: 6px; font-size: 0.82rem; color: var(--danger-text); overflow-wrap: anywhere;
}
.combo-pending button { white-space: normal; text-align: left; }
.combo-opt {
  display: flex; align-items: baseline; gap: 8px;
  padding: 8px 10px; border-radius: 7px; cursor: pointer; font-size: 0.9rem;
}
.combo-opt.hi { background: var(--accent-soft); }
.combo-opt.sel .opt-label { font-weight: 650; color: var(--accent); }
.opt-label { overflow-wrap: anywhere; }
.opt-sub { color: var(--muted); font-size: 0.8rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.combo-create { color: var(--accent); font-weight: 600; justify-content: space-between; overflow-wrap: anywhere; }
.combo-create .opt-sub { flex-shrink: 0; font-weight: 400; }
.combo-create.apart { margin-top: 5px; border-top: 1px solid var(--border); border-radius: 0 0 7px 7px; }
</style>
