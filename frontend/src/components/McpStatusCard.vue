<script setup>
import { ref, onMounted } from 'vue'
import { api } from '../api'

// Owner-only (GET /mcp/status 403s anyone else; the parent only mounts this for
// the owner). The sidecar is a separate process: when it refuses to start the
// only trace used to be the container log, so the server hands back a curated
// reason code + wording and the exact fix, which are shown verbatim.
const status = ref(null)
const loading = ref(true)
const error = ref('')

async function load() {
  loading.value = true
  error.value = ''
  try {
    status.value = await api.get('/mcp/status')
  } catch (e) {
    error.value = e.message || 'Unknown error'
  } finally {
    loading.value = false
  }
}
onMounted(load)
</script>

<template>
  <div v-if="loading" class="skeleton" style="height:56px;margin-bottom:16px"></div>

  <div v-else-if="error" class="card load-error" style="margin-bottom:16px">
    <span>Cannot read the MCP status. {{ error }}</span>
    <button class="secondary sm" @click="load">Retry</button>
  </div>

  <div v-else-if="status && status.enabled && !status.running"
       class="card info-card warn" role="alert" data-testid="mcp-down" style="margin-bottom:16px">
    <strong>MCP is turned on but not running.</strong>
    <template v-if="status.refusal">
      <p style="margin:6px 0 0">{{ status.refusal.message }}</p>
      <p style="margin:6px 0 0"><strong>What to do:</strong> {{ status.refusal.fix }}</p>
    </template>
    <p v-else style="margin:6px 0 0">
      Voice and Assist cannot reach HomeHoard until MCP runs. HomeHoard has no
      record of the cause.
      <template v-if="status.addon">Check the add-on log, then restart the add-on.</template>
      <template v-else>Check the server log, then restart the container or <code>mcp_server.py</code>.</template>
    </p>
    <div style="margin-top:10px">
      <button class="secondary sm" @click="load">Check again</button>
    </div>
  </div>

  <p v-else-if="status && status.enabled" class="muted" data-testid="mcp-ok"
     style="margin:0 0 16px;font-size:0.88rem">
    <span aria-hidden="true">●</span> MCP is running.
    {{ status.keyRequired ? 'Every client needs an MCP API key.' : 'Clients on the Home Assistant network do not need a key.' }}
  </p>

  <p v-else-if="status" class="muted" data-testid="mcp-off" style="margin:0 0 16px;font-size:0.88rem">
    MCP is turned off (<code>{{ status.addon ? 'enable_mcp' : 'HBOX_MCP_ENABLED' }}</code>).
  </p>
</template>

<style scoped>
.info-card { border-left: 4px solid var(--accent); background: var(--accent-soft); }
.info-card.warn { border-left-color: var(--danger); background: var(--danger-soft); }
.load-error {
  display: flex; align-items: center; gap: 12px; flex-wrap: wrap;
  color: var(--danger-text); font-size: 0.88rem;
  background: var(--danger-soft); border: 1px solid var(--danger);
  border-radius: var(--radius-sm); padding: 10px 12px;
}
.load-error span { flex: 1; }
</style>
