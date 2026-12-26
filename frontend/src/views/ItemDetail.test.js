// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

vi.mock('../api', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn(), upload: vi.fn() },
  apiUrl: (p) => p, getToken: () => null,
}))
const { api } = await import('../api')
const { useUI } = await import('../stores/ui')
const { addDays, localToday } = await import('../utils/snooze')
const ItemDetail = (await import('./ItemDetail.vue')).default
const Maintenance = (await import('./Maintenance.vue')).default

const base = {
  id: 'i1', name: 'Paracetamol', assetId: '000-001', quantity: 2, archived: false, checkedOut: false, labels: [],
  placementCount: 1, holdings: [{ id: 'h1', quantity: 2 }], attachments: [], checkoutHistory: [], expiresOn: null,
}
let w
async function open(component, answers) {
  api.get.mockImplementation(async (url) => answers[url] ?? [])
  const router = createRouter({ history: createMemoryHistory(),
    routes: [{ path: '/items/:id', component }, { path: '/:rest(.*)*', component: { template: '<i/>' } }] })
  router.push('/items/i1')
  await router.isReady()
  w = mount(component, { global: { plugins: [router] }, attachTo: document.body })
  await flushPromises()
}
const item = (over = {}, entries = []) => open(ItemDetail, {
  '/items/i1': { ...base, ...over }, '/items/i1/maintenance': { entries, costTotal: 5 } })
const button = (text) => w.findAll('button').find((b) => b.text() === text)
beforeEach(() => { setActivePinia(createPinia()); vi.clearAllMocks() })
afterEach(() => w?.unmount())

describe('Item page', () => {
  it('puts Edit first and Delete last, and says Here once', async () => {
    await item()
    const actions = w.findAll('.head-actions button').map((b) => b.text())
    expect(actions[0]).toBe('Edit')
    expect(actions.at(-1)).toBe('Delete')
    expect(w.text().match(/Here/g)).toHaveLength(1)
    expect(w.text()).not.toContain('not checked out')
  })

  it('an expired item says so and can be archived with Undo', async () => {
    await item({ expiresOn: addDays(localToday(), -5) })
    expect(w.find('.page-head .badge.danger').text()).toBe('Expired')
    api.patch.mockImplementation(async (_u, body) => ({ ...base, ...body }))
    await button('Used up / thrown away').trigger('click')
    await flushPromises()
    expect(api.patch).toHaveBeenLastCalledWith('/items/i1', { archived: true })
    expect(w.text()).toContain('This item is archived.')
    await useUI().toasts.at(-1).action.run()
    expect(api.patch).toHaveBeenLastCalledWith('/items/i1', { archived: false })
  })

  it('an archived item offers Restore and no check out', async () => {
    await item({ archived: true })
    expect(button('Restore')).toBeTruthy()
    expect(button('Check out')).toBeUndefined()
    expect(w.text()).not.toContain('Here')
  })

  it('a late Undo keeps what is typed in the edit form', async () => {
    await item()
    api.patch.mockImplementation(async (_u, body) => ({ ...base, ...body }))
    await button('Archive').trigger('click')
    await flushPromises()
    await button('Edit').trigger('click')
    const name = w.findAll('label.field').find((l) => l.text().startsWith('Name')).find('input')
    await name.setValue('New name')
    await useUI().toasts.at(-1).action.run()
    await flushPromises()
    expect(name.element.value).toBe('New name')
  })

  it('separates money spent from money planned, and marks only open jobs done', async () => {
    await item({}, [{ id: 'a', name: 'Oil', cost: 20, completedDate: null }, { id: 'b', name: 'Belt', cost: 5, completedDate: '2026-01-01' }])
    expect(w.text()).toContain('Spent (completed): $5.00')
    expect(w.text()).toContain('Planned: $20.00')
    expect(w.findAll('button').filter((b) => b.text() === 'Mark done')).toHaveLength(1)
  })

  it('can make another photo the main one', async () => {
    const photo = (id, primary) => ({ id, type: 'photo', primary, document: { id, title: id } })
    await item({ attachments: [photo('a', true), photo('b', false)] })
    expect(w.text()).toContain('Main photo')
    api.put.mockResolvedValueOnce(base)
    await button('Make main photo').trigger('click')
    expect(api.put).toHaveBeenCalledWith('/items/i1/attachments/b', { primary: true })
  })
})

describe('Maintenance page', () => {
  it('shows each job once, the soonest open job first', async () => {
    const job = (id, status, scheduledDate) => ({ id, name: 'Job ' + id, itemId: 'i1', itemName: 'X', status, scheduledDate,
      completedDate: status === 'completed' ? '2026-01-01' : null })
    await open(Maintenance, { '/maintenance': { costTotal: 0, entries: [
      job('none', 'scheduled', null), job('late', 'scheduled', '2027-05-01'), job('soon', 'scheduled', '2027-01-01'), job('done', 'completed', '2026-01-01')] } })
    expect(w.findAll('.jobs li strong').map((s) => s.text())).toEqual(['Job soon', 'Job late', 'Job none'])
    expect(w.findAll('tbody strong').map((s) => s.text())).toEqual(['Job done'])
    expect(w.findAll('button').filter((b) => b.text() === 'Mark done')).toHaveLength(3)
  })
})
