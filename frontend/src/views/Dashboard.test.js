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
  snoozedAttention: [],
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

describe('Dashboard snoozed rows: resurface badge + count chip', () => {
  let wrapper, ui, router
  let summary

  beforeEach(async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.resetAllMocks()
    vi.stubGlobal('localStorage', { getItem: () => null, setItem() {}, removeItem() {} })
    const pinia = createPinia()
    setActivePinia(pinia)
    ui = useUI()
    // One live alert (Drill, overdue checkout) plus two rows on an ACTIVE snooze —
    // the digest's snoozedAttention section, soonest first, exactly as the payload
    // carries it.
    summary = {
      ...summaryWith([{ id: 'i1', name: 'Drill', to: 'Bob', overdue: true }]),
      snoozedAttention: [
        { kind: 'maintenance', itemId: 'i2', name: 'Garage door opener', snoozedUntil: '2099-12-21' },
        { kind: 'checkout', itemId: 'i3', name: 'Ladder', snoozedUntil: '2099-12-25' },
      ],
    }
    api.get.mockImplementation(async (url) => {
      if (url === '/groups/statistics') return { ...SUMMARY.totals }
      if (url === '/items?orderBy=createdAt&pageSize=6') return { items: [] }
      if (url === '/locations') return []
      if (url === '/ha/summary') return summary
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

  it('badges each snoozed row with its resurface date and counts them in the chip', () => {
    expect(wrapper.text()).toContain('Needs attention')
    // The count chip next to the heading.
    expect(wrapper.text()).toContain('2 snoozed')
    // One badge per snoozed row, with the date it comes back.
    expect(wrapper.text()).toContain('resurfaces 2099-12-21')
    expect(wrapper.text()).toContain('resurfaces 2099-12-25')
    expect(wrapper.text()).toContain('Garage door opener')
    expect(wrapper.text()).toContain('Ladder')
    // Live rows keep rendering alongside the snoozed ones.
    expect(wrapper.find('button[aria-label="Acknowledge: Drill"]').exists()).toBe(true)
  })

  it('renders the strip — chip and badges — when only snoozed rows remain', async () => {
    summary.checkedOutItems = []
    summary.snoozedAttention = [
      { kind: 'restock', itemId: 'i4', name: 'Soap', snoozedUntil: '2099-12-21' },
    ]
    ui.dataChanged()
    await flushPromises()
    expect(wrapper.text()).toContain('Needs attention')
    expect(wrapper.text()).toContain('1 snoozed')
    expect(wrapper.text()).toContain('resurfaces 2099-12-21')
    expect(wrapper.text()).toContain('Soap')
    // Snoozed rows are purely presentational: no ack / snooze actions on them.
    expect(wrapper.find('button[aria-label^="Acknowledge:"]').exists()).toBe(false)
    expect(wrapper.find('button[aria-label^="Snooze:"]').exists()).toBe(false)
  })

  it('does not badge or count a snooze whose date has passed (stale payload)', async () => {
    summary.snoozedAttention = [
      { kind: 'restock', itemId: 'i4', name: 'Soap', snoozedUntil: '2020-01-01' },
    ]
    ui.dataChanged()
    await flushPromises()
    // A past date means the row already resurfaced (it belongs to the live list
    // with its resurface toast — the next card's job), so it gets no badge here.
    expect(wrapper.text()).not.toContain('resurfaces 2020-01-01')
    expect(wrapper.find('.chip').exists()).toBe(false)
  })

  it('shows no chip and no badges when nothing is snoozed', async () => {
    summary.snoozedAttention = []
    ui.dataChanged()
    await flushPromises()
    expect(wrapper.find('.chip').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('resurfaces')
    // The live alert still renders on its own.
    expect(wrapper.find('button[aria-label="Acknowledge: Drill"]').exists()).toBe(true)
  })
})

describe('Dashboard resurface toast: rows due again', () => {
  let wrapper, ui, router
  let summary

  beforeEach(async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.resetAllMocks()
    vi.stubGlobal('localStorage', { getItem: () => null, setItem() {}, removeItem() {} })
    const pinia = createPinia()
    setActivePinia(pinia)
    ui = useUI()
    // Drill's checkout snooze ran out: the row is back in the live list
    // carrying its (past) snoozedUntil, exactly as /ha/summary sends it —
    // the payload's signal that the row is due again.
    summary = summaryWith([
      { id: 'i1', name: 'Drill', to: 'Bob', overdue: true, snoozedUntil: '2020-01-01' },
    ])
    api.get.mockImplementation(async (url) => {
      if (url === '/groups/statistics') return { ...SUMMARY.totals }
      if (url === '/items?orderBy=createdAt&pageSize=6') return { items: [] }
      if (url === '/locations') return []
      if (url === '/ha/summary') return summary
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

  it('a past snoozedUntil puts the row back in the list and toasts "is due again"', () => {
    // The row reappeared: the strip offers its Ack / Snooze actions again…
    expect(wrapper.find('button[aria-label="Acknowledge: Drill"]').exists()).toBe(true)
    // …and the household is told, in plain words.
    const toast = ui.toasts.find((t) => t.message === 'Drill is due again')
    expect(toast).toBeTruthy()
    expect(toast.type).toBe('info')
    // No badge: a row that is already due again is not sitting on a snooze.
    expect(wrapper.text()).not.toContain('resurfaces')
  })

  it('says nothing about a snooze that is still running', async () => {
    // Drill's snooze is still active: the row is hidden and badged instead.
    summary.checkedOutItems = []
    summary.snoozedAttention = [
      { kind: 'checkout', itemId: 'i1', name: 'Drill', snoozedUntil: '2099-12-21' },
    ]
    ui.toasts.slice().forEach((t) => ui.dismiss(t.id))
    ui.dataChanged()
    await flushPromises()
    expect(ui.toasts.some((t) => t.message.includes('due again'))).toBe(false)
    expect(wrapper.text()).toContain('resurfaces 2099-12-21')
  })

  it('undo puts the row back without a resurface toast or badge', async () => {
    // Start from Drill on an ACTIVE snooze: hidden, badged, in the handled feed.
    summary.checkedOutItems = []
    summary.snoozedAttention = [
      { kind: 'checkout', itemId: 'i1', name: 'Drill', snoozedUntil: '2099-12-21' },
    ]
    summary.recentActions = [
      { action: 'snooze', kind: 'checkout', itemId: 'i1', name: 'Drill', timestamp: '2026-12-01T09:00:00+00:00', untilDate: '2099-12-21' },
    ]
    ui.toasts.slice().forEach((t) => ui.dismiss(t.id))
    ui.dataChanged()
    await flushPromises()
    expect(wrapper.text()).toContain('resurfaces 2099-12-21')

    // Undo: the snooze record is cleared, so the server sends the row back
    // with NO snoozedUntil — an undo is not a resurface.
    summary.checkedOutItems = [{ id: 'i1', name: 'Drill', to: 'Bob', overdue: true }]
    summary.snoozedAttention = []
    summary.recentActions = []
    await wrapper.find('button[aria-label="Undo: Drill"]').trigger('click')
    await flushPromises()

    expect(api.post).toHaveBeenCalledWith('/attention/undo', { kind: 'checkout', itemId: 'i1' })
    // The badge is cleared and the row is back as a plain live alert…
    expect(wrapper.text()).not.toContain('resurfaces 2099-12-21')
    expect(wrapper.find('button[aria-label="Acknowledge: Drill"]').exists()).toBe(true)
    // …and no resurface toast fired: undo reverses the resurface, it is not one.
    expect(ui.toasts.some((t) => t.message.includes('due again'))).toBe(false)
  })

  it('announces each resurfaced row once — a quiet refresh does not re-toast', async () => {
    expect(ui.toasts.filter((t) => t.message === 'Drill is due again')).toHaveLength(1)
    // Every write anywhere in the app bumps dataVersion; the dashboard's
    // quiet refresh must not announce the same row again.
    ui.dataChanged()
    await flushPromises()
    expect(ui.toasts.filter((t) => t.message === 'Drill is due again')).toHaveLength(1)
  })
})
