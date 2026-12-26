// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

vi.mock('../api', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn() },
  apiUrl: vi.fn(),
  getToken: vi.fn(),
}))

vi.mock('../stores/ui', () => ({
  // Minimal stand-in: the dashboard never touches toasts/confirm/session state,
  // and stubbing the store keeps the happy-dom env free of localStorage.
  useUI: () => ({ toasts: [], error: () => {}, dismiss: () => {}, toast: () => {} }),
}))

const { api } = await import('../api')
const Dashboard = (await import('./Dashboard.vue')).default

// Mirrors GET /api/v1/ha/summary for the pieces the briefing reads: overdue
// checkouts, warranties expiring within 30 days, overdue maintenance,
// low consumables.
function haSummary({ overdueLends = [], days30 = 0, maintOverdue = 0, restock = 0, expiringSoon } = {}) {
  return {
    ...(expiringSoon ? { expiringSoon } : {}),
    checkedOutItems: overdueLends.map((name, i) => ({ id: 'c' + i, name, to: 'Garage', overdue: true })),
    warrantiesExpiring: { days30, days90: 0, items: [] },
    maintenance: { overdue: maintOverdue, upcoming30: 0, entries: [] },
    restock: { count: restock, items: [] },
  }
}

describe('Dashboard', () => {
  let wrapper, router

  beforeEach(async () => {
    vi.resetAllMocks()
    // Dashboard reads the auth store for its first-run checklist, so the store
    // needs an active pinia before the view is set up.
    setActivePinia(createPinia())
    api.get.mockImplementation(async (url) => {
      if (url === '/groups/statistics') return { totalItems: 3, totalLocations: 2, totalLabels: 1, totalWithWarranty: 2, totalItemPrice: 100 }
      if (url === '/items?orderBy=createdAt&pageSize=6') return { items: [] }
      if (url === '/locations') return []
      if (url === '/ha/summary') return haSummary({ overdueLends: ['Drill'], days30: 2, maintOverdue: 1 })
      if (url === '/groups') return { currency: 'usd' }
      if (url === '/currency') return [{ code: 'usd', symbol: '$' }]
      throw new Error('Unexpected api.get: ' + url)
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
    wrapper = mount(Dashboard, { global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
  })

  afterEach(() => {
    wrapper.unmount()
    vi.clearAllMocks()
  })

  it('announces the attention digest via a polite live region', () => {
    const live = wrapper.find('[aria-live="polite"]')
    expect(live.exists()).toBe(true)
    expect(live.attributes('aria-live')).toBe('polite')
    // Visually hidden, but announced: the digest summary itself.
    expect(live.classes()).toContain('visually-hidden')
    // 1 overdue lend + 2 warranties expiring + 1 maintenance overdue.
    expect(live.text()).toBe('Attention digest: 4 items need attention')
  })

  it('has no value hint when every item has a value', () => {
    expect(wrapper.find('.price-hint').exists()).toBe(false)
  })

  it('says that items without a value make the total too low, and links to them', async () => {
    wrapper.unmount()
    const get = api.get.getMockImplementation()
    api.get.mockImplementation(async (url) => (url === '/groups/statistics'
      ? { ...await get(url), itemsWithoutValue: 3 } : get(url)))
    wrapper = mount(Dashboard, { global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
    expect(wrapper.find('.price-hint').text()).toContain('3 items have no value')
    expect(wrapper.find('.price-hint a').attributes('href')).toContain('/items?missing=value')
  })

  it('names the items of each line, up to 3', async () => {
    wrapper.unmount()
    const get = api.get.getMockImplementation()
    api.get.mockImplementation(async (url) => (url !== '/ha/summary' ? get(url) : {
      checkedOutItems: [],
      warrantiesExpiring: { days30: 1, days90: 2, items: [{ id: 'w1', name: 'Laptop' }, { id: 'w2', name: 'Phone' }] },
      maintenance: { overdue: 1, entries: [{ name: 'Clean', itemName: 'Blender', overdue: false }, { name: 'Oil', itemName: 'Lawn mower', overdue: true }] },
      restock: { count: 25, items: ['Flour', 'Olive oil', 'Plasters', 'Salt'].map((name, i) => ({ id: 'r' + i, name })) },
    }))
    wrapper = mount(Dashboard, { global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
    expect(wrapper.findAll('.brief a').map((a) => a.findAll('span').at(-1).text())).toEqual([
      'Maintenance: Lawn mower (Oil)', 'Flour, Olive oil, Plasters and 22 more', 'Warranty: Laptop'])
  })

  it('renders a plain-language severity label next to every colored attention badge', () => {
    const badges = wrapper.findAll('.badge')
    const texts = badges.map((b) => b.text())
    // Overdue checkout lend: badge reads "1 Overdue"; warranty expiring: "Expiring soon".
    expect(texts).toContain('1 Overdue')
    expect(texts).toContain('Expiring soon')
    // Colored chips never render bare — each carries a visible plain-language label.
    for (const t of texts) {
      expect(t.trim().length).toBeGreaterThan(0)
      expect(t).not.toMatch(/^\d+$/)
    }
  })
})

describe('Dashboard expired / expiring row', () => {
  let wrapper

  async function mountWith(expiringSoon) {
    vi.resetAllMocks()
    setActivePinia(createPinia())
    api.get.mockImplementation(async (url) => {
      if (url === '/groups/statistics') return { totalItems: 3, totalLocations: 2, totalLabels: 1, totalWithWarranty: 0, totalItemPrice: 0 }
      if (url === '/items?orderBy=createdAt&pageSize=6') return { items: [] }
      if (url === '/locations') return []
      if (url === '/ha/summary') return haSummary({ expiringSoon })
      if (url === '/groups') return { currency: 'usd' }
      if (url === '/currency') return [{ code: 'usd', symbol: '$' }]
      throw new Error('Unexpected api.get: ' + url)
    })
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: Dashboard },
        { path: '/:rest(.*)*', component: { render: () => null } },
      ],
    })
    router.push('/')
    await router.isReady()
    wrapper = mount(Dashboard, { global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
  }

  afterEach(() => wrapper?.unmount())

  it('names what is expiring, with why, and links to the filtered items list', async () => {
    const today = new Date()
    const p = (n) => String(n).padStart(2, '0')
    const expires = `${today.getFullYear()}-${p(today.getMonth() + 1)}-${p(today.getDate())}`
    await mountWith({
      count: 2,
      expired: 0,
      items: [
        { id: 'a', name: 'Milk', expires, expired: false, reason: { rule: 'item_expiring_soon', params: { days: 30, expires } } },
        { id: 'b', name: 'Yogurt' },
      ],
    })
    const link = wrapper.find('a[href$="/items?expiring=true"]')
    expect(link.exists()).toBe(true)
    expect(link.text()).toContain('Milk')
    expect(link.text()).toContain('Yogurt')
    // The row's own reason, phrased by the shared formatter; a row without one
    // still shows its name.
    const reasons = link.findAll('.row-reason')
    expect(reasons.map((r) => r.text())).toEqual(['Expires today (within 30-day window)'])
    expect(link.find('.badge').classes()).toContain('warn')
    expect(link.find('.badge').text()).toBe('Expiring soon')
    expect(wrapper.find('[aria-live="polite"]').text()).toBe('Attention digest: 2 items need attention')
  })

  it('puts expired and expiring items in separate groups', async () => {
    await mountWith({ count: 6, expired: 1, items: ['A', 'B', 'C', 'D', 'E', 'F'].map((n) => ({ id: n, name: n, expired: n === 'A' })) })
    const [expired, soon] = wrapper.findAll('a[href$="/items?expiring=true"]')
    expect(expired.find('.badge').classes()).toContain('danger')
    expect(expired.find('.badge').text()).toBe('Expired')
    expect(expired.text()).toContain('A')
    expect(expired.text()).not.toMatch(/B|…/)
    expect(soon.find('.badge').classes()).toContain('warn')
    expect(soon.find('.badge').text()).toBe('Expiring soon')
    for (const n of ['B', 'C', 'D']) expect(soon.text()).toContain(n)
    expect(soon.text()).not.toContain('F')
    expect(soon.text()).toContain('and 2 more')
  })

  it('shows the count when the summary has no rows for a group', async () => {
    await mountWith({ count: 25, expired: 21, items: Array.from({ length: 20 }, (_, n) => ({ id: n, name: 'x' + n, expired: true })) })
    expect(wrapper.findAll('a[href$="/items?expiring=true"]')[1].text()).toContain('4 items')
  })

  it('stays calm when nothing is expiring', async () => {
    await mountWith({ count: 0, expired: 0, items: [] })
    expect(wrapper.text()).not.toContain('Needs attention')
  })
})
