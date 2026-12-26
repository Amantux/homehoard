// @vitest-environment happy-dom
import { describe, it, expect, vi, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'
import { RESURFACED_ANNOUNCED } from '../storageKeys'

// Resurface-date (snooze) on the item edit form. The wire field is
// resurfaceDate (ISO string or null): the loaded value shows in a date input
// sliced to YYYY-MM-DD, saving sends the picked date, and a cleared input
// sends null — the server's explicit unsnooze.
function itemFixture(overrides = {}) {
  return {
    id: 'i1', name: 'Drill', assetId: 'A-001', description: '', notes: '',
    quantity: 1, insured: false, archived: false,
    serialNumber: '', modelNumber: '', manufacturer: '', barcode: '',
    purchaseFrom: '', purchasePrice: 0, purchaseDate: null, warrantyExpires: null,
    lifetimeWarranty: false, warrantyDetails: '',
    minQuantity: null, targetQuantity: null,
    resurfaceDate: '2026-06-01T00:00:00+00:00',
    labels: [], attachments: [], holdings: [],
    bin: null, location: null, placementCount: 1,
    checkedOut: false, checkedOutTo: null, checkedOutAt: null, checkoutDue: null,
    checkoutHistory: [],
    ...overrides,
  }
}

vi.mock('../api', () => ({
  api: {
    get: vi.fn(), put: vi.fn(), post: vi.fn(),
    patch: vi.fn(), del: vi.fn(), upload: vi.fn(),
  },
  apiUrl: (p) => p,
  getToken: () => null,
}))

const { api } = await import('../api')
const { useUI } = await import('../stores/ui')
const ItemDetail = (await import('./ItemDetail.vue')).default

async function mountDetail(fixture) {
  api.get.mockImplementation(async (url) => {
    if (url === '/items/i1') return fixture
    if (url === '/items/i1/path') return []
    if (url === '/items/i1/maintenance') return { entries: [], costTotal: 0 }
    if (url === '/groups') return { currency: 'USD' }
    if (url === '/currency') return [{ code: 'USD', symbol: '$' }]
    return []
  })
  api.put.mockImplementation(async (url, body) => ({ ...fixture, ...body }))
  const pinia = createPinia()
  setActivePinia(pinia)
  useUI()
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/items/:id', component: ItemDetail },
      { path: '/:rest(.*)*', component: { render: () => null } },
    ],
  })
  router.push('/items/i1')
  await router.isReady()
  const wrapper = mount(ItemDetail, {
    global: { plugins: [pinia, router], stubs: { QrPanel: true, PhotoCapture: true } },
    attachTo: document.body,
  })
  await flushPromises()
  return wrapper
}

// The edit form binds the date input the same way as purchaseDate /
// warrantyExpires: :value=dateInput(...) for display, @input writes the raw
// YYYY-MM-DD back onto the item.
function resurfaceInput(wrapper) {
  const label = wrapper.findAll('label').find((l) => l.text().includes('Resurface date'))
  expect(label, 'resurface-date field is rendered in the edit form').toBeTruthy()
  return label.find('input[type="date"]')
}

async function openEdit(wrapper) {
  await wrapper.findAll('button').find((b) => b.text() === 'Edit').trigger('click')
  await flushPromises()
}

describe('ItemDetail resurface-date (snooze) input', () => {
  let wrapper
  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
  })

  it('shows a loaded resurfaceDate sliced to YYYY-MM-DD', async () => {
    wrapper = await mountDetail(itemFixture())
    await openEdit(wrapper)
    expect(resurfaceInput(wrapper).element.value).toBe('2026-06-01')
  })

  it('shows an empty input when the item is not snoozed', async () => {
    wrapper = await mountDetail(itemFixture({ resurfaceDate: null }))
    await openEdit(wrapper)
    expect(resurfaceInput(wrapper).element.value).toBe('')
  })

  it('saves the picked date', async () => {
    wrapper = await mountDetail(itemFixture())
    await openEdit(wrapper)
    await resurfaceInput(wrapper).setValue('2027-01-15')
    await wrapper.findAll('button').find((b) => b.text() === 'Save').trigger('click')
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith(
      '/items/i1',
      expect.objectContaining({ resurfaceDate: '2027-01-15' }))
  })

  it('clearing the input saves null (unsnooze)', async () => {
    wrapper = await mountDetail(itemFixture())
    await openEdit(wrapper)
    await resurfaceInput(wrapper).setValue('')
    await wrapper.findAll('button').find((b) => b.text() === 'Save').trigger('click')
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith(
      '/items/i1',
      expect.objectContaining({ resurfaceDate: null }))
  })
})

// Re-arm: saving the item with a non-null resurface date (snoozed again —
// including a date already in the past) removes it from this browser's
// announced set, so the next resurfacing announces again. Clearing to null
// needs no re-arm: a null date never announces.
describe('ItemDetail re-arms the resurface announcement on re-snooze', () => {
  let wrapper
  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    localStorage.removeItem(RESURFACED_ANNOUNCED)
  })

  it('a save with a non-null resurface date removes the item from the announced set', async () => {
    localStorage.setItem(RESURFACED_ANNOUNCED, JSON.stringify(['i1', 'i2']))
    wrapper = await mountDetail(itemFixture())
    await openEdit(wrapper)
    await resurfaceInput(wrapper).setValue('2027-01-15')
    await wrapper.findAll('button').find((b) => b.text() === 'Save').trigger('click')
    await flushPromises()
    expect(JSON.parse(localStorage.getItem(RESURFACED_ANNOUNCED))).toEqual(['i2'])
  })

  it('a save that unsnoozes (null) leaves the announced set alone', async () => {
    localStorage.setItem(RESURFACED_ANNOUNCED, JSON.stringify(['i1']))
    wrapper = await mountDetail(itemFixture())
    await openEdit(wrapper)
    await resurfaceInput(wrapper).setValue('')
    await wrapper.findAll('button').find((b) => b.text() === 'Save').trigger('click')
    await flushPromises()
    expect(JSON.parse(localStorage.getItem(RESURFACED_ANNOUNCED))).toEqual(['i1'])
  })
})