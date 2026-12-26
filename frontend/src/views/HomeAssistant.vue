<script setup>
import { ref, computed, onMounted } from 'vue'
import { api } from '../api'
import { shortDate } from '../format'
import { useUI } from '../stores/ui'
import { useConfirm } from '../composables/useConfirm'
import EmptyState from '../components/EmptyState.vue'
import McpStatusCard from '../components/McpStatusCard.vue'
import { isIngress } from '../utils/bugReport'

const ui = useUI()
const confirm = useConfirm()

const tokens = ref([])
const loading = ref(true)
const loadError = ref('')
const creating = ref(false)
const newName = ref('')
// full = REST + MCP; rest = REST only; mcp = MCP transport only (rejected at REST).
const newScope = ref('full')
const newAccess = ref('write')
// Optional expiry (YYYY-MM-DD); empty = never expires.
const newExpires = ref('')
// The raw token is returned by the API exactly once — held here until the user
// dismisses it, since it can never be shown again.
const revealed = ref(null)

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    tokens.value = await api.get('/tokens')
  } catch (e) {
    loadError.value = e.message
  } finally {
    loading.value = false
  }
}
// Fail closed: until /me confirms ownership, no owner controls are shown. A /me
// failure is surfaced as an error, not mistaken for "you're not the owner".
const isOwner = ref(false)
const meError = ref('')
async function init() {
  meError.value = ''
  loading.value = true
  try {
    isOwner.value = !!(await api.get('/me')).isOwner
  } catch (e) {
    meError.value = e.message || 'Try again.'
    loading.value = false
    return
  }
  if (isOwner.value) load()
  else loading.value = false
}
onMounted(init)

// Open mode published outside ingress = anyone who can reach the port is the owner.
// /diagnostics may 403 for non-owners; that just means no banner.
const openExposure = ref(false)
onMounted(async () => {
  try {
    openExposure.value = !!(await api.get('/diagnostics')).authDisabled && !isIngress()
  } catch {
    openExposure.value = false
  }
})

async function create() {
  creating.value = true
  try {
    const t = await api.post('/tokens', {
      name: newName.value.trim() || 'Home Assistant', scope: newScope.value,
      // A debug key only ever reads; don't let the form offer to mint a
      // write-capable one.
      access: newScope.value === 'debug' ? 'read' : newAccess.value,
      // End of the chosen day, UTC; omitted when blank so the key never expires.
      ...(newExpires.value ? { expiresAt: new Date(newExpires.value + 'T23:59:59Z').toISOString() } : {}),
    })
    revealed.value = t
    newName.value = ''
    newScope.value = 'full'
    newAccess.value = 'write'
    newExpires.value = ''
    await load()
  } catch (e) {
    ui.error(e.message)
  } finally {
    creating.value = false
  }
}

async function revoke(t) {
  if (!await confirm({ title: `Revoke the API key “${t.name}”?`, body: 'Everything that uses this key stops working immediately.', confirmLabel: 'Revoke', danger: true }))
    return
  try {
    await api.del('/tokens/' + t.id)
    ui.toast('API key revoked')
    await load()
  } catch (e) {
    ui.error('Cannot revoke the key: ' + e.message)
  }
}

async function copy(text) {
  try {
    await navigator.clipboard.writeText(text)
    ui.toast('Copied to clipboard')
  } catch (e) {
    ui.error('Cannot copy. Select the text and copy it yourself.')
  }
}

// Best-effort MCP SSE URL for the Home Assistant "MCP Client" integration.
// The MCP server listens on 7766 regardless of how the app itself is reached.
const mcpUrl = computed(() => {
  const proto = window.location.protocol === 'https:' ? 'https' : 'http'
  const host = window.location.hostname || 'your-homehoard-host'
  return `${proto}://${host}:7766/sse`
})
</script>

<template>
  <div class="page-head">
    <h1>🔌 Home Assistant</h1>
  </div>
  <p class="muted" style="margin:-8px 0 20px;max-width:640px">
    HomeHoard gives Home Assistant inventory sensors and a calendar of warranties and
    maintenance. You can also find items and check them in and out by voice or AI chat.
  </p>

  <div v-if="openExposure" class="card info-card warn" role="alert" style="margin-bottom:16px">
    <strong>Sign-in is off, and this page is not behind Home Assistant ingress.</strong>
    Anyone who can reach this port acts as the household owner. Turn off <code>disable_auth</code>,
    or do not publish the port.
  </div>

  <!-- Owner-only: is the MCP sidecar serving, and if not, why and the fix -->
  <McpStatusCard v-if="isOwner" />

  <!-- Add-on users: zero-config reassurance -->
  <div class="card info-card" style="margin-bottom:16px">
    <strong>Do you use the HomeHoard add-on?</strong>
    <p class="muted" style="margin:6px 0 0">
      Home Assistant finds the add-on itself, and the integration does not need an API key from
      you. You need an API key only to connect a <em>standalone</em> HomeHoard, or an MCP client
      that must have one.
    </p>
  </div>

  <!-- Chat & voice via MCP (the recommended path) -->
  <div class="card" style="margin-bottom:16px">
    <h2>Voice &amp; AI chat assistant</h2>
    <p class="muted" style="margin-top:0">
      Ask <em>“Where is my drill?”</em> or say <em>“Check out the projector to Sam.”</em> To do
      this, use the Home Assistant <strong>MCP Client</strong> with an Assist pipeline that has
      an LLM. You do not need to install voice sentences.
    </p>
    <ol class="steps">
      <li>In Home Assistant: <strong>Settings → Devices &amp; Services → Add
        Integration → Model Context Protocol</strong>.</li>
      <li>Enter the address of the HomeHoard MCP server:</li>
    </ol>
    <div class="code-row">
      <code>{{ mcpUrl }}</code>
      <button class="secondary sm" @click="copy(mcpUrl)">Copy</button>
    </div>
    <p class="muted" style="font-size:0.82rem;margin-bottom:0">
      With the add-on, replace the host in this address with the hostname on the add-on’s info
      page. Home Assistant 2026.11 or later can find the add-on’s server itself. The add-on is
      not offered while MCP needs an API key, because the Home Assistant MCP client has no
      field for a key.
      For a standalone HomeHoard, run <code>mcp_server.py</code> (port 7766). If sign-in is on, set
      <code>HBOX_MCP_API_TOKEN</code> to an API key that you create below.
    </p>
  </div>

  <!-- API tokens -->
  <div v-if="meError" class="card">
    <h2 style="margin-top:0">API keys</h2>
    <div class="load-error">
      <span>Cannot check your permissions. {{ meError }}</span>
      <button class="secondary sm" @click="init">Retry</button>
    </div>
  </div>

  <div v-else-if="!isOwner" class="card">
    <h2 style="margin-top:0">API keys</h2>
    <p class="muted" style="margin:0">Only a household owner can manage API keys.</p>
  </div>

  <div v-else class="card">
    <div class="row" style="margin-bottom:6px">
      <h2 style="margin:0;flex:1">API keys</h2>
    </div>
    <p class="muted" style="margin-top:0">
      If sign-in is on, a standalone HomeHoard needs an API key to connect to Home Assistant.
      Create a key, then paste it into the “API key” field of the HomeHoard integration.
    </p>

    <!-- One-time reveal of a freshly created token -->
    <div v-if="revealed" class="reveal">
      <div class="row" style="gap:8px;align-items:flex-start">
        <span style="font-size:18px;line-height:1.2">🔑</span>
        <div style="flex:1;min-width:0">
          <strong>Copy your new API key now. HomeHoard shows it only once.</strong>
          <div class="code-row" style="margin-top:8px">
            <code class="tok">{{ revealed.token }}</code>
            <button class="sm" @click="copy(revealed.token)">Copy</button>
          </div>
        </div>
        <button class="ghost icon-btn" aria-label="Dismiss" @click="revealed = null">✕</button>
      </div>
    </div>

    <div class="row wrap" style="align-items:flex-end;gap:10px;margin:14px 0">
      <label class="field fill" style="margin:0;max-width:280px">
        <span>Key name</span>
        <input v-model="newName" placeholder="e.g. Home Assistant" @keyup.enter="create" />
      </label>
      <label class="field" style="margin:0;max-width:170px">
        <span>Scope</span>
        <select v-model="newScope">
          <option value="full">Full (REST + MCP)</option>
          <option value="rest">REST only</option>
          <option value="mcp">MCP only</option>
          <option value="debug">Debug only (reads logs)</option>
        </select>
      </label>
      <label class="field" style="margin:0;max-width:170px">
        <span>Access</span>
        <select v-model="newAccess" :disabled="newScope === 'debug'">
          <option value="write">Read &amp; write</option>
          <option value="read">Read only</option>
        </select>
      </label>
      <label class="field" style="margin:0;max-width:170px">
        <span>Expires (optional)</span>
        <input v-model="newExpires" type="date" />
      </label>
      <button :disabled="creating" @click="create">{{ creating ? 'Creating…' : 'Create API key' }}</button>
    </div>

    <p v-if="newScope === 'debug'" class="muted" style="margin:0 0 12px">
      Logs can include sign-in email addresses and error details. Keep this key secret, like a
      password, and revoke it after use. A debug key reads only the logs, recent errors and timings
      of this add-on. It cannot use the API or the voice assistant tools. The key works only if you
      turn on <code>mcp_debug_tools</code> in the add-on configuration.
    </p>

    <div v-if="loading" class="skeleton" style="height:80px"></div>

    <div v-else-if="loadError" class="load-error">
      <span>Cannot load the API keys. {{ loadError }}</span>
      <button class="secondary sm" @click="load">Retry</button>
    </div>

    <table v-else-if="tokens.length">
      <thead>
        <tr><th>Name</th><th>Scope</th><th>Access</th><th>Key</th><th>Created</th><th>Last used</th><th>Expires</th><th></th></tr>
      </thead>
      <tbody>
        <tr v-for="t in tokens" :key="t.id">
          <td><strong>{{ t.name }}</strong></td>
          <td class="muted">{{ (t.scope || 'full').toUpperCase() }}</td>
          <td class="muted">{{ (t.access || 'write') === 'read' ? 'Read only' : 'Read & write' }}</td>
          <td class="muted"><code>{{ t.hint }}…</code></td>
          <td class="muted">{{ shortDate(t.createdAt) }}</td>
          <td class="muted">{{ t.lastUsedAt ? shortDate(t.lastUsedAt) : 'Never' }}</td>
          <td class="muted">{{ t.expiresAt ? 'Expires ' + shortDate(t.expiresAt) : 'Never' }}</td>
          <td style="text-align:right">
            <button class="danger secondary sm" @click="revoke(t)">Revoke</button>
          </td>
        </tr>
      </tbody>
    </table>

    <EmptyState v-else icon="🔑" title="No API keys yet"
                hint="Create a key above to connect a standalone HomeHoard to Home Assistant." />
  </div>
</template>

<style scoped>
.info-card { border-left: 4px solid var(--accent); background: var(--accent-soft); }
.info-card.warn { border-left-color: var(--danger); background: var(--danger-soft); }
.steps { margin: 8px 0 12px; padding-left: 20px; }
.steps li { margin-bottom: 4px; }
.code-row {
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  background: var(--surface-2); border: 1px solid var(--border);
  border-radius: var(--radius-sm); padding: 8px 10px; margin: 8px 0;
}
.code-row code { flex: 1; min-width: 0; overflow-x: auto; white-space: nowrap; font-size: 0.85rem; }
.reveal {
  border: 1px solid var(--accent); background: var(--accent-soft);
  border-radius: var(--radius-sm); padding: 12px 14px; margin-top: 6px;
}
.reveal .code-row { background: var(--surface); }
.tok { user-select: all; font-weight: 600; }
.load-error {
  display: flex; align-items: center; gap: 12px; flex-wrap: wrap;
  color: var(--danger); font-size: 0.88rem;
  background: var(--danger-soft); border: 1px solid var(--danger);
  border-radius: var(--radius-sm); padding: 10px 12px;
}
.load-error span { flex: 1; }
</style>
