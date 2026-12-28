// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createRouter, createMemoryHistory } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import { shortDate } from '../format'

vi.mock('../api', () => ({
  api: { getReports: vi.fn(), getReport: vi.fn(), get: vi.fn(), patch: vi.fn(), post: vi.fn() },
  apiUrl: (p) => '/api/v1' + p,
  getToken: () => 'tok',
}))

const { api } = await import('../api')
const Report = (await import('./Report.vue')).default

// Mirrors the backend registry's inventory payload (GET /api/v1/reports/inventory):
// the shared envelope (generatedAt + currency) plus the valuation shape.
const INVENTORY = {
  generatedAt: '2026-01-01T00:00:00Z',
  currency: 'usd',
  summary: {
    totalItems: 1, totalValue: 100, insuredValue: 100, uninsuredValue: 0, insuredCount: 1,
    warranty: { lifetime: 0, active: 1, expiring: 0, expired: 0, none: 0 },
  },
  byLocation: [],
  byLabel: [],
  items: [
    {
      id: 'i1', name: 'Drill', location: 'Garage', labels: [], serialNumber: '',
      purchaseFrom: '', purchaseDate: '2025-01-01', purchasePrice: 100, quantity: 1,
      lineValue: 100, insured: true, warrantyStatus: 'active', imageId: null,
    },
  ],
}

// The GET /reports/inventory payload with data-completeness gaps, in the shape
// the backend registry sends it: every item row carries its per-item completeness
// flags, and the summary's completeness block carries one {count, items} entry
// per key fact the report treats as the shape of a complete item.
const GAP_ITEMS = [
  { id: 'i1', name: 'NoValue', location: 'Garage', labels: ['Tools'], serialNumber: '', purchaseFrom: '',
    purchaseDate: '2026-01-05T00:00:00Z', purchasePrice: 0, quantity: 1, lineValue: 0, insured: false,
    warrantyStatus: 'active', imageId: 'd1',
    completeness: { value: false, photo: true, location: true, label: true, warrantyDate: true, purchaseDate: true } },
  { id: 'i2', name: 'NoPurchaseDate', location: 'Garage', labels: ['Tools'], serialNumber: '', purchaseFrom: '',
    purchaseDate: '', purchasePrice: 20, quantity: 1, lineValue: 20, insured: true,
    warrantyStatus: 'lifetime', imageId: 'd2',
    completeness: { value: true, photo: true, location: true, label: true, warrantyDate: true, purchaseDate: false } },
  { id: 'i3', name: 'Drill', location: 'Garage', labels: ['Tools'], serialNumber: '', purchaseFrom: '',
    purchaseDate: '2026-02-05T00:00:00Z', purchasePrice: 100, quantity: 1, lineValue: 100, insured: true,
    warrantyStatus: 'lifetime', imageId: 'd3',
    completeness: { value: true, photo: true, location: true, label: true, warrantyDate: true, purchaseDate: true } },
]

function makeGapReport() {
  const completeness = {
    value: { count: 0, items: [] }, photo: { count: 0, items: [] }, location: { count: 0, items: [] },
    label: { count: 0, items: [] }, warrantyDate: { count: 0, items: [] }, purchaseDate: { count: 0, items: [] },
  }
  for (const it of GAP_ITEMS) {
    for (const key of Object.keys(it.completeness)) {
      if (!it.completeness[key]) completeness[key].count += 1, completeness[key].items.push(it.id)
    }
  }
  return {
    generatedAt: '2026-11-22T10:00:00Z',
    currency: 'usd',
    summary: {
      totalItems: GAP_ITEMS.length,
      totalValue: 120,
      insuredValue: 120,
      uninsuredValue: 0,
      insuredCount: 2,
      warranty: { lifetime: 2, active: 0, expiring: 0, expired: 0, none: 0 },
      completeness,
    },
    byLocation: [],
    byLabel: [],
    items: GAP_ITEMS,
  }
}

// The GET /reports/inventory attention rows, in the shape the backend sends:
// one deduplicated, severity-ordered row per item needing attention, carrying
// the single worst reason's gap and its due date (null when there is none).
const ATTENTION = [
  { id: 'i1', name: 'Old Drill', severity: 'expired', reasons: ['warranty_expired'], gap: 'Warranty expired on 2026-02-19', due: '2026-02-19T13:00:00+00:00' },
  { id: 'i2', name: 'Soon Drill', severity: 'expiring', reasons: ['warranty_expiring'], gap: 'Warranty expires on 2026-03-31', due: '2026-03-31T13:00:00+00:00' },
]

function makeAttentionReport(attention = ATTENTION) {
  return {
    ...makeGapReport(),
    summary: { ...makeGapReport().summary, attention },
  }
}

function makeRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/reports/:id', component: Report },
      { path: '/report', component: Report },
      { path: '/reports', component: { template: '<div/>' } },
      { path: '/items', component: { template: '<div/>' } },
      { path: '/:pathMatch(.*)*', component: { template: '<div/>' } },
    ],
  })
}

// Mirrors GET /api/v1/reports/inventory for the pieces the report view renders:
// the warranty summary counts plus the per-item warranty statuses.
function inventoryReport({ warranty = {}, items = [] } = {}) {
  const rows = items.length
    ? items
    : [
        { id: '1', name: 'Drill', location: '', labels: [], serialNumber: '', purchaseFrom: '', purchaseDate: null, purchasePrice: 100, quantity: 1, lineValue: 100, insured: true, warrantyStatus: 'active', imageId: null },
        { id: '2', name: 'Ladder', location: '', labels: [], serialNumber: '', purchaseFrom: '', purchaseDate: null, purchasePrice: 50, quantity: 2, lineValue: 100, insured: false, warrantyStatus: 'expiring', imageId: null },
      ]
  const counts = { lifetime: 0, active: 0, expiring: 0, expired: 0, none: 0 }
  for (const it of rows) counts[it.warrantyStatus] = (counts[it.warrantyStatus] || 0) + 1
  const totalValue = rows.reduce((a, i) => a + (Number(i.lineValue) || 0), 0)
  const insuredValue = rows.reduce((a, i) => a + (i.insured ? Number(i.lineValue) || 0 : 0), 0)
  return {
    generatedAt: new Date().toISOString(),
    currency: 'usd',
    summary: {
      totalItems: rows.length,
      totalValue,
      insuredValue,
      uninsuredValue: totalValue - insuredValue,
      insuredCount: rows.filter((i) => i.insured).length,
      warranty: { ...counts, ...warranty },
    },
    byLocation: [],
    byLabel: [],
    items: rows,
  }
}

async function mountReport(path = '/reports/inventory', opts = {}) {
  const router = makeRouter()
  router.push(path)
  await router.isReady()
  const pinia = createPinia()
  setActivePinia(pinia)
  const wrapper = mount(Report, { global: { plugins: [router, pinia] }, ...opts })
  await flushPromises()
  return { wrapper, router }
}

describe('Report (registry-driven)', () => {
  let wrapper

  beforeEach(() => {
    vi.resetAllMocks()
    setActivePinia(createPinia())
    api.getReport.mockResolvedValue(INVENTORY)
    wrapper = undefined
  })
  afterEach(() => { wrapper?.unmount(); vi.clearAllMocks(); vi.unstubAllGlobals() })

  it('shows the loading state while the report is in flight', async () => {
    api.getReport.mockReturnValue(new Promise(() => {}))
    const { wrapper: w } = await mountReport('/reports/inventory')
    wrapper = w
    expect(wrapper.text()).toContain('Loading the report')
  })

  it('loads the chosen registered report through the shared loader', async () => {
    const { wrapper: w } = await mountReport('/reports/inventory')
    wrapper = w
    expect(api.getReport).toHaveBeenCalledTimes(1)
    expect(api.getReport).toHaveBeenCalledWith('inventory')
    expect(wrapper.text()).toContain('Drill')
    expect(wrapper.text()).toContain('Total value')
  })

  it('defaults to the household inventory when no id is in the route', async () => {
    const { wrapper: w } = await mountReport('/report')
    wrapper = w
    expect(api.getReport).toHaveBeenCalledWith('inventory')
  })

  it('renders the valuation layout for an inventory-shaped payload', async () => {
    const { wrapper: w } = await mountReport('/reports/inventory')
    wrapper = w
    expect(wrapper.text()).toContain('Inventory report')
    expect(wrapper.text()).toContain('Insured (1 items)')
    expect(wrapper.text()).toContain('Warranty:')
  })

  it('shows the empty state when the report has no items', async () => {
    api.getReport.mockResolvedValue({
      ...INVENTORY,
      summary: { ...INVENTORY.summary, totalItems: 0, totalValue: 0, insuredValue: 0, uninsuredValue: 0, insuredCount: 0 },
    })
    const { wrapper: w } = await mountReport('/reports/inventory')
    wrapper = w
    expect(wrapper.text()).toContain('No items yet')
  })

  const ATTENTION = {
    generatedAt: '2026-01-01T00:00:00Z', currency: 'usd', title: 'Needs attention',
    description: 'Lists what needs attention.', filterable: false, filters: {},
    columns: [{ key: 'name', label: 'Item', kind: 'text' }, { key: 'state', label: 'State', kind: 'text' },
      { key: 'missing', label: 'Missing', kind: 'list' }, { key: 'date', label: 'Date', kind: 'date' },
      { key: 'value', label: 'Value', kind: 'money' }],
    rows: [
      { itemId: 'i1', name: 'Projector', state: 'Overdue', missing: ['Photo', 'Label'], date: '2026-12-23', value: 12.5 },
      { itemId: null, name: '3 more', state: 'Due soon', missing: [], date: '', value: 0 },
      // The digest's expiringSoon rows: food and medicine expiry. The table row
      // itself carries no count — the section below does, and the row's tap
      // reads the quantity from there.
      { itemId: 'i9', name: 'Milk', state: 'Expiring soon', missing: [], date: '2027-01-03', value: 0 },
      // Warranty expiry is not food expiry: this row gets no action.
      { itemId: 'i5', name: 'Kettle', state: 'Expiring soon', missing: [], date: '2027-02-01', value: 0 },
    ],
    expiringSoon: [
      { id: 'i9', name: 'Milk', expires: '2027-01-03', expired: false,
        reason: { rule: 'item_expiring_soon', params: { days: 30, expires: '2027-01-03' } }, quantity: 2 },
    ],
    warrantyExpiringSoon: [
      { id: 'i5', name: 'Kettle', expires: '2027-02-01' },
    ],
  }

  it('draws any registered report from its own columns and rows, under its own title', async () => {
    api.getReport.mockResolvedValue(ATTENTION)
    const { wrapper: w } = await mountReport('/reports/attention')
    wrapper = w
    expect(wrapper.find('h1').text()).toBe('Needs attention')
    expect(document.title).toBe('Needs attention · HomeHoard')
    expect(wrapper.findAll('thead th').map((t) => t.text())).toEqual(['Item', 'State', 'Missing', 'Date', 'Value'])
    const rows = wrapper.findAll('tbody tr')
    expect(rows[0].findAll('td').map((t) => t.text())).toEqual(
      ['Projector', 'Overdue', 'Photo, Label', shortDate('2026-12-23'), '$12.50'])
    expect(rows[0].find('a').attributes('href')).toBe('/items/i1')
    expect(rows[1].find('a').exists()).toBe(false)
    // A phone shows each cell as "Label  value".
    expect(rows[0].findAll('td')[1].attributes('data-label')).toBe('State')
    // The digest has no filters.
    expect(wrapper.find('select').exists()).toBe(false)
  })

  it('says so when a report has no rows', async () => {
    api.getReport.mockResolvedValue({ ...ATTENTION, rows: [] })
    const { wrapper: w } = await mountReport('/reports/attention')
    wrapper = w
    expect(wrapper.text()).toContain('No item belongs in this report now.')
  })

  // ── The digest's expiringSoon rows: one tap 'used it up' ──────────────────
  // The row's own link to the item stays; the tap posts the count the digest's
  // expiringSoon section carries (the flattened row carries none), the report
  // reloads and the used-up row is gone, and a refused tap (409) falls back to
  // the row's link, exactly as the restock rows do.
  const rowFor = (w, name) => w.findAll('tbody tr').find((r) => r.text().includes(name))
  const useButton = (row) => row?.findAll('button').find((b) => b.text() === 'Used it up')

  it('offers "Used it up" only on the digest\'s expiring rows', async () => {
    api.getReport.mockResolvedValue(ATTENTION)
    const { wrapper: w } = await mountReport('/reports/attention')
    wrapper = w
    expect(useButton(rowFor(w, 'Milk'))).toBeTruthy()
    // Warranty expiry (warrantyExpiringSoon) is not food expiry, and the other
    // rows are neither: no action on them.
    expect(useButton(rowFor(w, 'Kettle'))).toBeFalsy()
    expect(useButton(rowFor(w, 'Projector'))).toBeFalsy()
    expect(useButton(rowFor(w, '3 more'))).toBeFalsy()
  })

  it('posts the row\'s quantity and reloads, so the used-up row is gone', async () => {
    api.getReport.mockResolvedValue(ATTENTION)
    api.post.mockResolvedValue({ id: 'i9', quantity: 0, consumed: 2, previousOnHand: 2 })
    const { wrapper: w } = await mountReport('/reports/attention')
    wrapper = w
    // After the tap the digest no longer holds the used-up row: the backend's
    // expiring_clause drops quantity-0 items.
    api.getReport.mockResolvedValue({
      ...ATTENTION,
      rows: ATTENTION.rows.filter((r) => r.itemId !== 'i9'),
      expiringSoon: [],
    })
    await useButton(rowFor(w, 'Milk')).trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/items/i9/consume', { quantity: 2 })
    expect(api.getReport).toHaveBeenCalledTimes(2) // the report reloads after the post
    expect(w.text()).not.toContain('Milk')
  })

  it('flips a refused tap (409) to the row\'s link, as the restock rows do', async () => {
    api.getReport.mockResolvedValue(ATTENTION)
    const refused = new Error('This item is stocked in several places. To change the quantity, edit placements.')
    refused.status = 409
    api.post.mockRejectedValue(refused)
    // Attached to the document, as Restock's rows are: the fallback's focus
    // handoff needs the row to be findable in the document.
    const { wrapper: w } = await mountReport('/reports/attention', { attachTo: document.body })
    wrapper = w
    await useButton(rowFor(w, 'Milk')).trigger('click')
    await flushPromises()
    const milk = rowFor(w, 'Milk')
    expect(useButton(milk)).toBeFalsy() // the action is gone…
    const link = milk.find('a#placements-i9')
    expect(link.text()).toBe('Edit placements') // …and the row's link takes its place
    expect(link.attributes('href')).toBe('/items/i9')
    expect(document.activeElement).toBe(link.element) // focus follows the element that replaced the button
    // No reload on a refusal: the row stays until the placements are edited.
    expect(api.getReport).toHaveBeenCalledTimes(1)
    const { useUI } = await import('../stores/ui')
    const toast = useUI().toasts.at(-1)
    expect(toast.type).toBe('info')
    expect(toast.message).toContain('Milk')
  })

  describe('filters', () => {
    const FILTERED = { ...INVENTORY, title: 'Inventory', filterable: true,
      filters: { location: { id: 'g', name: 'Garage' } } }
    beforeEach(() => {
      api.getReport.mockResolvedValue(FILTERED)
      api.get.mockImplementation(async (p) => (p === '/labels' ? [{ id: 't', name: 'Tools' }]
        : [{ id: 'g', name: 'Garage', parent: null }, { id: 'b', name: 'Bench', parent: { id: 'g' } }]))
    })

    it('takes them from the URL, for the page and the CSV', async () => {
      const fetchMock = vi.fn(async () => ({ ok: false }))
      vi.stubGlobal('fetch', fetchMock)
      const { wrapper: w } = await mountReport('/reports/inventory?location=g&label=t')
      wrapper = w
      expect(api.getReport).toHaveBeenCalledWith('inventory', '?location=g&label=t')
      expect(wrapper.find('.filter-text').text()).toBe('Location: Garage, with its sub-locations')
      expect(wrapper.findAll('option').map((o) => o.text())).toContain('Garage › Bench')
      await wrapper.findAll('button').find((b) => b.text().includes('CSV')).trigger('click')
      expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/reports/inventory.csv?location=g&label=t')
    })

    it('writes a choice to the URL and loads again; Clear removes it', async () => {
      const { wrapper: w, router } = await mountReport('/reports/inventory')
      wrapper = w
      await wrapper.findAll('select')[0].setValue('b')
      await flushPromises()
      expect(router.currentRoute.value.query).toEqual({ location: 'b' })
      expect(api.getReport).toHaveBeenLastCalledWith('inventory', '?location=b')
      await wrapper.findAll('button').find((b) => b.text() === 'Clear filters').trigger('click')
      await flushPromises()
      expect(router.currentRoute.value.query).toEqual({})
      expect(api.getReport).toHaveBeenLastCalledWith('inventory')
    })

    it('can be cleared when the location is gone', async () => {
      api.getReport.mockRejectedValue(new Error('This location was deleted or never existed. Clear the location filter.'))
      const { wrapper: w } = await mountReport('/reports/inventory?location=gone')
      wrapper = w
      expect(wrapper.text()).toContain('Clear the location filter.')
      expect(wrapper.findAll('button').some((b) => b.text() === 'Clear filters')).toBe(true)
    })
  })

  it('shows the error state and retries through the shared loader', async () => {
    api.getReport.mockRejectedValue(new Error('Could not load the report.'))
    const { wrapper: w } = await mountReport('/reports/inventory')
    wrapper = w
    expect(wrapper.text()).toContain('Could not load the report.')
    const retry = wrapper.findAll('button').find((b) => b.text() === 'Retry')
    expect(retry, 'the error state offers a retry').toBeTruthy()
    await retry.trigger('click')
    await flushPromises()
    expect(api.getReport).toHaveBeenCalledTimes(2)
  })

  it('exports the CSV through the shared helper for the loaded report', async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      blob: async () => new Blob(['name,value']),
      headers: { get: () => 'attachment; filename="homehoard-inventory-report.csv"' },
    }))
    vi.stubGlobal('fetch', fetchMock)
    const createObjectURL = vi.fn(() => 'blob:mock')
    const revokeObjectURL = vi.fn()
    vi.stubGlobal('URL', { createObjectURL, revokeObjectURL })
    const clickSpy = vi.fn()
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(clickSpy)

    const { wrapper: w } = await mountReport('/reports/inventory')
    wrapper = w
    const csv = wrapper.findAll('button').find((b) => b.text().includes('CSV'))
    expect(csv, 'the report offers a CSV export').toBeTruthy()
    await csv.trigger('click')
    await flushPromises()

    expect(fetchMock).toHaveBeenCalledWith('/api/v1/reports/inventory.csv', { headers: { Authorization: 'tok' } })
    expect(createObjectURL).toHaveBeenCalledTimes(1)
    expect(clickSpy).toHaveBeenCalled()
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:mock')
  })

  it('surfaces the CSV error through the ui error toast', async () => {
    const fetchMock = vi.fn(async () => ({ ok: false, status: 500, blob: async () => new Blob([]), headers: { get: () => '' } }))
    vi.stubGlobal('fetch', fetchMock)
    const { wrapper: w } = await mountReport('/reports/inventory')
    wrapper = w
    const { useUI } = await import('../stores/ui')
    const ui = useUI()
    const errorSpy = vi.spyOn(ui, 'error').mockImplementation(() => {})
    const csv = wrapper.findAll('button').find((b) => b.text().includes('CSV'))
    await csv.trigger('click')
    await flushPromises()
    expect(errorSpy).toHaveBeenCalledWith('Cannot download the CSV file.')
  })
})

describe('Report inventory data-completeness', () => {
  let wrapper

  beforeEach(() => {
    vi.resetAllMocks()
    setActivePinia(createPinia())
    api.getReport.mockResolvedValue(makeGapReport())
    wrapper = undefined
  })
  afterEach(() => { wrapper?.unmount(); vi.clearAllMocks(); vi.unstubAllGlobals() })

  it('renders the missing-field counts from the report payload', async () => {
    const { wrapper: w } = await mountReport('/reports/inventory')
    wrapper = w
    const text = wrapper.text()
    expect(text).toContain('Missing information')
    expect(text).toContain('Missing value')
    expect(text).toContain('Missing purchase date')
    expect(text).toContain('Missing purchase date: 1')
  })

  it('links every missing gap to the item list filter', async () => {
    const { wrapper: w } = await mountReport('/reports/inventory')
    wrapper = w
    const links = wrapper.findAllComponents({ name: 'RouterLink' }).filter((l) => l.element.closest('.gap-links'))
    const gaps = []
    for (const l of links) {
      const to = l.props('to') || {}
      expect(to.path).toBe('/items')
      expect(to.query.missing).toBeTruthy()
      gaps.push(to.query.missing)
    }
    // The fixture has exactly two gaps with missing entries: an unvalued item and
    // one that never got a purchase date.
    expect(links.length).toBe(2)
    expect(gaps).toContain('value')
    expect(gaps).toContain('purchaseDate')
  })

  it('says under the totals that items without a value make them too low', async () => {
    const { wrapper: w } = await mountReport('/reports/inventory')
    wrapper = w
    expect(wrapper.text()).toMatch(/1 item has no value,\s+so the total value is too low/)
  })

  it('shows the all-complete state when nothing is missing', async () => {
    api.getReport.mockResolvedValue({
      ...makeGapReport(),
      summary: { ...makeGapReport().summary, completeness: {
        value: { count: 0, items: [] }, photo: { count: 0, items: [] }, location: { count: 0, items: [] },
        label: { count: 0, items: [] }, warrantyDate: { count: 0, items: [] }, purchaseDate: { count: 0, items: [] },
      } },
    })
    const { wrapper: w } = await mountReport('/reports/inventory')
    wrapper = w
    expect(wrapper.text()).toContain('No information missing')
  })

  // ---- row reasons and the listing header ------------------------------------

  it('explains a flagged row in a text line under its name', async () => {
    // Frozen at 2026-12-09, so the 2026-12-20 expiry is 11 days out.
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date(2026, 11, 9, 12, 0))
    try {
      const report = makeGapReport()
      report.items = [
        { ...report.items[0], warrantyStatus: 'expiring',
          reason: { rule: 'warranty_expiring_soon', params: { days: 60, expires: '2026-12-20' } } },
        ...report.items.slice(1),
      ]
      api.getReport.mockResolvedValue(report)
      const { wrapper: w } = await mountReport('/reports/inventory')
      wrapper = w
      const rows = wrapper.find('table.items').findAll('tbody tr')
      expect(rows[0].find('.row-reason').text()).toBe(
        'Warranty expires in 11 days (within 60-day window)')
      // A row without a reason renders exactly as before: no reason element.
      expect(rows[1].find('.row-reason').exists()).toBe(false)
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('Report inventory attention', () => {
  let wrapper

  beforeEach(() => {
    vi.resetAllMocks()
    setActivePinia(createPinia())
    wrapper = undefined
  })
  afterEach(() => { wrapper?.unmount(); vi.clearAllMocks(); vi.unstubAllGlobals() })

  it('renders the ranked attention rows with severity chip, gap, due date and item link', async () => {
    api.getReport.mockResolvedValue(makeAttentionReport())
    const { wrapper: w } = await mountReport('/reports/inventory')
    wrapper = w
    const text = wrapper.text()

    // Section heading.
    expect(text).toContain('Needs attention')
    // Ranked rows: item names.
    expect(text).toContain('Old Drill')
    expect(text).toContain('Soon Drill')

    // Severity chips per row (expired / expiring), through the shared label util.
    const chips = wrapper.findAll('span.chip').map((c) => c.text())
    expect(chips).toContain('Expired')
    expect(chips).toContain('Expiring soon')

    // The specific gap per row.
    expect(text).toContain('Warranty expired on 2026-02-19')
    expect(text).toContain('Warranty expires on 2026-03-31')

    // One-click link to the item for each ranked row.
    const links = wrapper.findAllComponents({ name: 'RouterLink' })
    const targets = links.map((l) => l.props('to'))
    expect(targets).toContain('/items/i1')
    expect(targets).toContain('/items/i2')
  })

  it('does not mix items that only lack information with the alerts', async () => {
    const gap = (id) => ({ id, name: 'Thing ' + id, severity: 'incomplete', reasons: ['incomplete_key_facts'], gap: 'No warranty', due: null })
    api.getReport.mockResolvedValue(makeAttentionReport([
      { id: 'p', name: 'Projector', severity: 'overdue', reasons: ['checkout_overdue', 'incomplete_key_facts'],
        gap: 'Lent out to Sam. Due back on 2026-12-23', due: '2026-12-23' }, gap('a'), gap('b')]))
    const { wrapper: w } = await mountReport('/reports/inventory')
    wrapper = w
    const rows = wrapper.findAll('.attention-list li')
    expect(rows).toHaveLength(1)
    expect(rows[0].text()).toContain('Overdue')
    expect(wrapper.text()).not.toContain('Incomplete')
    // They are counted apart, and the gap that makes the total wrong comes first.
    expect(wrapper.findAll('.gap-links a')[0].text()).toBe('Missing value: 1')
    wrapper.unmount()
    api.getReport.mockResolvedValue(makeAttentionReport([gap('a')]))
    wrapper = (await mountReport('/reports/inventory')).wrapper
    expect(wrapper.text()).toContain('Nothing needs attention')
  })

  it('marks an item as insured from the list, with Undo', async () => {
    const { useUI } = await import('../stores/ui')
    const report = (insured) => ({ ...makeGapReport(), items: GAP_ITEMS.map((i) => (i.id === 'i1' ? { ...i, insured } : i)) })
    api.getReport.mockResolvedValue(report(false))
    wrapper = (await mountReport('/reports/inventory')).wrapper
    const box = () => wrapper.get('input[aria-label="NoValue is insured"]')
    expect(box().element.checked).toBe(false)

    api.getReport.mockResolvedValue(report(true))
    await box().setValue(true)
    await flushPromises()
    expect(api.patch).toHaveBeenLastCalledWith('/items/i1', { insured: true })
    expect(box().element.checked).toBe(true)
    expect(wrapper.find('.report').exists()).toBe(true) // no loading card in between

    api.getReport.mockResolvedValue(report(false))
    await useUI().toasts.at(-1).action.run()
    await flushPromises()
    expect(api.patch).toHaveBeenLastCalledWith('/items/i1', { insured: false })
    expect(box().element.checked).toBe(false)

    api.patch.mockRejectedValueOnce(new Error('Backup in progress.'))
    await box().setValue(true)
    await flushPromises()
    expect(box().element.checked).toBe(false) // never shows what the server refused
    expect(useUI().toasts.at(-1).message).toContain('Backup in progress.')
  })

  it('narrows Missing information to one gap, and no other report', async () => {
    api.get.mockResolvedValue([])
    api.getReport.mockResolvedValue({ filterable: true, filters: { missing: { id: 'value' } }, columns: [], rows: [] })
    wrapper = (await mountReport('/reports/completeness?missing=value')).wrapper
    expect(api.getReport).toHaveBeenLastCalledWith('completeness', '?missing=value')
    expect(wrapper.find('.filter-text').text()).toBe('Missing value')
    const select = wrapper.findAll('select').at(-1)
    await select.setValue('photo')
    await flushPromises()
    expect(api.getReport).toHaveBeenLastCalledWith('completeness', '?missing=photo')
    wrapper.unmount()
    api.getReport.mockResolvedValue({ ...makeGapReport(), filterable: true, filters: {} })
    wrapper = (await mountReport('/reports/inventory?missing=value')).wrapper
    expect(api.getReport).toHaveBeenLastCalledWith('inventory')
    expect(wrapper.findAll('.report-filter')).toHaveLength(2)
  })

  it('shows the all-clear line when nothing needs attention', async () => {
    api.getReport.mockResolvedValue(makeAttentionReport([]))
    const { wrapper: w } = await mountReport('/reports/inventory')
    wrapper = w
    expect(wrapper.text()).toContain('Nothing needs attention')
  })
})

// The inventory payload's "expiring" section: warranties and checkouts falling
// due, bucketed by calendar urgency against the household's local today. The
// backend builds it from the same items the item rows come from, so every entry
// has a row here and the counts match the entries.
const DUE_ITEMS = [
  { id: 'i7', name: 'Old toaster', location: '', labels: [], serialNumber: '', purchaseFrom: '',
    purchaseDate: '2024-01-02', purchasePrice: 100, quantity: 1, lineValue: 100,
    insured: false, warrantyStatus: 'expired', imageId: null },
  { id: 'i9', name: 'Camera lens', location: '', labels: [], serialNumber: '', purchaseFrom: '',
    purchaseDate: '2024-01-02', purchasePrice: 100, quantity: 1, lineValue: 100,
    insured: false, warrantyStatus: 'none', imageId: null },
  { id: 'i12', name: 'Cordless drill', location: '', labels: [], serialNumber: '', purchaseFrom: '',
    purchaseDate: '2024-01-02', purchasePrice: 100, quantity: 1, lineValue: 100,
    insured: false, warrantyStatus: 'active', imageId: null },
  { id: 'i3', name: 'Sewing machine', location: '', labels: [], serialNumber: '', purchaseFrom: '',
    purchaseDate: '2024-01-02', purchasePrice: 100, quantity: 1, lineValue: 100,
    insured: false, warrantyStatus: 'expiring', imageId: null },
]

const DUE_SOON = {
  counts: { expired: 2, thisWeek: 1, thisMonth: 1 },
  items: [
    { id: 'i9', name: 'Camera lens', kind: 'checkoutDue', due: '2026-12-08', bucket: 'expired' },
    { id: 'i7', name: 'Old toaster', kind: 'warranty', due: '2026-12-09', bucket: 'expired' },
    { id: 'i12', name: 'Cordless drill', kind: 'checkoutDue', due: '2026-12-12', bucket: 'thisWeek' },
    { id: 'i3', name: 'Sewing machine', kind: 'warranty', due: '2026-12-28', bucket: 'thisMonth' },
  ],
}

function makeDueReport(expiring) {
  return {
    generatedAt: '2026-12-10T08:00:00+00:00',
    currency: 'usd',
    summary: {
      totalItems: DUE_ITEMS.length, totalValue: 400, insuredValue: 0, uninsuredValue: 400,
      insuredCount: 0,
      warranty: { lifetime: 0, active: 1, expiring: 1, expired: 1, none: 1 },
    },
    byLocation: [],
    byLabel: [],
    ...(expiring === undefined ? {} : { expiring }),
    items: DUE_ITEMS,
  }
}

describe('Report inventory needs attention (due soon)', () => {
  let wrapper

  beforeEach(() => {
    vi.resetAllMocks()
    setActivePinia(createPinia())
    api.getReport.mockResolvedValue(makeDueReport(DUE_SOON))
    wrapper = undefined
  })
  afterEach(() => { wrapper?.unmount(); vi.clearAllMocks(); vi.unstubAllGlobals() })

  it('renders the three due-soon counts from one report fetch', async () => {
    const { wrapper: w } = await mountReport('/reports/inventory')
    wrapper = w
    expect(api.getReport).toHaveBeenCalledTimes(1)

    const card = wrapper.get('.needs-attention')
    expect(card.findAll('.sum .v').map((n) => n.text())).toEqual(['2', '1', '1'])
    expect(card.findAll('.sum .l').map((n) => n.text()))
      .toEqual(['Expired or overdue', 'This week', 'This month'])
  })

  it('lists due items with kind, due date and bucket, linking to the item', async () => {
    const { wrapper: w } = await mountReport('/reports/inventory')
    wrapper = w
    const card = wrapper.get('.needs-attention')
    expect(card.findAll('thead th').map((th) => th.text()))
      .toEqual(['Item', 'Kind', 'Date', 'State'])

    const rows = card.findAll('tbody tr')
    expect(rows).toHaveLength(4)
    const rowFor = (name) => rows.find((r) => r.text().includes(name))

    const toaster = rowFor('Old toaster')
    expect(toaster.text()).toContain('Warranty')
    expect(toaster.text()).toContain('Expired')
    expect(toaster.find('a').attributes('href')).toBe('/items/i7')
    // Cells: item, kind, due date, bucket — the date renders, not an em dash.
    expect(toaster.findAll('td')[2].text()).toContain('2026')

    const drill = rowFor('Cordless drill')
    expect(drill.text()).toContain('Lent out')
    expect(drill.text()).toContain('This week')
    expect(drill.find('a').attributes('href')).toBe('/items/i12')

    // A loan past its date is overdue, the dashboard's word, never "Expired".
    const lens = rowFor('Camera lens')
    expect(lens.text()).toContain('Overdue')
    expect(lens.text()).not.toContain('Expired')
  })

  it('shows a single Nothing due line when all three counts are zero', async () => {
    api.getReport.mockResolvedValue(makeDueReport({ counts: { expired: 0, thisWeek: 0, thisMonth: 0 }, items: [] }))
    const { wrapper: w } = await mountReport('/reports/inventory')
    wrapper = w
    const card = wrapper.get('.needs-attention')
    expect(card.findAll('.sum .v').map((n) => n.text())).toEqual(['0', '0', '0'])
    expect(card.text()).toContain('Nothing due')
    expect(card.find('table').exists()).toBe(false)
  })

  it('renders an older payload without the expiring section without breaking', async () => {
    api.getReport.mockResolvedValue(makeDueReport(undefined))
    const { wrapper: w } = await mountReport('/reports/inventory')
    wrapper = w
    expect(wrapper.find('.report').exists()).toBe(true)
    expect(wrapper.text()).toContain('By location')
    const card = wrapper.get('.needs-attention')
    expect(card.findAll('.sum .v').map((n) => n.text())).toEqual(['0', '0', '0'])
    expect(card.text()).toContain('Nothing due')
  })
})

// The PR's plain-language severity labels, exercised through the registry-driven
// loader the report now uses (GET /reports/inventory via the shared loader).
describe('Report plain-language severity labels', () => {
  let wrapper

  beforeEach(() => {
    vi.resetAllMocks()
    setActivePinia(createPinia())
    api.getReport.mockResolvedValue(inventoryReport({ warranty: { lifetime: 0, active: 1, expiring: 1, expired: 0, none: 0 } }))
    wrapper = undefined
  })
  afterEach(() => { wrapper?.unmount(); vi.clearAllMocks(); vi.unstubAllGlobals() })

  it('announces the report’s overall completeness / severity via a polite live region', async () => {
    const { wrapper: w } = await mountReport('/reports/inventory')
    wrapper = w
    const live = wrapper.find('[aria-live="polite"]')
    expect(live.exists()).toBe(true)
    expect(live.attributes('aria-live')).toBe('polite')
    // Visually hidden, but announced: the report’s overall severity summary.
    expect(live.classes()).toContain('visually-hidden')
    // 1 warranty expiring soon out of 2 total warranties.
    expect(live.text()).toBe('Inventory report: 1 warranty needs attention')
  })

  it('renders a visible plain-language severity label on every colored status chip', async () => {
    const { wrapper: w } = await mountReport('/reports/inventory')
    wrapper = w
    const chips = wrapper.findAll('.chip')
    const texts = chips.map((c) => c.text().trim())
    // The covered aggregate keeps its plain-language word; the status chips
    // each say what is counted.
    expect(texts.join(' ')).toContain('covered')
    expect(texts).toContain('1 expiring soon')
    expect(texts).toContain('0 expired')
    expect(texts).toContain('0 with no warranty date')
  })

  it('renders each item’s warranty status as a visible plain-language label', async () => {
    const { wrapper: w } = await mountReport('/reports/inventory')
    wrapper = w
    const statuses = wrapper.findAll('tbody tr td span').map((s) => s.text().trim())
    expect(statuses).toContain('Active')
    expect(statuses).toContain('Expiring soon')
  })
})
