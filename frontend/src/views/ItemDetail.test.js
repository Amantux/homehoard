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
const { useVault } = await import('../stores/vault')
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

  it('offers Use one and Used it up while there is stock', async () => {
    await item()
    expect(button('Use one')).toBeTruthy()
    expect(button('Used it up')).toBeTruthy()
  })

  it('offers neither use button when nothing is counted', async () => {
    await item({ quantity: 0 })
    expect(button('Use one')).toBeUndefined()
    expect(button('Used it up')).toBeUndefined()
  })

  it('Use one posts a single unit to the consume endpoint', async () => {
    await item()
    api.post.mockResolvedValue({ ...base, quantity: 1, consumed: 1, previousOnHand: 2 })
    await button('Use one').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/items/i1/consume', { quantity: 1 })
  })

  it('Used it up posts the whole quantity the page shows', async () => {
    await item({ quantity: 3 })
    api.post.mockResolvedValue({ ...base, quantity: 0, consumed: 3, previousOnHand: 3 })
    await button('Used it up').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/items/i1/consume', { quantity: 3 })
  })

  it('a use lands on the page: the count drops and the buttons follow the stock', async () => {
    await item({ quantity: 1 })
    api.post.mockResolvedValue({ ...base, quantity: 0, consumed: 1, previousOnHand: 1 })
    await button('Used it up').trigger('click')
    await flushPromises()
    expect(useUI().toasts.at(-1).message).toBe('Used 1. You now have 0 of “Paracetamol”')
    // The buttons render off the quantity, so their going is the reload showing.
    expect(button('Use one')).toBeUndefined()
    expect(button('Used it up')).toBeUndefined()
  })

  it('a refused use says why and leaves the page as it was', async () => {
    await item()
    api.post.mockRejectedValue(Object.assign(
      new Error('This item is stocked in several places. To change the quantity, edit placements.'),
      { status: 409 }))
    await button('Use one').trigger('click')
    await flushPromises()
    expect(useUI().toasts.at(-1)).toMatchObject({
      type: 'error',
      message: 'This item is stocked in several places. To change the quantity, edit placements.',
    })
    expect(button('Use one')).toBeTruthy() // stock and buttons remain
    expect(api.put).not.toHaveBeenCalled()
  })

  it('Undo of a use puts back the exact number, while nothing has moved', async () => {
    await item()
    api.post.mockResolvedValue({ ...base, quantity: 1, consumed: 1, previousOnHand: 2 })
    await button('Use one').trigger('click')
    await flushPromises()
    const toast = useUI().toasts.at(-1)
    expect(toast.action.label).toBe('Undo')
    // The page's reads now report the post-use count, so Undo can verify.
    api.get.mockImplementation(async (url) => (url === '/items/i1' ? { ...base, quantity: 1 } : []))
    api.put.mockResolvedValue({ ...base, quantity: 2 })
    await toast.action.run()
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith('/items/i1', { quantity: 2 })
    expect(useUI().toasts.at(-1).message).toBe('Use undone. You have 2 of “Paracetamol”')
  })

  it('Undo refuses when the count moved on since the use', async () => {
    await item()
    api.post.mockResolvedValue({ ...base, quantity: 1, consumed: 1, previousOnHand: 2 })
    await button('Use one').trigger('click')
    await flushPromises()
    const toast = useUI().toasts.at(-1)
    // Someone added stock in the meantime: the count no longer reads as the use left it.
    api.get.mockImplementation(async (url) => (url === '/items/i1' ? { ...base, quantity: 5 } : []))
    await toast.action.run()
    await flushPromises()
    expect(api.put).not.toHaveBeenCalled()
    expect(useUI().toasts.at(-1).type).toBe('error')
  })

  it('an expired item says so and can be archived with Undo', async () => {
    await item({ expiresOn: addDays(localToday(), -5) })
    expect(w.find('.page-head .badge.danger').text()).toBe('Expired')
    api.patch.mockImplementation(async (_u, body) => ({ ...base, ...body }))
    await button('Archive this item').trigger('click')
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

  it('a double tap on Archive sends one request', async () => {
    await item()
    let answer
    api.patch.mockImplementationOnce(() => new Promise((r) => { answer = r }))
    await button('Archive').trigger('click')
    expect(button('Archive').element.disabled).toBe(true)
    await button('Archive').trigger('click')
    expect(api.patch).toHaveBeenCalledTimes(1)
    answer({ ...base })
    await flushPromises()
    expect(button('Archive').element.disabled).toBe(false)
  })

  it('Check out asks first: Cancel records nothing, one submit records the loan with its details', async () => {
    await item()
    const sheet = () => w.find('[role="dialog"]')
    const inSheet = (text) => sheet().findAll('button').find((b) => b.text() === text)
    await button('Check out').trigger('click')
    await flushPromises()
    expect(document.activeElement).toBe(sheet().find('input').element)
    await inSheet('Cancel').trigger('click')
    expect(sheet().exists()).toBe(false)
    expect(api.post).not.toHaveBeenCalled()

    await button('Check out').trigger('click')
    await flushPromises()
    await sheet().find('input').setValue(' Sam ')
    let answer
    api.post.mockImplementationOnce(() => new Promise((r) => { answer = r }))
    await sheet().find('form').trigger('submit')
    await sheet().find('form').trigger('submit')
    expect(api.post).toHaveBeenCalledExactlyOnceWith('/items/i1/checkout', { person: 'Sam', due: null, notes: '' })
    answer({ ...base, ...out })
    await flushPromises()
    expect(sheet().exists()).toBe(false)
    expect(w.find('.checkout').text()).toContain('Checked out to Sam')
    // The Check out button is gone: the keyboard goes on from the card of the loan.
    expect(document.activeElement).toBe(w.find('.checkout strong').element)
  })

  it('keeps the check out sheet open, with the reason, when it fails', async () => {
    await item()
    await button('Check out').trigger('click')
    api.post.mockRejectedValueOnce(new Error('This item is already checked out.'))
    await w.find('[role="dialog"] form').trigger('submit')
    await flushPromises()
    expect(w.find('[role="dialog"] [role="alert"]').text()).toBe('This item is already checked out.')
  })

  it('marks an overdue loan in the header and on the card', async () => {
    await item({ ...out, checkoutDue: '2026-01-02', overdue: true })
    expect(w.findAll('.page-head .badge').map((b) => b.text())).toContain('Overdue')
    expect(w.find('.checkout .badge.danger').text()).toMatch(/^Overdue/)
  })

  it('lists every place of a split item, and no single path', async () => {
    api.get.mockReset()
    await open(ItemDetail, {
      '/items/i1': { ...base, placementCount: 2, bin: { id: 'b1', name: 'Christmas' }, location: { id: 'l1', name: 'Attic' },
        holdings: [{ id: 'h1', quantity: 2, bin: { id: 'b1', name: 'Christmas' }, location: { id: 'l1', name: 'Attic' } },
                   { id: 'h2', quantity: 1, location: { id: 'l2', name: 'Garage' } }] },
      '/items/i1/maintenance': { entries: [], costTotal: 0 },
      '/items/i1/path': [{ id: 'l1', type: 'location', name: 'Attic' }, { id: 'i1', type: 'item', name: 'Paracetamol' }],
    })
    const terms = w.findAll('.kv dt').map((d) => d.text())
    expect(terms).toContain('Places')
    expect(terms).not.toContain('Bin')
    expect(w.findAll('.kv dd')[0].findAll('div').map((d) => d.text())).toEqual(['Christmas · Attic: 2', 'Garage: 1'])
    expect(w.find('.breadcrumb').text()).not.toContain('Attic')
  })

  it.each([[{}, 'No reminder'], [{ minQuantity: 2 }, 'At 2 or less'], [{ minQuantity: 0, targetQuantity: 4 }, 'At 0 or less, buy up to 4']])(
    'shows the restock settings: %o', async (over, text) => {
      await item(over)
      const i = w.findAll('.kv dt').findIndex((d) => d.text() === 'Restock')
      expect(w.findAll('.kv dd')[i].text()).toBe(text)
    })

  describe('and the vault', () => {
    const unlock = (locked = false) => useVault().$patch({ configured: true, locked })
    const text = () => w.findAll('.head-actions button').map((b) => b.text())

    it('takes a hidden item out, with Undo', async () => {
      await item({ hidden: true })
      unlock()
      await flushPromises()
      expect(w.find('.page-head').text()).toContain('🔒 Hidden')
      expect(text()).not.toContain('Hide in vault')
      api.patch.mockResolvedValue({})
      await button('Remove from the vault').trigger('click')
      await flushPromises()
      expect(api.patch).toHaveBeenLastCalledWith('/items/i1', { hidden: false })
      expect(text()).toContain('Hide in vault')
      await useUI().toasts.at(-1).action.run()
      expect(api.patch).toHaveBeenLastCalledWith('/items/i1', { hidden: true })
    })

    it('hides an item, and leaves its page when the vault is locked', async () => {
      await item()
      unlock(true)
      api.get.mockImplementation(async (url) => (url === '/vault/status' ? { configured: true, locked: true } : []))
      api.patch.mockResolvedValue({})
      await button('Hide in vault').trigger('click')
      expect(api.patch).not.toHaveBeenCalled()
      useUI().resolveConfirm(true)
      await flushPromises()
      expect(api.patch).toHaveBeenLastCalledWith('/items/i1', { hidden: true })
      expect(w.vm.$router.currentRoute.value.path).toBe('/items')
    })

    it('takes a hidden item off the screen when the vault locks, an open form too', async () => {
      await item({ hidden: true })
      unlock()
      await flushPromises()
      await button('Edit').trigger('click')
      unlock(true)
      await flushPromises()
      expect(w.text()).not.toContain('Paracetamol')
      expect(w.findAll('input')).toHaveLength(0)
      expect(w.text()).toContain('was deleted or never existed')
    })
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
