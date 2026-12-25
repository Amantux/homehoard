// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

// ?expiring=true arrives from the dashboard's "expired or expiring" row. The
// view reads it off the route, hands it to the list API (letting the server sort
// soonest-first), shows the active filter with a way out, and badges each row.
const day = (offset) => {
  const d = new Date(Date.now() + offset * 86400000)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}
const ITEMS = [
  { id: 'a', name: 'Old yogurt', expiresOn: day(-1), labels: [] },
  { id: 'b', name: 'Milk', expiresOn: day(3), labels: [] },
  { id: 'c', name: 'Rice', expiresOn: day(200), labels: [] },
]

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

const { api } = await import('../api')
const { useUI } = await import('../stores/ui')
const Items = (await import('./Items.vue')).default

describe('Items expiring filter', () => {
  let wrapper
  beforeEach(() => {
    vi.stubGlobal('localStorage', { getItem: () => null, setItem() {}, removeItem() {}, clear() {} })
  })
  afterEach(() => {
    wrapper?.unmount()
    vi.unstubAllGlobals()
  })

  async function mountItems(path) {
    const pinia = createPinia()
    setActivePinia(pinia)
    useUI()
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/items', component: Items },
        { path: '/:rest(.*)*', component: { render: () => null } },
      ],
    })
    router.push(path)
    await router.isReady()
    wrapper = mount(Items, {
      global: { plugins: [pinia, router], stubs: { ItemCard: true } },
      attachTo: document.body,
    })
    await flushPromises()
    return wrapper
  }

  const listUrls = () => api.get.mock.calls.map((c) => c[0]).filter((u) => u.startsWith('/items?'))
  const sortSelect = () => wrapper.find('select[aria-label="Sort by"]')

  it('asks the list API for the expiring set, soonest first, and the dropdown says so', async () => {
    api.get.mockClear()
    await mountItems('/items?expiring=true')
    const url = listUrls()[0]
    expect(url).toContain('expiring=true')
    expect(url).toContain('orderBy=expiresOn')
    expect(sortSelect().element.value).toBe('expiresOn')
    expect(sortSelect().find('option[value="expiresOn"]').text()).toBe('Expiry date')
  })

  it('sorts by name when Name is picked on the expiring list (the dropdown is never a lie)', async () => {
    vi.useFakeTimers()
    try {
      await mountItems('/items?expiring=true')
      api.get.mockClear()
      await sortSelect().setValue('name')
      vi.advanceTimersByTime(300)
      await flushPromises()
      const url = listUrls().at(-1)
      expect(url).toContain('expiring=true')
      expect(url).toContain('orderBy=name')
    } finally {
      vi.useRealTimers()
    }
  })

  it('offers Expiry date only with the filter, and falls back to Name when it is cleared', async () => {
    await mountItems('/items?expiring=true')
    const clear = wrapper.findAll('button').find((b) => b.text().includes('Clear filters'))
    await clear.trigger('click')
    await flushPromises()
    expect(sortSelect().element.value).toBe('name')
    expect(sortSelect().findAll('option').map((o) => o.element.value)).not.toContain('expiresOn')
  })

  it('shows the active filter, and Clear filters removes it', async () => {
    await mountItems('/items?expiring=true')
    expect(wrapper.find('.chip').text()).toBe('Expired or expiring')
    const clear = wrapper.findAll('button').find((b) => b.text().includes('Clear filters'))
    await clear.trigger('click')
    await flushPromises()
    expect(wrapper.find('.chip').exists()).toBe(false)
  })

  it('badges expired rows danger and soon rows warn, and leaves far-off ones alone', async () => {
    localStorage.getItem = () => 'list'
    await mountItems('/items?expiring=true')
    const rowText = (name) => wrapper.findAll('tbody tr').find((tr) => tr.text().includes(name))
    expect(rowText('Old yogurt').find('.badge.danger').text()).toBe('expired')
    expect(rowText('Milk').find('.badge.warn').text()).toBe('expires in 3d')
    expect(rowText('Rice').find('.badge.warn').exists()).toBe(false)
  })
})
