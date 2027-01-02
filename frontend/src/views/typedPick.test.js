// @vitest-environment happy-dom
// Every page with a picker and a button beside it: one press of the button takes
// a typed exact name. The button must not wait for the picker to lose focus.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

vi.mock('../api', () => ({
  api: { get: vi.fn(), post: vi.fn(async () => ({ id: 's1' })), put: vi.fn(async () => ({})), patch: vi.fn(async () => ({})) },
  apiUrl: (p) => p, ApiError: class extends Error {},
}))
const { api } = await import('../api')

const PLACE = { id: 'p', name: 'Kitchen', items: [], bins: [], children: [], parent: null, location: null, path: [], attachments: [] }
const VIEWS = [
  { file: 'Stocktakes', path: '/stocktakes', field: 'Location or bin to count', text: 'kitchen', button: 'Start counting',
    call: () => expect(api.post).toHaveBeenCalledWith('/stocktakes', expect.objectContaining({ locationId: 'p' })) },
  { file: 'LocationDetail', path: '/locations/p', field: 'Move an existing item here', text: 'hammer', button: 'Move here',
    call: () => expect(api.patch).toHaveBeenCalledWith('/items/i1', { locationId: 'p', binId: null }) },
  { file: 'BinDetail', path: '/bins/p', field: 'Add an existing item', text: 'hammer', button: 'Add to bin',
    call: () => expect(api.put).toHaveBeenCalledWith('/bins/p/items/i1') },
  { file: 'Scan', path: '/t/abc', field: 'Record', text: 'hammer', button: 'Link',
    call: () => expect(api.post).toHaveBeenCalledWith('/qr-tags', expect.objectContaining({ kind: 'item', targetId: 'i1' })) },
]

describe.each(VIEWS)('$file', ({ file, path, field, text, button, call }) => {
  let wrapper
  beforeEach(async () => {
    setActivePinia(createPinia())
    for (const fn of Object.values(api)) fn.mockClear()
    api.get.mockImplementation(async (url) => {
      if (url.startsWith('/items?')) return { items: [{ id: 'i1', name: 'Hammer', assetId: '000-001' }] }
      if (url === '/stocktakes') return { open: [], applied: [] }
      if (url === '/locations' || url === '/bins') return url === '/locations' ? [PLACE] : []
      if (/^\/(locations|bins)\/p$/.test(url)) return structuredClone(PLACE)
      if (/qr|scan|lookup|resolve/.test(url)) return { found: false, status: 'unknown' }
      return []
    })
    const router = createRouter({ history: createMemoryHistory(), routes: [
      { path: '/t/:code', component: { render: () => null } },
      { path: '/:kind/:id', component: { render: () => null } },
      { path: '/:rest(.*)*', component: { render: () => null } },
    ] })
    await router.push(path)
    const View = (await import(`./${file}.vue`)).default
    wrapper = mount(View, { global: { plugins: [router], stubs: { QrPanel: true } }, attachTo: document.body })
    await flushPromises()
  })
  afterEach(() => wrapper.unmount())
  const go = () => wrapper.findAll('button').find((b) => b.text() === button)

  it('one press takes a typed exact name', async () => {
    expect(go().element.disabled).toBe(true)
    const input = wrapper.get(`[role="combobox"][aria-label="${field}"]`)
    await input.trigger('focus')
    await input.setValue(text)
    await new Promise((r) => setTimeout(r, 260)) // the remote search answers
    expect(go().element.disabled).toBe(false)
    await go().trigger('click')
    await flushPromises()
    call()
  })

  it('a name that does not exist does nothing and says why', async () => {
    const input = wrapper.get(`[role="combobox"][aria-label="${field}"]`)
    await input.trigger('focus')
    await input.setValue('zzz')
    await go().trigger('click')
    await flushPromises()
    expect([api.post, api.put, api.patch].flatMap((fn) => fn.mock.calls)).toEqual([])
    expect(wrapper.text()).toContain('“zzz” is not in the list. Select one from the list.')
  })
})
