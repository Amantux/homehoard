// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

vi.mock('../api', () => ({ api: { get: vi.fn(), post: vi.fn(), del: vi.fn(async () => ({ trashId: null })) } }))

const { api } = await import('../api')
const { useUI } = await import('../stores/ui')
const Trash = (await import('./Trash.vue')).default
const { useTrash } = await import('../composables/useTrash')

const day = 86400000
const entry = (o = {}) => ({ id: 't1', kind: 'item', name: 'Drill', deletedBy: 'Sam',
  deletedAt: new Date(Date.now() - day).toISOString(), expiresAt: new Date(Date.now() + 29 * day - 1000).toISOString(), ...o })

let entries, wrapper, ui, router
beforeEach(() => {
  vi.clearAllMocks()
  entries = [entry(), entry({ id: 't2', kind: 'bin', name: 'Box', deletedBy: null })]
  api.get.mockImplementation(async () => ({ items: entries, total: entries.length, retentionDays: 30, maxEntries: 1000 }))
  api.post.mockImplementation(async (url) => (url === '/trash/empty' ? { deleted: 2 }
    : { kind: 'item', id: 'i1', name: 'Drill', notices: [] }))
})
afterEach(() => wrapper?.unmount())

async function mountPage(component = Trash) {
  const pinia = createPinia()
  setActivePinia(pinia)
  ui = useUI()
  router = createRouter({ history: createMemoryHistory(),
    routes: [{ path: '/:rest(.*)*', component: { render: () => null } }] })
  router.push('/trash')
  await router.isReady()
  wrapper = mount(component, { global: { plugins: [pinia, router] }, attachTo: document.body })
  await flushPromises()
}
const btn = (label) => wrapper.findAll('button').find((b) => (b.attributes('aria-label') || b.text()).trim() === label)
async function answer(ok) {
  await flushPromises()
  ui.resolveConfirm(ok)
  await flushPromises()
}

describe('the Trash page', () => {
  it('lists what was deleted, by whom, and how long it stays', async () => {
    await mountPage()
    const rows = wrapper.findAll('li').map((r) => r.text())
    expect(rows[0]).toContain('Drill')
    expect(rows[0]).toContain('by Sam')
    expect(rows[0]).toContain('29 days left')
    expect(rows[1]).toContain('Bin')
    expect(rows[1]).not.toContain(' by ')
  })

  it('restores an entry, and offers to open it', async () => {
    await mountPage()
    await btn('Restore Drill').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/trash/t1/restore', {})
    expect(ui.toasts[0].message).toBe('Restored “Drill”.')
    await ui.toasts[0].action.run()
    expect(router.currentRoute.value.path).toBe('/items/i1')
  })

  it('deletes for good only after a yes, and names what goes', async () => {
    await mountPage()
    await btn('Delete Box for good').trigger('click')
    await flushPromises()
    expect(ui.confirmRequest.title).toContain('Box')
    expect(ui.confirmRequest.body).toContain('cannot undo')
    await answer(false)
    expect(api.del).not.toHaveBeenCalled()
    await btn('Delete Box for good').trigger('click')
    await answer(true)
    expect(api.del).toHaveBeenCalledWith('/trash/t2')
  })

  it('empties with the count that was shown, and says so when it changed', async () => {
    await mountPage()
    await btn('Empty trash').trigger('click')
    await answer(true)
    expect(api.post).toHaveBeenCalledWith('/trash/empty', { confirm: true, willDelete: 2 })
    api.post.mockRejectedValueOnce(Object.assign(new Error('the Trash changed'), { status: 409 }))
    await btn('Empty trash').trigger('click')
    await answer(true)
    expect(ui.toasts.at(-1)).toMatchObject({ type: 'error', message: 'the Trash changed' })
  })

  it('says what the Trash is for when it is empty, and offers nothing to empty', async () => {
    entries = []
    await mountPage()
    expect(wrapper.text()).toContain('stays here for 30 days')
    expect(btn('Empty trash')).toBeUndefined()
  })

  it('shows a long Trash in parts', async () => {
    entries = Array.from({ length: 70 }, (_, i) => entry({ id: 't' + i, name: 'N' + i }))
    await mountPage()
    expect(wrapper.findAll('li')).toHaveLength(50)
    await btn('Show more (20)').trigger('click')
    expect(wrapper.findAll('li')).toHaveLength(70)
  })
})

describe('undo of a delete', () => {
  let trash
  const Host = { setup() { trash = useTrash() }, render: () => null }

  it('is not offered without a trash id', async () => {
    await mountPage(Host)
    expect(trash.undo([null, undefined])).toBe(null)
  })

  it('restores each one and shows each notice once', async () => {
    await mountPage(Host)
    api.post.mockImplementation(async () => ({ kind: 'item', id: 'x', name: 'X', notices: ['Its old bin no longer exists.'] }))
    await trash.undo(['a', 'b']).run()
    expect(api.post.mock.calls.map((c) => c[0])).toEqual(['/trash/b/restore', '/trash/a/restore'])
    expect(ui.toasts[0].message).toBe('Restored 2 items. Its old bin no longer exists.')
  })

  const fail = (status, message = 'x') => Object.assign(new Error(message), { status })

  it('restores the rest when one fails, and says both', async () => {
    await mountPage(Host)
    api.post.mockRejectedValueOnce(fail(404)).mockResolvedValue({ kind: 'item', id: 'x', name: 'X', notices: ['It has a new asset ID: 7.'] })
    await trash.undo(['a', 'b', 'c']).run()
    expect(api.post).toHaveBeenCalledTimes(3)
    expect(ui.toasts).toHaveLength(1)
    expect(ui.toasts[0]).toMatchObject({ type: 'error',
      message: 'Restored 2 of 3. Cannot restore the rest: It is not in the Trash now. It has a new asset ID: 7.' })
  })

  it.each([0, 401])('stops when each one would fail (%s)', async (status) => {
    await mountPage(Host)
    api.post.mockRejectedValue(fail(status, 'Sign in again.'))
    await trash.undo(['a', 'b', 'c']).run()
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(ui.toasts[0].message).toBe('Restored 0 of 3. Cannot restore the rest: Sign in again.')
  })
})
