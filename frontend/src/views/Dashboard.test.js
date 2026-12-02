// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'
import { formatDateTime } from '../format'

vi.mock('../api', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), del: vi.fn() },
}))

const { api } = await import('../api')
const { useUI } = await import('../stores/ui')
const Dashboard = (await import('./Dashboard.vue')).default

const SUMMARY = {
  health: true,
  restock: { count: 0, items: [] },
  group: 'H',
  recentItems: [],
  checkedOutItems: [],
  locations: [],
  totals: { items: 0, bins: 0, locations: 0, labels: 0, value: 0, insuredValue: 0, withWarranty: 0, checkedOut: 0 },
  warrantiesExpiring: { days30: 0, days90: 0, items: [] },
  maintenance: { overdue: 0, upcoming30: 0, entries: [] },
  hiddenAttention: { checkout: 0, restock: 0, warranty: 0, maintenance: 0 },
  recentActions: [],
}

function summaryWith(overdueLends = []) {
  return {
    ...SUMMARY,
    checkedOutItems: overdueLends,
  }
}

describe('Dashboard ack / snooze toast + undo', () => {
  let wrapper, ui, router
  let summary
  let resolveAck

  beforeEach(async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.resetAllMocks()
    vi.stubGlobal('localStorage', { getItem: () => null, setItem() {}, removeItem() {} })
    const pinia = createPinia()
    setActivePinia(pinia)
    ui = useUI()
    summary = summaryWith([{ id: 'i1', name: 'Drill', to: 'Bob', overdue: true }])
    api.get.mockImplementation(async (url) => {
      if (url === '/groups/statistics') return { ...SUMMARY.totals }
      if (url === '/items?orderBy=createdAt&pageSize=6') return { items: [] }
      if (url === '/locations') return []
      if (url === '/ha/summary') return summary
      if (url === '/groups') return { currency: 'USD' }
      if (url === '/currency') return [{ code: 'USD', symbol: '$' }]
      throw new Error('unexpected GET ' + url)
    })
    api.post.mockImplementation(() => new Promise((r) => { resolveAck = r }))
    router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: Dashboard },
        { path: '/:rest(.*)*', component: { render: () => null } },
      ],
    })
    router.push('/')
    await router.isReady()
    wrapper = mount(Dashboard, { global: { plugins: [pinia, router] }, attachTo: document.body })
    await flushPromises()
  })

  afterEach(() => {
    wrapper.unmount()
    ui.toasts.slice().forEach((t) => ui.dismiss(t.id))
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it('ack optimistically hides the row and toasts with an Undo action', async () => {
    await wrapper.find('button[aria-label="Acknowledge: Drill"]').trigger('click')
    await flushPromises()
    const toast = ui.toasts[ui.toasts.length - 1]
    expect(toast.type).toBe('success')
    expect(toast.message).toBe('Acknowledged Drill')
    expect(toast.action).toEqual({ label: 'Undo', run: expect.any(Function) })
    // Optimistic: the row leaves the "needs attention" strip before the write resolves.
    expect(wrapper.find('button[aria-label="Acknowledge: Drill"]').exists()).toBe(false)
    resolveAck({})
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/attention/ack', { kind: 'checkout', itemId: 'i1' })
  })

  it('undo runs the undo endpoint and puts the row back', async () => {
    api.post.mockResolvedValue({})
    await wrapper.find('button[aria-label="Acknowledge: Drill"]').trigger('click')
    await flushPromises()
    const toast = ui.toasts[ui.toasts.length - 1]
    expect(toast.action).toBeTruthy()
    await toast.action.run()
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/attention/undo', { kind: 'checkout', itemId: 'i1' })
    // Undo cleared the optimistic ledger, so the row is live again.
    expect(wrapper.find('button[aria-label="Acknowledge: Drill"]').exists()).toBe(true)
  })

  it('a failed ack rolls the optimistic update back and shows a visible error', async () => {
    api.post.mockRejectedValue(Object.assign(new Error('Ack failed'), { status: 500 }))
    await wrapper.find('button[aria-label="Acknowledge: Drill"]').trigger('click')
    await flushPromises()
    const toast = ui.toasts[ui.toasts.length - 1]
    expect(toast.type).toBe('error')
    expect(toast.message).toContain('Ack failed')
    // Rolled back: the optimistic row is back in the strip…
    expect(wrapper.find('button[aria-label="Acknowledge: Drill"]').exists()).toBe(true)
    // …and the write went to the ack endpoint.
    expect(api.post).toHaveBeenCalledWith('/attention/ack', { kind: 'checkout', itemId: 'i1' })
  })
})

describe('Dashboard recently handled section', () => {
  let wrapper, ui, router
  let handled

  beforeEach(async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.resetAllMocks()
    vi.stubGlobal('localStorage', { getItem: () => null, setItem() {}, removeItem() {} })
    const pinia = createPinia()
    setActivePinia(pinia)
    ui = useUI()
    handled = [
      { action: 'ack', kind: 'checkout', itemId: 'i1', name: 'Drill', timestamp: '2026-11-27T09:00:00+00:00', untilDate: null },
      { action: 'snooze', kind: 'maintenance', itemId: 'i2', name: 'Garage door opener', timestamp: '2026-11-28T14:30:00+00:00', untilDate: '2026-12-21' },
    ]
    api.get.mockImplementation(async (url) => {
      if (url === '/groups/statistics') return { ...SUMMARY.totals }
      if (url === '/items?orderBy=createdAt&pageSize=6') return { items: [] }
      if (url === '/locations') return []
      if (url === '/ha/summary') return { ...SUMMARY, recentActions: handled }
      if (url === '/groups') return { currency: 'USD' }
      if (url === '/currency') return [{ code: 'USD', symbol: '$' }]
      throw new Error('unexpected GET ' + url)
    })
    api.post.mockResolvedValue({})
    router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: Dashboard },
        { path: '/:rest(.*)*', component: { render: () => null } },
      ],
    })
    router.push('/')
    await router.isReady()
    wrapper = mount(Dashboard, { global: { plugins: [pinia, router] }, attachTo: document.body })
    await flushPromises()
  })

  afterEach(() => {
    wrapper.unmount()
    ui.toasts.slice().forEach((t) => ui.dismiss(t.id))
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it('renders the recently handled feed with action, name, timestamp and snooze resurface', () => {
    expect(wrapper.text()).toContain('Recently handled')
    expect(wrapper.text()).toContain('Drill')
    expect(wrapper.text()).toContain('Garage door opener')
    expect(wrapper.text()).toContain('ack')
    expect(wrapper.text()).toContain('snooze')
    expect(wrapper.text()).toContain('resurfaces 2026-12-21')
    expect(wrapper.text()).toContain(formatDateTime('2026-11-27T09:00:00+00:00'))
  })

  it('hides the recently handled section when nothing was handled', async () => {
    handled = []
    ui.dataChanged()
    await flushPromises()
    expect(wrapper.text()).not.toContain('Recently handled')
  })

  it('undo from the feed removes the entry immediately and calls the undo endpoint', async () => {
    let resolveUndo
    api.post.mockImplementation(() => new Promise((r) => { resolveUndo = r }))
    await wrapper.find('button[aria-label="Undo: Garage door opener"]').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/attention/undo', { kind: 'maintenance', itemId: 'i2' })
    // Optimistic: the undone entry is gone from the feed before the write resolves
    // (the section itself may legitimately still render while other entries remain).
    expect(wrapper.text()).not.toContain('Garage door opener')
    resolveUndo({})
    await flushPromises()
  })

  it('a failed undo rolls the optimistic feed update back', async () => {
    api.post.mockRejectedValue(Object.assign(new Error('Undo failed'), { status: 500 }))
    await wrapper.find('button[aria-label="Undo: Garage door opener"]').trigger('click')
    await flushPromises()
    const toast = ui.toasts[ui.toasts.length - 1]
    expect(toast.type).toBe('error')
    expect(toast.message).toContain('Undo failed')
    // Rolled back: the entry is handled again, so it is back in the feed.
    expect(wrapper.text()).toContain('Garage door opener')
  })
})
