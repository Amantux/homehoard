// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'

// Contract under test (docs/chat-and-providers.md): status on mount, streamed
// deltas then the authoritative `done` reply, and a provider failure mid-chat
// flips back to the setup state and pops the orphaned user message.
let diagnostics
let streamEvents
let streamError

vi.mock('../api', () => {
  class ApiError extends Error {
    constructor(message, status) { super(message); this.status = status }
  }
  return {
    ApiError,
    api: {
      get: vi.fn(async (url) => {
        if (url === '/settings/chat') return { stream: true }
        if (url === '/diagnostics') return diagnostics
        return {}
      }),
      post: vi.fn(),
      patch: vi.fn(),
    },
    streamPost: vi.fn(async (path, body, onEvent) => {
      for (const ev of streamEvents) onEvent(ev)
      if (streamError) throw streamError
    }),
  }
})

import ChatAssistant from './ChatAssistant.vue'
import { ApiError, api, streamPost } from '../api'

async function mountOpen() {
  const w = mount(ChatAssistant, {
    global: { stubs: { 'router-link': { template: '<a><slot /></a>' }, transition: false } },
    attachTo: document.body,
  })
  await flushPromises()
  await w.find('.fab').trigger('click')
  await flushPromises()
  return w
}

async function say(w, text) {
  await w.find('.pinput').setValue(text)
  await w.find('.send').trigger('click')
  await flushPromises()
}

describe('ChatAssistant', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    document.body.innerHTML = ''
    diagnostics = { aiProvider: 'ollama' }
    streamEvents = []
    streamError = null
    vi.clearAllMocks()
  })

  it('shows the setup state, not the input, when no provider is configured', async () => {
    diagnostics = { aiProvider: 'none' }
    const w = await mountOpen()
    expect(w.text()).toContain('There is no AI provider')
    expect(w.find('.ai-tag').text()).toBe('not set up')
    expect(w.find('.pinput').element.disabled).toBe(true)
    expect(w.find('.send').element.disabled).toBe(true)
    expect(w.findAll('.chip')).toHaveLength(0)
    w.unmount()
  })

  it('says when the key is for another server, not that nothing is set up', async () => {
    diagnostics = { aiProvider: 'openai', aiKeyElsewhere: true }
    const w = await mountOpen()
    expect(w.text()).toContain('The API key is for another AI server')
    expect(w.text()).not.toContain('There is no AI provider')
    expect(w.find('.pinput').element.disabled).toBe(true)
    w.unmount()
  })

  it('shows the input and suggestions when a provider is configured', async () => {
    const w = await mountOpen()
    expect(w.find('.ai-tag').text()).toBe('ollama')
    expect(w.find('.pinput').element.disabled).toBe(false)
    expect(w.findAll('.chip').length).toBeGreaterThan(0)
    w.unmount()
  })

  it('streams deltas, then the done event supplies the authoritative reply', async () => {
    streamEvents = [
      { type: 'delta', text: 'Your drill ' },
      { type: 'delta', text: 'is in the gar' },
      { type: 'done', sessionId: 's1', reply: 'Your drill is in the garage.', actions: [] },
    ]
    const w = await mountOpen()
    await say(w, 'Where is my drill?')
    const bubbles = w.findAll('.bubble').map((b) => b.text())
    expect(bubbles).toEqual(['Where is my drill?', 'Your drill is in the garage.'])
    expect(streamPost).toHaveBeenCalledWith(
      '/chat/stream', { message: 'Where is my drill?', sessionId: null }, expect.any(Function))
    w.unmount()
  })

  it('concatenates deltas when no done event rewrites them', async () => {
    streamEvents = [{ type: 'delta', text: 'Hel' }, { type: 'delta', text: 'lo' }]
    const w = await mountOpen()
    await say(w, 'hi')
    expect(w.findAll('.bubble').map((b) => b.text())).toEqual(['hi', 'Hello'])
    w.unmount()
  })

  it('a provider error mid-stream pops the user turn and flips to the setup state', async () => {
    streamEvents = [{ type: 'error', error: 'AI provider unreachable' }]
    const w = await mountOpen()
    await say(w, 'Where is my drill?')
    expect(w.findAll('.turn')).toHaveLength(0)
    expect(w.find('.ai-tag').text()).toBe('not set up')
    expect(w.text()).toContain('There is no AI provider')
    w.unmount()
  })

  it('a non-provider stream error keeps the user turn and shows the error bubble', async () => {
    streamEvents = [{ type: 'error', error: 'Boom' }]
    const w = await mountOpen()
    await say(w, 'hello')
    const bubbles = w.findAll('.bubble')
    expect(bubbles.map((b) => b.text())).toEqual(['hello', 'Boom'])
    expect(bubbles[1].classes()).toContain('err')
    w.unmount()
  })

  it('a failed AI call keeps the turn, shows the reference and leaves the input usable', async () => {
    streamEvents = [{ type: 'error', error: 'The AI service returned an error (ref abc).' }]
    const w = await mountOpen()
    await say(w, 'hello')
    expect(w.findAll('.bubble').map((b) => b.text())).toEqual(
      ['hello', 'The AI service returned an error (ref abc).'])
    expect(w.find('.ai-tag').text()).toBe('ollama')
    expect(w.find('.pinput').element.disabled).toBe(false)
    w.unmount()
  })

  it('a 401 from the stream shows the inline error (session-expiry is the api layer hook)', async () => {
    // The 401 hook (setUnauthorizedHook) fires inside api.js, which is mocked here;
    // the component itself has no sessionExpired path, so it renders the message.
    streamError = new ApiError('Sign in again.', 401)
    const w = await mountOpen()
    await say(w, 'hello')
    const bubbles = w.findAll('.bubble')
    expect(bubbles.map((b) => b.text())).toEqual(['hello', 'Sign in again.'])
    expect(bubbles[1].classes()).toContain('err')
    w.unmount()
  })
  describe('a merge the assistant proposed (HH-04)', () => {
    const pending = {
      tool: 'merge_duplicate_items', pending: true, label: 'Merge “AA cells” into “AA batteries”',
      confirm: { op: 'merge_items', keepId: 'k1', sourceId: 's1' },
    }
    const undo = { keepId: 'k1', source: { name: 'AA cells' }, moved: {} }

    it('merges only when the user presses Merge, via REST, then offers Undo', async () => {
      streamEvents = [{ type: 'done', sessionId: 's', reply: 'Want me to merge?', actions: [{ ...pending, confirm: { ...pending.confirm } }] }]
      api.post.mockResolvedValueOnce({ id: 'k1', undo })
      const w = await mountOpen()
      await say(w, 'merge my batteries')
      expect(api.post).not.toHaveBeenCalled()
      expect(w.text()).toContain('Merge “AA cells” into “AA batteries”')
      await w.find('.merge-btn').trigger('click')
      await flushPromises()
      expect(api.post).toHaveBeenCalledWith('/items/k1/merge', { sourceId: 's1' })
      expect(w.text()).toContain('✓ Merged')

      api.post.mockResolvedValueOnce({})
      await w.find('.undo-btn').trigger('click')
      await flushPromises()
      expect(api.post).toHaveBeenLastCalledWith('/items/undo-merge', undo)
      expect(w.text()).toContain('Merge undone')
      expect(w.find('.merge-btn').exists()).toBe(false)
      w.unmount()
    })

    it('a failed merge keeps the button and shows why', async () => {
      streamEvents = [{ type: 'done', sessionId: 's', reply: 'Merge?', actions: [{ ...pending, confirm: { ...pending.confirm } }] }]
      api.post.mockRejectedValueOnce(new ApiError('Not found', 404))
      const w = await mountOpen()
      await say(w, 'merge')
      await w.find('.merge-btn').trigger('click')
      await flushPromises()
      expect(w.find('.action-err').text()).toBe('Not found')
      expect(w.find('.merge-btn').exists()).toBe(true)
      w.unmount()
    })
  })

  it('sets the first vault passphrase as a step of a hide that the assistant proposed', async () => {
    let configured = false
    api.get.mockImplementation(async (url) => (url === '/settings/chat' ? { stream: true }
      : url === '/diagnostics' ? diagnostics : url === '/vault/status' ? { configured }
        : url === '/me' ? { isOwner: true } : {}))
    api.post.mockImplementation(async () => { configured = true; return {} })
    streamEvents = [{ type: 'done', sessionId: 's1', reply: 'There is no vault passphrase.', actions: [
      { tool: 'hide_item', pending: true, label: 'Hide “Laptop” in the vault', confirm: { op: 'hide_item', itemId: 'i1' } },
      { tool: 'hide_item', pending: true, label: 'Hide “Ring” in the vault', confirm: { op: 'hide_item', itemId: 'i2' } }] }]
    const w = await mountOpen()
    await say(w, 'Hide my laptop')
    for (const b of w.findAll('.hide-btn')) b.trigger('click') // both, before the first answer
    await flushPromises()
    expect(api.patch).not.toHaveBeenCalled()
    const fields = w.findAll('[aria-modal="true"] input[type="password"]')
    expect(fields).toHaveLength(2)
    for (const f of fields) await f.setValue('open sesame')
    await w.find('[aria-modal="true"] form').trigger('submit')
    await flushPromises()
    expect(api.patch).toHaveBeenCalledWith('/items/i1', { hidden: true })
    expect(api.patch).toHaveBeenCalledWith('/items/i2', { hidden: true })
    expect(w.text()).toContain('✓ Hidden in the vault')
    w.unmount()
  })
})

it('opens from the button in the top bar of a phone, and gives the focus back to it', async () => {
  setActivePinia(createPinia())
  document.body.innerHTML = '<button id="top">chat</button>'
  const w = mount(ChatAssistant, { global: { stubs: { 'router-link': true, transition: false } }, attachTo: document.body })
  await flushPromises()
  const top = document.getElementById('top')
  top.focus()
  w.vm.toggle()
  await flushPromises()
  expect(w.find('.panel').exists()).toBe(true)
  await w.find('.phone-close').trigger('click')
  await flushPromises()
  expect(document.activeElement).toBe(top)
  w.unmount()
})
