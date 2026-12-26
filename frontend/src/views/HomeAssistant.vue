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
    if (revealed.value?.id === t.id) revealed.value = null // a dead key: nothing to copy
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

// The MCP server listens on 7766 regardless of how the app itself is reached. The
// add-on does not publish that port, so only its internal hostname works, and that is
// not in this page's address: the add-on tab shows a placeholder to replace.
const setup = ref(isIngress() ? 'addon' : 'standalone')
const TABS = [{ id: 'addon', label: 'Add-on' }, { id: 'standalone', label: 'Standalone' }]
const mcpUrl = computed(() => {
  if (setup.value === 'addon') return 'http://ADD-ON-HOSTNAME:7766/sse'
  const proto = window.location.protocol === 'https:' ? 'https' : 'http'
  const host = window.location.hostname || 'your-homehoard-host'
  return `${proto}://${host}:7766/sse`
})
function moveTab(e) {
  setup.value = setup.value === 'addon' ? 'standalone' : 'addon'
  e.currentTarget.parentElement.querySelector(`#ha-tab-${setup.value}`)?.focus()
}
</script>

<template>
  <div class="page-head">
    <h1>🔌 Home Assistant</h1>
  </div>
  <div v-if="openExposure" class="card info-card warn" role="alert" style="margin-bottom:16px">
    <strong>Sign-in is off.</strong> Anyone who can open this address can see and change everything.
    Turn sign-in on, or close this port.
    <details>
      <summary>How to do this</summary>
      <ul class="steps">
        <li>Home Assistant add-on: in the add-on configuration, clear the port under
          <strong>Network</strong>. HomeHoard then opens only from the Home Assistant sidebar. To keep the
          port and turn sign-in on, turn <code>disable_auth</code> off.</li>
        <li>Standalone: set <code>HBOX_DISABLE_AUTH=false</code>.</li>
        <li>Then restart HomeHoard.</li>
      </ul>
    </details>
  </div>

  <div class="tabs" role="tablist" aria-label="How you run HomeHoard">
    <button v-for="t in TABS" :id="'ha-tab-' + t.id" :key="t.id" role="tab" class="tab"
            :class="setup === t.id && 'active'" :aria-selected="setup === t.id" aria-controls="ha-setup"
            :tabindex="setup === t.id ? 0 : -1" @click="setup = t.id"
            @keydown.left.prevent="moveTab" @keydown.right.prevent="moveTab">{{ t.label }}</button>
  </div>

  <div id="ha-setup" role="tabpanel" :aria-labelledby="'ha-tab-' + setup" class="card" style="margin-bottom:16px">
    <h2>MCP server address</h2>
    <div class="code-row">
      <code>{{ mcpUrl }}</code>
      <button class="secondary sm" @click="copy(mcpUrl)">Copy</button>
    </div>
    <p class="muted" style="margin-top:0">Use this address for voice and AI chat, for example <em>“Where is my drill?”</em></p>

    <ol v-if="setup === 'addon'" class="steps">
      <li>Open <strong>Settings → Devices &amp; Services</strong> in Home Assistant. Home Assistant finds HomeHoard
        itself. You do not need an API key.</li>
      <li>Home Assistant 2026.11 or later also finds the MCP server. Confirm <strong>Model Context Protocol</strong>.</li>
      <li>If it is not there, select <strong>Add Integration → Model Context Protocol</strong> and enter the
        address above. Replace <code>ADD-ON-HOSTNAME</code> with the hostname on the add-on’s info page.</li>
    </ol>
    <ol v-else class="steps">
      <li>Run <code>mcp_server.py</code> (port 7766).</li>
      <li>If sign-in is on, create an API key below and set <code>HBOX_MCP_API_TOKEN</code> to it.</li>
      <li>In Home Assistant, select <strong>Settings → Devices &amp; Services → Add Integration → Model Context
        Protocol</strong> and enter the address above.</li>
    </ol>
    <details>
      <summary>More about this connection</summary>
      <p class="muted">For voice and chat, use an Assist pipeline that has an LLM. You do not need to install voice
        sentences. The HomeHoard integration also gives Home Assistant inventory sensors, and a calendar of
        warranties and maintenance.</p>
      <p v-if="setup === 'addon'" class="muted">Home Assistant does not offer the MCP server while MCP needs an API
        key, because its MCP client has no field for a key.</p>
    </details>
  </div>

  <!-- Owner-only: is the MCP sidecar serving, and if not, why and the fix -->
  <McpStatusCard v-if="isOwner" />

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

    <div v-else-if="tokens.length" class="table-scroll" role="region" aria-label="API keys" tabindex="0">
    <table>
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
    </div>

    <EmptyState v-else icon="🔑" title="No API keys yet"
                hint="Create a key above to connect a standalone HomeHoard to Home Assistant." />
  </div>
</template>

<style scoped>
.info-card { border-left: 4px solid var(--accent); background: var(--accent-soft); }
.info-card.warn { border-left-color: var(--danger); background: var(--danger-soft); }
.steps { margin: 8px 0 12px; padding-left: 20px; }
.steps li { margin-bottom: 4px; overflow-wrap: anywhere; }
summary { cursor: pointer; padding: 11px 0; color: var(--accent); }
.tabs button { min-height: 44px; }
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
  color: var(--danger-text); font-size: 0.88rem;
  background: var(--danger-soft); border: 1px solid var(--danger);
  border-radius: var(--radius-sm); padding: 10px 12px;
}
.load-error span { flex: 1; }
</style>
