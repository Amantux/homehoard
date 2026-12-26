<script setup>
// One placement in a count: found, missing or a different quantity, one-handed.
import { computed, nextTick, ref, watch } from 'vue'
import { readDraft, writeDraft } from '../utils/stocktakeDrafts'

const props = defineProps({
  row: { type: Object, required: true },
  countId: { type: String, default: '' },
  busy: { type: Boolean, default: false },
  mark: { type: Function, required: true }, // (body) => a promise, truthy once saved
})
const emit = defineEmits(['clear'])

// A typed quantity counts only after Save, but it must not get lost on the way: until
// Save or Cancel it is kept, and its field is open again when this row comes back.
const draft = readDraft(props.countId, props.row.holdingId)
const editing = ref(draft !== null)
const quantity = ref(draft ?? '')
const present = () => String(props.row.line ? props.row.line.counted : props.row.recorded)
watch([editing, quantity], () => {
  writeDraft(props.countId, props.row.holdingId,
    editing.value && String(quantity.value) !== present() ? String(quantity.value) : null)
}, { flush: 'sync' })
const field = ref(null)

const line = computed(() => props.row.line)
const result = computed(() => {
  if (!line.value) return null
  const { counted, recorded } = line.value
  if (counted === recorded) return { text: counted ? `Found ${counted}` : 'None here', tone: 'ok' }
  if (!counted) return { text: 'Missing', tone: 'danger' }
  return { text: `${recorded} → ${counted}`, tone: 'warn' }
})
const where = computed(() => [
  props.row.bin && `🗃️ ${props.row.bin}`,
  `${props.row.recorded} recorded here`,
  props.row.otherPlaces > 0 && 'also in other places',
].filter(Boolean).join(' · '))

async function edit() {
  quantity.value = present()
  editing.value = true
  await nextTick()
  field.value?.focus()
  field.value?.select()
}
function step(by) {
  // To the 3 decimals the server keeps: 2.3 − 1 is 1.2999999999999998 in floats.
  const next = Math.round(((Number(quantity.value) || 0) + by) * 1000) / 1000
  quantity.value = String(Math.max(0, next))
}
async function save() {
  if (quantity.value === '' || props.busy) return
  // Stays open until it is saved, so a failure doesn't throw the number away.
  if (await props.mark({ outcome: 'quantity', quantity: quantity.value })) editing.value = false
}
</script>

<template>
  <li class="st-row" :class="{ counted: line }">
    <div class="who">
      <strong>{{ row.name }}</strong> <span v-if="row.hidden" class="badge">🔒 Hidden</span>
      <div class="muted txt-sm">{{ where }}</div>
    </div>
    <span v-if="result && !editing" class="badge" :class="result.tone">{{ result.text }}</span>

    <form v-if="editing" class="acts" @submit.prevent="save">
      <button type="button" class="secondary" :aria-label="`One less: ${row.name}`" @click="step(-1)">−</button>
      <input ref="field" v-model="quantity" type="number" inputmode="decimal" min="0" step="any"
             :aria-label="`How many are here: ${row.name}`" @keydown.esc.stop="editing = false" />
      <button type="button" class="secondary" :aria-label="`One more: ${row.name}`" @click="step(1)">＋</button>
      <button type="submit" :disabled="quantity === '' || busy">{{ busy ? 'Saving…' : 'Save' }}</button>
      <button type="button" class="ghost" @click="editing = false">Cancel</button>
    </form>
    <div v-else-if="line" class="acts">
      <button class="secondary" :disabled="busy" :aria-label="`Change quantity: ${row.name}`" @click="edit">Change</button>
      <button class="ghost" :disabled="busy" :aria-label="`Undo: ${row.name}`" @click="emit('clear')">Undo</button>
    </div>
    <div v-else class="acts">
      <button v-if="row.recorded" class="secondary" :disabled="busy" :aria-label="`Found: ${row.name}`"
              @click="mark({ outcome: 'found' })">Found</button>
      <button class="secondary" :disabled="busy" :aria-label="`${row.recorded ? 'Missing' : 'None here'}: ${row.name}`"
              @click="mark({ outcome: 'missing' })">{{ row.recorded ? 'Missing' : 'None here' }}</button>
      <button class="secondary" :disabled="busy" :aria-label="`Change quantity: ${row.name}`"
              @click="edit">Quantity</button>
    </div>
  </li>
</template>

<style scoped>
.st-row {
  display: flex; align-items: center; flex-wrap: wrap; gap: 10px 12px;
  padding: 14px 16px; border-bottom: 1px solid var(--border);
  border-left: 3px solid transparent;
}
.st-row:last-child { border-bottom: none; }
.st-row.counted { border-left-color: var(--accent); background: var(--surface-2); }
.who { flex: 1 1 200px; min-width: 0; overflow-wrap: anywhere; }
.acts { display: flex; gap: 8px; }
/* 44px everywhere, not only on touch: this is worked through with a thumb. No
   double-tap zoom, so two quick taps stay two taps. */
.acts button { min-height: 44px; min-width: 44px; justify-content: center; touch-action: manipulation; }
.acts input { width: 84px; min-height: 44px; text-align: center; font-variant-numeric: tabular-nums; }
@media (max-width: 720px) {
  .who { flex-basis: 60%; }
  .acts { flex: 1 1 100%; }
  .acts button { flex: 1 1 auto; padding: 8px 10px; }
  .acts input { flex: 1 1 60px; width: 60px; min-width: 0; }
}
</style>
