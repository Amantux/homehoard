<script setup>
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api, apiUrl } from '../api'
import { useUI } from '../stores/ui'
import EmptyState from '../components/EmptyState.vue'
import ErrorState from '../components/ErrorState.vue'
import { useLoader } from '../components/useLoader'
import BaseModal from '../components/BaseModal.vue'
import Field from '../components/Field.vue'
import { locationOptions } from '../locationTree'

const router = useRouter()
const ui = useUI()
const bins = ref([])
const locations = ref([])
const showCreate = ref(false)
const form = ref({ name: '', description: '', locationId: '' })
const dirty = computed(() => !!(form.value.name.trim() || form.value.description.trim()))
function closeCreate() {
  showCreate.value = false
  form.value = { name: '', description: '', locationId: '' }
  nameError.value = ''
}
const nameError = ref('')
const nameInput = ref(null)

// useLoader gives this view the standard skeleton -> error+retry -> content flow.
const { loading, error, reload: load } = useLoader(async () => {
  ;[bins.value, locations.value] = await Promise.all([
    api.get('/bins'),
    api.get('/locations'),
  ])
})
const places = computed(() => locationOptions(locations.value))
function locName(id) { return places.value.find((l) => l.id === id)?.path || 'No location' }

// Two bins with one name in one place look the same in every list. That can be
// what the user wants, so this warns and does not refuse.
const twin = computed(() => {
  const name = form.value.name.trim().toLowerCase()
  if (!name) return null
  return bins.value.find((b) => b.name.trim().toLowerCase() === name
    && (b.locationId || '') === form.value.locationId) || null
})
const createButton = ref(null)
// Enter in the name field must not go past a warning that has just come up.
function enter() {
  if (twin.value) createButton.value?.focus()
  else create()
}

const busy = ref(false)
async function create() {
  if (busy.value) return
  const name = form.value.name.trim()
  if (!name) { nameError.value = 'Enter a name for the bin.'; nameInput.value?.focus(); return }
  busy.value = true
  try {
    const b = await api.post('/bins', { ...form.value, name })
    ui.toast('Bin created')
    closeCreate()
    router.push('/bins/' + b.id)
  } catch (e) {
    ui.error(e.message)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="page-head">
    <h1>Bins</h1><span class="badge">{{ bins.length }}</span>
    <div class="grow"></div>
    <button @click="showCreate = true">＋ New bin</button>
  </div>

  <div v-if="loading" class="card-grid"><div v-for="i in 4" :key="i" class="skeleton" style="height:120px"></div></div>

  <ErrorState v-else-if="error" :message="error" @retry="load" />
  <div v-else-if="bins.length" class="card-grid">
    <div v-for="b in bins" :key="b.id" class="item-card">
      <div class="thumb">
        <img v-if="b.imageId" :src="apiUrl('/documents/' + b.imageId + '?thumb=1')" alt=""
             @error="$event.target.style.display='none'" />
        <span v-else>🗃️</span>
      </div>
      <div class="body">
        <router-link class="title stretched-link" :to="'/bins/' + b.id">{{ b.name }}</router-link>
        <div class="sub bin-place">📍 {{ locName(b.locationId) }}</div>
        <div class="labels"><span class="chip">{{ b.itemCount }} items</span></div>
      </div>
    </div>
  </div>
  <div v-else class="card">
    <EmptyState icon="🗃️" title="No bins yet"
                hint="A bin is a box or a drawer that you can move. Put it in a location, then put items in it.">
      <button @click="showCreate = true">Create bin</button>
    </EmptyState>
  </div>

  <BaseModal v-if="showCreate" :dirty="dirty" discard-title="Discard this bin?" @close="closeCreate" v-slot="{ titleId, close }">
      <div class="modal-head"><h2 :id="titleId">New bin</h2>
        <button aria-label="Close" class="ghost icon-btn" @click="close">✕</button></div>
      <Field label="Name" :error="nameError"><input ref="nameInput" v-model="form.name" autofocus aria-required="true"
             :aria-invalid="nameError ? 'true' : undefined" @input="nameError = ''" @keyup.enter="enter" /></Field>
      <label class="field"><span>Description</span><textarea v-model="form.description" rows="2"></textarea></label>
      <label class="field"><span>Location</span>
        <select v-model="form.locationId"><option value="">None</option>
          <option v-for="l in places" :key="l.id" :value="l.id">{{ l.path }}</option></select></label>
      <!-- Always present, so a screen reader announces the text when it comes up. -->
      <div role="status">
        <p v-if="twin" class="twin">
          {{ twin.locationId ? `“${locName(twin.locationId)}” already has` : 'There is already' }}
          a bin with the name “{{ twin.name }}”{{ twin.locationId ? '' : ' without a location' }}.
          Enter a different name, or select Create anyway.
        </p>
      </div>
      <div class="row" style="justify-content:flex-end">
        <button class="secondary" @click="close">Cancel</button>
        <button ref="createButton" :disabled="busy" @click="create">{{ busy ? 'Creating…' : twin ? 'Create anyway' : 'Create' }}</button>
      </div>
  </BaseModal>
</template>

<style scoped>
/* A path that is cut off loses the room, the part that matters. */
.bin-place { white-space: normal; overflow-wrap: anywhere; }
.twin {
  margin: 0 0 14px; padding: 10px 12px; overflow-wrap: anywhere;
  background: var(--surface-2); border-left: 3px solid var(--warning); border-radius: var(--radius-sm);
}
</style>
