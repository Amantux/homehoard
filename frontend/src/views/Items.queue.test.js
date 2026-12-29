// @vitest-environment happy-dom
// The shopping-list toggle on the Items page — grid card and table row. The
// same idempotent POST/DELETE the backend's queue endpoints answer; the
// server's answer lands on the row itself, so a queued item shows as queued
// without waiting for anything else to move.
//
// The button renders as glyph span + .queue-label span (the space between them
// is CSS, and phone cards keep the glyph alone), so the assertions check the
// two parts, not one merged string.

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

let items
vi.mock('../api', () => ({
  apiUrl: (p) => p,
  api: {
    get: vi.fn(async (url) => {
      if (url.startsWith('/items?')) return { items, total: items.length }
      if (url === '/vault/status') return { configured: false, locked: false, hiddenCount: 0 }
      return []
    }),
    post: vi.fn(async () => ({ queued: true, itemId: 'a' })),
    del: vi.fn(async () => ({ queued: false, itemId: 'a' })),
  },
}))
const { api } = await import('../api')
const { useUI } = await import('../stores/ui')
const Items = (await import('./Items.vue')).default

const apiError = (status, message) => Object.assign(new Error(message), { status })
const row = (over) => ({
  id: 'a', name: 'Milk', quantity: 2, labels: [], archived: false, expiresOn: null, ...over,
})

describe('Items shopping-list queue toggle', () => {
  let wrapper, ui

  beforeEach(() => {
    vi.useFakeTimers()
    vi.clearAllMocks()
    localStorage.clear()
    items = [row()]
  })
  afterEach(() => {
    wrapper?.unmount()
    vi.useRealTimers()
  })

  async function open(path = '/items?view=table') {
    const pinia = createPinia()
    setActivePinia(pinia)
    ui = useUI()
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/:rest(.*)*', component: { render: () => null } }],
    })
    router.push(path)
    await router.isReady()
    wrapper = mount(Items, { global: { plugins: [pinia, router] }, attachTo: document.body })
    await flushPromises()
  }

  const toggle = () => wrapper.find('button[aria-label$="shopping list"]')
  const settle = async () => {
    vi.advanceTimersByTime(300)
    await flushPromises()
  }
  // The three states of the toggle, as the row shows them.
  const expectState = (state) => {
    if (state === 'pending') {
      expect(toggle().text()).toBe('…')
      return
    }
    const queued = state === 'queued'
    expect(toggle().find('.queue-label').text()).toBe(queued ? 'Queued' : 'Queue')
    expect(toggle().text()).toContain(queued ? '🛒' : '＋')
  }

  it('queueing from the table row POSTs, marks the row, and offers Undo', async () => {
    await open()
    expectState('queue')
    await toggle().trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/items/a/shopping-list', {})
    expectState('queued')
    expect(toggle().attributes('aria-label')).toBe('Remove Milk from the shopping list')
    const toast = ui.toasts.at(-1)
    expect(toast.message).toBe('"Milk" is on your shopping list')
    expect(toast.action.label).toBe('Undo')
  })

  it('the grid card carries the same toggle', async () => {
    await open('/items')
    expect(toggle().exists()).toBe(true)
    expectState('queue')
    await toggle().trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/items/a/shopping-list', {})
    expectState('queued')
  })

  it('removing a queued item DELETEs and clears the mark', async () => {
    items = [row({ queued: true })]
    await open()
    expectState('queued')
    await toggle().trigger('click')
    await flushPromises()
    expect(api.del).toHaveBeenCalledWith('/items/a/shopping-list')
    expectState('queue')
    expect(ui.toasts.at(-1).message).toBe('"Milk" is off your shopping list')
  })

  it('an archived item renders but never rides the queue', async () => {
    items = [row({ archived: true })]
    await open()
    expect(wrapper.text()).toContain('Milk')
    expect(toggle().exists()).toBe(false)
  })

  it('a second tap while the write is pending does not fire a second write', async () => {
    let release
    api.post.mockImplementation(() => new Promise((r) => { release = r }))
    await open()
    await toggle().trigger('click')
    await flushPromises()
    expectState('pending')
    expect(toggle().element.disabled).toBe(true)
    await toggle().trigger('click') // disabled, and the composable guards anyway
    release({ queued: true, itemId: 'a' })
    await settle()
    expect(api.post).toHaveBeenCalledTimes(1)
    expectState('queued')
  })

  it('a 404 names the item and leaves the row unqueued', async () => {
    api.post.mockRejectedValue(apiError(404, 'not found'))
    await open()
    await toggle().trigger('click')
    await flushPromises()
    const toast = ui.toasts.at(-1)
    expect(toast.type).toBe('error')
    expect(toast.message).toBe('"Milk" is no longer available.')
    expectState('queue')
  })
})