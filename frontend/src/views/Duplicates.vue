<script setup>
import { computed, ref } from 'vue'
import { api } from '../api'
import { useUI } from '../stores/ui'
import { useConfirm } from '../composables/useConfirm'
import EmptyState from '../components/EmptyState.vue'
import ErrorState from '../components/ErrorState.vue'
import { useLoader } from '../components/useLoader'

const ui = useUI()
const confirm = useConfirm()
const items = ref([])
const total = ref(0)               // server-side item count; only the first page is checked
const merging = ref('')

const { loading, error, reload: load } = useLoader(async () => {
  const res = await api.get('/items?pageSize=1000')
  items.value = res.items
  total.value = res.total ?? res.items.length
})

// Group by normalised name; only groups with 2+ members are duplicates.
const groups = computed(() => {
  const by = new Map()
  for (const i of items.value) {
    const key = i.name.trim().toLowerCase()
    if (!by.has(key)) by.set(key, [])
    by.get(key).push(i)
  }
  return [...by.values()]
    .filter((g) => g.length > 1)
    .map((g) => [...g].sort((a, b) => (a.createdAt || '').localeCompare(b.createdAt || '')))
    .sort((a, b) => b.length - a.length)
})

const place = (i) => i.bin?.name || i.location?.name || ''
const where = (i) => place(i) || 'No location'
// "the item in Garage" / "the item with no location"
const itemIn = (i) => (place(i) ? `the item in ${place(i)}` : 'the item with no location')
// Duplicates are often in the same place, so the place then cannot tell them apart: use the
// age (the list shows it too).
function names(keep, source) {
  if (where(keep) !== where(source)) return [`${itemIn(keep)} (the oldest)`, itemIn(source)]
  return [`the oldest item (quantity ${keep.quantity})`, 'the newer item']
}

async function mergeInto(keep, source) {
  // Destructive: the confirm names both objects and says what merging means —
  // this is the ONE place a dialog belongs, not on every create.
  const [stays, goes] = names(keep, source)
  if (!await confirm({ confirmLabel: 'Merge', danger: true, title: `Merge two “${keep.name}” items into one?`, body:
    `HomeHoard keeps ${stays}. It moves the quantity (${source.quantity}), places, labels ` +
    `and photos of ${goes} to it. Then it deletes ${goes}. ` +
    `The total quantity will be ${Number((keep.quantity + source.quantity).toFixed(3))}.` })) return
  merging.value = source.id
  try {
    const merged = await api.post(`/items/${keep.id}/merge`, { sourceId: source.id })
    // The server's undo payload is the road back for a destructive action:
    // it recreates the source and moves the same holdings/photos/history rows
    // back, so Undo restores — it does not duplicate.
    const places = merged.placementCount > 1 ? ` in ${merged.placementCount} places` : ''
    ui.toast(`Merged. “${keep.name}” is now one item: quantity ${merged.quantity}${places}`, 'success', {
      action: { label: 'Undo', run: () => undoMerge(merged.undo, keep.name) },
    })
    await load()
  } catch (e) {
    ui.error(e.message || 'Cannot merge the items.')
  } finally {
    merging.value = ''
  }
}

async function undoMerge(undo, name) {
  try {
    await api.post('/items/undo-merge', undo)
    ui.toast(`Merge undone. “${name}” is two items again`)
    await load()
  } catch (e) {
    // Errors persist until dismissed (house rule) — ui.error does that.
    ui.error(e.message || 'Cannot undo the merge.')
  }
}
</script>

<template>
  <div class="page-head">
    <h1>Duplicates</h1>
    <span v-if="groups.length" class="badge warn">{{ groups.length }} name{{ groups.length === 1 ? '' : 's' }}</span>
    <div class="grow"></div>
  </div>

  <p v-if="!loading && !error && total > items.length" class="muted txt-sm" role="status">
    HomeHoard checked only the first {{ items.length }} of {{ total }} items. There can be more duplicates.
  </p>
  <div v-if="loading" class="card"><div class="skeleton" style="height:200px"></div></div>
  <ErrorState v-else-if="error" :message="error" @retry="load" />
  <EmptyState v-else-if="!groups.length" icon="✨" title="No duplicate names"
              hint="Items with the same name show here. You can merge them into one item with one total quantity." />

  <div v-else class="stack">
    <div v-for="g in groups" :key="g[0].id" class="card">
      <h2 class="m-0" style="margin-bottom:8px">{{ g[0].name }} <span class="muted txt-sm">× {{ g.length }}</span></h2>
      <div v-for="(i, idx) in g" :key="i.id" class="row" style="padding:6px 0;border-top:1px solid var(--border)">
        <router-link :to="'/items/' + i.id" class="fill">
          {{ where(i) }} · quantity {{ i.quantity }}
          <span v-if="idx === 0" class="muted txt-sm">· oldest</span>
          <span v-if="i.hidden" class="badge">🔒 Hidden</span>
        </router-link>
        <!-- Merge INTO the oldest (first) — it keeps history and identity. -->
        <button v-if="idx > 0" class="secondary sm" :disabled="merging === i.id"
                @click="mergeInto(g[0], i)">
          {{ merging === i.id ? 'Merging…' : 'Merge into oldest' }}
        </button>
      </div>
    </div>
  </div>
</template>
