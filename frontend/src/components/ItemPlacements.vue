<script setup>
// Where the units of one item are. Two different things can happen here, and they
// are two buttons: Move keeps the total, Add more stock raises it.
import { computed, ref } from 'vue'
import { api } from '../api'
import { useUI } from '../stores/ui'
import { useConfirm } from '../composables/useConfirm'
import { binLabel, locationOptions } from '../locationTree'
import BaseModal from './BaseModal.vue'

const props = defineProps({
  item: { type: Object, required: true },
  bins: { type: Array, required: true },
  locations: { type: Array, default: () => [] },
})
const emit = defineEmits(['changed'])
const ui = useUI()
const confirm = useConfirm()

const NOWHERE = 'none'
const mode = ref(null) // 'move' | 'add' while a dialog is open
const fromId = ref('')
const to = ref('') // 'bin:<id>', 'loc:<id>' or NOWHERE
const quantity = ref(1)
const busy = ref(false)

const holdings = computed(() => props.item.holdings || [])
const from = computed(() => holdings.value.find((h) => h.id === fromId.value))
const place = (h) => h?.bin?.name || h?.location?.name || 'no place'
// Every place except the one the units are in now.
const places = computed(() => [
  ...props.bins.map((b) => ({ value: 'bin:' + b.id, name: b.name, label: `🗃️ ${binLabel(b)}`, kind: 'bin',
    body: { binId: b.id }, has: holdings.value.find((h) => h.bin?.id === b.id) })),
  ...locationOptions(props.locations).map((l) => ({ value: 'loc:' + l.id, name: l.path, label: `📍 ${l.path}`, kind: 'loc',
    body: { locationId: l.id }, has: holdings.value.find((h) => !h.bin && h.location?.id === l.id) })),
].filter((p) => mode.value === 'add' || !p.has || p.has.id !== fromId.value))
const groups = computed(() => [['Bins', 'bin'], ['Locations', 'loc']]
  .map(([title, kind]) => ({ title, options: places.value.filter((p) => p.kind === kind) }))
  .filter((g) => g.options.length))
// Quantities have at most 3 decimal places; 0.1 + 0.2 must read 0.3.
const newTotal = computed(() => +(Number(props.item.quantity) + (Number(quantity.value) || 0)).toFixed(3))
const tooMany = computed(() => mode.value === 'move' && Number(quantity.value) > (from.value?.quantity || 0))
const ready = computed(() => Boolean(to.value) && Number(quantity.value) > 0 && !tooMany.value
  && (mode.value === 'add' || Boolean(from.value)))

const dirty = computed(() => Boolean(to.value) || quantity.value !== (mode.value === 'move' ? from.value?.quantity : 1))

function pickFrom(h) { fromId.value = h.id; quantity.value = h.quantity; to.value = '' }
function openMove(h = holdings.value[0]) { pickFrom(h); mode.value = 'move' }
function openAdd() { to.value = ''; quantity.value = 1; mode.value = 'add' }

async function submit() {
  if (!ready.value || busy.value) return
  busy.value = true
  const n = Number(quantity.value)
  const dest = places.value.find((p) => p.value === to.value)
  const name = dest?.name
  try {
    if (mode.value === 'add') {
      await api.post(`/items/${props.item.id}/holdings`, { ...dest.body, quantity: n })
      ui.toast(`Added ${n} to “${name}”. The total is now ${newTotal.value}`)
    } else {
      await api.post(`/holdings/${from.value.id}/move`,
        { toBinId: dest?.body.binId || null, toLocationId: dest?.body.locationId || null, quantity: n })
      ui.toast(name ? `Moved ${n} to “${name}”` : `Moved ${n} out of “${place(from.value)}”`)
    }
    mode.value = null
    emit('changed')
  } catch (e) {
    ui.error(e.message || 'Cannot change the placements.')
  } finally {
    busy.value = false
  }
}

async function editHolding(h, qty) {
  const q = Number(qty)
  if (q > 0) {
    try { await api.put(`/holdings/${h.id}`, { quantity: q }) } catch (e) { ui.error(e.message) }
  }
  emit('changed')
}
async function removeHolding(h) {
  if (!(await confirm({ title: `Remove the placement in ${place(h)}?`, body: `This removes the quantity there (${h.quantity}) from the total of “${props.item.name}”.`, confirmLabel: 'Remove placement', danger: true }))) return
  try { await api.del(`/holdings/${h.id}`); emit('changed') } catch (e) { ui.error(e.message) }
}
</script>

<template>
  <section class="placements" aria-labelledby="placements-title">
    <div class="row head">
      <h3 id="placements-title" tabindex="-1">Placements</h3>
      <span class="muted">{{ item.quantity }} total</span>
    </div>
    <div v-for="h in holdings" :key="h.id" class="row placement">
      <span class="fill where">
        <router-link v-if="h.bin" :to="'/bins/' + h.bin.id">{{ h.bin.name }}</router-link>
        <router-link v-else-if="h.location" :to="'/locations/' + h.location.id">{{ h.location.name }}</router-link>
        <template v-else>No bin or location</template>
        <span v-if="h.bin && h.location" class="muted"> ·
          <router-link :to="'/locations/' + h.location.id">{{ h.location.name }}</router-link>
        </span></span>
      <input :aria-label="`Quantity in ${place(h)}`" type="number" min="0" step="any" class="qty" :value="h.quantity"
        @change="(e) => editHolding(h, e.target.value)" />
      <template v-if="holdings.length > 1">
        <button type="button" class="secondary sm" :aria-label="`Move from ${place(h)}`" @click="openMove(h)">Move</button>
        <button type="button" class="danger secondary sm" title="Remove this placement"
                :aria-label="`Remove the placement in ${place(h)}`" @click="removeHolding(h)">✕</button>
      </template>
    </div>
    <div class="choices">
      <div v-if="holdings.length">
        <button type="button" class="secondary" @click="openMove()">Move some to another place</button>
        <p class="muted txt-sm">The total does not change.</p>
      </div>
      <div>
        <button type="button" class="secondary" :disabled="!bins.length && !locations.length" @click="openAdd">Add more stock</button>
        <p class="muted txt-sm">{{ bins.length || locations.length ? 'You have new units. The total goes up.' : 'Create a bin or a location first.' }}</p>
      </div>
    </div>

    <BaseModal v-if="mode" :title="mode === 'move' ? `Move “${item.name}”` : `Add more “${item.name}”`"
               width="440px" :dirty="dirty" @close="mode = null" v-slot="{ close }">
      <form @submit.prevent="submit">
        <label v-if="mode === 'move' && holdings.length > 1" class="field"><span>From</span>
          <select :value="fromId" @change="pickFrom(holdings.find((h) => h.id === $event.target.value))">
            <option v-for="h in holdings" :key="h.id" :value="h.id">{{ place(h) }} (has {{ h.quantity }})</option>
          </select></label>
        <label class="field"><span>{{ mode === 'move' ? 'To' : 'Place for the new units' }}</span>
          <select v-model="to" required>
            <option value="" disabled>(select a place)</option>
            <optgroup v-for="g in groups" :key="g.title" :label="g.title">
              <option v-for="p in g.options" :key="p.value" :value="p.value">{{ p.label }}{{ p.has ? ` (has ${p.has.quantity})` : '' }}</option>
            </optgroup>
            <option v-if="mode === 'move' && (from?.bin || from?.location)" :value="NOWHERE">No bin or location</option>
          </select></label>
        <label class="field">
          <span>{{ mode === 'move' ? `Quantity to move (${from?.quantity} in ${place(from)})` : 'Quantity to add' }}</span>
          <input v-model.number="quantity" type="number" min="0" step="any" :max="mode === 'move' ? from?.quantity : null" />
          <span v-if="tooMany" class="field-error">There are only {{ from.quantity }} in {{ place(from) }}. Enter a smaller quantity.</span>
        </label>
        <p v-if="mode === 'move'" class="muted txt-sm">The total stays {{ item.quantity }}.</p>
        <p v-else class="muted txt-sm">The total goes from {{ item.quantity }} to <strong>{{ newTotal }}</strong>.
          To divide what you already have, select “Move some to another place” instead.</p>
        <div class="row buttons">
          <button type="button" class="secondary" @click="close">Cancel</button>
          <button type="submit" :disabled="!ready || busy">{{ mode === 'move' ? 'Move' : 'Add stock' }}</button>
        </div>
      </form>
    </BaseModal>
  </section>
</template>

<style scoped>
.head { justify-content: space-between; margin-bottom: 6px; }
.head h3 { scroll-margin-top: calc(var(--topbar-h) + 16px); }
.placement { gap: 8px; padding: 6px 0; border-bottom: 1px solid var(--border); }
.where { overflow-wrap: anywhere; }
.qty { width: 76px; flex: none; }
.choices { display: flex; flex-wrap: wrap; gap: 10px 20px; margin-top: 14px; }
.choices p { margin: 4px 0 0; }
form p { margin: 0 0 12px; }
.buttons { justify-content: flex-end; }
@media (max-width: 374px) { .placement { flex-wrap: wrap; } .where { flex-basis: 100%; } }
@media (pointer: coarse) { button, .qty { min-height: 44px; } }
</style>
