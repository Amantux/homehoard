// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'
import { shortDate } from '../format'

vi.mock('../api', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), del: vi.fn() },
  apiUrl: (path) => '/api/v1' + path,
  getToken: () => null,
}))

vi.mock('../stores/ui', () => ({
  // Minimal stand-in: the report never touches toasts/confirm/session state,
  // and stubbing the store keeps the happy-dom env free of localStorage.
  useUI: () => ({ toasts: [], error: () => {}, dismiss: () => {}, toast: () => {} }),
}))

const { api } = await import('../api')
const { useUI } = await import('../stores/ui')
const Report = (await import('./Report.vue')).default

// The GET /reports/inventory attention rows, in the shape the backend sends:
// one deduplicated, severity-ordered row per item needing attention, carrying
// the single worst reason's gap and its due date (null when there is none).
const ATTENTION = [
  { id: 'i1', name: 'Old Drill', severity: 'expired', reasons: ['warranty_expired'], gap: 'warranty expired on 2026-02-19', due: '2026-02-19T13:00:00+00:00' },
  { id: 'i2', name: 'Soon Drill', severity: 'expiring', reasons: ['warranty_expiring'], gap: 'warranty expires on 2026-03-31', due: '2026-03-31T13:00:00+00:00' },
]

// The GET /reports/inventory item rows, in the shape the backend sends: each
// carries the per-item completeness flags (the key facts the report treats as
// the shape of a complete item), and the two ranked attention rows above line
// up with the same ids and names.
const ITEMS = [
  { id: 'i1', name: 'Old Drill', location: 'Garage', labels: ['Tools'], serialNumber: '', purchaseFrom: '',
    purchaseDate: '2026-01-01T00:00:00Z', purchasePrice: 0, quantity: 1, lineValue: 0, insured: true,
    warrantyStatus: 'expired', imageId: null,
    completeness: { value: false, photo: true, location: true, label: true, warrantyDate: true, purchaseDate: true } },
  { id: 'i2', name: 'Soon Drill', location: 'Garage', labels: ['Tools'], serialNumber: '', purchaseFrom: '',
    purchaseDate: '', purchasePrice: 25, quantity: 1, lineValue: 25, insured: false,
    warrantyStatus: 'expiring', imageId: null,
    completeness: { value: true, photo: true, location: true, label: true, warrantyDate: true, purchaseDate: false } },
  { id: 'i3', name: 'Drill', location: 'Garage', labels: ['Tools'], serialNumber: '', purchaseFrom: '',
    purchaseDate: '2026-02-05T00:00:00Z', purchasePrice: 100, quantity: 1, lineValue: 100, insured: true,
    warrantyStatus: 'lifetime', imageId: 'd3',
    completeness: { value: true, photo: true, location: true, label: true, warrantyDate: true, purchaseDate: true } },
]

function makeReport(attention = ATTENTION) {
  // The summary's completeness block carries one {count, items} entry per key
  // fact, derived from the rows so flags and counts can never disagree.
  const completeness = {
    value: { count: 0, items: [] }, photo: { count: 0, items: [] }, location: { count: 0, items: [] },
    label: { count: 0, items: [] }, warrantyDate: { count: 0, items: [] }, purchaseDate: { count: 0, items: [] },
  }
  for (const it of ITEMS) {
    for (const key of Object.keys(it.completeness)) {
      if (!it.completeness[key]) completeness[key].count += 1, completeness[key].items.push(it.id)
    }
  }
  return {
    generatedAt: '2026-11-22T10:00:00Z',
    currency: 'usd',
    summary: {
      totalItems: ITEMS.length,
      totalValue: 125,
      insuredValue: 100,
      uninsuredValue: 25,
      insuredCount: 2,
      warranty: { lifetime: 1, active: 0, expiring: 1, expired: 1, none: 0 },
      completeness,
      attention,
    },
    byLocation: [],
    byLabel: [],
    items: ITEMS,
  }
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

describe('Report inventory report', () => {
  let wrapper
  let attention = ATTENTION

  async function mountReport() {
    const pinia = createPinia()
    setActivePinia(pinia)
    useUI()
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/report', component: Report },
        { path: '/items', component: { render: () => null } },
        { path: '/:rest(.*)*', component: { render: () => null } },
      ],
    })
    router.push('/report')
    await router.isReady()
    const w = mount(Report, { global: { plugins: [pinia, router] }, attachTo: document.body })
    await flushPromises()
    return w
  }

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.resetAllMocks()
    vi.stubGlobal('localStorage', { getItem: () => null, setItem() {}, removeItem() {} })
    api.get.mockImplementation(async (url) =>
      url === '/reports/inventory' ? makeReport(attention) : [])
  })
  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it('shows the loading state while the report is in flight', async () => {
    api.get.mockReturnValue(new Promise(() => {}))
    wrapper = await mountReport()
    expect(wrapper.text()).toContain('Loading your inventory report')
  })

  it('shows the error state and can retry', async () => {
    api.get.mockRejectedValue(new Error('boom'))
    wrapper = await mountReport()
    expect(wrapper.text()).toContain('Couldn’t load the report.')
    expect(wrapper.text()).toContain('boom')
    const retry = wrapper.findAll('button').find((b) => b.text().includes('Retry'))
    expect(retry).toBeTruthy()
    await retry.trigger('click')
    await flushPromises()
    expect(api.get).toHaveBeenCalledTimes(2)
  })

  it('shows the empty state when the group has no items', async () => {
    api.get.mockImplementation(async () => ({ summary: { totalItems: 0 } }))
    wrapper = await mountReport()
    expect(wrapper.text()).toContain('No items yet')
  })

  it('renders the missing-field counts from the report payload', async () => {
    wrapper = await mountReport()
    const text = wrapper.text()
    expect(text).toContain('Data completeness')
    expect(text).toContain('Missing value')
    expect(text).toContain('Missing purchase date')
    expect(text).toContain('1 missing')
  })

  it('links every missing gap to the item list filter', async () => {
    wrapper = await mountReport()
    // The attention rows also link, straight to an item as a plain path; the
    // gap links are the object-form ones pointing at the filtered item list.
    const gapLinks = wrapper.findAllComponents({ name: 'RouterLink' })
      .filter((l) => typeof l.props('to') !== 'string')
    const gaps = []
    for (const l of gapLinks) {
      const to = l.props('to') || {}
      expect(to.path).toBe('/items')
      expect(to.query.missing).toBeTruthy()
      gaps.push(to.query.missing)
    }
    // The fixture has exactly two gaps with missing entries: an unvalued item and
    // one that never got a purchase date.
    expect(gapLinks.length).toBe(2)
    expect(gaps).toContain('value')
    expect(gaps).toContain('purchaseDate')
  })

  it('shows the all-complete state when nothing is missing', async () => {
    api.get.mockImplementation(async () => ({
      ...makeReport(),
      summary: { ...makeReport().summary, completeness: {
        value: { count: 0, items: [] }, photo: { count: 0, items: [] }, location: { count: 0, items: [] },
        label: { count: 0, items: [] }, warrantyDate: { count: 0, items: [] }, purchaseDate: { count: 0, items: [] },
      } },
    }))
    wrapper = await mountReport()
    expect(wrapper.text()).toContain('All key facts present')
  })
  it('renders the ranked attention rows with severity chip, gap, due date and item link', async () => {
    wrapper = await mountReport()
    const text = wrapper.text()

    // Section heading.
    expect(text).toContain('Attention')
    // Ranked rows: item names.
    expect(text).toContain('Old Drill')
    expect(text).toContain('Soon Drill')

    // Severity chips per row (expired / expiring), through the shared label util.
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

  it('shows the empty state when nothing needs attention', async () => {
    attention = []
    wrapper = await mountReport()
    expect(wrapper.text()).toContain('Nothing needs attention')
  })
})

describe('Report', () => {
  let wrapper, router

  beforeEach(async () => {
    vi.resetAllMocks()
    api.get.mockImplementation(async (url) => {
      if (url === '/reports/inventory') return inventoryReport({ warranty: { lifetime: 0, active: 1, expiring: 1, expired: 0, none: 0 } })
      throw new Error('Unexpected api.get: ' + url)
    })
    router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: Report },
        { path: '/:rest(.*)*', component: { render: () => null } },
      ],
    })
    router.push('/')
    await router.isReady()
    wrapper = mount(Report, { global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
  })

  afterEach(() => {
    wrapper.unmount()
    vi.clearAllMocks()
  })

  it('announces the report’s overall completeness / severity via a polite live region', () => {
    const live = wrapper.find('[aria-live="polite"]')
    expect(live.exists()).toBe(true)
    expect(live.attributes('aria-live')).toBe('polite')
    // Visually hidden, but announced: the report’s overall severity summary.
    expect(live.classes()).toContain('visually-hidden')
    // 1 warranty expiring soon out of 2 total warranties.
    expect(live.text()).toBe('Inventory report: 1 warranty needs attention')
  })

  it('renders a visible plain-language severity label on every colored status chip', () => {
    const chips = wrapper.findAll('.chip')
    const texts = chips.map((c) => c.text().trim())
    // The covered aggregate keeps its plain-language word; the status chips
    // read the shared util’s plain-language label, e.g. "1 Expiring soon".
    expect(texts.join(' ')).toContain('covered')
    expect(texts).toContain('1 Expiring soon')
    expect(texts).toContain('0 Expired')
    expect(texts).toContain('0 None')
  })

  it('renders each item’s warranty status as a visible plain-language label', () => {
    const statuses = wrapper.findAll('tbody tr td span').map((s) => s.text().trim())
    expect(statuses).toContain('Active')
    expect(statuses).toContain('Expiring soon')
  })
})