// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

vi.mock('../api', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), del: vi.fn() },
  apiUrl: (path) => '/api/v1' + path,
  getToken: () => null,
}))

const { api } = await import('../api')
const Dashboard = (await import('./Dashboard.vue')).default

// Frozen at 2026-12-09, so a due date of 2026-12-04 is 5 days overdue — the
// same shape the HA summary feed emits for overdue checkouts.
const overdue = (id, name, to, due, daysOverdue) => ({
  id, name, to, overdue: true,
  reason: { rule: 'overdue_checkout', params: { due, daysOverdue } },
})

const STATS = {
  totalItems: 3, totalLocations: 1, totalLabels: 2, totalWithWarranty: 1,
  totalItemPrice: 100,
}

describe('Dashboard attention', () => {
  let wrapper

  async function mountWith(overdueLends) {
    api.get.mockImplementation(async (url) => {
      if (url === '/groups') return [{ currency: 'usd' }]
      if (url === '/currency') return [{ code: 'usd', symbol: '$' }]
      if (url === '/groups/statistics') return STATS
      if (url === '/items?orderBy=createdAt&pageSize=6') return { items: [] }
      if (url === '/locations') return []
      if (url === '/ha/summary') {
        return {
          checkedOutItems: overdueLends,
          warrantiesExpiring: { days30: 0 },
          maintenance: { overdue: 0 },
          restock: { count: 0 },
        }
      }
      return []
    })
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/dashboard', component: Dashboard },
        { path: '/:rest(.*)*', component: { render: () => null } },
      ],
    })
    router.push('/dashboard')
    await router.isReady()
    wrapper = mount(Dashboard, { global: { plugins: [pinia, router] }, attachTo: document.body })
    await flushPromises()
  }

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.resetAllMocks()
    vi.setSystemTime(new Date(2026, 11, 9, 12, 0))
  })
  afterEach(() => {
    wrapper?.unmount()
    vi.useRealTimers()
  })

  it('explains each overdue lend under its name', async () => {
    await mountWith([
      overdue(1, 'Ladder', 'Bob', '2026-12-04', 5),
      overdue(2, 'Drill', null, '2026-12-07', 2),
    ])
    const link = wrapper.find('a[href="/checkouts"]')
    expect(link.exists()).toBe(true)
    expect(link.text()).toContain('Ladder (Bob)')
    expect(link.text()).toContain('Drill')
    expect(link.text()).toContain('Overdue by 5 days')
    expect(link.text()).toContain('Overdue by 2 days')
    expect(link.findAll('.row-reason')).toHaveLength(2)
    expect(link.text()).toContain('still out')
  })

  it('says what counts above the attention lines', async () => {
    await mountWith([overdue(1, 'Ladder', 'Bob', '2026-12-04', 5)])
    expect(wrapper.text()).toContain(
      'What counts here: checkouts past their due date.')
  })

  it('renders a lend without a reason as just its name', async () => {
    await mountWith([{ id: 1, name: 'Ladder', to: 'Bob', overdue: true }])
    const link = wrapper.find('a[href="/checkouts"]')
    expect(link.text()).toContain('Ladder (Bob)')
    expect(link.findAll('.row-reason')).toHaveLength(0)
  })

  it('still compresses the list past three lends', async () => {
    await mountWith([1, 2, 3, 4].map((n) => overdue(n, `Ladder ${n}`, null, '2026-12-04', 5)))
    const link = wrapper.find('a[href="/checkouts"]')
    expect(link.text()).toContain('…')
    expect(link.text()).not.toContain('Ladder 4')
    expect(link.findAll('.row-reason')).toHaveLength(3)
  })

  it('stays quiet when nothing is overdue', async () => {
    await mountWith([])
    expect(wrapper.find('a[href="/checkouts"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('What counts here')
  })
})