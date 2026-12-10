// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'

vi.mock('../api', () => ({
  api: { get: vi.fn(async () => ({})) },
  apiUrl: (p) => p,
  getToken: () => null,
}))

const { api } = await import('../api')
const Report = (await import('./Report.vue')).default

// The report only links out to an item, it never navigates itself, so a
// stub that renders the `to` as an href is enough (and keeps the test
// free of a router plugin).
const RouterLinkStub = {
  props: ['to'],
  template: '<a :href="to"><slot /></a>',
}

function itemRow(id, name, warrantyStatus = 'active') {
  return {
    id, name, location: '', labels: [], serialNumber: '', purchaseFrom: '',
    purchaseDate: '2024-01-02', purchasePrice: 100, quantity: 1, lineValue: 100,
    insured: false, warrantyStatus, imageId: null,
  }
}

// Mirrors what GET /reports/inventory returns: the expiring section is built
// from the same items, so every entry's id appears in the item rows, the
// counts match the entries, and items are sorted by due date.
function payload(expiring) {
  const items = [
    itemRow(7, 'Old toaster', 'expired'),
    itemRow(9, 'Camera lens'),
    itemRow(12, 'Cordless drill'),
    itemRow(3, 'Sewing machine', 'expiring'),
  ]
  return {
    generatedAt: '2026-12-10T08:00:00+00:00',
    currency: 'usd',
    summary: {
      totalItems: items.length,
      totalValue: 400,
      insuredValue: 0,
      uninsuredValue: 400,
      insuredCount: 0,
      warranty: { lifetime: 0, active: 2, expiring: 1, expired: 1, none: 0 },
    },
    byLocation: [],
    byLabel: [],
    ...(expiring ? { expiring } : {}),
    items,
  }
}

const DUE_SOON = {
  counts: { expired: 2, thisWeek: 1, thisMonth: 1 },
  items: [
    { id: 9, name: 'Camera lens', kind: 'checkoutDue', due: '2026-12-08', bucket: 'expired' },
    { id: 7, name: 'Old toaster', kind: 'warranty', due: '2026-12-09', bucket: 'expired' },
    { id: 12, name: 'Cordless drill', kind: 'checkoutDue', due: '2026-12-12', bucket: 'thisWeek' },
    { id: 3, name: 'Sewing machine', kind: 'warranty', due: '2026-12-28', bucket: 'thisMonth' },
  ],
}

describe('Report — needs attention', () => {
  let wrapper
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
    api.get.mockReset()
  })
  afterEach(() => wrapper?.unmount())

  async function mountReport(expiring) {
    api.get.mockImplementation(async () => payload(expiring))
    wrapper = mount(Report, { global: { stubs: { 'router-link': RouterLinkStub } } })
    await flushPromises()
  }

  it('renders the three due-soon counts from one report fetch', async () => {
    await mountReport(DUE_SOON)
    expect(api.get).toHaveBeenCalledTimes(1)
    expect(api.get).toHaveBeenCalledWith('/reports/inventory')

    const card = wrapper.get('.needs-attention')
    expect(card.findAll('.sum .v').map((n) => n.text())).toEqual(['2', '1', '1'])
    expect(card.findAll('.sum .l').map((n) => n.text()))
      .toEqual(['Expired', 'This week', 'This month'])
  })

  it('lists due items with kind, due date and bucket, linking to the item', async () => {
    await mountReport(DUE_SOON)
    const card = wrapper.get('.needs-attention')
    expect(card.findAll('thead th').map((th) => th.text()))
      .toEqual(['Item', 'Kind', 'Due date', 'Bucket'])

    const rows = card.findAll('tbody tr')
    expect(rows).toHaveLength(4)
    const rowFor = (name) => rows.find((r) => r.text().includes(name))

    const toaster = rowFor('Old toaster')
    expect(toaster.text()).toContain('Warranty')
    expect(toaster.text()).toContain('Expired')
    expect(toaster.find('a').attributes('href')).toBe('/items/7')
    // Cells: item, kind, due date, bucket — the date renders, not an em dash.
    expect(toaster.findAll('td')[2].text()).toContain('2026')

    const drill = rowFor('Cordless drill')
    expect(drill.text()).toContain('Checkout due')
    expect(drill.text()).toContain('This week')
    expect(drill.find('a').attributes('href')).toBe('/items/12')
  })

  it('shows a single Nothing due line when all three counts are zero', async () => {
    await mountReport({ counts: { expired: 0, thisWeek: 0, thisMonth: 0 }, items: [] })
    const card = wrapper.get('.needs-attention')
    expect(card.findAll('.sum .v').map((n) => n.text())).toEqual(['0', '0', '0'])
    expect(card.text()).toContain('Nothing due')
    expect(card.find('table').exists()).toBe(false)
  })

  it('renders an older payload without the expiring section without breaking', async () => {
    await mountReport(undefined)
    expect(wrapper.find('.report').exists()).toBe(true)
    expect(wrapper.text()).toContain('By location')
    const card = wrapper.get('.needs-attention')
    expect(card.findAll('.sum .v').map((n) => n.text())).toEqual(['0', '0', '0'])
    expect(card.text()).toContain('Nothing due')
  })
})