<script setup>
// Ambient inventory assistant — a floating button on every page (on a phone, a button
// in the top bar of App.vue, which calls toggle), matching the
// Edibl / myMeal chat experience. Reuses HomeHoard's /chat backend (streaming
// optional) and shows suggestion chips + a proactive setup state.
import { ref, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { api, streamPost } from '../api'
import { useUI } from '../stores/ui'
import { hideMarker, finalizeReply } from '../utils/bugMarker'
import { useHidePassphrase } from '../composables/useHidePassphrase'
import VaultPassphraseModal from './VaultPassphraseModal.vue'

const ui = useUI()
const { asking, answer, ensurePassphrase } = useHidePassphrase()

const open = ref(false)
const msgs = ref([]) // { role, content, actions?, error? }
const input = ref('')
const busy = ref(false)
const sessionId = ref(null)
const body = ref(null)
const fab = ref(null)
const panel = ref(null)
const inputEl = ref(null)

// Provider status → badge + proactive setup state (via the login-gated
// /diagnostics, which reports the effective provider name — never a secret).
const aiStatus = ref({ enabled: true, provider: '', keyElsewhere: false })
const notConfigured = computed(() => aiStatus.value.enabled === false)
async function loadStatus() {
  try {
    const d = await api.get('/diagnostics')
    const p = (d.aiProvider || '').toLowerCase()
    aiStatus.value = { enabled: !!p && p !== 'none' && !d.aiKeyElsewhere, provider: p === 'none' ? '' : p, keyElsewhere: !!d.aiKeyElsewhere }
  } catch (e) { /* stay optimistic */ }
}

// Transport is controlled by the household setting (fetched below) — no per-widget
// toggle. Defaults to classic POST. See docs/chat-and-providers.md.
const householdDefault = ref(false)
const streaming = computed(() => householdDefault.value)

// Esc closes the panel. It is a non-modal side panel (the page stays usable),
// so no aria-modal / focus trap; and Esc is left to a real modal when one is open.
function onKeydown(e) {
  if (e.key === 'Escape' && open.value && !document.querySelector('[aria-modal="true"]')) open.value = false
}
onBeforeUnmount(() => document.removeEventListener('keydown', onKeydown))

onMounted(async () => {
  document.addEventListener('keydown', onKeydown)
  try { householdDefault.value = !!(await api.get('/settings/chat')).stream } catch (e) { /* default false */ }
  loadStatus()
})

const suggestions = [
  'Where is my drill?',
  'What is in the garage?',
  'Find my winter clothes',
  'Show my labels',
]

let opener = null // gets the focus back
function toggle() {
  if (!open.value) opener = document.activeElement
  open.value = !open.value
  if (open.value) { loadStatus(); scrollDown() }
}
// Focus the input on open; on close, hand focus back to the button that opened it, but only if it
// was inside the panel (a page-level Esc must not yank focus off a form).
// Pre-flush watch: the panel is still in the DOM when this runs on close.
watch(open, async (isOpen) => {
  if (isOpen) {
    await nextTick()
    const el = inputEl.value && !inputEl.value.disabled ? inputEl.value : panel.value
    el?.focus()
  } else if (panel.value?.contains(document.activeElement)) {
    (opener?.isConnected && opener !== document.body ? opener : fab.value)?.focus()
  }
})
defineExpose({ toggle })
function reset() { msgs.value = []; sessionId.value = null }

async function scrollDown() {
  await nextTick()
  if (body.value) body.value.scrollTop = body.value.scrollHeight
}

async function sendPost(message) {
  const r = await api.post('/chat', { message, sessionId: sessionId.value })
  sessionId.value = r.sessionId
  const { content, summary } = finalizeReply(r.reply)
  msgs.value.push({ role: 'assistant', content, actions: r.actions || [], bugReportSummary: summary })
}

async function sendStream(message) {
  msgs.value.push({ role: 'assistant', content: '', raw: '', actions: [] })
  const idx = msgs.value.length - 1 // mutate via the reactive proxy, not the raw object
  let errored = null
  try {
    await streamPost('/chat/stream', { message, sessionId: sessionId.value }, (ev) => {
      const a = msgs.value[idx]
      if (ev.type === 'delta') {
        a.raw += ev.text
        a.content = hideMarker(a.raw)   // hide the marker (incl. a mid-stream partial) as it streams
        scrollDown()
      } else if (ev.type === 'done') {
        sessionId.value = ev.sessionId
        a.raw = ev.reply || a.raw
        const { content, summary } = finalizeReply(a.raw)
        a.content = content
        a.actions = ev.actions || []
        a.bugReportSummary = summary
      } else if (ev.type === 'error') { errored = new Error(ev.error || 'An error occurred. Try again.') }
    })
  } catch (e) {
    if (!msgs.value[idx].content) msgs.value.splice(idx, 1)
    throw e
  }
  if (errored) {
    if (!msgs.value[idx].content) msgs.value.splice(idx, 1)
    throw errored
  }
}

// A merge the assistant PROPOSED arrives as a pending action: the model can't merge
// (HH-04), so the user's press here runs the same REST merge as the Duplicates view,
// and its undo payload backs the Undo button.
async function confirmMerge(a) {
  if (a.busy) return
  a.busy = true
  a.err = ''
  try {
    const r = await api.post(`/items/${a.confirm.keepId}/merge`, { sourceId: a.confirm.sourceId })
    a.undo = r.undo || null
    a.merged = true
    ui.dataChanged()
  } catch (e) {
    a.err = e.message || 'Cannot merge the items.'
  } finally {
    a.busy = false
  }
}

// A hide that stopped because the household has no vault passphrase: the user sets one
// here (the assistant cannot), and the hide then goes on.
async function confirmHide(a) {
  if (a.busy) return
  a.busy = true
  a.err = ''
  try {
    if (!await ensurePassphrase()) return
    await api.patch('/items/' + a.confirm.itemId, { hidden: true })
    a.done = true
    ui.dataChanged()
  } catch (e) {
    a.err = e.message || 'Cannot hide the item.'
  } finally {
    a.busy = false
  }
}

async function undoMerge(a) {
  if (a.busy || !a.undo) return
  a.busy = true
  a.err = ''
  try {
    await api.post('/items/undo-merge', a.undo)
    a.merged = false
    a.undone = true
    ui.dataChanged()
  } catch (e) {
    if (e.status === 404) { a.merged = false; a.undone = true } // already gone counts as undone
    else a.err = e.message || 'Cannot undo the merge.'
  } finally {
    a.busy = false
  }
}

async function send(text) {
  const message = (text ?? input.value).trim()
  if (!message || busy.value) return
  input.value = ''
  msgs.value.push({ role: 'user', content: message })
  busy.value = true
  await scrollDown()
  try {
    if (streaming.value) await sendStream(message)
    else await sendPost(message)
    if (notConfigured.value) aiStatus.value = { enabled: true, provider: aiStatus.value.provider }
  } catch (e) {
    if (String(e.message || '').toLowerCase().includes('provider')) {
      aiStatus.value = { enabled: false, provider: '' }
      if (msgs.value.length && msgs.value[msgs.value.length - 1].role === 'user') msgs.value.pop()
    } else {
      msgs.value.push({ role: 'assistant', error: true, content: e.message || 'An error occurred. Try again.' })
    }
  } finally {
    busy.value = false
    await scrollDown()
  }
}
</script>

<template>
  <div class="asst">
    <button ref="fab" class="fab" :class="{ open }" @click="toggle"
            :aria-label="open ? 'Close assistant' : 'Open assistant'">
      <span v-if="!open">💬</span><span v-else>✕</span>
    </button>

    <transition name="asst-panel">
      <section v-if="open" ref="panel" class="panel" role="dialog" aria-label="HomeHoard assistant" tabindex="-1">
        <header class="phead">
          <div style="display:flex;gap:8px;align-items:center">
            <strong>🔎 Assistant</strong>
            <span class="ai-tag" :class="aiStatus.enabled ? 'on' : 'off'">
              {{ aiStatus.enabled ? (aiStatus.provider || 'ready') : 'not set up' }}
            </span>
          </div>
          <div style="display:flex;gap:10px;align-items:center">
            <button v-if="msgs.length" class="linkish" @click="reset">New chat</button>
            <button class="ghost icon-btn phone-close" aria-label="Close" @click="toggle">✕</button>
          </div>
        </header>

        <div ref="body" class="pbody" role="log" aria-live="polite" aria-label="Conversation">
          <div v-if="!msgs.length" class="empty">
            <p v-if="aiStatus.keyElsewhere" class="muted">🔑 The API key is for another AI server, so HomeHoard does not
              send it to the server in use. The owner of the first household can enter the key for this server in
              <router-link to="/tools" @click="toggle">Tools → AI provider</router-link>.</p>
            <template v-else-if="notConfigured">
              <p class="muted">🔌 There is no AI provider. The owner of the first household can set one up in
                <router-link to="/tools" @click="toggle">Tools → AI provider</router-link>
                (for example Ollama, a local OpenAI-compatible model or Claude).</p>
            </template>
            <template v-else>
              <p class="muted">Ask where an item is or what is in a location. You can also ask for changes, for example to add a label.</p>
              <button v-for="s in suggestions" :key="s" class="chip" @click="send(s)">{{ s }}</button>
            </template>
          </div>

          <div v-for="(m, i) in msgs" :key="i" class="turn" :class="m.role">
            <!-- Busy while streaming: screen readers hold the deltas and read the final reply. -->
            <div class="bubble" :class="{ err: m.error }"
                 :aria-busy="busy && streaming && m.role === 'assistant' && i === msgs.length - 1 ? 'true' : null">
              <template v-if="m.content">{{ m.content }}</template>
              <span v-else-if="!m.error" class="muted">…</span>
            </div>
            <div v-if="m.actions && m.actions.length" class="actions">
              <template v-for="(a, j) in m.actions" :key="j">
                <span v-if="a.pending && a.confirm?.op === 'hide_item'" class="pending">
                  <span class="action">{{ a.done ? '✓ Hidden in the vault' : a.label }}</span>
                  <button v-if="!a.done" class="bug-btn hide-btn" :disabled="a.busy"
                          @click="confirmHide(a)">{{ a.busy ? 'Please wait…' : 'Hide' }}</button>
                  <span v-if="a.err" class="action-err" role="alert">{{ a.err }}</span>
                </span>
                <span v-else-if="a.pending && a.confirm" class="pending">
                  <span class="action">{{ a.merged ? '✓ Merged' : a.undone ? 'Merge undone' : (a.label || 'Merge these items') }}</span>
                  <button v-if="!a.merged && !a.undone" class="bug-btn merge-btn" :disabled="a.busy"
                          @click="confirmMerge(a)">{{ a.busy ? 'Merging…' : 'Merge' }}</button>
                  <button v-else-if="a.merged && a.undo" class="bug-btn undo-btn" :disabled="a.busy"
                          @click="undoMerge(a)">{{ a.busy ? 'Undoing…' : 'Undo' }}</button>
                  <span v-if="a.err" class="action-err" role="alert">{{ a.err }}</span>
                </span>
                <span v-else class="action">✓ {{ a.tool.replace(/_/g, ' ') }}</span>
              </template>
            </div>
            <div v-if="m.bugReportSummary" class="actions">
              <button class="bug-btn" @click="ui.openBugReport({ description: m.bugReportSummary })">
                🐞 Open bug report
              </button>
            </div>
          </div>

          <div v-if="busy && !streaming" class="muted thinking">Thinking…</div>
        </div>

        <div class="pfoot">
          <input ref="inputEl" v-model="input" class="pinput"
                 :placeholder="aiStatus.keyElsewhere ? 'Enter the AI key first' : notConfigured ? 'Set up an AI provider first' : 'Ask the assistant…'"
                 :disabled="busy || notConfigured" @keyup.enter="send()"
                 aria-label="Message the assistant" />
          <button class="send" :disabled="busy || notConfigured || !input.trim()" @click="send()">{{ busy ? 'Sending…' : 'Send' }}</button>
        </div>
      </section>
    </transition>
    <VaultPassphraseModal v-if="asking" mode="set" @close="answer(false)" @done="answer(true)" />
  </div>
</template>

<style scoped>
.fab {
  position: fixed; right: max(24px, env(safe-area-inset-right)); bottom: calc(24px + env(safe-area-inset-bottom));
  width: 56px; height: 56px; border-radius: 50%; border: none;
  background: var(--accent); color: var(--accent-fg);
  font-size: 1.4rem; cursor: pointer; box-shadow: var(--shadow-lg); z-index: 60;
}
.fab.open { background: var(--surface-2); color: var(--text); border: 1px solid var(--border); }

.panel {
  position: fixed; right: max(24px, env(safe-area-inset-right)); bottom: calc(92px + env(safe-area-inset-bottom));
  width: 360px; max-width: calc(100vw - 32px);
  height: 520px; max-height: calc(100vh - 128px);
  display: flex; flex-direction: column;
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius); box-shadow: var(--shadow-lg); z-index: 60; overflow: hidden;
}
.phead {
  display: flex; align-items: center; justify-content: space-between;
  padding: 12px 16px; border-bottom: 1px solid var(--border);
}
.linkish { background: none; border: none; color: var(--accent); cursor: pointer; font-size: 0.8rem; }
.ai-tag { font-size: 0.66rem; padding: 1px 7px; border-radius: 999px; border: 1px solid var(--border); white-space: nowrap; }
.ai-tag.on { background: var(--accent-soft); color: var(--accent); border-color: transparent; }
.ai-tag.off { background: var(--danger-soft); color: var(--danger-text); border-color: transparent; }

.pbody { flex: 1; overflow-y: auto; padding: 16px; }
.empty { display: flex; flex-direction: column; gap: 8px; align-items: flex-start; }
.chip {
  border: 1px solid var(--border); background: var(--surface-2); color: var(--text);
  border-radius: 999px; padding: 7px 13px; font-size: 0.82rem; cursor: pointer; text-align: left;
}
.chip:hover { border-color: var(--accent); }

.turn { margin-bottom: 14px; }
.turn.user { text-align: right; }
.bubble {
  display: inline-block; padding: 9px 13px; border-radius: 14px; max-width: 85%;
  text-align: left; white-space: pre-wrap; font-size: 0.88rem; background: var(--surface-2);
}
.turn.user .bubble { background: var(--accent-soft); color: var(--accent); }
.bubble.err { background: var(--danger-soft); color: var(--danger-text); }

.actions { margin-top: 6px; display: flex; flex-wrap: wrap; gap: 6px; }
.bug-btn { font-size: .8rem; padding: 5px 10px; border-radius: 8px; cursor: pointer;
  border: 1px solid var(--border); background: var(--surface-2, transparent); color: var(--text); font-weight: 600; }
.bug-btn:hover { border-color: var(--accent); }
.action {
  display: inline-flex; align-items: center; gap: 6px; font-size: 0.74rem;
  background: var(--surface-2); color: var(--text); border: 1px solid var(--border);
  border-radius: 999px; padding: 2px 9px;
}
.pending { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.action-err { font-size: 0.74rem; color: var(--danger-text); }
.thinking { font-size: 0.85rem; }

.pfoot { display: flex; gap: 8px; padding: 12px; border-top: 1px solid var(--border); }
.pinput {
  flex: 1; border: 1px solid var(--border); border-radius: var(--radius-sm);
  padding: 9px 12px; background: var(--surface); color: var(--text); font-size: 0.88rem;
}
.send {
  border: none; background: var(--accent); color: var(--accent-fg);
  border-radius: var(--radius-sm); padding: 0 16px; cursor: pointer;
}
.send:disabled { opacity: 0.5; cursor: default; }

.asst-panel-enter-active, .asst-panel-leave-active { transition: opacity 0.16s ease, transform 0.16s ease; }
.asst-panel-enter-from, .asst-panel-leave-to { opacity: 0; transform: translateY(8px); }
@media (prefers-reduced-motion: reduce) {
  .asst-panel-enter-active, .asst-panel-leave-active { transition: none; }
}

/* On phones the panel docks as a full-height sheet, over the button that closes it. */
.phone-close { display: none; }
@media (max-width: 720px) {
  .fab { display: none; }
  .phone-close { display: inline-flex; }
  .panel { bottom: calc(24px + env(safe-area-inset-bottom)); max-height: calc(100dvh - 100px); }
}
@media (max-width: 560px) {
  .panel {
    right: 0; left: 0; bottom: 0; top: 0;
    width: 100%; max-width: none; height: 100%; max-height: none;
    border: 0; border-radius: 0; z-index: 80;
  }
}
</style>
