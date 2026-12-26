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

  it('a file can be marked as a receipt, and only an image as a photo', async () => {
    const file = (id, type, title) => ({ id, type, document: { id: 'd' + id, title } })
    const attachments = [file('a', 'photo', 'photo.jpg'), file('b', 'attachment', 'manual.pdf')]
    await item({ attachments })
    const selects = w.findAll('.file-kind')
    expect(selects[1].findAll('option').map((o) => o.text())).toEqual(['Other file', 'Receipt', 'Manual', 'Warranty'])
    api.put.mockResolvedValue({ ...base, attachments: [file('a', 'receipt', 'photo.jpg'), attachments[1]] })
    await selects[0].setValue('receipt')
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith('/items/i1/attachments/a', { type: 'receipt' })
    expect(w.findAll('.file-kind')[0].element.value).toBe('receipt')
    expect(w.find('.thumb img').exists()).toBe(true) // still a picture
    api.put.mockRejectedValue(new Error('No connection.'))
    await w.findAll('.file-kind')[1].setValue('manual')
    await flushPromises()
    expect(w.findAll('.file-kind')[1].element.value).toBe('attachment')
  })

  it('a file of a kind that is not offered still has a name', async () => {
    await item({ attachments: [{ id: 'a', type: 'wifi', document: { id: 'da', title: 'router.pdf' } }] })
    const names = w.findAll('.file-kind option').map((o) => o.text())
    expect(names[0]).toBe('Wi-Fi details')
    expect(names).not.toContain('wifi')
    expect(w.get('.file-kind').element.value).toBe('wifi')
  })

  it('does not save a repeat that HomeHoard cannot use', async () => {
    await item()
    const field = (text) => w.findAll('label').find((l) => l.text().startsWith(text))
    await field('Task').get('input').setValue('Oil')
    for (const bad of [0, -3, 1.5, 5000]) {
      await field('Repeat every').get('input').setValue(bad)
      await button('Add').trigger('click')
      expect(w.get('#repeat-error').text()).toContain('whole number from 1 to 1200')
    }
    expect(api.post).not.toHaveBeenCalled()
    await field('Repeat every').get('input').setValue('')
    await button('Add').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(w.find('.field-error').exists()).toBe(false)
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

  it('saves a quantity of 0 as 0', async () => {
    await item({ quantity: 0 })
    api.put.mockImplementation(async (_u, body) => ({ ...base, ...body, labels: [] }))
    await button('Edit').trigger('click')
    await button('Save').trigger('click')
    await flushPromises()
    expect(api.put.mock.calls[0][1].quantity).toBe(0)
  })

  const field = (label) => w.findAll('label.field').find((l) => l.text().startsWith(label)).find('input')

  it('Edit goes to the name, Enter in a field saves once, and the focus goes back to Edit', async () => {
    await item()
    await w.findAll('.tab')[1].trigger('click') // the fields are on another tab
    await button('Edit').trigger('click')
    await flushPromises()
    expect(document.activeElement).toBe(field('Name').element)
    expect(w.find('.tab.active').text()).toBe('Details')
    api.put.mockImplementation(async (_u, body) => ({ ...base, ...body, labels: [] }))
    await field('Name').setValue('New name')
    // Enter in a field is a submit of its form, by the form's submit button.
    expect(button('Save').attributes()).toMatchObject({ type: 'submit', form: w.get('form').attributes('id') })
    w.get('form').trigger('submit')
    await w.get('form').trigger('submit')
    await flushPromises()
    expect(api.put).toHaveBeenCalledTimes(1)
    expect(document.activeElement).toBe(button('Edit').element)
  })

  it('does not save an item without a name', async () => {
    await item()
    await button('Edit').trigger('click')
    await field('Name').setValue(' ')
    await w.get('form').trigger('submit')
    expect(api.put).not.toHaveBeenCalled()
    expect(w.get('.field-error').text()).toBe('Enter a name for the item.')
  })

  it('Archive goes to Restore, and Restore goes to Edit', async () => {
    await item()
    api.patch.mockImplementation(async (_u, body) => ({ ...base, ...body }))
    await button('Archive').trigger('click')
    await flushPromises()
    expect(document.activeElement).toBe(button('Restore').element)
    await button('Restore').trigger('click')
    await flushPromises()
    expect(document.activeElement).toBe(button('Edit').element)
  })

  it('says before a save that something else has the barcode', async () => {
    await item({ barcode: '111' })
    const get = api.get.getMockImplementation()
    const holders = { 111: 'Other blender', 222: 'Red toolbox' }
    api.get.mockImplementation(async (url) => {
      const c = url.split('/barcode/')[1]
      return c ? { status: 'registered', kind: 'bin', targetId: 'b', target: { name: holders[c] } } : get(url)
    })
    api.put.mockImplementation(async (_u, body) => ({ ...base, ...body, labels: [] }))
    await button('Edit').trigger('click')
    await field('Barcode').setValue('222')
    await button('Save').trigger('click')
    await flushPromises()
    expect(api.put).not.toHaveBeenCalled()
    expect(w.get('.warn-note').text()).toContain('The bin “Red toolbox” already has this barcode.')
    await field('Barcode').trigger('keydown', { key: 'Enter' }) // to the button, not past the warning
    expect(document.activeElement).toBe(button('Save anyway').element)
    await button('Save anyway').trigger('click')
    await flushPromises()
    expect(api.put.mock.calls[0][1].barcode).toBe('222')

    // A barcode that did not change is not news.
    await button('Edit').trigger('click')
    await field('Name').setValue('X')
    await button('Save').trigger('click')
    await flushPromises()
    expect(api.put).toHaveBeenCalledTimes(2)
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

  const out = { checkedOut: true, checkedOutTo: 'Sam', checkedOutAt: '2026-11-01', checkoutDue: null, checkoutHistory: [{ id: 'h1', action: 'out' }] }
  const inAgain = { ...base, checkoutHistory: [{ id: 'h2', action: 'in' }] }

  it('a check in from the edit form shows, and keeps what is typed', async () => {
    await item(out)
    await button('Edit').trigger('click')
    const name = w.findAll('label.field').find((l) => l.text().startsWith('Name')).find('input')
    await name.setValue('New name')
    api.post.mockResolvedValueOnce(inAgain)
    await button('Check in').trigger('click')
    await flushPromises()
    expect(w.find('.checkout').exists()).toBe(false)
    expect(name.element.value).toBe('New name')
  })

  it('a live refresh that was on its way when Edit opened does not overwrite the form', async () => {
    await item(out)
    let answer
    api.get.mockImplementationOnce(() => new Promise((r) => { answer = r }))
    useUI().dataVersion += 1
    await flushPromises()
    expect(answer).toBeTruthy()
    await button('Edit').trigger('click')
    const name = w.findAll('label.field').find((l) => l.text().startsWith('Name')).find('input')
    await name.setValue('New name')
    api.post.mockResolvedValueOnce(inAgain)
    await button('Check in').trigger('click')
    await flushPromises()
    answer({ ...base, ...out })
    await flushPromises()
    expect(name.element.value).toBe('New name')
    expect(w.find('.checkout').exists()).toBe(false)
  })

  it('Undo of a check in shows the item as checked out again', async () => {
    await item(out)
    api.post.mockResolvedValueOnce(inAgain)
    await button('Check in').trigger('click')
    await flushPromises()
    expect(w.find('.checkout').exists()).toBe(false)
    api.post.mockResolvedValueOnce({ ...base, ...out })
    await useUI().toasts.at(-1).action.run()
    await flushPromises()
    expect(api.post).toHaveBeenLastCalledWith('/items/i1/checkin/undo', { entryId: 'h2' })
    expect(w.find('.checkout').text()).toContain('Checked out to Sam')
  })

  it('a double tap on Check out or Archive sends one request', async () => {
    for (const [text, call] of [['Check out', api.post], ['Archive', api.patch]]) {
      await item()
      let answer
      call.mockImplementationOnce(() => new Promise((r) => { answer = r }))
      await button(text).trigger('click')
      expect(button(text).element.disabled).toBe(true)
      await button(text).trigger('click')
      expect(call).toHaveBeenCalledTimes(1)
      answer({ ...base })
      await flushPromises()
      expect(button(text).element.disabled).toBe(false)
      w.unmount()
    }
  })

  it.each([{ archived: true }, { soldDate: '2026-01-01' }])('offers no Mark done when the item is gone: %o', async (gone) => {
    await item(gone, [{ id: 'a', name: 'Oil', cost: 0, completedDate: null }])
    expect(w.text()).toContain('Oil')
    expect(button('Mark done')).toBeUndefined()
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
  it('says why a job of an archived or sold item cannot be marked done', async () => {
    const job = (id, over) => ({ id, name: 'Job ' + id, itemId: 'i1', itemName: 'X', status: 'scheduled', scheduledDate: null, ...over })
    await open(Maintenance, { '/maintenance': { costTotal: 0, entries: [
      job('a', { itemArchived: true }), job('b', { itemSold: true }), job('c')] } })
    const rows = w.findAll('.jobs li')
    expect(rows.map((r) => r.text().includes('Mark done'))).toEqual([false, false, true])
    expect(rows[0].text()).toContain('Item archived')
    expect(rows[1].text()).toContain('Item sold')
  })

  it('shows each job once, the soonest open job first', async () => {
    const job = (id, status, scheduledDate) => ({ id, name: 'Job ' + id, itemId: 'i1', itemName: 'X', status, scheduledDate,
      completedDate: status === 'completed' ? '2026-01-01' : null })
    await open(Maintenance, { '/maintenance': { costTotal: 0, entries: [
      job('none', 'scheduled', null), job('late', 'scheduled', '2027-05-01'), job('soon', 'scheduled', '2027-01-01'), job('done', 'completed', '2026-01-01')] } })
    expect(w.findAll('.jobs').map((ul) => ul.findAll('strong').map((s) => s.text())))
      .toEqual([['Job soon', 'Job late', 'Job none'], ['Job done']])
    expect(w.findAll('button').filter((b) => b.text() === 'Mark done')).toHaveLength(3)
  })
})
