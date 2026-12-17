// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createRouter, createMemoryHistory } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import { shortDate } from '../format'

vi.mock('../api', () => ({
  api: { getReports: vi.fn(), getReport: vi.fn() },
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
      // The ReportRow contract fields the registry serializer rides along on
      // every inventory row — the item table renders from these.
      item_ref: 'item:i1', title: 'Drill', status_label: 'Active',
      status_tone: 'ok', reason: 'Covered until 2026-06-01.', action_url: '/#/items/i1',
    },
  ],
}

// A narrower registry payload (attention digest): no valuation shape, so it takes
// the "no printable layout yet" branch instead of the inventory template.
const DIGEST = { generatedAt: '2026-01-01T00:00:00Z', currency: 'usd', isEmpty: false, counts: {} }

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
  { id: 'i1', name: 'Old Drill', severity: 'expired', reasons: ['warranty_expired'], gap: 'warranty expired on 2026-02-19', due: '2026-02-19T13:00:00+00:00' },
  { id: 'i2', name: 'Soon Drill', severity: 'expiring', reasons: ['warranty_expiring'], gap: 'warranty expires on 2026-03-31', due: '2026-03-31T13:00:00+00:00' },
]

function makeAttentionReport(attention = ATTENTION) {
  return {
    ...makeGapReport(),
    summary: { ...makeGapReport().summary, attention },
  }
}


// GET /reports/inventory answers an item row carrying the ReportRow contract
// (item_ref/title/status_label/status_tone/reason/action_url) plus the
// valuation keys the report itself prints.
const ROW = {
  id: 'i1',
  item_ref: 'item:i1',
  title: 'Drill',
  status_label: 'Expired',
  status_tone: 'bad',
  reason: 'Warranty expired 2026-08-01.',
  action_url: '/#/items/i1',
  location: 'Garage',
  serialNumber: '',
  purchaseDate: '2026-01-01T00:00:00',
  purchasePrice: 100,
  quantity: 1,
  lineValue: 100,
  insured: true,
}

const REPORT = {
  generatedAt: '2026-11-23T08:00:00Z',
  currency: 'usd',
  summary: {
    totalItems: 1,
    totalValue: 100,
    insuredValue: 100,
    uninsuredValue: 0,
    insuredCount: 1,
    warranty: { lifetime: 0, active: 0, expiring: 0, expired: 1, none: 0 },
  },
  byLocation: [],
  byLabel: [],
  items: [ROW],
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

async function mountReport(path = '/reports/inventory') {
  const router = makeRouter()
  router.push(path)
  await router.isReady()
  const pinia = createPinia()
  setActivePinia(pinia)
  const wrapper = mount(Report, { global: { plugins: [router, pinia] } })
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
    expect(wrapper.text()).toContain('Loading your inventory report')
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

  it('renders the fallback for a registered report without a printable layout', async () => {
    api.getReport.mockResolvedValue(DIGEST)
    const { wrapper: w } = await mountReport('/reports/attention')
    wrapper = w
    expect(api.getReport).toHaveBeenCalledWith('attention')
    expect(wrapper.text()).toContain('This report has no printable layout yet.')
  })

  it('renders the item data-completeness report through the shared loader', async () => {
    const COMPLETENESS = {
      generatedAt: '2026-01-01T00:00:00Z', currency: 'usd',
      summary: { totalItems: 1, missing: { hasValue: 1, hasPhoto: 0, hasLocation: 0, hasLabel: 0, hasWarranty: 1, hasPurchaseDate: 0 } },
      fields: [],
      items: [],
    }
    api.getReport.mockResolvedValue(COMPLETENESS)
    const { wrapper: w } = await mountReport('/reports/completeness')
    wrapper = w
    expect(api.getReport).toHaveBeenCalledWith('completeness')
    expect(wrapper.text()).toContain('This report has no printable layout yet.')
  })

  it('renders the stale items report through the shared loader', async () => {
    const STALE = {
      generatedAt: '2026-01-01T00:00:00Z', currency: 'usd',
      summary: { totalItems: 1, staleCount: 1, warranty: { lifetime: 0, active: 0, expiring: 0, expired: 1, none: 0 } },
      items: [],
    }
    api.getReport.mockResolvedValue(STALE)
    const { wrapper: w } = await mountReport('/reports/stale')
    wrapper = w
    expect(api.getReport).toHaveBeenCalledWith('stale')
    expect(wrapper.text()).toContain('This report has no printable layout yet.')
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
    expect(errorSpy).toHaveBeenCalledWith('Could not download the CSV.')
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
    expect(text).toContain('Data completeness')
    expect(text).toContain('Missing value')
    expect(text).toContain('Missing purchase date')
    expect(text).toContain('1 missing')
  })

  it('links every missing gap to the item list filter', async () => {
    const { wrapper: w } = await mountReport('/reports/inventory')
    wrapper = w
    const links = wrapper.findAllComponents({ name: 'RouterLink' })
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
    expect(wrapper.text()).toContain('All key facts present')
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
    expect(text).toContain('Attention')
    // Ranked rows: item names.
    expect(text).toContain('Old Drill')
    expect(text).toContain('Soon Drill')

    // Severity chips per row (expired / expiring), through the shared wlabel.
    const chips = wrapper.findAll('span.chip').map((c) => c.text())
    expect(chips).toContain('Expired')
    expect(chips).toContain('Expiring soon')

    // The specific gap per row.
    expect(text).toContain('warranty expired on 2026-02-19')
    expect(text).toContain('warranty expires on 2026-03-31')

    // Due date per row, formatted through the shared shortDate helper.
    expect(text).toContain(shortDate('2026-02-19T13:00:00+00:00'))
    expect(text).toContain(shortDate('2026-03-31T13:00:00+00:00'))

    // One-click link to the item for each ranked row.
    const links = wrapper.findAllComponents({ name: 'RouterLink' })
    const targets = links.map((l) => l.props('to'))
    expect(targets).toContain('/items/i1')
    expect(targets).toContain('/items/i2')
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
      .toEqual(['Expired', 'This week', 'This month'])
  })

  it('lists due items with kind, due date and bucket, linking to the item', async () => {
    const { wrapper: w } = await mountReport('/reports/inventory')
    wrapper = w
    const card = wrapper.get('.needs-attention')
    expect(card.findAll('thead th').map((th) => th.text()))
      .toEqual(['Item', 'Kind', 'Due date', 'Bucket'])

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
    expect(drill.text()).toContain('Checkout due')
    expect(drill.text()).toContain('This week')
    expect(drill.find('a').attributes('href')).toBe('/items/i12')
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

describe('Report view', () => {
  let wrapper

  beforeEach(() => {
    vi.resetAllMocks()
    setActivePinia(createPinia())
    // happy-dom in this environment exposes no localStorage; the UI store reads
    // it while creating its state, so give it a minimal stand-in.
    vi.stubGlobal('localStorage', { getItem: () => null, setItem: () => {}, removeItem: () => {} })
    api.getReport.mockResolvedValue(REPORT)
    wrapper = undefined
  })
  afterEach(() => { wrapper?.unmount(); vi.clearAllMocks(); vi.unstubAllGlobals() })

  it('renders each item row from the ReportRow fields', async () => {
    const { wrapper: w } = await mountReport('/report')
    wrapper = w
    const row = w.findAll('tbody tr').find((r) => r.text().includes('Drill'))
    expect(row).toBeTruthy()
    expect(row.text()).toContain('Expired')
    expect(row.text()).toContain('Warranty expired 2026-08-01.')
  })

  it('reads the status label and tone from the row, not a per-surface map', async () => {
    const { wrapper: w } = await mountReport('/report')
    wrapper = w
    const badge = w.find('tbody .badge')
    expect(badge.text()).toBe('Expired')
    expect(badge.classes()).toContain('badge')
    expect(badge.classes()).toContain('bad')
  })

  it('links the row through its action_url instead of building a path', async () => {
    const { wrapper: w } = await mountReport('/report')
    wrapper = w
    const link = w.find('tbody a')
    expect(link.attributes('href')).toBe('/#/items/i1')
  })
})
