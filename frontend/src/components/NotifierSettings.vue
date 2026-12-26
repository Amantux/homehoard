<script setup>
import { ref, onMounted } from 'vue'
import { api } from '../api'
import { shortDate } from '../format'
import ErrorState from './ErrorState.vue'

// Mirrors the backend's freshness window for notifier delivery
// (NOTIFIER_DELIVERY_WINDOW in backend/app/api/misc.py): the daily digest
// cadence plus slack, so one missed run doesn't flip the report.
const DELIVERY_WINDOW_HOURS = 26
// Two or more consecutive failed sends means the endpoint is likely broken,
// not just missed once — dispatch resets the counter on the first success.
const FAILURE_FLAG_AT = 2

const notifiers = ref([])
const loadError = ref('')
// Per-row Send-test feedback: id -> result text (null = nothing shown yet).
const testState = ref({})
const testing = ref({})

async function load() {
  loadError.value = ''
  try {
    const r = await api.get('/notifiers')
    notifiers.value = Array.isArray(r) ? r : []
  } catch (e) {
    loadError.value = e.message || 'Could not load the notifiers.'
  }
}
onMounted(load)

// Last-digest status line. A never-sent notifier must NEVER read as
// delivered: lastSentAt stays null until the first dispatch records an
// outcome, and lastOk is only true when a send actually succeeded.
function statusLine(n) {
  if (!n.lastSentAt) return 'never sent - no delivery recorded'
  const when = shortDate(n.lastSentAt)
  if (n.lastOk) return `Last digest: delivered ${when}`
  return `Last digest: failed ${when}` + (n.lastError ? ` - ${n.lastError}` : '')
}

// Visible flag (text + icon, not colour alone) when delivery looks unhealthy.
function flagReason(n) {
  const reasons = []
  const fails = n.consecutiveFailures || 0
  if (fails >= FAILURE_FLAG_AT) reasons.push(`${fails} consecutive failures`)
  if (n.lastSentAt &&
      Date.now() - new Date(n.lastSentAt).getTime() > DELIVERY_WINDOW_HOURS * 3600 * 1000) {
    reasons.push(`no delivery in the last ${DELIVERY_WINDOW_HOURS} hours`)
  }
  return reasons.length ? `Needs attention: ${reasons.join(' · ')}` : ''
}

async function sendTest(n) {
  testing.value[n.id] = true
  testState.value[n.id] = null
  try {
    // The endpoint tests a URL, not a stored row: POST /notifiers/test {url}.
    const r = await api.post('/notifiers/test', { url: n.url })
    if (r && r.delivered) testState.value[n.id] = 'delivered'
    else if (r && r.error) testState.value[n.id] = `URL valid, delivery failed — ${r.error}`
    else if (r && r.validated) testState.value[n.id] = 'URL valid, delivery untested'
    else testState.value[n.id] = 'Test finished without a result'
  } catch (e) {
    testState.value[n.id] = e.message || 'Test failed'
  } finally {
    testing.value[n.id] = false
  }
}
</script>

<template>
  <div class="card">
    <h2>Notifier delivery</h2>
    <p class="muted">Where the daily alert digest goes, and whether it lands.
      Notifiers are created and managed through the API; this card reports their
      health and lets you fire a one-off test.</p>
    <ErrorState v-if="loadError" :message="loadError" @retry="load" />
    <p v-else-if="!notifiers.length" class="muted">No notifiers configured.</p>
    <ul v-else class="notifier-list">
      <li v-for="n in notifiers" :key="n.id" class="row top notifier-row">
        <div class="fill">
          <strong>{{ n.name || '(unnamed)' }}</strong>
          <div class="muted txt-sm">{{ statusLine(n) }}</div>
          <div v-if="flagReason(n)" class="notifier-flag">⚠️ {{ flagReason(n) }}</div>
          <div v-if="testState[n.id]" class="txt-sm mt-6" role="status">{{ testState[n.id] }}</div>
        </div>
        <button class="secondary sm" :disabled="testing[n.id] || !n.url"
                :aria-label="`Send a test notification to ${n.name || 'notifier'}`"
                @click="sendTest(n)">
          {{ testing[n.id] ? 'Sending…' : 'Send test' }}
        </button>
      </li>
    </ul>
  </div>
</template>

<style scoped>
.notifier-list { list-style: none; margin: 0; padding: 0; }
.notifier-row + .notifier-row {
  border-top: 1px solid var(--border); margin-top: 12px; padding-top: 12px;
}
/* The flag carries its meaning in text + icon; the colour only reinforces. */
.notifier-flag { color: var(--danger); font-weight: 600; font-size: 0.85rem; margin-top: 4px; }
</style>