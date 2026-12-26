// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

vi.mock('../api', () => ({ api: { get: vi.fn(), post: vi.fn(), del: vi.fn() } }))
// The camera itself is ScannerModal.test.js's; here a code is typed.
vi.mock('../components/zxingPrefetch', () => ({
  prefetchZxing: () => Promise.reject(new Error('no camera')), resetZxing: () => {},
}))

const { api } = await import('../api')
const { useUI } = await import('../stores/ui')
const Stocktake = (await import('./Stocktake.vue')).default

const row = (id, name, recorded, extra = {}) => ({
  holdingId: id, itemId: 'i-' + id, name, bin: null, recorded, lentOut: false, lentTo: '',
  otherPlaces: 0, codes: ['code-' + id], line: null, ...extra,
})
const apiError = (status, message) => Object.assign(new Error(message), { status })

describe('Stocktake', () => {
  let wrapper, ui, router, server

  // What App.vue wires to every successful write: open views are told to refresh.
  const wrote = (value) => { ui.dataChanged(); return value }

  beforeEach(() => {
    setActivePinia(createPinia())
    ui = useUI()
    server = {
      id: 's', status: 'open', startedAt: '2026-12-25T10:00:00+00:00', finishedAt: null,
      place: { kind: 'location', id: 'loc', name: 'Garage', path: '' },
      rows: [row('a', 'Drill', 1), row('b', 'Screws', 10), row('c', 'Tape', 4),
             row('d', 'Ladder', 1, { lentOut: true, lentTo: 'Bo' })],
      total: 3, counted: 0, changes: [], conflicts: [], revision: 'rev-1',
    }
    api.get.mockReset().mockImplementation(async () => structuredClone(server))
    api.post.mockReset().mockImplementation(async (path, body) => {
      const r = server.rows.find((x) => x.holdingId === body.holdingId)
      const counted = { found: r?.recorded, missing: 0 }[body.outcome] ?? Number(body.quantity)
      const line = { id: 'l-' + body.holdingId, counted, recorded: r?.recorded }
      if (r) r.line = line
      return wrote(structuredClone(line))
    })
    api.del.mockReset().mockImplementation(async () => wrote(''))
  })
  afterEach(() => { wrapper?.unmount(); sessionStorage.clear() })

  async function open(path = '/stocktakes/s') {
    router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/stocktakes/:id', component: Stocktake },
               { path: '/:rest(.*)*', component: { render: () => null } }],
    })
    await router.push(path)
    wrapper = mount({ template: '<router-view />' }, { global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
  }
  const button = (label) => wrapper.findAll('button').find(
    (b) => (b.attributes('aria-label') || b.text()) === label)
  async function click(label) {
    expect(button(label), label).toBeTruthy()
    await button(label).trigger('click')
    await flushPromises()
  }
  const listed = () => wrapper.findAll('.card-flush .st-row strong').map((e) => e.text())

  it('counts a row with one request and no refetch', async () => {
    await open()
    expect(wrapper.text()).toContain('0 of 3 counted')
    await click('Found: Drill')
    expect(api.post).toHaveBeenCalledExactlyOnceWith('/stocktakes/s/lines', { holdingId: 'a', recorded: 1, outcome: 'found' })
    expect(api.get).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('1 of 3 counted')
  })

  it('keeps a counted row in its slot until the list is opened again', async () => {
    await open()
    await click('Missing: Drill')
    expect(listed()).toEqual(['Drill', 'Screws', 'Tape'])
    await click('Counted 1')
    expect(listed()).toEqual(['Drill'])
    await click('To count 2')
    expect(listed()).toEqual(['Screws', 'Tape'])
  })

  it('takes a corrected quantity, and takes a count back', async () => {
    await open()
    await click('Change quantity: Screws')
    await wrapper.find('input[aria-label="How many are here: Screws"]').setValue('8')
    await wrapper.find('.st-row form').trigger('submit')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/stocktakes/s/lines', { holdingId: 'b', recorded: 10, outcome: 'quantity', quantity: 8 })
    expect(wrapper.text()).toContain('10 → 8')
    await click('Undo: Screws')
    expect(api.del).toHaveBeenCalledWith('/stocktakes/s/lines/l-b')
    expect(wrapper.text()).toContain('0 of 3 counted')
  })

  it('steps in whole decimals and keeps the number when saving fails', async () => {
    server.rows[1].recorded = 2.3
    await open()
    await click('Change quantity: Screws')
    await click('One less: Screws')
    const field = () => wrapper.find('input[aria-label="How many are here: Screws"]')
    expect(field().element.value).toBe('1.3')
    api.post.mockRejectedValueOnce(apiError(0, 'offline'))
    await wrapper.find('.st-row form').trigger('submit')
    await flushPromises()
    expect(field().element.value).toBe('1.3')
  })

  it('refreshes once after a tap that another change arrived during', async () => {
    await open()
    api.post.mockImplementationOnce(async () => {
      server.rows[1].line = { id: 'l-b', counted: 10, recorded: 10 }
      ui.dataChanged() // the poll, while the tap is on its way
      server.rows[0].line = { id: 'l-a', counted: 1, recorded: 1 }
      return wrote({ id: 'l-a', counted: 1, recorded: 1 })
    })
    await click('Found: Drill')
    expect(api.get).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('2 of 3 counted')
  })

  it('picks up a change from another phone, but not one read before a tap here', async () => {
    await open()
    server.rows[1].line = { id: 'l-b', counted: 10, recorded: 10 }
    ui.dataChanged()
    await flushPromises()
    expect(wrapper.text()).toContain('1 of 3 counted')

    let answer
    api.get.mockImplementationOnce(() => new Promise((r) => { answer = r }))
    const stale = structuredClone(server)
    ui.dataChanged()
    await click('Found: Drill')
    answer(stale)
    await flushPromises()
    expect(wrapper.text()).toContain('2 of 3 counted')
  })

  it('lists a lent-out item apart and never asks to count it', async () => {
    await open()
    expect(button('Missing: Ladder')).toBeFalsy()
    expect(wrapper.find('.lent').text()).toContain('With Bo')
    await click('Check in: Ladder')
    expect(api.post).toHaveBeenCalledWith('/items/i-d/checkin', {})
  })

  describe('scanning', () => {
    async function scan(code) {
      if (!wrapper.find('input[aria-label="Code"]').exists()) await click('📷 Scan')
      await wrapper.find('input[aria-label="Code"]').setValue(code)
      await wrapper.find('.scan-card form.row').trigger('submit')
      await flushPromises()
    }
    const said = () => wrapper.find('.said').text()

    it('marks a single item found', async () => {
      await open()
      await scan('code-a')
      expect(said()).toBe('Found Drill')
      expect(wrapper.text()).toContain('1 of 3 counted')
    })
    it('asks how many when more than one is on record', async () => {
      await open()
      await scan('https://home.example/#/t/code-b')
      expect(api.post).not.toHaveBeenCalled()
      expect(said()).toBe('How many Screws are here?')
      expect(wrapper.find('.boxed').text()).toContain('Screws')
    })
    it('says a code is not in this count without asking anyone what it is', async () => {
      await open()
      const before = api.get.mock.calls.length
      await scan('hidden-or-unknown')
      expect(said()).toBe('That code is not in this count.')
      expect(api.get.mock.calls.length).toBe(before)
      expect(api.post).not.toHaveBeenCalled()
    })
    it('says a lent-out item is lent out', async () => {
      await open()
      await scan('code-d')
      expect(said()).toContain('Ladder is lent out')
    })
  })

  describe('review', () => {
    beforeEach(() => {
      server.rows[0].line = { id: 'l-a', counted: 1, recorded: 1 }
      server.rows[1].line = { id: 'l-b', counted: 0, recorded: 10 }
      server.changes = [{ lineId: 'l-b', itemId: 'i-b', name: 'Screws', bin: null, from: 10, to: 0 }]
    })

    it('lists what will change, and says what the rest will do', async () => {
      await open('/stocktakes/s?step=review')
      const text = wrapper.text()
      expect(text).toContain('1 quantity will change')
      expect(text).toContain('1 counted as expected')
      expect(text).toContain('1 item not counted. HomeHoard does not treat it as missing.')
    })

    it('applies the revision that was reviewed, after a confirm that says what happens', async () => {
      await open('/stocktakes/s?step=review')
      await click('Apply 1 change')
      expect(ui.confirmRequest.points).toEqual([
        'Quantity becomes 0 here: Screws. HomeHoard does not delete it.',
        'Not counted, no change: 1 item.',
        'You cannot undo this.',
      ])
      expect(api.post).not.toHaveBeenCalled()
      api.post.mockResolvedValueOnce({ ...server, status: 'applied', finishedAt: '2026-12-25T11:00:00+00:00', skipped: [] })
      ui.resolveConfirm(true)
      await flushPromises()
      expect(api.post).toHaveBeenCalledWith('/stocktakes/s/apply', { revision: 'rev-1' })
      expect(wrapper.text()).toContain('Garage counted')
    })

    it('shows a conflict that stopped the apply, and lets the row be counted again', async () => {
      await open('/stocktakes/s?step=review')
      await click('Apply 1 change')
      api.post.mockImplementationOnce(async () => {
        server.conflicts = [{ ...server.changes[0], reason: 'changed', message: 'Stock went from 10 to 12 since you counted it.' }]
        server.changes = []
        throw apiError(409, 'Stock changed since you counted.')
      })
      ui.resolveConfirm(true)
      await flushPromises()
      expect(wrapper.find('.conflicts').text()).toContain('Stock went from 10 to 12')
      expect(wrapper.find('.apply').attributes('disabled')).toBeDefined()
      server.conflicts = []
      server.rows[1].line = null
      await click('Count again: Screws')
      expect(api.del).toHaveBeenCalledWith('/stocktakes/s/lines/l-b')
      expect(listed()).toEqual(['Screws', 'Tape'])
    })
  })

  it('keeps a typed quantity that was not saved, and shows no review without it', async () => {
    await open()
    await click('Change quantity: Screws')
    await click('One less: Screws')
    wrapper.unmount()
    await open()
    expect(wrapper.find('input[aria-label="How many are here: Screws"]').element.value).toBe('9')
    await click('Found: Drill')
    await click('Review')
    expect(ui.toasts.at(-1).message).toContain('not saved: Screws')
    expect(router.currentRoute.value.query.step).toBeUndefined()
    await click('Cancel')
    await click('Review')
    expect(router.currentRoute.value.query.step).toBe('review')
    wrapper.unmount()
    await open()
    expect(wrapper.find('input[type="number"]').exists()).toBe(false)
  })

  it('forgets the kept quantity once it is saved', async () => {
    await open()
    await click('Change quantity: Screws')
    await click('One less: Screws')
    await wrapper.find('.st-row form').trigger('submit')
    await flushPromises()
    // The router keeps its own scroll entry there; only ours must be gone.
    expect(Object.keys(sessionStorage).filter((k) => !k.startsWith('vue-router'))).toEqual([])
  })

  it('offers Undo for a check in', async () => {
    await open()
    api.post.mockImplementationOnce(async () => wrote({ checkoutHistory: [{ id: 'h9' }] }))
    await click('Check in: Ladder')
    expect(ui.toasts.at(-1).message).toBe('“Ladder” is back. Count it now.')
    api.post.mockImplementationOnce(async () => wrote({}))
    await ui.toasts.at(-1).action.run()
    expect(api.post).toHaveBeenLastCalledWith('/items/i-d/checkin/undo', { entryId: 'h9' })
  })

  it('names the sub-locations that it leaves out, and starts a count of one', async () => {
    server.place.subLocations = [{ id: 'w', name: 'Workbench' }]
    await open()
    expect(wrapper.find('.subs').text()).toContain('does not include 1 sub-location')
    api.post.mockImplementationOnce(async () => ({ id: 's2' }))
    await click('Count Workbench')
    expect(api.post).toHaveBeenLastCalledWith('/stocktakes', { locationId: 'w' })
    expect(router.currentRoute.value.path).toBe('/stocktakes/s2')
  })

  it('says a count is gone rather than showing a broken page', async () => {
    api.get.mockRejectedValue(apiError(404, 'not found'))
    await open()
    expect(wrapper.text()).toContain('This count was discarded or never existed.')
  })
})
