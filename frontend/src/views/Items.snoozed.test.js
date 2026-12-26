// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'
import { shortDate } from '../format'

// The snoozed filter and its resurface badge. The SERVER owns the snooze
// definition: ?snoozed=true returns exactly the items whose resurface date is
// still ahead, so the view passes the flag through untouched and badges the
// dates it gets back — no client-side date math. The default list keeps
// snoozed items out, and resurfaced items (their day has come) appear there
// plain, without a badge.
function fakeStorage(initial = {}) {
  const data = { ...initial }
  return {
    data,
    getItem: (k) => (k in data ? data[k] : null),
    setItem: (k, v) => { data[k] = String(v) },
    removeItem: (k) => { delete data[k] },
  }
}

// Dates relative to the real local today, like the resurface-toast tests.
function dateISO(daysFromToday) {
  const d = new Date()
  d.setDate(d.getDate() + daysFromToday)
  const pad = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T00:00:00+00:00`
}

const SNOOZED = [
  { id: 'a', name: 'Drill', resurfaceDate: dateISO(30) },
  // Defensive: the server never returns a dateless row under snoozed=true,
  // but a row without a date must not grow a badge if one ever shows up.
  { id: 'b', name: 'Saw', resurfaceDate: null },
]
// Resurfaced: the snooze date has arrived, so the default list shows it — plain.
const DEFAULT = [{ id: 'c', name: 'Ladder', resurfaceDate: dateISO(-1) }]

vi.mock('../api', () => ({
  api: {
    get: vi.fn(async (url) => {
      if (url.startsWith('/items?')) {
        const rows = url.includes('snoozed=true') ? SNOOZED : DEFAULT
        return { items: rows, total: rows.length }
      }
      if (url === '/vault/status') return { configured: false, locked: true, hiddenCount: 0 }
      return []
    }),
    post: vi.fn(async () => ({})),
    patch: vi.fn(async () => ({})),
    del: vi.fn(async () => ({})),
  },
}))

const { api } = await import('../api')
const { useUI } = await import('../stores/ui')
const { ITEM_VIEW } = await import('../storageKeys')
const Items = (await import('./Items.vue')).default

describe('Items snoozed filter', () => {
  let wrapper
  beforeEach(() => {
    api.get.mockClear()
    // Table view: that is where the resurface badge lives.
    vi.stubGlobal('localStorage', fakeStorage({ [ITEM_VIEW]: 'table' }))
  })
  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    vi.unstubAllGlobals()
  })

  async function mountItems() {
    const pinia = createPinia()
    setActivePinia(pinia)
    useUI()
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/items', component: Items },
        { path: '/items/:id', component: { render: () => null } },
        { path: '/:rest(.*)*', component: { render: () => null } },
      ],
    })
    router.push('/items')
    await router.isReady()
    wrapper = mount(Items, {
      global: { plugins: [pinia, router], stubs: { ItemCard: true } },
      attachTo: document.body,
    })
    await flushPromises()
  }

  // The view debounces filter changes by 250ms before refetching; outlast it.
  const settle = () => new Promise((r) => setTimeout(r, 300))

  function snoozeBox() {
    const label = wrapper.findAll('label').find((l) => l.text().includes('Snoozed'))
    return label.find('input')
  }
  async function setSnoozed(on) {
    await snoozeBox().setValue(on)
    await settle()
    await flushPromises()
  }

  const listUrls = () => api.get.mock.calls.map(([u]) => u).filter((u) => u.startsWith('/items?'))
  const lastListUrl = () => listUrls().at(-1)

  it('asks the list API for snoozed=true when the filter is on, and without it when off', async () => {
    await mountItems()
    expect(lastListUrl()).not.toContain('snoozed')
    await setSnoozed(true)
    expect(lastListUrl()).toContain('snoozed=true')
    await setSnoozed(false)
    expect(lastListUrl()).not.toContain('snoozed')
  })

  it('badges the resurface date on snoozed-view rows that carry one, and only those', async () => {
    await mountItems()
    await setSnoozed(true)
    const rows = wrapper.findAll('tbody tr')
    expect(rows).toHaveLength(2)
    expect(rows[0].text()).toContain('Drill')
    expect(rows[1].text()).toContain('Saw')
    const badge = rows[0].find('.badge')
    expect(badge.exists()).toBe(true)
    expect(badge.text()).toContain(shortDate(SNOOZED[0].resurfaceDate))
    expect(rows[1].find('.badge').exists()).toBe(false)
  })

  it('keeps the default view plain, even for an item whose snooze date has arrived', async () => {
    await mountItems()
    const rows = wrapper.findAll('tbody tr')
    expect(rows).toHaveLength(1)
    expect(rows[0].text()).toContain('Ladder')
    expect(rows[0].find('.badge').exists()).toBe(false)
  })

  it('Clear filters turns the snoozed filter off', async () => {
    await mountItems()
    await setSnoozed(true)
    const clear = wrapper.findAll('button').find((b) => b.text().includes('Clear filters'))
    expect(clear).toBeTruthy()
    await clear.trigger('click')
    await settle()
    await flushPromises()
    expect(snoozeBox().element.checked).toBe(false)
    expect(lastListUrl()).not.toContain('snoozed')
  })
})