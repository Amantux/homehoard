// @vitest-environment happy-dom
// Locations, bins and their detail pages: what they list, and what a delete says.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

vi.mock('../api', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), del: vi.fn() },
  apiUrl: (p) => p,
  getToken: () => null,
}))

const { api } = await import('../api')
const { useUI } = await import('../stores/ui')
const views = {
  Locations: (await import('./Locations.vue')).default,
  LocationDetail: (await import('./LocationDetail.vue')).default,
  Bins: (await import('./Bins.vue')).default,
  BinDetail: (await import('./BinDetail.vue')).default,
}

const loc = (id, name, parent, o = {}) => ({
  id, name, description: '', parent: parent || null, children: [], bins: [], itemCount: 0, childCount: 0, ...o })
const GARAGE = loc('g', 'Garage')
const BENCH = loc('w', 'Workbench', { id: 'g', name: 'Garage' })
const item = (id, name) => ({ id, name, quantity: 1, placementCount: 1, labels: [] })
const NOTHING = { itemCount: 0, groups: [], onDelete: { items: 0, bins: 0, locations: 0 } }

describe('places', () => {
  let wrapper, ui, router, answers
  beforeEach(() => {
    vi.resetAllMocks()
    const pinia = createPinia()
    setActivePinia(pinia)
    ui = useUI()
    answers = {
      '/locations': [GARAGE, BENCH, loc('l', 'Loft')],
      '/bins': [],
      '/labels': [],
      '/groups': { currency: 'USD' },
      '/locations/g': { ...GARAGE, items: [item('i1', 'Ladder')], itemCount: 1, totalPrice: 0 },
      '/locations/g/path': [{ id: 'g', name: 'Garage' }],
      '/locations/g/below': NOTHING,
      '/bins/b': { id: 'b', name: 'Red toolbox', description: '', locationId: 'w',
        location: { id: 'w', name: 'Workbench' }, items: [], itemCount: 0, totalPrice: 0, attachments: [] },
    }
    api.get.mockImplementation(async (url) => {
      const a = answers[url]
      if (a === undefined) throw Object.assign(new Error('Not found.'), { status: 404 })
      return structuredClone(a)
    })
    router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/locations/:id', component: views.LocationDetail },
        { path: '/bins/:id', component: views.BinDetail },
        { path: '/:rest(.*)*', component: { render: () => null } },
      ],
    })
  })
  afterEach(() => wrapper?.unmount())

  async function open(view, path) {
    router.push(path)
    await router.isReady()
    wrapper = mount(views[view], { global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
  }
  const button = (label) => wrapper.findAll('button').find((b) => b.text() === label)
  async function click(label) {
    await button(label).trigger('click')
    await flushPromises()
  }
  const options = () => wrapper.findAll('select option').map((o) => o.text())

  it('an empty location in the list says 0 items', async () => {
    answers['/locations'][0].childCount = 1
    await open('Locations', '/locations')
    const row = (name) => wrapper.findAll('.tree-label').find((r) => r.text().includes(name))
    expect(row('Loft').find('.badge').text()).toBe('0 items')
    expect(row('Garage').text()).not.toContain('0 items') // it says "1 sub"
    await wrapper.find('input[aria-label="Search locations"]').setValue('o')
    const hit = (name) => wrapper.findAll('.search-hit').find((r) => r.text().includes(name))
    expect(hit('Loft').find('.badge').text()).toBe('0 items')
  })

  describe('a location page', () => {
    const BELOW = {
      itemCount: 3,
      groups: [
        { id: 'w', name: 'Workbench', path: 'Workbench', itemCount: 1, items: [item('i2', 'Drill')] },
        { id: 's', name: 'Shelf', path: 'Workbench › Shelf', itemCount: 2, items: [item('i3', 'Glue')] },
      ],
      onDelete: { items: 4, bins: 1, locations: 2 },
    }

    it('shows items in sub-locations in their own open group, and keeps its own count', async () => {
      answers['/locations/g/below'] = BELOW
      await open('LocationDetail', '/locations/g')
      const group = wrapper.find('details.below')
      expect(group.attributes('open')).toBeDefined()
      expect(group.find('summary').text()).toContain('3 items')
      expect(group.findAll('h3').map((h) => h.text().replace(/\s+/g, ' ')))
        .toEqual(['📍 Workbench 1 item', '📍 Workbench › Shelf 2 items'])
      expect(group.text()).toContain('Drill')
      expect(group.text()).toContain('This page shows 1 of 2 items.')
      expect(wrapper.find('.tab.active .badge').text()).toBe('1')
    })

    it('Edit goes to the name, and Save goes back to Edit', async () => {
      await open('LocationDetail', '/locations/g')
      await click('Edit')
      expect(document.activeElement).toBe(wrapper.get('#location-edit input').element)
      await wrapper.get('#location-edit').trigger('submit')
      await flushPromises()
      expect(api.put).toHaveBeenCalledTimes(1)
      expect(document.activeElement).toBe(button('Edit').element)
    })

    it('has no such group when there is nothing below', async () => {
      await open('LocationDetail', '/locations/g')
      expect(wrapper.find('details.below').exists()).toBe(false)
    })

    it('says before a delete how much goes and how many items lose their place', async () => {
      answers['/locations/g/below'] = BELOW
      await open('LocationDetail', '/locations/g')
      await click('Delete')
      expect(ui.confirmRequest.body).toBe('The location moves to the Trash for 30 days, with 2 sub-locations and 1 bin. 4 items will lose their place. '
        + 'HomeHoard does not delete items. Items in this location stay, but lose their location.')
      ui.resolveConfirm(false)
    })

    it('does not ask for the location again after it is deleted', async () => {
      api.del.mockImplementation(async () => { delete answers['/locations/g']; ui.dataChanged(); return '' })
      await open('LocationDetail', '/locations/g')
      await click('Delete')
      api.get.mockClear()
      ui.resolveConfirm(true)
      await flushPromises()
      expect(router.currentRoute.value.path).toBe('/locations')
      expect(api.get).not.toHaveBeenCalled()
    })

    it('refreshes as before when the delete fails', async () => {
      api.del.mockRejectedValue(new Error('offline'))
      await open('LocationDetail', '/locations/g')
      await click('Delete')
      ui.resolveConfirm(true)
      await flushPromises()
      api.get.mockClear()
      ui.dataChanged()
      await flushPromises()
      expect(api.get).toHaveBeenCalledWith('/locations/g')
    })
  })

  describe('a bin page', () => {
    // The page cannot know about items in a locked vault, and must not hint at them.
    // So the same words come up for every bin, also for one with items in it.
    const DELETE_TEXT = 'The bin moves to the Trash for 30 days, with its photos. HomeHoard does not delete items. '
      + 'Items in this bin stay, but lose their bin.'

    it.each([['empty', []], ['full', [item('i1', 'Hammer')]]])('asks the same before a delete: %s', async (_n, items) => {
      Object.assign(answers['/bins/b'], { items, itemCount: items.length })
      await open('BinDetail', '/bins/b')
      if (!items.length) expect(wrapper.text()).toContain('There are no items to show in this bin.')
      await click('Delete')
      expect(ui.confirmRequest.body).toBe(DELETE_TEXT)
      ui.resolveConfirm(false)
    })

    it('does not ask for the bin again after it is deleted', async () => {
      api.del.mockImplementation(async () => { delete answers['/bins/b']; ui.dataChanged(); return '' })
      await open('BinDetail', '/bins/b')
      await click('Delete')
      api.get.mockClear()
      ui.resolveConfirm(true)
      await flushPromises()
      expect(router.currentRoute.value.path).toBe('/bins')
      expect(api.get).not.toHaveBeenCalled()
    })

    it('a new name or place that makes a twin warns before the save', async () => {
      answers['/bins'] = [answers['/bins/b'], { id: 'x', name: 'Cables', locationId: 'w' }, { id: 'y', name: 'Red toolbox', locationId: 'w' }]
      api.put.mockImplementation(async () => answers['/bins/b'])
      await open('BinDetail', '/bins/b')
      await click('Edit')
      const name = wrapper.get('#bin-edit input')
      expect(document.activeElement).toBe(name.element)
      expect(wrapper.find('.warn-note').exists()).toBe(false) // a twin from before the edit
      await name.setValue('cables')
      expect(wrapper.get('.warn-note').text()).toContain('“Garage › Workbench” already has a bin with the name “Cables”.')
      await name.trigger('keydown', { key: 'Enter' }) // to the button, not past the warning
      expect(document.activeElement).toBe(button('Save anyway').element)
      await click('Save anyway')
      expect(api.put).toHaveBeenCalledTimes(1)
      expect(document.activeElement).toBe(button('Edit').element)
    })

    it('a save that is faster than the list of bins still warns', async () => {
      await open('BinDetail', '/bins/b')
      let answer
      const get = api.get.getMockImplementation()
      api.get.mockImplementation((url) => (url === '/bins' ? new Promise((r) => { answer = r }) : get(url)))
      await click('Edit')
      await wrapper.get('#bin-edit input').setValue('cables')
      await click('Save')
      answer([{ id: 'x', name: 'Cables', locationId: 'w' }])
      await flushPromises()
      expect(api.put).not.toHaveBeenCalled()
      expect(wrapper.find('.warn-note').exists()).toBe(true)
    })

    it('shows the quantity in this bin, and marks hidden and archived items', async () => {
      answers['/bins/b'].items = [
        { ...item('i1', 'Saw'), quantity: 5, quantityHere: 2, placementCount: 2, hidden: true, archived: true },
        { ...item('i2', 'Bolts'), quantity: 9, quantityHere: 9 }]
      await open('BinDetail', '/bins/b')
      expect(wrapper.findAll('.item-card .sub').map((e) => e.text())).toEqual(['Qty here: 2 of 5', 'Qty: 9'])
      expect(wrapper.findAll('.item-card .badge').map((e) => e.text())).toEqual(['Archived', '🔒 Hidden'])
    })

    it('gives the full path of each location in the form', async () => {
      await open('BinDetail', '/bins/b')
      await click('Edit')
      expect(options()).toEqual(['None', 'Garage', 'Garage › Workbench', 'Loft'])
    })
  })

  describe('a new bin', () => {
    const name = () => wrapper.find('.modal input')
    beforeEach(async () => {
      answers['/bins'] = [{ id: 'b', name: 'Cables box', locationId: 'w', location: { id: 'w', name: 'Workbench' }, itemCount: 1 }]
      api.post.mockResolvedValue({ id: 'new' })
      await open('Bins', '/bins')
      await click('＋ New bin')
    })

    it('gives the full path of each location, on the cards too', () => {
      expect(options()).toEqual(['None', 'Garage', 'Garage › Workbench', 'Loft'])
      expect(wrapper.find('.bin-place').text()).toBe('📍 Garage › Workbench')
    })

    it('warns about the same name in the same location, and still allows it', async () => {
      await name().setValue(' cables BOX ')
      expect(wrapper.find('.twin').exists()).toBe(false) // no location: another place
      await wrapper.find('.modal select').setValue('w')
      expect(wrapper.find('[role="status"] .twin').text().replace(/\s+/g, ' ')).toBe(
        '“Garage › Workbench” already has a bin with the name “Cables box”. Enter a different name, or select Create anyway.')

      await name().trigger('keyup.enter') // goes to the button, not past the warning
      expect(api.post).not.toHaveBeenCalled()
      expect(document.activeElement).toBe(button('Create anyway').element)

      await click('Create anyway')
      expect(api.post).toHaveBeenCalledWith('/bins', { name: 'cables BOX', description: '', locationId: 'w' })
    })

    it('two taps create one bin, and a failure keeps the form', async () => {
      let fail
      api.post.mockReturnValue(new Promise((_r, reject) => { fail = reject }))
      await name().setValue('Paint')
      button('Create').trigger('click')
      name().trigger('keyup.enter')
      await flushPromises()
      expect(api.post).toHaveBeenCalledTimes(1)
      fail(new Error('offline'))
      await flushPromises()
      expect(ui.toasts.at(-1).message).toBe('offline')
      expect(name().element.value).toBe('Paint')
    })
  })
})
