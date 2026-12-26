// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

// Once-per-browser resurface toasts. An item whose snooze date has arrived
// (resurfaceDate on or before today) is back in the default list; this browser
// announces it exactly once — one info toast with a View action — and stays
// silent on later loads until the item is snoozed again (re-armed elsewhere).
function fakeStorage(initial = {}) {
  const data = { ...initial }
  return {
    data,
    getItem: (k) => (k in data ? data[k] : null),
    setItem: (k, v) => { data[k] = String(v) },
    removeItem: (k) => { delete data[k] },
  }
}

// A date the client check treats as arrived, relative to the real local today.
function localDateISO(daysAgo) {
  const d = new Date()
  d.setDate(d.getDate() - daysAgo)
  const pad = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T00:00:00+00:00`
}

const RESURFACED = { id: 'a', name: 'Drill', resurfaceDate: localDateISO(1) }
const NOT_YET = { id: 'b', name: 'Future item', resurfaceDate: localDateISO(-30) }
const NEVER = { id: 'c', name: 'Plain item', resurfaceDate: null }
const ITEMS = [RESURFACED, NOT_YET, NEVER]

vi.mock('../api', () => ({
  api: {
    get: vi.fn(async (url) => {
      if (url.startsWith('/items?')) return { items: ITEMS, total: ITEMS.length }
      if (url === '/vault/status') return { configured: false, locked: true, hiddenCount: 0 }
      return []
    }),
    post: vi.fn(async () => ({})),
    patch: vi.fn(async () => ({})),
    del: vi.fn(async () => ({})),
  },
}))

const { useUI } = await import('../stores/ui')
const { RESURFACED_ANNOUNCED } = await import('../storageKeys')
const Items = (await import('./Items.vue')).default

describe('Items resurface toasts', () => {
  let wrapper, router, ui, storage
  beforeEach(() => {
    storage = fakeStorage()
    vi.stubGlobal('localStorage', storage)
  })
  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    vi.unstubAllGlobals()
  })

  async function mountItems() {
    const pinia = createPinia()
    setActivePinia(pinia)
    ui = useUI()
    router = createRouter({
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

  it('announces a resurfaced item once, with a View action that navigates to it', async () => {
    await mountItems()
    expect(ui.toasts).toHaveLength(1)
    const [t] = ui.toasts
    expect(t.type).toBe('info')
    expect(t.message).toContain('Drill')
    expect(t.action).toBeTruthy()
    expect(t.action.label).toBe('View')
    t.action.run()
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/items/a')
  })

  it('does not announce items that are not snoozed or not yet due', async () => {
    await mountItems()
    // Exactly one toast: only the resurfaced item, never the future/null ones.
    expect(ui.toasts).toHaveLength(1)
    expect(ui.toasts[0].message).toContain('Drill')
  })

  it('records the announced id and stays silent on a later load', async () => {
    await mountItems()
    expect(ui.toasts).toHaveLength(1)
    expect(JSON.parse(storage.getItem(RESURFACED_ANNOUNCED))).toEqual(['a'])
    // Second load in the same browser: the list is the same, the toast is not.
    wrapper.unmount()
    await mountItems()
    expect(ui.toasts).toHaveLength(0)
  })
})