<script setup>
// Deleted items, bins and locations: restore them, or delete them for good.
import { computed, ref } from 'vue'
import { api } from '../api'
import { useUI } from '../stores/ui'
import { useConfirm } from '../composables/useConfirm'
import { useTrash } from '../composables/useTrash'
import { useLoader } from '../components/useLoader'
import EmptyState from '../components/EmptyState.vue'
import ErrorState from '../components/ErrorState.vue'

const PAGE = 50
const KINDS = { item: { icon: '📦', label: 'Item' }, bin: { icon: '🗃️', label: 'Bin' },
  location: { icon: '📍', label: 'Location' } }

const ui = useUI()
const confirm = useConfirm()
const { restore } = useTrash()
const trash = ref({ items: [], total: 0, retentionDays: 30, maxEntries: 0 })
const shown = ref(PAGE)
const busy = ref('')      // the entry an action runs on, or 'all'

const { loading, error, reload, refresh } = useLoader(async () => {
  trash.value = await api.get('/trash')
})
const rows = computed(() => trash.value.items.slice(0, shown.value))

function when(e) {
  const by = e.deletedBy ? ` by ${e.deletedBy}` : ''
  return `Deleted ${new Date(e.deletedAt).toLocaleDateString()}${by}`
}
function left(e) {
  const days = Math.max(0, Math.ceil((new Date(e.expiresAt) - Date.now()) / 86400000))
  return days === 1 ? '1 day left' : `${days} days left`
}

async function act(key, run) {
  if (busy.value) return
  busy.value = key
  try {
    await run()
  } catch (e) {
    ui.error(e.message)
  } finally {
    await refresh()
    busy.value = ''
  }
}

const putBack = (e) => act(e.id, () => restore([e.id]))

async function deleteForGood(e) {
  if (!await confirm({ title: `Delete “${e.name}” for good?`, danger: true, confirmLabel: 'Delete for good',
    body: 'This also deletes its photos, files and history. You cannot undo this.' })) return
  await act(e.id, async () => {
    await api.del('/trash/' + e.id)
    ui.toast(`“${e.name}” is deleted for good`)
  })
}

async function emptyTrash() {
  const n = trash.value.total
  if (!await confirm({ title: 'Empty the Trash?', danger: true,
    confirmLabel: n === 1 ? 'Delete 1 entry for good' : `Delete ${n} entries for good`,
    body: 'This deletes everything in the Trash, with the photos, files and history. You cannot undo this.' })) return
  await act('all', async () => {
    await api.post('/trash/empty', { confirm: true, willDelete: n })
    ui.toast('The Trash is empty')
  })
}
</script>

<template>
  <div class="page-head">
    <h1>Trash</h1>
    <div class="grow"></div>
    <button v-if="trash.total" class="secondary tall" :disabled="!!busy" @click="emptyTrash">
      {{ busy === 'all' ? 'Deleting…' : 'Empty trash' }}</button>
  </div>

  <div v-if="loading" class="card"><div class="skeleton" style="height:200px"></div></div>
  <ErrorState v-else-if="error" :message="error" @retry="reload" />
  <div v-else-if="!trash.total" class="card">
    <EmptyState icon="🗑️" title="The Trash is empty"
                :hint="`If you delete an item, bin or location, it stays here for ${trash.retentionDays} days. You can restore it from here.`" />
  </div>
  <div v-else class="card">
    <p class="muted" style="margin-top:0">HomeHoard keeps deleted items, bins and locations for
      {{ trash.retentionDays }} days, up to {{ trash.maxEntries }} entries. Then it deletes the oldest for good.</p>
    <ul class="entries">
      <li v-for="e in rows" :key="e.id">
        <span class="ico" aria-hidden="true">{{ KINDS[e.kind].icon }}</span>
        <div class="what">
          <strong>{{ e.name || 'No name' }} <span v-if="e.hidden" class="badge">🔒 Hidden</span></strong>
          <span class="muted txt-sm">{{ KINDS[e.kind].label }} · {{ when(e) }} · {{ left(e) }}</span>
        </div>
        <div class="acts">
          <button class="secondary sm tall" :disabled="!!busy" :aria-label="`Restore ${e.name}`"
                  @click="putBack(e)">{{ busy === e.id ? 'Working…' : 'Restore' }}</button>
          <button class="ghost sm tall bad" :disabled="!!busy" :aria-label="`Delete ${e.name} for good`"
                  @click="deleteForGood(e)">Delete for good</button>
        </div>
      </li>
    </ul>
    <button v-if="trash.total > shown" class="secondary tall" @click="shown += PAGE">
      Show more ({{ trash.total - shown }})</button>
  </div>
</template>

<style scoped>
.tall { min-height: 44px; }
.entries { list-style: none; margin: 0; padding: 0; }
.entries li {
  display: flex; align-items: center; gap: 12px; flex-wrap: wrap; padding: 10px 0;
  border-top: 1px solid var(--border);
}
.what { flex: 1 1 180px; min-width: 0; display: flex; flex-direction: column; overflow-wrap: anywhere; }
.acts { display: flex; gap: 8px; margin-left: auto; }
.bad { color: var(--danger-text); }
</style>
