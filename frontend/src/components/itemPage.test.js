// @vitest-environment happy-dom
// The parts of the item page: checkout card, history, placements, "Mark done", tabs, menu.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { h, ref } from 'vue'

vi.mock('../api', () => ({
  api: { get: vi.fn(async () => []), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  apiUrl: (p) => p, getToken: () => null,
}))
const { api } = await import('../api')
const { useUI } = await import('../stores/ui')
const { localToday } = await import('../utils/snooze')
const ItemCheckout = (await import('./ItemCheckout.vue')).default
const CheckoutHistory = (await import('./CheckoutHistory.vue')).default
const ItemPlacements = (await import('./ItemPlacements.vue')).default
const MaintenanceDone = (await import('./MaintenanceDone.vue')).default
const HeadMenu = (await import('./HeadMenu.vue')).default
const TabBar = (await import('./TabBar.vue')).default
const QrPanel = (await import('./QrPanel.vue')).default

let w, ui
const show = (component, props, extra = {}) => {
  w = mount(component, { props, attachTo: document.body, global: { stubs: { RouterLink: { template: '<a><slot/></a>' } } }, ...extra })
  return w
}
const button = (text) => w.findAll('button').find((b) => b.text() === text)
beforeEach(() => { setActivePinia(createPinia()); ui = useUI(); vi.clearAllMocks() })
afterEach(() => w?.unmount())

const lent = {
  id: 'i1', name: 'Drill', checkedOut: true, checkedOutTo: 'Sam', checkedOutAt: '2026-11-01T09:00:00Z',
  checkoutDue: '2026-12-01T00:00:00+00:00',
  checkoutHistory: [{ id: 'h1', action: 'out', person: 'Sam', due: '2026-12-01T00:00:00+00:00', notes: 'deck', at: '2026-11-01T09:00:00Z' }],
}

describe('ItemCheckout', () => {
  it('changes person, due date and notes of a lent item at any time, from the present values', async () => {
    show(ItemCheckout, { checkIn: vi.fn(), item: lent })
    expect(w.find('form').exists()).toBe(false)
    await button('Change details').trigger('click')
    expect(w.findAll('input').map((i) => i.element.value)).toEqual(['Sam', '2026-12-01', 'deck'])
    await w.find('input[type="date"]').setValue('2027-01-15')
    api.patch.mockResolvedValueOnce({ ...lent, checkoutDue: '2027-01-15' })
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(api.patch).toHaveBeenCalledWith('/items/i1/checkout', { person: 'Sam', due: '2027-01-15', notes: 'deck' })
    expect(w.emitted('updated')[0][0].checkoutDue).toBe('2027-01-15')
    expect(w.find('form').exists()).toBe(false)
  })

  it('warns about a due date in the past, and still saves it', async () => {
    show(ItemCheckout, { checkIn: vi.fn(), item: { ...lent, checkoutDue: null } })
    await button('Change details').trigger('click')
    expect(w.text()).not.toContain('in the past')
    await w.find('input[type="date"]').setValue('2020-01-15')
    expect(w.find('[role="status"]').text()).toBe('This date is in the past.')
    api.patch.mockResolvedValueOnce(lent)
    await w.find('form').trigger('submit')
    expect(api.patch.mock.calls[0][1].due).toBe('2020-01-15')
  })
})

describe('CheckoutHistory', () => {
  it('is a list with person and due date, three rows until Show all', async () => {
    const entries = [1, 2, 3, 4].map((n) => ({ ...lent.checkoutHistory[0], id: 'h' + n }))
    show(CheckoutHistory, { entries })
    expect(w.findAll('li')).toHaveLength(3)
    expect(w.find('li').text()).toMatch(/Checked out to Sam\s*Due .*2026 · deck/)
    await button('Show all 4').trigger('click')
    expect(w.findAll('li')).toHaveLength(4)
  })
})

describe('ItemPlacements', () => {
  const bins = [{ id: 'b1', name: 'Red toolbox' }, { id: 'b2', name: 'Christmas' }]
  const item = { id: 'i1', name: 'Hammer', quantity: 2, holdings: [{ id: 'h1', quantity: 2, bin: bins[0] }] }

  it('Move starts with no place selected, leaves out the bin it moves from, and keeps the total', async () => {
    show(ItemPlacements, { item, bins })
    await button('Move some to another place').trigger('click')
    expect(w.findAll('.modal option').map((o) => o.text())).toEqual(['(select a place)', '🗃️ Christmas', 'No bin or location'])
    expect(button('Move').attributes('disabled')).toBeDefined()
    await w.find('.modal select').setValue('bin:b2')
    await w.find('.modal input').setValue(5)
    expect(button('Move').attributes('disabled')).toBeDefined()
    expect(w.find('.field-error').text()).toContain('only 2')
    await w.find('.modal input').setValue(1)
    await w.find('.modal form').trigger('submit')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/holdings/h1/move', { toBinId: 'b2', toLocationId: null, quantity: 1 })
  })

  it('moves units straight to a location, by its full path', async () => {
    const garage = { id: 'l1', name: 'Garage' }
    const locations = [garage, { id: 'l2', name: 'Shelf', parent: garage }]
    show(ItemPlacements, { item, bins, locations })
    await button('Move some to another place').trigger('click')
    expect(w.findAll('.modal option').map((o) => o.text())).toContain('📍 Garage › Shelf')
    await w.find('.modal select').setValue('loc:l2')
    await w.find('.modal form').trigger('submit')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/holdings/h1/move', { toBinId: null, toLocationId: 'l2', quantity: 2 })
    expect(ui.toasts.at(-1).message).toBe('Moved 2 to “Garage › Shelf”')
  })

  it('Add more stock says what the new total is before it adds', async () => {
    show(ItemPlacements, { item, bins })
    await button('Add more stock').trigger('click')
    expect(w.find('.modal').text()).toContain('The total goes from 2 to 3.')
    await w.find('.modal select').setValue('bin:b2')
    await w.find('.modal form').trigger('submit')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/items/i1/holdings', { binId: 'b2', quantity: 1 })
    expect(w.emitted('changed')).toHaveLength(1)
  })
})

describe('MaintenanceDone', () => {
  const job = { id: 'm1', itemId: 'i1', name: 'Oil', recurMonths: 6, scheduledDate: '2026-01-01' }
  it('completes the job today by default, only if it is open, and Undo takes both writes back', async () => {
    show(MaintenanceDone, { job })
    api.put.mockResolvedValueOnce({ ...job, nextId: 'm2' })
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith('/items/i1/maintenance/m1', { completedDate: localToday(), onlyIfOpen: true })
    expect(w.emitted('close')).toHaveLength(1)
    await ui.toasts.at(-1).action.run()
    expect(api.post).toHaveBeenCalledWith('/items/i1/maintenance/m1/reopen', { nextId: 'm2' })
    expect(w.emitted('changed')).toHaveLength(2)
  })
})

describe('HeadMenu', () => {
  it('has the focus on its button before an action opens a dialog, so the dialog can give it back', async () => {
    const onClick = vi.fn(() => document.activeElement)
    show(HeadMenu, {}, { slots: { default: () => h('button', { class: 'danger', onClick }, 'Delete') } })
    const toggle = w.find('.head-menu-toggle').element
    Object.defineProperty(toggle, 'offsetParent', { value: document.body }) // shown, as on a phone
    await w.find('.danger').trigger('click')
    expect(onClick).toHaveReturnedWith(toggle)
  })

  it('opens, closes on an action, and Esc gives the focus back', async () => {
    show(HeadMenu, {}, { slots: { default: '<button class="danger">Delete</button>' } })
    const toggle = w.find('.head-menu-toggle')
    await toggle.trigger('click')
    expect(toggle.attributes('aria-expanded')).toBe('true')
    await w.find('.danger').trigger('click')
    expect(toggle.attributes('aria-expanded')).toBe('false')
    await toggle.trigger('click')
    w.find('.danger').element.focus()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await flushPromises()
    expect(toggle.attributes('aria-expanded')).toBe('false')
    expect(document.activeElement).toBe(toggle.element)
  })
})

describe('TabBar', () => {
  it('scrolls to a newly selected tab, and shows where more tabs are', async () => {
    const tab = ref('a')
    const badge = ref(0)
    show({
      components: { TabBar }, setup: () => ({ tab, badge }),
      template: '<TabBar><button class="tab" :class="tab===\'a\'&&\'active\'">A</button><button class="tab" :class="tab===\'b\'&&\'active\'">B {{ badge }}</button></TabBar>',
    })
    const bar = w.find('.tabs').element
    for (const [k, v] of [['clientWidth', 100], ['scrollWidth', 300]]) Object.defineProperty(bar, k, { value: v })
    Object.defineProperty(w.findAll('.tab')[1].element, 'offsetLeft', { value: 150 })
    await w.find('.tabs').trigger('scroll')
    expect(w.find('.tab-bar').classes()).toEqual(['tab-bar', 'more-right'])
    tab.value = 'b'
    await flushPromises()
    expect(bar.scrollLeft).toBe(100)
    expect(w.find('.tab-bar').classes()).toContain('more-left')
    bar.scrollLeft = 7 // the user scrolls; a new badge must not move the row
    badge.value = 1
    await flushPromises()
    expect(bar.scrollLeft).toBe(7)
  })
})

describe('QrPanel', () => {
  it('shows the product barcode, and names the record that has a code', async () => {
    show(QrPanel, { kind: 'item', targetId: 'i1', barcode: '012345678905' })
    await flushPromises()
    expect(w.text()).toContain('012345678905')
    const said = 'This code is already linked to the bin “Cables box”.'
    api.post.mockRejectedValueOnce(new Error(said))
    await w.find('input').setValue('012345678905')
    await button('Link code').trigger('click')
    await flushPromises()
    expect(ui.toasts.at(-1).message).toBe(said)
  })
})
