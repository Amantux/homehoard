// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

vi.mock('../api', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn() },
}))

const { api } = await import('../api')
const { useUI } = await import('../stores/ui')
const Dashboard = (await import('./Dashboard.vue')).default

const STATS = { totalItems: 3, totalLocations: 1, totalLabels: 0, totalWithWarranty: 1, totalItemPrice: 0 }

// The HA summary the dashboard folds into its "Needs attention" card. Only
// the keys under test vary; the rest stay calm so the card's visibility is
// decided by the expiry count alone.
const haSummary = (over = {}) => ({
  restock: { count: 0, items: [] },
  checkedOutItems: [],
  warrantiesExpiring: { days30: 0, days90: 0, items: [] },
  maintenance: { overdue: 0, upcoming30: 0, entries: [] },
  ...over,
})

describe('Dashboard expiring-soon attention', () => {
  let wrapper, ui, pinia
  let ha // what /ha/summary answers, read at fetch time

  beforeEach(() => {
    vi.resetAllMocks()
    pinia = createPinia()
    setActivePinia(pinia)
    ui = useUI()
    api.get.mockImplementation(async (url) => {
      if (url === '/groups') return { currency: 'usd' }
      if (url === '/currency') return [{ code: 'usd', symbol: '$' }]
      if (url === '/groups/statistics') return STATS
      if (url.startsWith('/items')) return { items: [], total: 0 }
      if (url === '/locations') return []
      if (url === '/ha/summary') return ha
      return null
    })
  })
  afterEach(() => {
    wrapper?.unmount()
    ui.toasts.slice().forEach((t) => ui.dismiss(t.id))
  })

  async function mountDashboard(summary) {
    ha = summary
    const router = createRouter({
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
  }

  it('renders the expiring-soon count and names from the HA summary', async () => {
    await mountDashboard(haSummary({
      expiringSoon: {
        count: 2,
        items: [
          { id: 'a', name: 'Milk', expires: '2026-12-20' },
          { id: 'b', name: 'Yogurt', expires: '2026-12-24' },
        ],
      },
    }))

    expect(wrapper.get('h2').text()).toBe('Needs attention')
    expect(wrapper.text()).toContain('Milk, Yogurt expiring within 30 days')
    const badge = wrapper.find('.badge.warn')
    expect(badge.text()).toBe('2')
  })

  it('truncates the name list past three items', async () => {
    await mountDashboard(haSummary({
      expiringSoon: {
        count: 4,
        items: [
          { id: 'a', name: 'Milk', expires: '2026-12-20' },
          { id: 'b', name: 'Yogurt', expires: '2026-12-21' },
          { id: 'c', name: 'Cream', expires: '2026-12-22' },
          { id: 'd', name: 'Butter', expires: '2026-12-23' },
        ],
      },
    }))

    expect(wrapper.text()).toContain('Milk, Yogurt, Cream… expiring within 30 days')
    expect(wrapper.text()).not.toContain('Butter')
  })

  it('stays calm when nothing is expiring', async () => {
    await mountDashboard(haSummary())
    // The "Recently added" heading is always there; the attention card is not.
    expect(wrapper.text()).not.toContain('Needs attention')
    expect(wrapper.text()).not.toContain('expiring within 30 days')
  })
})