// @vitest-environment happy-dom
// Every delete of an item, bin or location says that it goes to the Trash, and its toast
// can bring it back.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

const RECORD = { id: 'x1', name: 'Thing', quantity: 1, items: [], bins: [], children: [], labels: [], fields: [],
  attachments: [], holdings: [], itemCount: 0 }
vi.mock('../api', () => ({
  apiUrl: (p) => p,
  api: {
    get: vi.fn(async (url) => {
      if (url.startsWith('/items?')) return { items: [{ id: 'a', name: 'Drill' }, { id: 'b', name: 'Saw' }], total: 2 }
      if (/^\/(items|bins|locations)\/x1$/.test(url)) return { ...RECORD }
      if (url.endsWith('/maintenance')) return { entries: [], costTotal: 0 }
      if (url === '/vault/status') return { configured: false, locked: true, hiddenCount: 0 }
      if (url.endsWith('/below')) return { itemCount: 0, groups: [], onDelete: { items: 0, bins: 0, locations: 0 } }
      return []
    }),
    post: vi.fn(async () => ({ kind: 'item', id: 'x1', name: 'Thing', notices: [] })),
    del: vi.fn(async (url) => ({ trashId: 't-' + url.split('/').pop() })),
  },
}))

const { api } = await import('../api')
const { useUI } = await import('../stores/ui')
const views = {
  items: (await import('./ItemDetail.vue')).default,
  bins: (await import('./BinDetail.vue')).default,
  locations: (await import('./LocationDetail.vue')).default,
}
const Items = (await import('./Items.vue')).default

let wrapper, ui
beforeEach(() => { vi.clearAllMocks(); localStorage.clear() })
afterEach(() => wrapper?.unmount())

async function mountAt(path, pattern, component) {
  const pinia = createPinia()
  setActivePinia(pinia)
  ui = useUI()
  const blank = { render: () => null }
  const router = createRouter({ history: createMemoryHistory(),
    routes: [{ path: pattern, component: blank }, { path: '/:rest(.*)*', component: blank }] })
  router.push(path)
  await router.isReady()
  wrapper = mount(component, { global: { plugins: [pinia, router], stubs: { ItemCard: true, QrPanel: true } },
    attachTo: document.body })
  await flushPromises()
}
async function confirmDelete() {
  await wrapper.find('button[aria-label="More actions"]').trigger('click')
  await wrapper.findAll('button').find((b) => /^(🗑️? ?)?Delete$/.test(b.text().trim())).trigger('click')
  await flushPromises()
  const { body } = ui.confirmRequest
  ui.resolveConfirm(true)
  await flushPromises()
  return body
}

describe.each(Object.keys(views))('delete on the %s page', (kind) => {
  it('says where it goes, and Undo brings it back', async () => {
    await mountAt(`/${kind}/x1`, `/${kind}/:id`, views[kind])
    const body = await confirmDelete()
    expect(body).toContain('to the Trash for 30 days')
    expect(body).not.toContain('cannot undo')
    expect(api.del).toHaveBeenCalledWith(`/${kind}/x1`)
    const toast = ui.toasts[0]
    expect(toast.action.label).toBe('Undo')
    await toast.action.run()
    expect(api.post).toHaveBeenCalledWith('/trash/t-x1/restore', {})
  })
})

it('a bulk delete of items has one Undo for all of them, the last one first', async () => {
  await mountAt('/items', '/items', Items)
  for (const name of ['Drill', 'Saw']) await wrapper.find(`input[aria-label="Select ${name}"]`).setValue(true)
  expect(await confirmDelete()).toContain('to the Trash for 30 days')
  expect(ui.toasts[0].message).toBe('Deleted 2 items')
  await ui.toasts[0].action.run()
  expect(api.post.mock.calls.map((c) => c[0])).toEqual(['/trash/t-b/restore', '/trash/t-a/restore'])
})
