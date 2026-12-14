// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

vi.mock('../api', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), del: vi.fn(), upload: vi.fn() },
}))

const { api } = await import('../api')
const { useUI } = await import('../stores/ui')
const Dashboard = (await import('./Dashboard.vue')).default

const OVERDUE_CHECKOUT = { id: 'c1', name: 'Drill', to: 'Garage', overdue: true }
const MAINT_ENTRY = { id: 'm1', name: 'Drill bit', itemId: 'c1', itemName: 'Drill', scheduled: '2026-01-01', overdue: true }
const LOW_ITEM = { id: 'r1', name: 'AA batteries', onHand: 8, suggestedQuantity: 4, oneTap: true }

let summary = {
  checkedOutItems: [],
  warrantiesExpiring: { days30: 0, days90: 0, items: [] },
  maintenance: { overdue: 0, upcoming30: 0, entries: [] },
  restock: { count: 0, items: [] },
}

const apiError = (status, message) => Object.assign(new Error(message), { status })
async function settle() { for (let i = 0; i < 6; i++) await flushPromises() }

// The ui store reads localStorage at state init; the happy-dom env here has none.
globalThis.localStorage ??= { getItem: () => null, setItem() {}, removeItem() {}, clear() {} }

async function mountDashboard() {
  const pinia = createPinia()
  setActivePinia(pinia)
  const ui = useUI()
  api.get.mockImplementation(async (url) => {
    if (url === '/groups') return { currency: 'USD' }
    if (url === '/currency') return [{ code: 'USD', symbol: '$' }]
    if (url === '/groups/statistics') return { totalItems: 0, totalLocations: 0, totalLabels: 0, totalWithWarranty: 0, totalItemPrice: 0 }
    if (url.startsWith('/items?')) return { items: [], total: 0 }
    if (url === '/locations') return []
    if (url === '/ha/summary') return summary
    throw new Error('Unexpected GET ' + url)
  })
  api.post.mockReset().mockResolvedValue({})
  api.put.mockReset().mockResolvedValue({})

  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: Dashboard },
      { path: '/checkouts', component: { render: () => null } },
      { path: '/maintenance', component: { render: () => null } },
      { path: '/restock', component: { render: () => null } },
      { path: '/report', component: { render: () => null } },
      { path: '/:pathMatch(.*)*', component: { render: () => null } },
    ],
  })
  router.push('/')
  await router.isReady()
  const wrapper = mount(Dashboard, { global: { plugins: [pinia, router], stubs: { ItemCard: true } }, attachTo: document.body })
  await flushPromises()
  return { wrapper, ui, router }
}

describe('Dashboard attention one-tap actions', () => {
  let wrapper, ui
  beforeEach(() => {
    vi.resetAllMocks()
    globalThis.localStorage?.clear()
    summary = {
      checkedOutItems: [],
      warrantiesExpiring: { days30: 0, days90: 0, items: [] },
      maintenance: { overdue: 0, upcoming30: 0, entries: [] },
      restock: { count: 0, items: [] },
    }
  })
  afterEach(() => { wrapper?.unmount() })

  it('renders an inline action button beside the link for a known row type', async () => {
    summary.checkedOutItems = [OVERDUE_CHECKOUT]
    const mounted = await mountDashboard()
    wrapper = mounted.wrapper
    ui = mounted.ui

    const rows = wrapper.findAll('.row')
    expect(rows).toHaveLength(1)
    const row = rows[0]
    const button = row.find('button.secondary.sm')
    expect(button.exists()).toBe(true)
    expect(button.text()).toBe('📥 Check in')
    expect(row.find('a').exists()).toBe(true)
    expect(row.find('a').attributes('href')).toBe('/checkouts')
  })

  it('renders a link-only row for an unknown action type', async () => {
    summary.warrantiesExpiring = { days30: 2, days90: 0, items: [] }
    const mounted = await mountDashboard()
    wrapper = mounted.wrapper
    ui = mounted.ui

    const rows = wrapper.findAll('.row')
    expect(rows).toHaveLength(1)
    expect(rows[0].find('button').exists()).toBe(false)
    // The row IS the link: a router-link row renders as an anchor, not a div + child.
    expect(rows[0].element.tagName).toBe('A')
  })

  it('checks an overdue checkout in with one tap and refreshes the attention block on success', async () => {
    summary.checkedOutItems = [OVERDUE_CHECKOUT]
    const mounted = await mountDashboard()
    wrapper = mounted.wrapper
    ui = mounted.ui
    const summaryGets = () => api.get.mock.calls.filter(([u]) => u === '/ha/summary').length

    expect(summaryGets()).toBe(1)
    await wrapper.find('.row button.secondary.sm').trigger('click')
    await settle()
    ui.resolveConfirm(true)
    await settle()

    expect(api.post).toHaveBeenCalledWith('/items/c1/checkin', {})
    expect(summaryGets()).toBe(2)
    expect(wrapper.find('.row button.secondary.sm').exists()).toBe(false)
  })

  it('restores the row and shows the inline error when the write fails', async () => {
    summary.checkedOutItems = [OVERDUE_CHECKOUT]
    const mounted = await mountDashboard()
    wrapper = mounted.wrapper
    ui = mounted.ui
    api.post.mockRejectedValue(apiError(0, 'offline'))

    await wrapper.find('.row button.secondary.sm').trigger('click')
    await settle()
    ui.resolveConfirm(true)
    await settle()

    expect(api.post).toHaveBeenCalledWith('/items/c1/checkin', {})
    expect(wrapper.find('.row-error').text()).toBe('offline')
    expect(wrapper.find('.row button.secondary.sm').exists()).toBe(true)
  })

  it('routes the destructive maintenance action through the confirmation modal', async () => {
    summary.maintenance = { overdue: 1, upcoming30: 0, entries: [MAINT_ENTRY] }
    const mounted = await mountDashboard()
    wrapper = mounted.wrapper
    ui = mounted.ui

    await wrapper.find('.row button.secondary.sm').trigger('click')
    await settle()
    expect(api.put).not.toHaveBeenCalled()
    expect(ui.confirmRequest).toMatchObject({ danger: true, confirmLabel: 'Mark done' })

    ui.resolveConfirm(false)
    await settle()
    expect(api.put).not.toHaveBeenCalled()
    expect(wrapper.find('.row button.secondary.sm').exists()).toBe(true) // row kept

    // The first answer was "no" — now answer the real (destructive) question.
    await wrapper.find('.row button.secondary.sm').trigger('click')
    await settle()
    expect(api.put).not.toHaveBeenCalled()
    ui.resolveConfirm(true)
    await settle()
    expect(api.put).toHaveBeenCalledWith('/items/c1/maintenance/m1', expect.objectContaining({ onlyIfOpen: true }))
  })

  it('records a low consumable purchase with one tap from its attention row', async () => {
    summary.restock = { count: 1, items: [LOW_ITEM] }
    const mounted = await mountDashboard()
    wrapper = mounted.wrapper
    ui = mounted.ui

    await wrapper.find('.row button.secondary.sm').trigger('click')
    await settle()

    expect(api.post).toHaveBeenCalledWith('/restock/r1/restocked', { quantity: 4 })
    // Optimistic clear: the row is gone until the refreshed summary disagrees.
    expect(wrapper.find('.row button.secondary.sm').exists()).toBe(false)
  })
})
