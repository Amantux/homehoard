// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

let reply
vi.mock('../api', () => ({
  apiUrl: (p) => p,
  api: {
    get: vi.fn(async (url) => {
      if (url.startsWith('/items?')) return reply
      if (url === '/vault/status') return { configured: false, locked: true, hiddenCount: 0 }
      if (url === '/labels') return [{ id: 'kids', name: 'Kids' }]
      if (url === '/locations') return [{ id: 'attic', name: 'Attic' }]
      return []
    }),
    patch: vi.fn(async () => ({})),
  },
}))
const { api } = await import('../api')
const { useUI } = await import('../stores/ui')
const Items = (await import('./Items.vue')).default

const ROWS = [
  { id: 'a', name: 'Bike pump', quantity: 1, assetId: '000-000', labels: [], archived: false },
  { id: 'b', name: 'Tent', quantity: 1, assetId: '000-004', labels: [], archived: true },
]

describe('Items', () => {
  let wrapper, router
  beforeEach(() => {
    vi.useFakeTimers()
    vi.clearAllMocks()
    localStorage.clear()
    reply = { items: ROWS, total: 60, similar: false }
  })
  afterEach(() => { wrapper?.unmount(); vi.useRealTimers() })

  async function open(path) {
    const pinia = createPinia()
    setActivePinia(pinia)
    router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/:rest(.*)*', component: { render: () => null } }],
    })
    router.push(path)
    await router.isReady()
    wrapper = mount(Items, { global: { plugins: [pinia, router] }, attachTo: document.body })
    await flushPromises()
  }
  const lastList = () => new URLSearchParams(
    api.get.mock.calls.map((c) => c[0]).filter((u) => u.startsWith('/items?')).at(-1).slice(7))
  const settle = async () => { vi.advanceTimersByTime(300); await flushPromises() }
  const button = (t) => wrapper.findAll('button').find((b) => b.text().includes(t))

  describe('and the URL', () => {
    it('opens the list that the URL describes', async () => {
      await open('/items?q=tent&location=attic&label=kids&sort=createdAt&archived=true&page=2&view=table')
      expect(Object.fromEntries(lastList())).toMatchObject({
        q: 'tent', locations: 'attic', labels: 'kids', orderBy: 'createdAt', includeArchived: 'true', page: '2' })
      expect(wrapper.find('table').exists()).toBe(true)
      expect(wrapper.find('select[aria-label="Filter by label"]').element.value).toBe('kids')
    })

    it('lists the items of one import, and says so until the filter is cleared', async () => {
      await open('/items?createdFrom=2026-12-26T06:00:00.000001%2B00:00&createdTo=2026-12-26T06:00:00.000003%2B00:00')
      expect(Object.fromEntries(lastList())).toMatchObject({
        createdFrom: '2026-12-26T06:00:00.000001+00:00', createdTo: '2026-12-26T06:00:00.000003+00:00' })
      expect(wrapper.find('.chip').text()).toContain('Added ')
      await button('Clear filters').trigger('click')
      await settle()
      expect(lastList().has('createdFrom')).toBe(false)
      expect(router.currentRoute.value.query).toEqual({})
    })

    it('writes the state with replace, so Back leaves the list', async () => {
      await open('/items')
      const push = vi.spyOn(router, 'push')
      await wrapper.find('input[aria-label="Search items"]').setValue('tent')
      await wrapper.find('select[aria-label="Filter by label"]').setValue('kids')
      await settle()
      expect(router.currentRoute.value.query).toEqual({ q: 'tent', label: 'kids' })
      await button('Next').trigger('click')
      await flushPromises()
      expect(router.currentRoute.value.query).toEqual({ q: 'tent', label: 'kids', page: '2' })
      expect(lastList().get('page')).toBe('2')
      await wrapper.find('button[aria-label="Table view"]').trigger('click')
      await flushPromises()
      expect(router.currentRoute.value.query.view).toBe('table')
      expect(push).not.toHaveBeenCalled()
    })

    it('goes back to page 1 when a filter changes', async () => {
      await open('/items?page=2')
      await wrapper.find('select[aria-label="Filter by label"]').setValue('kids')
      await settle()
      expect(router.currentRoute.value.query).toEqual({ label: 'kids' })
      expect(lastList().get('page')).toBe('1')
    })

    it('follows a link to Items while Items is open', async () => {
      await open('/items?q=tent&page=2')
      await router.push('/items')
      await flushPromises()
      expect(wrapper.find('input[aria-label="Search items"]').element.value).toBe('')
      expect(lastList().get('q')).toBeNull()
      expect(lastList().get('page')).toBe('1')
    })

    it('applies the same search again when the field was changed but the URL was not yet', async () => {
      await open('/items?q=tent')
      await wrapper.find('input[aria-label="Search items"]').setValue('tentacle')
      await router.push('/items?q=tent')
      await settle()
      expect(wrapper.find('input[aria-label="Search items"]').element.value).toBe('tent')
      expect(lastList().get('q')).toBe('tent')
    })

    it('waits with the URL while a sheet is open, because a new URL closes the sheet', async () => {
      await open('/items')
      const sheet = document.body.appendChild(document.createElement('div'))
      sheet.setAttribute('aria-modal', 'true')
      await wrapper.find('input[aria-label="Search items"]').setValue('tent')
      await settle()
      expect(lastList().get('q')).toBe('tent')
      expect(router.currentRoute.value.query).toEqual({})
      sheet.remove()
      await settle()
      expect(router.currentRoute.value.query).toEqual({ q: 'tent' })
    })

    it('does not touch the URL of the next page', async () => {
      await open('/items')
      await wrapper.find('input[aria-label="Search items"]').setValue('tent')
      await router.push('/bins')
      await settle()
      expect(router.currentRoute.value.fullPath).toBe('/bins')
    })

    it('returns to the scroll position after the items load', async () => {
      const scroll = vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
      window.history.replaceState({ scroll: { left: 0, top: 900 } }, '')
      await open('/items')
      expect(scroll).toHaveBeenCalledWith(0, 900)
      window.history.replaceState({}, '')
    })
  })

  it('says when the list shows near matches', async () => {
    await open('/items?q=tent')
    expect(lastList().get('similar')).toBe('true')
    expect(wrapper.text()).not.toContain('No exact match')
    wrapper.unmount()
    reply = { items: ROWS, total: 2, similar: true }
    await open('/items?q=tnet')
    expect(wrapper.text()).toContain('No exact match. Similar items:')
  })

  it('shows no place and no asset ID in words, not as blanks or 000-000', async () => {
    await open('/items')
    expect(wrapper.findAll('.item-card')[0].text()).toContain('No location')
    wrapper.unmount()
    await open('/items?view=table')
    expect(wrapper.find('tbody').text()).toContain('No location')
    expect(wrapper.find('tbody').text()).not.toContain('000-000')
    expect(wrapper.find('tbody').text()).toContain('000-004')
  })

  describe('bulk actions', () => {
    const select = (name) => wrapper.find(`input[aria-label="Select ${name}"]`).setValue(true)
    const confirmYes = async () => { await flushPromises(); useUI().resolveConfirm(true); await flushPromises() }

    it('puts the bar after the list, with Hide and Delete behind More', async () => {
      await open('/items')
      await select('Tent')
      const bar = wrapper.find('.bulk-bar')
      const grid = wrapper.find('.card-grid').element
      expect(grid.compareDocumentPosition(bar.element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
      expect(bar.text()).not.toMatch(/Hide|Delete/)
      expect(button('Archive').attributes('title')).toContain('Archived')
      await bar.find('[aria-label="More actions"]').trigger('click')
      expect(bar.text()).toMatch(/Hide in vault.*only when you unlock the vault.*Delete/)
      await bar.find('.dropdown').trigger('keydown', { key: 'Escape' })
      expect(bar.text()).not.toContain('Delete')
      expect(document.activeElement.getAttribute('aria-label')).toBe('More actions')
    })

    it('undoes an archive, and leaves an item that was archived before', async () => {
      await open('/items')
      await select('Bike pump')
      await select('Tent')
      await button('Archive').trigger('click')
      await confirmYes()
      expect(api.patch.mock.calls).toEqual([['/items/a', { archived: true }], ['/items/b', { archived: true }]])
      const toast = useUI().toasts.at(-1)
      expect(toast.action.label).toBe('Undo')
      api.patch.mockClear()
      await toast.action.run()
      expect(api.patch.mock.calls).toEqual([['/items/a', { archived: false }], ['/items/b', { archived: true }]])
      expect(useUI().toasts.at(-1).message).toBe('Restored 2 items')
    })

    it('marks items as insured', async () => {
      await open('/items')
      await select('Tent')
      await wrapper.find('[aria-label="More actions"]').trigger('click')
      await button('Mark as insured').trigger('click')
      await flushPromises()
      expect(api.patch).toHaveBeenCalledWith('/items/b', { insured: true })
    })

    it('moves to the chosen place', async () => {
      await open('/items')
      await select('Tent')
      await wrapper.find('select[aria-label="Move selected to"]').setValue('loc:attic')
      await flushPromises()
      expect(api.patch).toHaveBeenCalledWith('/items/b', { binId: null, locationId: 'attic' })
    })
  })
})
