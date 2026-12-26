<script setup>
import { computed, ref } from 'vue'
import { api } from '../api'
import { useUI } from '../stores/ui'
import { useConfirm } from '../composables/useConfirm'
import EmptyState from '../components/EmptyState.vue'
import ErrorState from '../components/ErrorState.vue'
import { useLoader } from '../components/useLoader'
import BaseModal from '../components/BaseModal.vue'

const ui = useUI()
const confirm = useConfirm()
const labels = ref([])
const showModal = ref(false)
const form = ref({ name: '', description: '', color: '#0d9488' })
const editing = ref(null)
const opened = ref('') // the form as it was when the sheet opened
const dirty = computed(() => JSON.stringify(form.value) !== opened.value)
const formError = ref('')
const busy = ref(false)
function openForm() { formError.value = '';  opened.value = JSON.stringify(form.value); showModal.value = true }

// useLoader: a failed load previously left `loading` true forever — the
// permanent-skeleton failure the frontend rules exist to prevent.
const { loading, error, reload: load } = useLoader(async () => {
  labels.value = await api.get('/labels')
})

function openNew() { editing.value = null; form.value = { name: '', description: '', color: '#0d9488' }; openForm() }
function openEdit(l) { editing.value = l.id; form.value = { name: l.name, description: l.description, color: l.color || '#0d9488' }; openForm() }

async function submit() {
  if (busy.value) return
  if (!form.value.name.trim()) { formError.value = 'Enter a name for the label.'; return }
  busy.value = true
  try {
    if (editing.value) await api.put('/labels/' + editing.value, form.value)
    else await api.post('/labels', form.value)
  } catch (e) {
    formError.value = e.message || 'Cannot save the label. Try again.'
    return
  } finally {
    busy.value = false
  }
  ui.toast('Label saved'); showModal.value = false; await load()
}
async function remove(l) {
  if (!(await confirm({ title: `Delete label "${l.name}"?`, body: 'This removes the label from every item that has it. It does not delete the items.', confirmLabel: 'Delete label', danger: true }))) return
  try { await api.del('/labels/' + l.id) } catch (e) { ui.error(e.message); return }
  ui.toast('Label deleted'); await load()
}
</script>

<template>
  <div class="page-head">
    <h1>Labels</h1><span class="badge">{{ labels.length }}</span>
    <div class="grow"></div>
    <router-link class="btn secondary" to="/labels/print">🖨️ Print QR stickers</router-link>
    <button @click="openNew">＋ New label</button>
  </div>

  <div v-if="loading" class="card-grid"><div v-for="i in 4" :key="i" class="skeleton" style="height:90px"></div></div>
  <ErrorState v-else-if="error" :message="error" @retry="load" />
  <div v-else-if="labels.length" class="card-grid">
    <div v-for="l in labels" :key="l.id" class="card label-card">
      <div class="row">
        <span class="color-dot" :style="{ background: l.color || 'var(--accent)' }"></span>
        <router-link class="label-link" :to="{ path: '/items', query: { label: l.id } }">
          <strong>{{ l.name }}</strong>
          <span class="muted">{{ l.itemCount || 0 }} item{{ l.itemCount === 1 ? '' : 's' }} →</span>
        </router-link>
      </div>
      <div v-if="l.description" class="muted" style="font-size:0.85rem">{{ l.description }}</div>
      <div class="row wrap" style="gap:6px;margin-top:auto">
        <button class="secondary sm" @click="openEdit(l)">Edit</button>
        <router-link class="btn secondary sm" :aria-label="`Report: ${l.name}`" :to="{ path: '/reports/inventory', query: { label: l.id } }">Report</router-link>
        <button class="danger secondary sm" @click="remove(l)">Delete</button>
      </div>
    </div>
  </div>
  <div v-else class="card"><EmptyState icon="🏷️" title="No labels yet" hint="Use labels to group and filter items.">
    <button @click="openNew">Add label</button></EmptyState></div>

  <BaseModal v-if="showModal" :dirty="dirty" :discard-title="editing ? 'Discard your changes?' : 'Discard this label?'"
             @close="showModal = false" v-slot="{ titleId, close }">
      <div class="modal-head"><h2 :id="titleId">{{ editing ? 'Edit' : 'New' }} label</h2>
        <button aria-label="Close" class="ghost icon-btn" @click="close">✕</button></div>
      <label class="field"><span>Name</span><input v-model="form.name" autofocus @keyup.enter="submit" /></label>
      <label class="field"><span>Description</span><input v-model="form.description" /></label>
      <label class="field"><span>Color</span><input type="color" v-model="form.color" /></label>
      <p v-if="formError" class="field-error" role="alert" style="margin:0 0 12px">{{ formError }}</p>
      <div class="row" style="justify-content:flex-end">
        <button class="secondary" @click="close">Cancel</button>
        <button :disabled="busy" @click="submit">{{ busy ? 'Saving…' : 'Save' }}</button>
      </div>
  </BaseModal>
</template>

<style scoped>
.label-card { margin: 0; display: flex; flex-direction: column; gap: 8px; } /* the grid sets the gap */
.label-link { flex: 1; min-width: 0; min-height: 44px; display: flex; flex-wrap: wrap; align-items: center; gap: 0 10px; }
.label-link strong { flex: 1 1 auto; max-width: 100%; color: var(--text); overflow-wrap: anywhere; }
.label-link .muted { font-size: 0.85rem; white-space: nowrap; }
.label-link:hover strong { color: var(--accent); }
</style>
