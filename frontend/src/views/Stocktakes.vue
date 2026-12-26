<script setup>
// Counts of a location or bin: start one, carry on with an open one, look back.
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api'
import { useUI } from '../stores/ui'
import Combobox from '../components/Combobox.vue'
import EmptyState from '../components/EmptyState.vue'
import ErrorState from '../components/ErrorState.vue'
import { useLoader } from '../components/useLoader'
import { startStocktake } from '../composables/useStocktake'
import { dateTime, placeName } from '../utils/stocktake'
import { indexById, pathString } from '../locationTree'
import { itemCount } from '../utils/tellApart'

const router = useRouter()
const ui = useUI()
const counts = ref({ open: [], applied: [] })
const places = ref([])
const picked = ref('')
const pickedText = ref('') // typed, not selected yet
const pickBox = ref(null)
const starting = ref(false)

const { loading, error, reload } = useLoader(async () => {
  const [list, locations, bins] = await Promise.all([
    api.get('/stocktakes'), api.get('/locations'), api.get('/bins')])
  const byId = indexById(locations)
  places.value = [
    ...locations.map((l) => ({ id: 'location:' + l.id, label: '📍 ' + pathString(l, byId), name: l.name, detail: itemCount(l.itemCount), createdAt: l.createdAt })),
    ...bins.map((b) => ({ id: 'bin:' + b.id, label: '🗃️ ' + b.name, name: b.name, sublabel: b.location?.name || '', detail: itemCount(b.itemCount), createdAt: b.createdAt })),
  ].sort((a, b) => a.label.localeCompare(b.label))
  counts.value = list
})
const none = computed(() => !counts.value.open.length && !counts.value.applied.length)

async function start() {
  if (starting.value || !pickBox.value.resolve() || !picked.value) return
  const [kind, id] = picked.value.split(':')
  starting.value = true
  try {
    await startStocktake(router, kind, id)
  } catch (e) {
    ui.error(e.message)
  } finally {
    starting.value = false
  }
}
</script>

<template>
  <div class="page-head"><h1>Stocktake</h1></div>

  <div v-if="loading" class="card"><div class="skeleton" style="height:200px"></div></div>
  <ErrorState v-else-if="error" :message="error" @retry="reload" />
  <template v-else>
    <div class="card">
      <h2>Count a place</h2>
      <p class="muted" style="margin-top:0">Select a location or bin and count the items there. Then correct all the quantities in one step.
        The count of a location includes its bins, but not its sub-locations.</p>
      <EmptyState v-if="!places.length" icon="📍" title="No locations or bins yet"
                  hint="Add a location and put items in it. Then you can count them.">
        <router-link to="/locations" class="btn">Go to locations</router-link>
      </EmptyState>
      <form v-else class="row wrap" @submit.prevent="start">
        <div class="pick">
          <Combobox ref="pickBox" v-model="picked" v-model:text="pickedText" :options="places" placeholder="Find a location or bin…"
                    aria-label="Location or bin to count" create-noun="place" />
        </div>
        <button :disabled="(!picked && !pickedText.trim()) || starting">{{ starting ? 'Starting…' : 'Start counting' }}</button>
      </form>
    </div>

    <div v-if="counts.open.length" class="card">
      <h2>Not finished</h2>
      <router-link v-for="s in counts.open" :key="s.id" class="count-link" :to="'/stocktakes/' + s.id">
        <span class="fill"><strong>{{ placeName(s.place) }}</strong>
          <span class="muted txt-sm">{{ s.counted }} counted · started {{ dateTime(s.startedAt) }}</span></span>
        <span class="go">Continue</span>
      </router-link>
    </div>

    <div v-if="counts.applied.length" class="card">
      <h2>Finished</h2>
      <router-link v-for="s in counts.applied" :key="s.id" class="count-link" :to="'/stocktakes/' + s.id">
        <span class="fill"><strong>{{ placeName(s.place) }}</strong>
          <span class="muted txt-sm">{{ s.counted }} counted · {{ dateTime(s.finishedAt) }}</span></span>
        <span class="go">View</span>
      </router-link>
    </div>

    <EmptyState v-if="none && places.length" icon="📋" title="No counts yet"
                hint="Your counts show here." />
  </template>
</template>

<style scoped>
.pick { flex: 1 1 260px; max-width: 520px; }
form :deep(input), form button { min-height: 44px; }
.count-link {
  display: flex; align-items: center; gap: 12px; min-height: 56px; padding: 10px 0;
  color: inherit; border-top: 1px solid var(--border);
}
h2 + .count-link { border-top: none; }
.count-link .fill { flex: 1; min-width: 0; display: flex; flex-direction: column; overflow-wrap: anywhere; }
.go { color: var(--accent); font-weight: 600; }
</style>
