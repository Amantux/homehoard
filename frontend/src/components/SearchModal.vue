<script setup>
import { ref, computed, onMounted, onBeforeUnmount, watch, nextTick } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api'
import BaseModal from './BaseModal.vue'

// Text typed in the page header before this sheet took the keyboard.
const props = defineProps({ initial: { type: String, default: '' } })
const emit = defineEmits(['close'])
const router = useRouter()

const q = ref(props.initial)
const results = ref([])
const near = ref(false) // nothing matched: `results` are names spelled almost like it
const searched = ref('') // the query that `results` (or `error`) answers
const loading = ref(false)
const error = ref('')
const input = ref(null)
const list = ref(null)
const highlight = ref(-1) // -1 = none; Enter then shows every match on Items

const term = computed(() => q.value.trim())

let timer
let seq = 0
watch(q, () => {
  clearTimeout(timer)
  highlight.value = -1 // the rows are about to change under it
  timer = setTimeout(run, 200)
})
onBeforeUnmount(() => clearTimeout(timer))

async function run() {
  const query = term.value
  const mine = ++seq // a slow answer to an older query must not replace a newer one
  if (!query) { results.value = []; searched.value = ''; error.value = ''; loading.value = false; return }
  loading.value = true
  try {
    const found = await api.get('/search?near=true&q=' + encodeURIComponent(query))
    if (mine !== seq) return
    near.value = !found.results.length && !!found.near?.length
    results.value = near.value ? found.near : found.results
    error.value = ''
  } catch (e) {
    if (mine !== seq) return
    results.value = []
    error.value = e.message
  }
  highlight.value = -1
  searched.value = query
  loading.value = false
}

const ICON = { item: '📦', bin: '🗃️', location: '📍' }
function destFor(r) {
  return { item: '/items/', bin: '/bins/', location: '/locations/' }[r.type] + r.id
}
async function go(to) {
  emit('close')
  await nextTick() // closed, with focus back on the page, before the page changes
  router.push(to)
}
function open(r) { go(destFor(r)) }
function showAll() { go({ path: '/items', query: { q: term.value } }) }
function onEnter() {
  if (highlight.value >= 0) open(results.value[highlight.value])
  else if (term.value) showAll()
}
function move(delta) {
  const n = results.value.length
  if (!n) return
  highlight.value = highlight.value < 0 ? (delta > 0 ? 0 : n - 1) : (highlight.value + delta + n) % n
  nextTick(() => list.value?.querySelector('.hi')?.scrollIntoView?.({ block: 'nearest' }))
}
function subtitle(r) {
  if (r.type === 'item') return '📍 ' + r.where
  if (r.count === undefined) return [r.type === 'bin' ? 'Bin' : 'Location', r.where].filter(Boolean).join(' · ')
  const label = r.type === 'bin' ? 'Bin' : 'Location'
  const count = `${r.count} item${r.count === 1 ? '' : 's'}`
  return r.where ? `${label} · ${r.where} · ${count}` : `${label} · ${count}`
}

onMounted(async () => {
  if (term.value) run()
  await nextTick()
  input.value?.focus()
})
</script>

<template>
  <BaseModal aria-label="Search" backdrop-style="align-items:flex-start;padding-top:10vh"
             card-style="width:min(560px,100%);padding:0;overflow:hidden" @close="emit('close')" v-slot="{ close }">
      <div style="padding:14px 16px;border-bottom:1px solid var(--border);display:flex;gap:10px;align-items:center">
        <span aria-hidden="true">🔍</span>
        <input aria-label="Find an item, bin or location" ref="input" v-model="q" placeholder="Find an item, bin or location…"
               role="combobox" aria-autocomplete="list" aria-controls="search-results"
               :aria-expanded="results.length > 0" autocomplete="off" enterkeyhint="search"
               :aria-activedescendant="highlight >= 0 ? 'search-result-' + highlight : undefined"
               style="border:none;background:none;box-shadow:none;padding:4px 0"
               @keydown.down.prevent="move(1)" @keydown.up.prevent="move(-1)" @keydown.enter.prevent="onEnter" />
        <button class="ghost sm" aria-label="Close search" @click="close">Esc</button>
      </div>

      <div ref="list" style="max-height:60vh;overflow:auto">
        <div v-if="!term" class="muted" style="padding:24px;text-align:center">
          Search by name, label, brand or serial number.
        </div>

        <div v-else-if="!results.length && searched !== term" style="padding:18px">
          <div class="skeleton" style="height:44px;margin-bottom:8px"></div>
          <div class="skeleton" style="height:44px"></div>
        </div>

        <div v-else-if="error" role="alert" class="muted" style="padding:24px;text-align:center">{{ error }}</div>

        <div v-else-if="!results.length" role="status" class="muted" style="padding:24px;text-align:center">
          Nothing matches “{{ term }}”.
        </div>

        <p v-if="term && near && results.length" role="status" class="search-near">
          Nothing matches “{{ searched }}”. Did you mean:</p>
        <div v-show="term && results.length" id="search-results" role="listbox" aria-label="Search results">
          <button v-for="(r, i) in results" :id="'search-result-' + i" :key="r.type + r.id" class="search-row"
                  role="option" :aria-selected="i === highlight" :class="{ hi: i === highlight }" @click="open(r)">
            <span class="search-icon">{{ ICON[r.type] }}</span>
            <span class="search-main">
              <span class="search-name">{{ r.name }}</span>
              <span class="search-where">{{ subtitle(r) }}</span>
            </span>
            <span v-if="r.hidden" class="badge">🔒 Hidden</span>
            <span v-if="r.type === 'item' && r.quantity !== undefined && Number(r.quantity) !== 1" class="badge">×{{ r.quantity }}</span>
            <span class="search-go">→</span>
          </button>
        </div>
        <button v-if="term && results.length && !near" class="search-row search-all" @click="showAll">
          <span class="search-main">Show all items that match “{{ term }}”</span>
          <span class="search-go" aria-hidden="true">↵</span>
        </button>
      </div>
  </BaseModal>
</template>

<style scoped>
.search-row {
  width: 100%; min-height: 44px; display: flex; align-items: center; gap: 12px;
  padding: 11px 16px; background: none; color: var(--text); border: none;
  border-bottom: 1px solid var(--border); border-radius: 0; text-align: left; white-space: normal;
}
.search-row:hover, .search-row.hi { background: var(--accent-soft); }
.search-row:focus-visible { outline-offset: -2px; }
.search-near { margin: 0; padding: 12px 16px 6px; font-weight: 600; overflow-wrap: anywhere; }
.search-icon { font-size: 18px; }
.search-main { flex: 1; display: flex; flex-direction: column; min-width: 0; overflow-wrap: anywhere; }
.search-name { font-weight: 600; }
.search-where { font-size: 0.82rem; color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.search-go { color: var(--muted); }
.search-all { color: var(--accent); border-bottom: none; }
</style>
