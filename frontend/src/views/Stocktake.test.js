// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

// The camera can't run under happy-dom: the zxing mock makes the scanner fail
// cleanly into its error state, which is exactly what the manual path must
// survive.
vi.mock('@zxing/browser', () => ({
  BrowserMultiFormatReader: class {
    async decodeFromConstraints() { throw new Error('no camera in tests') }
  },
}))
vi.mock('../api', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
}))

const { api } = await import('../api')
const { useUI } = await import('../stores/ui')
const Stocktake = (await import('./Stocktake.vue')).default

const apiError = (status, message) => Object.assign(new Error(message), { status })

const SCOPE = { kind: 'bin', id: 'b1', name: 'Garage' }
const progress = (over = {}) => ({
  id: 's1',
  status: 'open',
  scope: SCOPE,
  startedAt: '2026-12-09T10:00:00+00:00',
  finishedAt: null,
  counts: { expected: 2, found: 1, missing: 0, notScanned: 1 },
  items: [
    { id: 'i1', name: 'AA batteries', recorded: 8, outcome: 'found', countedQuantity: 8 },
    { id: 'i2', name: 'Cups', recorded: 3, outcome: null, countedQuantity: null },
  ],
  discrepancies: [],
  ...over,
})

describe('Stocktake view', () => {
  let wrapper, ui, router, state

  // What the real api does on a successful write, and what App.vue wires to
  // dataChanged — tests trigger it explicitly where refresh behaviour matters.
  const settle = async () => { ui.dataChanged(); await flushPromises() }

  beforeEach(async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.resetAllMocks()
    const pinia = createPinia()
    setActivePinia(pinia)
    ui = useUI()
    state = {
      sessions: [],            // GET /stocktakes
      progress: progress(),    // GET /stocktakes/s1
      bins: [{ id: 'b1', name: 'Garage' }],
      locations: [],
      tags: {},                // item id -> qr tags
      posts: [],
      postImpl: null,          // (url, body) => result, per test
    }
    api.get.mockImplementation(async (url) => {
      if (url === '/stocktakes') return { sessions: state.sessions }
      if (url === '/stocktakes/s1') return state.progress
      if (url === '/bins') return state.bins
      if (url === '/locations') return state.locations
      if (url.startsWith('/qr-tags')) {
        const m = url.match(/targetId=([^&]+)/)
        return state.tags[decodeURIComponent(m[1])] || []
      }
      if (url.startsWith('/items/')) {
        const id = decodeURIComponent(url.split('/').pop())
        return id === 'i1' ? { id: 'i1', barcode: 'BC-I1' } : { id: 'i2', barcode: null }
      }
      throw apiError(404, 'Not found')
    })
    api.post.mockImplementation(async (url, body) => {
      state.posts.push({ url, body })
      return state.postImpl ? state.postImpl(url, body) : state.progress
    })
    router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/stocktake', component: Stocktake },
        { path: '/:rest(.*)*', component: { render: () => null } },
      ],
    })
    router.push('/stocktake')
    await router.isReady()
  })
  afterEach(() => {
    wrapper?.unmount()
    ui.toasts.slice().forEach((t) => ui.dismiss(t.id))
    vi.useRealTimers()
  })

  const mountView = async () => {
    wrapper = mount(Stocktake, { global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
  }
  const button = (name) => wrapper.findAll('button').find((b) => b.text() === name)
  const rowButton = (item, action) =>
    wrapper.find(`button[aria-label^="${action}: ${item}"]`)
  const entries = () => state.posts.filter((p) => p.url === '/stocktakes/s1/entries')

  it('resumes the open session on mount', async () => {
    state.sessions = [{ id: 's1', status: 'open', scope: SCOPE }]
    await mountView()
    expect(api.get).toHaveBeenCalledWith('/stocktakes/s1')
    expect(wrapper.text()).toContain('Garage')
    expect(wrapper.text()).toContain('Open')
    expect(wrapper.text()).toContain('AA batteries')
    expect(wrapper.text()).toContain('Cups')
    expect(wrapper.text()).toContain('Expected')
    // The camera failed under happy-dom — the manual path must still work.
    expect(wrapper.find('input[aria-label="Code"]').exists()).toBe(true)
  })

  it('offers the scope picker when nothing is open, and starts the picked bin', async () => {
    await mountView()
    expect(wrapper.text()).toContain('Start a stocktake')
    expect(api.get).toHaveBeenCalledWith('/bins')
    const sel = wrapper.find('select')
    expect(sel.findAll('option').map((o) => o.text()).join(' ')).toContain('Garage')
    await sel.setValue('bin:b1')
    await button('Start stocktake').trigger('click')
    await flushPromises()
    expect(state.posts).toEqual([{ url: '/stocktakes', body: { binId: 'b1' } }])
    expect(wrapper.text()).toContain('Open')
    expect(wrapper.text()).toContain('Cups')
  })

  it('does not resume a finished session on a fresh mount', async () => {
    state.sessions = [{ id: 's1', status: 'cancelled', scope: SCOPE }]
    await mountView()
    expect(api.get).not.toHaveBeenCalledWith('/stocktakes/s1')
    expect(wrapper.text()).toContain('Start a stocktake')
  })

  it('records a manual code as found, prompts for the count, and surfaces backend errors', async () => {
    state.sessions = [{ id: 's1', status: 'open', scope: SCOPE }]
    await mountView()
    const input = wrapper.find('input[aria-label="Code"]')
    const cupsFound = progress({
      counts: { expected: 2, found: 2, missing: 0, notScanned: 0 },
      items: [
        { id: 'i1', name: 'AA batteries', recorded: 8, outcome: 'found', countedQuantity: 8 },
        { id: 'i2', name: 'Cups', recorded: 3, outcome: 'found', countedQuantity: null },
      ],
    })
    state.postImpl = async (url) => (url.endsWith('/entries') ? cupsFound : state.progress)
    await input.setValue('CUP-1')
    await button('Record').trigger('click')
    await flushPromises()
    // The raw scan text is forwarded; the backend resolves and validates it.
    expect(entries()).toEqual([{ url: '/stocktakes/s1/entries', body: { code: 'CUP-1', outcome: 'found' } }])
    expect(wrapper.find('.fb').text()).toContain('Found: Cups')
    expect(wrapper.find('.fb').classes()).toContain('ok')
    // The optional count prompt is there, keyboard-operable.
    const qty = wrapper.find('input[type="number"]')
    expect(qty.exists()).toBe(true)

    // A backend validation error surfaces as text, not a silent drop.
    state.postImpl = async () => { throw apiError(400, 'invalid barcode') }
    await input.setValue('NOPE')
    await button('Record').trigger('click')
    await flushPromises()
    expect(entries()[1].body).toEqual({ code: 'NOPE', outcome: 'found' })
    expect(wrapper.find('.fb').text()).toContain('invalid barcode')
    expect(wrapper.find('.fb').classes()).toContain('bad')
    // The failed scan replaced the prompt's subject — no stale count input.
    expect(wrapper.find('input[type="number"]').exists()).toBe(false)
  })

  it('saves the optional counted quantity for the scan that just landed', async () => {
    state.sessions = [{ id: 's1', status: 'open', scope: SCOPE }]
    await mountView()
    const cupsFound = progress({
      counts: { expected: 2, found: 2, missing: 0, notScanned: 0 },
      items: [
        { id: 'i1', name: 'AA batteries', recorded: 8, outcome: 'found', countedQuantity: 8 },
        { id: 'i2', name: 'Cups', recorded: 3, outcome: 'found', countedQuantity: null },
      ],
    })
    state.postImpl = async (url) => {
      if (!url.endsWith('/entries')) return state.progress
      return entries().length === 1 ? cupsFound : progress({ ...cupsFound, items: cupsFound.items.map((i) => (i.id === 'i2' ? { ...i, countedQuantity: 2.5 } : i)) })
    }
    await wrapper.find('input[aria-label="Code"]').setValue('CUP-1')
    await button('Record').trigger('click')
    await flushPromises()
    await wrapper.find('input[type="number"]').setValue('2.5')
    await button('Save count').trigger('click')
    await flushPromises()
    expect(entries()[1]).toEqual({
      url: '/stocktakes/s1/entries',
      body: { code: 'CUP-1', outcome: 'found', countedQuantity: 2.5 },
    })
    expect(wrapper.find('.fb').text()).toContain('Count saved for Cups')
    // A live refresh must not clobber the session the write just produced.
    await settle()
    expect(wrapper.text()).toContain('Open')
    expect(wrapper.text()).toContain('Cups')
  })

  it('marks a checklist item missing via the item QR tag code', async () => {
    state.sessions = [{ id: 's1', status: 'open', scope: SCOPE }]
    state.tags = { i2: [{ code: 'TAG-I2', token: 'TOK' }] }
    await mountView()
    await rowButton('Cups', 'Mark missing').trigger('click')
    await flushPromises()
    expect(entries()).toEqual([{ url: '/stocktakes/s1/entries', body: { code: 'TAG-I2', outcome: 'missing' } }])
    expect(ui.toasts.some((t) => /Marked .*Cups.* missing/.test(t.message))).toBe(true)
  })

  it('marks a found item missing through its product barcode when it has no QR tag', async () => {
    state.sessions = [{ id: 's1', status: 'open', scope: SCOPE }]
    // i1 (found) has no tags; its detail carries a barcode.
    await mountView()
    await rowButton('AA batteries', 'Mark missing').trigger('click')
    await flushPromises()
    expect(entries()).toEqual([{ url: '/stocktakes/s1/entries', body: { code: 'BC-I1', outcome: 'missing' } }])
  })

  it('says so when an item has no scannable code instead of posting', async () => {
    state.sessions = [{ id: 's1', status: 'open', scope: SCOPE }]
    // i2: no tags, barcode null.
    await mountView()
    await rowButton('Cups', 'Mark missing').trigger('click')
    await flushPromises()
    expect(state.posts).toHaveLength(0)
    expect(ui.toasts.some((t) => t.type === 'error' && /no scannable code/.test(t.message))).toBe(true)
  })

  it('gates Apply behind the confirm dialog and shows the applied session read-only', async () => {
    state.sessions = [{ id: 's1', status: 'open', scope: SCOPE }]
    const applied = progress({ status: 'applied', finishedAt: '2026-12-09T11:00:00+00:00' })
    state.postImpl = async (url) => {
      if (url === '/stocktakes/s1/apply') {
        // The server no longer has an open session; the applied one is final.
        state.sessions = []
        state.progress = applied
        return applied
      }
      return state.progress
    }
    await mountView()

    await button('Apply corrections').trigger('click')
    await flushPromises()
    // The dialog is pending; nothing was posted yet.
    expect(ui.confirmRequest).toBeTruthy()
    expect(state.posts.filter((p) => p.url.endsWith('/apply'))).toHaveLength(0)
    ui.resolveConfirm(false)
    await flushPromises()
    expect(state.posts.filter((p) => p.url.endsWith('/apply'))).toHaveLength(0)
    expect(wrapper.text()).toContain('Apply corrections')

    await button('Apply corrections').trigger('click')
    await flushPromises()
    ui.resolveConfirm(true)
    await flushPromises()
    expect(state.posts.filter((p) => p.url.endsWith('/apply'))).toHaveLength(1)
    expect(wrapper.text()).toContain('Applied')
    expect(wrapper.text()).toContain('read-only')
    // Read-only: no scanner, no checklist actions.
    expect(wrapper.find('input[aria-label="Code"]').exists()).toBe(false)
    expect(wrapper.find('button[aria-label^="Mark missing"]').exists()).toBe(false)
    // A later live refresh must keep the applied session on screen.
    await settle()
    expect(wrapper.text()).toContain('Applied')
    expect(wrapper.text()).not.toContain('Start a stocktake')
  })

  it('cancels via the confirm-gated path without writing quantities', async () => {
    state.sessions = [{ id: 's1', status: 'open', scope: SCOPE }]
    const cancelled = progress({ status: 'cancelled', finishedAt: '2026-12-09T11:00:00+00:00' })
    state.postImpl = async (url) => {
      if (url === '/stocktakes/s1/cancel') {
        state.sessions = []
        state.progress = cancelled
        return cancelled
      }
      return state.progress
    }
    await mountView()
    await button('Cancel stocktake').trigger('click')
    await flushPromises()
    ui.resolveConfirm(true)
    await flushPromises()
    expect(state.posts).toEqual([{ url: '/stocktakes/s1/cancel', body: {} }])
    expect(wrapper.text()).toContain('Cancelled')
    expect(wrapper.text()).toContain('no quantities were written')
  })
})