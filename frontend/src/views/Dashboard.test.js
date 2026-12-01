// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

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
}

function summaryWith(overdueLends = [], hiddenAttention = {}) {
  return {
    ...SUMMARY,
    checkedOutItems: overdueLends,
    hiddenAttention: { checkout: 0, restock: 0, warranty: 0, maintenance: 0, ...hiddenAttention },
  }
}

describe('Dashboard attention ack / snooze', () => {
  let wrapper, ui, router
  let summary

  beforeEach(async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.resetAllMocks()
    vi.stubGlobal('localStorage', { getItem: () => null, setItem() {}, removeItem() {} })
    const pinia = createPinia()
    setActivePinia(pinia)
    ui = useUI()
    summary = summaryWith()
    api.get.mockImplementation(async (url) => {
      if (url === '/groups/statistics') return { ...SUMMARY.totals }
      if (url === '/items?orderBy=createdAt&pageSize=6') return { items: [] }
      if (url === '/locations') return []
      if (url === '/ha/summary') return summary
      if (url === '/groups') return { currency: 'USD' }
      if (url === '/currency') return [{ code: 'USD', symbol: '$' }]
      if (url === '/attention/hidden') return { items: [] }
      throw new Error('unexpected GET ' + url)
    })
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
  })

  it('renders nothing when nothing needs attention', () => {
    expect(wrapper.text()).not.toContain('Needs attention')
  })

  it('offers one-tap Acknowledge and Snooze per attention row and writes through', async () => {
    api.post.mockResolvedValue({})
    summary = summaryWith([{ id: 'i1', name: 'Drill', to: 'Bob', overdue: true }])
    ui.dataChanged()
    await flushPromises()

    expect(wrapper.text()).toContain('Needs attention')
    const ack = wrapper.find('button[aria-label="Acknowledge: Drill"]')
    expect(ack.exists()).toBe(true)
    await ack.trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/attention/ack', { kind: 'checkout', itemId: 'i1' })

    const snooze = wrapper.find('button[aria-label="Snooze: Drill"]')
    expect(snooze.exists()).toBe(true)
    await snooze.trigger('click')
    const input = wrapper.find('input[placeholder="Reason (optional)"]')
    expect(input.exists()).toBe(true)
    await input.setValue('borrowed for the deck')
    const confirm = wrapper.findAll('button').find((b) => b.text() === 'Snooze 3d')
    expect(confirm).toBeTruthy()
    await confirm.trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenLastCalledWith('/attention/snooze', { kind: 'checkout', itemId: 'i1', days: 3, reason: 'borrowed for the deck' })
  })

  it('reveals the acknowledged rows behind the Show N acknowledged toggle and lets the user un-ack', async () => {
    summary = summaryWith([], { checkout: 1 })
    api.get.mockImplementation(async (url) => {
      if (url === '/attention/hidden') {
        return { items: [{ kind: 'checkout', itemId: 'i1', name: 'Drill', reason: 'borrowed for the deck', untilDate: null }] }
      }
      if (url === '/groups/statistics') return { ...SUMMARY.totals }
      if (url === '/items?orderBy=createdAt&pageSize=6') return { items: [] }
      if (url === '/locations') return []
      if (url === '/ha/summary') return summary
      if (url === '/groups') return { currency: 'USD' }
      if (url === '/currency') return [{ code: 'USD', symbol: '$' }]
      throw new Error('unexpected GET ' + url)
    })
    ui.dataChanged()
    await flushPromises()

    const toggle = wrapper.findAll('button').find((b) => b.text().includes('Show 1 acknowledged'))
    expect(toggle).toBeTruthy()
    await toggle.trigger('click')
    await flushPromises()
    expect(api.get).toHaveBeenCalledWith('/attention/hidden')
    expect(wrapper.text()).toContain('borrowed for the deck')

    await wrapper.find('button[aria-label="Un-acknowledge: Drill"]').trigger('click')
    await flushPromises()
    expect(api.del).toHaveBeenCalledWith('/attention/ack/checkout/i1')
  })
})
