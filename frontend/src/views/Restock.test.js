// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

vi.mock('../api', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), del: vi.fn() },
}))

const { api } = await import('../api')
const { useUI } = await import('../stores/ui')
const Restock = (await import('./Restock.vue')).default
const { addDays, localToday } = await import('../utils/snooze')

const BAGS = { id: 'b', name: 'Bags', onHand: 1, threshold: 6, target: 6, suggestedQuantity: 6 }
const BATTERIES = { id: 'a', name: 'AA batteries', onHand: 8, threshold: 10, target: 12, suggestedQuantity: 4 }
const CUPS = { id: 'c', name: 'Cups', onHand: 9, threshold: 10, target: 12, suggestedQuantity: 3 }
const BAGS_BOUGHT = { ...BAGS, onHand: 7, suggestedQuantity: 1, isLow: false, bought: 6, previousOnHand: 1 }
const BATTERIES_BOUGHT = { ...BATTERIES, onHand: 12, suggestedQuantity: 1, isLow: false, bought: 4, previousOnHand: 8 }

const apiError = (status, message) => Object.assign(new Error(message), { status })

function deferred() {
  let resolve
  const promise = new Promise((r) => { resolve = r })
  return { promise, resolve }
}

describe('Restock one-tap Bought', () => {
  let wrapper, ui, router
  let list    // what GET /restock answers
  let item    // what GET /items/<id> answers (or throws, when it's an Error)

  // What the real api does on a successful write, and what App.vue wires to
  // dataChanged: every open view refreshes because of the write itself.
  const writes = (result) => async () => {
    const value = await result
    ui.dataChanged()
    return value
  }

  beforeEach(async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.resetAllMocks()
    const pinia = createPinia()
    setActivePinia(pinia)
    ui = useUI()
    list = [BAGS, BATTERIES, CUPS]
    item = null
    api.get.mockImplementation(async (url) => {
      if (url === '/restock') return { items: list.map((r) => ({ ...r })) }
      if (item instanceof Error) throw item
      return item
    })
    router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/restock', component: Restock },
        { path: '/:rest(.*)*', component: { render: () => null } },
      ],
    })
    router.push('/restock')
    await router.isReady()
    wrapper = mount(Restock, { global: { plugins: [pinia, router] }, attachTo: document.body })
    await flushPromises()
  })
  afterEach(() => {
    wrapper.unmount()
    ui.toasts.slice().forEach((t) => ui.dismiss(t.id))
    vi.useRealTimers()
  })

  const button = (name) => wrapper.find(`button[aria-label$=": ${name}"]`)
  const slots = () => wrapper.findAll('tbody tr').map((tr) => tr.find('strong').text())
  const onHand = (name) => wrapper.findAll('tbody tr')
    .find((tr) => tr.find('strong').text() === name).findAll('td')[1].text()
  const restockGets = () => api.get.mock.calls.filter(([u]) => u === '/restock').length
  const errors = () => ui.toasts.filter((t) => t.type === 'error').map((t) => t.message)
  const lastToast = () => ui.toasts[ui.toasts.length - 1]
  const later = (ms = 1000) => vi.setSystemTime(Date.now() + ms)
  async function tap(name) {
    await button(name).trigger('click')
    await flushPromises()
  }

  it('labels the button with what it does', () => {
    expect(button('AA batteries').text()).toBe('Bought 4')
    expect(button('Bags').text()).toBe('Bought 6')
  })

  it('names the action column for assistive tech', () => {
    expect(wrapper.findAll('thead th').at(-1).text()).toBe('Record purchase')
  })

  it('records the number on the button, says so, and holds the row in place with Undo', async () => {
    api.post.mockImplementation(writes(BATTERIES_BOUGHT))
    list = [BAGS, CUPS]
    const before = restockGets()
    expect(wrapper.find('.page-head .badge').text()).toBe('3 low')

    await tap('AA batteries')

    expect(api.post).toHaveBeenCalledTimes(1)
    expect(api.post).toHaveBeenCalledWith('/restock/a/restocked', { quantity: 4 })
    expect(slots()).toEqual(['Bags', 'AA batteries', 'Cups'])
    expect(onHand('AA batteries')).toBe('12')
    expect(button('AA batteries').text()).toBe('Undo')
    expect(wrapper.find('.page-head .badge').text()).toBe('2 low')
    expect(ui.toasts).toHaveLength(1)
    expect(ui.toasts[0].type).toBe('success')
    expect(ui.toasts[0].message).toContain('AA batteries')
    expect(ui.toasts[0].message).toContain('You now have 12 of')
    expect(ui.toasts[0].message).not.toContain('still')
    expect(restockGets()).toBeGreaterThan(before)
  })

  // ---- another amount than the suggestion --------------------------------------

  const amount = (name) => wrapper.find(`input[aria-label="Amount bought of ${name}"]`)

  it('starts at the suggestion and records the amount the user enters', async () => {
    api.post.mockImplementation(writes({ ...BAGS_BOUGHT, onHand: 3.5, bought: 2.5, isLow: true }))
    list = [{ ...BAGS, onHand: 3.5 }, BATTERIES, CUPS]
    expect(amount('Bags').element.value).toBe('6')
    await amount('Bags').setValue('2.5')
    expect(button('Bags').text()).toBe('Bought 2.5')
    expect(button('AA batteries').text()).toBe('Bought 4')

    await tap('Bags')

    expect(api.post).toHaveBeenCalledWith('/restock/b/restocked', { quantity: 2.5 })
    expect(amount('Bags').exists()).toBe(false)
    expect(button('Bags').text()).toBe('Undo')
    expect(router.currentRoute.value.path).toBe('/restock')
  })

  it('a refresh of the list does not wipe an entered amount', async () => {
    await amount('Bags').setValue('9')
    ui.dataChanged()
    await flushPromises()
    expect(amount('Bags').element.value).toBe('9')
  })

  it.each(['', '0', '-2', '1.2345'])('does not record %j, and says what to enter', async (text) => {
    await amount('Bags').setValue(text)
    expect(button('Bags').text()).toBe('Bought')
    await tap('Bags')
    expect(api.post).not.toHaveBeenCalled()
    expect(errors()[0]).toContain('Enter how many of “Bags” you bought.')
    expect(document.activeElement).toBe(amount('Bags').element)
  })

  it('Enter in the field buys once and leaves focus on the button', async () => {
    api.post.mockImplementation(writes(BAGS_BOUGHT))
    amount('Bags').element.focus()
    await amount('Bags').trigger('keydown.enter')
    await button('Bags').trigger('click') // the same key press, now on the button
    await flushPromises()
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(document.activeElement).toBe(button('Bags').element)
  })

  // ---- the row under the pointer is the row that was aimed at -----------------

  it('a double-click records once, and its second click touches nothing else', async () => {
    api.post.mockImplementation(writes(BAGS_BOUGHT))
    list = [BATTERIES, CUPS]

    await tap('Bags')
    later(120)
    // The same spot on screen: the first button. It must still be Bags.
    await wrapper.findAll('tbody td:last-child button')[0].trigger('click')
    await flushPromises()

    expect(api.post).toHaveBeenCalledTimes(1)
    expect(api.post).toHaveBeenCalledWith('/restock/b/restocked', { quantity: 6 })
    expect(api.put).not.toHaveBeenCalled()
    expect(slots()).toEqual(['Bags', 'AA batteries', 'Cups'])
    expect(button('Bags').text()).toBe('Undo')
  })

  it('a burst of clicks is one gesture however long it runs: a held Enter neither re-buys nor undoes', async () => {
    api.post.mockImplementation(writes(BAGS_BOUGHT))
    list = [BATTERIES, CUPS]

    await tap('Bags')
    for (let i = 0; i < 10; i++) {
      later(300)
      await tap('Bags')
    }

    expect(api.post).toHaveBeenCalledTimes(1)
    expect(api.get).not.toHaveBeenCalledWith('/items/b')
    expect(api.put).not.toHaveBeenCalled()
  })

  it('a click while the write is pending is ignored, on that row only', async () => {
    const post = deferred()
    api.post.mockImplementation(writes(post.promise))
    list = [BATTERIES, CUPS]

    await button('Bags').trigger('click')
    expect(button('Bags').text()).toBe('Adding…')
    expect(button('Bags').attributes('aria-disabled')).toBe('true')
    expect(button('AA batteries').text()).toBe('Bought 4')
    expect(button('AA batteries').attributes('aria-disabled')).toBe('false')

    later()
    await tap('Bags')
    expect(api.post).toHaveBeenCalledTimes(1)

    post.resolve(BAGS_BOUGHT)
    await flushPromises()
    expect(button('Bags').text()).toBe('Undo')
    expect(button('Bags').attributes('aria-disabled')).toBe('false')
  })

  it('working down the list writes the item aimed at, not the one that would have slid up', async () => {
    api.post.mockImplementation(writes(BAGS_BOUGHT))
    list = [BATTERIES, CUPS]
    await tap('Bags')

    later(350)
    api.post.mockImplementation(writes(BATTERIES_BOUGHT))
    list = [CUPS]
    await wrapper.findAll('tbody td:last-child button')[1].trigger('click')
    await flushPromises()

    expect(api.post).toHaveBeenCalledTimes(2)
    expect(api.post).toHaveBeenLastCalledWith('/restock/a/restocked', { quantity: 4 })
    expect(slots()).toEqual(['Bags', 'AA batteries', 'Cups'])
    expect(button('Cups').text()).toBe('Bought 3')
  })

  it('does not re-sort while the list is being worked through', async () => {
    api.post.mockImplementation(writes({ ...BATTERIES_BOUGHT, onHand: 9, isLow: true }))
    list = [{ ...CUPS, onHand: 0 }, BAGS, { ...BATTERIES, onHand: 9 }]

    await tap('AA batteries')

    expect(slots()).toEqual(['Bags', 'AA batteries', 'Cups'])
    expect(onHand('Cups')).toBe('0') // numbers still update in place
  })

  it('a refresh landing while the write is pending cannot drop the row', async () => {
    const post = deferred()
    api.post.mockImplementation(writes(post.promise))
    list = [BATTERIES, CUPS]    // the POST has committed; its response hasn't arrived

    await button('Bags').trigger('click')
    ui.dataChanged()
    await flushPromises()
    expect(slots()).toEqual(['Bags', 'AA batteries', 'Cups'])

    post.resolve(BAGS_BOUGHT)
    await flushPromises()
    expect(button('Bags').text()).toBe('Undo')
  })

  it('a list fetched before the write landed cannot undo the hold with its old count', async () => {
    const stale = deferred()
    const fresh = [BATTERIES, CUPS]
    api.get.mockImplementationOnce(() => stale.promise) // e.g. the live-sync poll
    ui.dataChanged()
    await flushPromises()
    api.post.mockImplementation(writes(BAGS_BOUGHT))
    list = fresh

    await tap('Bags')           // lands while that GET is still out
    expect(button('Bags').text()).toBe('Undo')

    stale.resolve({ items: [BAGS, BATTERIES, CUPS] })
    await flushPromises()

    expect(onHand('Bags')).toBe('7')
    expect(button('Bags').text()).toBe('Undo')
    expect(slots()).toEqual(['Bags', 'AA batteries', 'Cups'])
    // ...and the write's own refresh, queued behind it, still got fetched and applied.
    list = [{ ...BATTERIES, onHand: 5 }, CUPS]
    ui.dataChanged()
    await flushPromises()
    expect(onHand('AA batteries')).toBe('5')
  })

  it('an item that newly runs low joins at the end, leaving every slot alone', async () => {
    api.post.mockImplementation(writes(BAGS_BOUGHT))
    list = [{ id: 'z', name: 'Aardvark food', onHand: 0, threshold: 1, target: 1, suggestedQuantity: 2 }, BATTERIES, CUPS]

    await tap('Bags')
    expect(slots()).toEqual(['Bags', 'AA batteries', 'Cups', 'Aardvark food'])

    // Nothing moved, so the next row is tappable straight away.
    api.post.mockImplementation(writes(BATTERIES_BOUGHT))
    later(50)
    await tap('AA batteries')
    expect(api.post).toHaveBeenLastCalledWith('/restock/a/restocked', { quantity: 4 })
  })

  it('a click right after someone else moved the rows does not write the row that moved into place', async () => {
    list = [BATTERIES, CUPS]    // another client restocked Bags: the rows slide up
    ui.dataChanged()
    await flushPromises()
    expect(slots()).toEqual(['AA batteries', 'Cups'])
    api.post.mockImplementation(writes(BATTERIES_BOUGHT))

    later(200)
    await wrapper.findAll('tbody td:last-child button')[0].trigger('click')
    await flushPromises()
    expect(api.post).not.toHaveBeenCalled()

    // Once they have settled, a click there means what it says.
    later(1000)
    await wrapper.findAll('tbody td:last-child button')[0].trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/restock/a/restocked', { quantity: 4 })
  })

  it('a minute after the last tap, a refresh brings the list back to the server\'s order', async () => {
    api.post.mockImplementation(writes(BAGS_BOUGHT))
    list = [BATTERIES, CUPS]
    await tap('Bags')

    later(61000)
    list = [CUPS, BATTERIES]
    ui.dataChanged()
    await flushPromises()

    expect(slots()).toEqual(['Cups', 'AA batteries'])
    // That moved rows too, so the same guard applies to it.
    api.post.mockImplementation(writes(BATTERIES_BOUGHT))
    later(100)
    await wrapper.findAll('tbody td:last-child button')[0].trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledTimes(1)
  })

  it('once the list has moved on, an item that runs low again is an ordinary row, not an old Undo', async () => {
    api.post.mockImplementation(writes(BAGS_BOUGHT))
    list = [BATTERIES, CUPS]
    await tap('Bags')

    later(61000)
    ui.dataChanged()
    await flushPromises()
    expect(slots()).toEqual(['AA batteries', 'Cups'])

    list = [BATTERIES, CUPS, BAGS_BOUGHT]   // the same count this page once wrote
    later(61000)
    ui.dataChanged()
    await flushPromises()
    expect(button('Bags').text()).toBe('Bought 1')
  })

  it('a bought row goes back to normal if the server lists it at a count this page did not write', async () => {
    api.post.mockImplementation(writes(BAGS_BOUGHT))
    list = [BATTERIES, CUPS]
    await tap('Bags')
    expect(button('Bags').text()).toBe('Undo')

    list = [{ ...BAGS, onHand: 2, suggestedQuantity: 5 }, BATTERIES, CUPS]
    ui.dataChanged()
    await flushPromises()

    expect(slots()).toEqual(['Bags', 'AA batteries', 'Cups'])
    expect(onHand('Bags')).toBe('2')
    expect(button('Bags').text()).toBe('Bought 5')
  })

  // ---- the confirmation does not wait on the list -----------------------------

  it('confirms at once, with Undo ready, even if the refresh never comes back', async () => {
    api.post.mockImplementation(writes(BAGS_BOUGHT))
    api.get.mockReturnValue(new Promise(() => {}))

    await tap('Bags')

    expect(ui.toasts).toHaveLength(1)
    expect(ui.toasts[0].message).toContain('You now have 7 of')
    expect(onHand('Bags')).toBe('7')
    expect(button('Bags').text()).toBe('Undo')
    expect(button('Bags').attributes('aria-disabled')).toBe('false')
  })

  it('keeps the new state when the refresh fails', async () => {
    api.post.mockImplementation(writes(BAGS_BOUGHT))
    api.get.mockRejectedValue(new Error('offline'))

    await tap('Bags')

    expect(onHand('Bags')).toBe('7')
    expect(button('Bags').text()).toBe('Undo')
    expect(errors()).toEqual([])
  })

  it('says so when the purchase left the item low: the number on the button had gone stale', async () => {
    api.post.mockImplementation(writes({ ...BAGS_BOUGHT, onHand: 4, suggestedQuantity: 3, isLow: true }))
    list = [{ ...BAGS, onHand: 4, suggestedQuantity: 3 }, BATTERIES, CUPS]

    await tap('Bags')

    expect(lastToast().message).toContain('You now have 4 of')
    expect(lastToast().message).toContain('still at or below')
    expect(button('Bags').text()).toBe('Undo') // the refresh agrees on 4, so still held
  })

  // ---- navigation --------------------------------------------------------------

  it('a tap does not also open the item, though the row itself does', async () => {
    api.post.mockImplementation(writes(BAGS_BOUGHT))
    await tap('Bags')
    expect(router.currentRoute.value.path).toBe('/restock')

    await wrapper.findAll('tbody tr')[0].trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/items/b')
  })

  // ---- keyboard ---------------------------------------------------------------

  it('keeps keyboard focus on the button through Bought, Adding and Undo', async () => {
    const post = deferred()
    api.post.mockImplementation(writes(post.promise))
    list = [BATTERIES, CUPS]
    const el = button('Bags').element
    el.focus()
    expect(document.activeElement).toBe(el)

    await button('Bags').trigger('click')
    expect(button('Bags').text()).toBe('Adding…')
    expect(document.activeElement).toBe(el)

    post.resolve(BAGS_BOUGHT)
    await flushPromises()
    expect(button('Bags').text()).toBe('Undo')
    expect(button('Bags').element).toBe(el)
    expect(document.activeElement).toBe(el)
    expect(el.getAttribute('disabled')).toBeNull()
  })

  it('when a refused tap removes the focused row, focus moves to whatever took its slot', async () => {
    api.post.mockRejectedValue(apiError(422, 'This item is not on the restock list any more'))
    list = [BATTERIES, CUPS]
    button('Bags').element.focus()

    await tap('Bags')

    expect(slots()).toEqual(['AA batteries', 'Cups'])
    expect(document.activeElement).toBe(button('AA batteries').element)
  })

  it('when the last row in the list is removed, focus falls back to the row above it', async () => {
    api.post.mockRejectedValue(apiError(404, 'not found'))
    list = [BAGS, BATTERIES]
    button('Cups').element.focus()

    await tap('Cups')

    expect(document.activeElement).toBe(button('AA batteries').element)
  })

  it('when the only row is removed, focus falls back to the page heading', async () => {
    list = [BAGS]
    ui.dataChanged()
    await flushPromises()
    api.post.mockRejectedValue(apiError(404, 'not found'))
    list = []
    button('Bags').element.focus()

    later()
    await tap('Bags')

    expect(wrapper.find('tbody').exists()).toBe(false)
    expect(document.activeElement).toBe(wrapper.find('h1').element)
  })

  it('leaves focus alone when it was somewhere else', async () => {
    api.post.mockRejectedValue(apiError(422, 'stale'))
    list = [BATTERIES, CUPS]
    const outside = document.createElement('button')
    document.body.appendChild(outside)
    outside.focus()

    await tap('Bags')

    expect(document.activeElement).toBe(outside)
    outside.remove()
  })

  // ---- refusals ---------------------------------------------------------------

  it('on a 409 it swaps the button for a link to the item page', async () => {
    api.post.mockRejectedValue(apiError(409, 'edit placements'))
    list = [BATTERIES, CUPS]
    const before = restockGets()

    await tap('Bags')

    const link = wrapper.find('a#placements-b')
    expect(link.text()).toBe('Edit placements')
    expect(link.attributes('href')).toBe('/items/b')
    expect(document.activeElement).toBe(link.element)
    expect(button('Bags').exists()).toBe(false)
    expect(button('AA batteries').text()).toBe('Bought 4')
    // Nothing was bought, so no Undo and no claim that it was; the row is not stale.
    expect(errors()).toEqual([])
    expect(ui.toasts).toHaveLength(1)
    expect(ui.toasts[0].type).toBe('info')
    expect(ui.toasts[0].message).toContain('Bags')
    expect(restockGets()).toBe(before)

    await link.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/items/b')
  })

  it('a refused tap (422) shows why and drops the out-of-date row', async () => {
    const message = 'This item is not on the restock list any more: it is no longer low, or it was archived.'
    api.post.mockRejectedValue(apiError(422, message))
    list = [BATTERIES, CUPS]

    await tap('Bags')

    expect(errors()).toEqual([message])
    expect(slots()).toEqual(['AA batteries', 'Cups'])
    expect(wrapper.find('#placements-b').exists()).toBe(false)
  })

  it('a 404 names the item instead of a bare "not found"', async () => {
    api.post.mockRejectedValue(apiError(404, 'not found'))
    list = [BATTERIES, CUPS]

    await tap('Bags')

    expect(errors()).toEqual(['“Bags” is no longer available.'])
    expect(slots()).toEqual(['AA batteries', 'Cups'])
  })

  it('a failed tap leaves the button usable', async () => {
    api.post.mockRejectedValue(apiError(0, 'offline'))

    await tap('Bags')

    expect(errors()).toEqual(['offline'])
    expect(button('Bags').text()).toBe('Bought 6')
    expect(button('Bags').attributes('aria-disabled')).toBe('false')
  })

  it('a refused tap that hangs on its refresh still lets the row go back to normal', async () => {
    api.post.mockRejectedValue(apiError(0, 'offline'))
    api.get.mockReturnValue(new Promise(() => {}))

    await tap('Bags')

    expect(button('Bags').text()).toBe('Bought 6')
  })

  // ---- Undo -------------------------------------------------------------------

  describe('Undo', () => {
    beforeEach(async () => {
      api.post.mockImplementation(writes(BATTERIES_BOUGHT))
      list = [BAGS, CUPS]
      await tap('AA batteries')
      list = [BAGS, BATTERIES, CUPS]
      later()
    })

    it('is on the row, not a toast whose button shares the Bought column on a phone', () => {
      expect(button('AA batteries').text()).toBe('Undo')
      expect(ui.toasts[0].action).toBeNull()
    })

    it('puts the count back and the row back as it was, in its slot', async () => {
      item = { id: 'a', quantity: 12 }
      api.put.mockImplementation(writes({ id: 'a', quantity: 8 }))

      await tap('AA batteries')

      expect(api.put).toHaveBeenCalledWith('/items/a', { quantity: 8 })
      expect(errors()).toEqual([])
      expect(lastToast().message).toContain('You have 8 of')
      expect(slots()).toEqual(['Bags', 'AA batteries', 'Cups'])
      expect(onHand('AA batteries')).toBe('8')
      expect(button('AA batteries').text()).toBe('Bought 4')
      expect(wrapper.find('.page-head .badge').text()).toBe('3 low')
    })

    it('the row shows the restored numbers even if the refresh fails', async () => {
      item = { id: 'a', quantity: 12 }
      api.put.mockImplementation(writes({ id: 'a', quantity: 8 }))
      const realGet = api.get.getMockImplementation()
      api.get.mockImplementation(async (url) => {
        if (url === '/restock') throw new Error('offline')
        return realGet(url)
      })

      await tap('AA batteries')

      expect(onHand('AA batteries')).toBe('8')
      expect(button('AA batteries').text()).toBe('Bought 4')
    })

    it('a list fetched before the Undo landed cannot drop the row it just brought back', async () => {
      const stale = deferred()
      item = { id: 'a', quantity: 12 }
      api.put.mockImplementation(writes({ id: 'a', quantity: 8 }))
      list = [BAGS, CUPS]
      api.get.mockImplementationOnce(() => stale.promise)
      ui.dataChanged()
      await flushPromises()

      await tap('AA batteries')     // lands while that GET is still out
      expect(button('AA batteries').text()).toBe('Bought 4')

      list = [BAGS, BATTERIES, CUPS]
      stale.resolve({ items: [BAGS, CUPS] }) // from when it wasn't low
      await flushPromises()

      expect(slots()).toEqual(['Bags', 'AA batteries', 'Cups'])
    })

    it('a double-click on Undo does not buy it again', async () => {
      item = { id: 'a', quantity: 12 }
      api.put.mockImplementation(writes({ id: 'a', quantity: 8 }))

      await tap('AA batteries')
      expect(button('AA batteries').text()).toBe('Bought 4')
      later(150)
      await tap('AA batteries')

      expect(api.post).toHaveBeenCalledTimes(1)
    })

    it('works again after a real pause: buy, undo, buy', async () => {
      item = { id: 'a', quantity: 12 }
      api.put.mockImplementation(writes({ id: 'a', quantity: 8 }))
      await tap('AA batteries')
      later()
      list = [BAGS, CUPS]

      await tap('AA batteries')

      expect(api.post).toHaveBeenCalledTimes(2)
      expect(button('AA batteries').text()).toBe('Undo')
    })

    it('shows it is undoing and blocks a tap on the row meanwhile', async () => {
      item = { id: 'a', quantity: 12 }
      const put = deferred()
      api.put.mockImplementation(writes(put.promise))

      await tap('AA batteries')
      expect(button('AA batteries').text()).toBe('Undoing…')
      expect(button('AA batteries').attributes('aria-disabled')).toBe('true')
      later()
      await tap('AA batteries')
      expect(api.put).toHaveBeenCalledTimes(1)

      put.resolve({ id: 'a', quantity: 8 })
      await flushPromises()
      expect(button('AA batteries').text()).toBe('Bought 4')
      expect(button('AA batteries').attributes('aria-disabled')).toBe('false')
    })

    it('refuses when the count has moved since the tap, rather than overwrite it', async () => {
      item = { id: 'a', quantity: 11 }    // someone used one
      list = [BAGS, CUPS]
      const before = restockGets()

      await tap('AA batteries')

      expect(api.put).not.toHaveBeenCalled()
      expect(errors()).toHaveLength(1)
      expect(errors()[0]).toContain('AA batteries')
      expect(errors()[0]).toContain('now 11')
      // It wasn't undone and isn't low: nothing left for this page to offer.
      expect(restockGets()).toBeGreaterThan(before)
      expect(slots()).toEqual(['Bags', 'Cups'])
    })

    it('reports a failure when the PUT was ignored (several placements by now)', async () => {
      item = { id: 'a', quantity: 12 }
      api.put.mockImplementation(writes({ id: 'a', quantity: 12 }))

      await tap('AA batteries')

      expect(api.put).toHaveBeenCalled()
      expect(errors()).toHaveLength(1)
      expect(errors()[0]).toContain('now 12')
      expect(ui.toasts.some((t) => t.message.includes('back to'))).toBe(false)
    })

    it('a 404 says it cannot be undone, not that the purchase is gone (it may just be vault-locked)', async () => {
      item = apiError(404, 'not found')
      list = [BAGS, CUPS]

      await tap('AA batteries')

      expect(api.put).not.toHaveBeenCalled()
      expect(errors()).toEqual([])
      expect(lastToast().type).toBe('info')
      expect(lastToast().message).toContain('cannot undo this')
      expect(slots()).toEqual(['Bags', 'Cups'])
    })

    it('treats a 404 from the PUT the same way', async () => {
      item = { id: 'a', quantity: 12 }
      api.put.mockRejectedValue(apiError(404, 'not found'))
      list = [BAGS, CUPS]

      await tap('AA batteries')

      expect(errors()).toEqual([])
      expect(lastToast().message).toContain('cannot undo this')
      expect(slots()).toEqual(['Bags', 'Cups'])
    })

    it('any other failure keeps Undo on the row so it can be retried', async () => {
      item = { id: 'a', quantity: 12 }
      api.put.mockRejectedValue(apiError(500, 'HomeHoard had an error. Try again.'))
      list = [BAGS, CUPS]         // it did not go through, so it's still not low
      const before = restockGets()

      await tap('AA batteries')

      expect(errors()).toEqual(['HomeHoard had an error. Try again.'])
      expect(restockGets()).toBeGreaterThan(before)
      expect(button('AA batteries').text()).toBe('Undo')

      api.put.mockImplementation(writes({ id: 'a', quantity: 8 }))
      later()
      await tap('AA batteries')
      expect(lastToast().message).toContain('You have 8 of')
    })
  })

  // ---- Snooze ------------------------------------------------------------------

  describe('Snooze', () => {
    const weekOut = () => addDays(localToday(), 7)
    const row = (name) => wrapper.findAll('tbody tr').find((tr) => tr.find('strong').text() === name)
    const rowButton = (name, text) => row(name).findAll('button').find((b) => b.text() === text)
    async function open(name) {
      await wrapper.find(`button[aria-label="Snooze ${name}"]`).trigger('click')
      await flushPromises()
    }

    it('a week posts the calendar day 7 days out, dims the row, keeps it buyable, toasts with Undo', async () => {
      api.post.mockResolvedValue({ ...BAGS, snoozedUntil: `${weekOut()}T00:00:00+00:00` })
      await open('Bags')
      await rowButton('Bags', '1 week').trigger('click')
      await flushPromises()

      expect(api.post).toHaveBeenCalledWith('/items/b/snooze', { until: weekOut() })
      expect(row('Bags').classes()).toContain('snoozed')
      expect(row('Bags').text()).toContain('Snoozed until')
      expect(slots()).toEqual(['Bags', 'AA batteries', 'Cups'])
      expect(button('Bags').text()).toBe('Bought 6')
      expect(lastToast().message).toContain('“Bags” is snoozed until')
      expect(lastToast().action.label).toBe('Undo')

      // Undo is the same DELETE as Clear, and the row comes back.
      api.del.mockResolvedValue({ ...BAGS, snoozedUntil: null })
      await lastToast().action.run()
      await flushPromises()
      expect(api.del).toHaveBeenCalledWith('/items/b/snooze')
      expect(row('Bags').classes()).not.toContain('snoozed')
    })

    it('a chosen day is posted as that day; today or earlier, or past a year, cannot be set', async () => {
      api.post.mockResolvedValue({ ...BAGS, snoozedUntil: '2099-01-02T00:00:00+00:00' })
      await open('Bags')
      const input = row('Bags').find('input[type="date"]')
      await input.setValue(localToday())
      expect(rowButton('Bags', 'Set').attributes('disabled')).toBeDefined()
      await input.setValue(addDays(localToday(), 366))
      expect(rowButton('Bags', 'Set').attributes('disabled')).toBeDefined()
      expect(input.attributes('max')).toBe(addDays(localToday(), 365))
      const day = addDays(localToday(), 365)
      await input.setValue(day)
      await rowButton('Bags', 'Set').trigger('click')
      await flushPromises()
      expect(api.post).toHaveBeenCalledWith('/items/b/snooze', { until: day })
    })

    it('a snoozed row offers Clear; an expired snooze leaves the row plain', async () => {
      list = [{ ...BAGS, snoozedUntil: '2099-01-01T00:00:00+00:00' },
        { ...BATTERIES, snoozedUntil: `${localToday()}T00:00:00+00:00` }, CUPS]
      ui.dataChanged()
      await flushPromises()

      expect(row('Bags').classes()).toContain('snoozed')
      expect(row('Bags').find('button[aria-label="Snooze Bags"]').exists()).toBe(false)
      // Back on the day itself.
      expect(row('AA batteries').classes()).not.toContain('snoozed')
      expect(row('AA batteries').find('button[aria-label="Snooze AA batteries"]').exists()).toBe(true)

      api.del.mockResolvedValue({ ...BAGS, snoozedUntil: null })
      await wrapper.find('button[aria-label="Clear snooze for Bags"]').trigger('click')
      await flushPromises()
      expect(api.del).toHaveBeenCalledWith('/items/b/snooze')
      expect(row('Bags').classes()).not.toContain('snoozed')
      expect(lastToast().message).toContain('no longer snoozed')
    })

    it('a refused snooze keeps the row as it was and says why', async () => {
      api.post.mockRejectedValue(apiError(422, 'until must be after today'))
      await open('Bags')
      await rowButton('Bags', '1 week').trigger('click')
      await flushPromises()
      expect(errors()).toEqual(['until must be after today'])
      expect(row('Bags').classes()).not.toContain('snoozed')
    })

    it('a 404 names the item and refreshes the out-of-date list', async () => {
      api.post.mockRejectedValue(apiError(404, 'not found'))
      list = [BATTERIES, CUPS]
      await open('Bags')
      await rowButton('Bags', '1 week').trigger('click')
      await flushPromises()
      expect(errors()).toEqual(['“Bags” is no longer available.'])
      expect(slots()).toEqual(['AA batteries', 'Cups'])
    })
  })
})

// ---- row reasons and the "what counts here" header ---------------------------

describe('Restock row reasons', () => {
  // BAGS at threshold 6, on hand 1, carrying the reason the restock feed
  // emits for exactly that state.
  const REASONED = { ...BAGS, reason: { rule: 'below_minimum', params: { min: 6, current: 1 } } }
  let wrapper, ui

  async function mountWith(rows) {
    vi.resetAllMocks()
    api.get.mockImplementation(async (url) =>
      url === '/restock' ? { items: rows.map((r) => ({ ...r })) } : null)
    const pinia = createPinia()
    setActivePinia(pinia)
    ui = useUI()
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/restock', component: Restock },
        { path: '/:rest(.*)*', component: { render: () => null } },
      ],
    })
    router.push('/restock')
    await router.isReady()
    wrapper = mount(Restock, { global: { plugins: [pinia, router] }, attachTo: document.body })
    await flushPromises()
  }

  afterEach(() => {
    wrapper?.unmount()
    ui?.toasts.slice().forEach((t) => ui.dismiss(t.id))
  })

  it('explains a flagged row in a text line under its name', async () => {
    await mountWith([REASONED, BATTERIES])
    const tr = wrapper.findAll('tbody tr')[0]
    expect(tr.find('.row-reason').text()).toBe(
      'At or below the restock minimum (1 on hand, minimum 6)')
  })

  it('leaves a row without a reason exactly as it was', async () => {
    await mountWith([REASONED, BATTERIES])
    expect(wrapper.findAll('tbody tr')[1].find('.row-reason').exists()).toBe(false)
  })

  it('says what counts above the list', async () => {
    await mountWith([REASONED, BATTERIES])
    expect(wrapper.text()).toContain(
      'What counts here: items at or below their restock minimum.')
  })

  it('shows no header and no reasons when no row carries one', async () => {
    await mountWith([BAGS, BATTERIES])
    expect(wrapper.text()).not.toContain('What counts here')
    expect(wrapper.findAll('.row-reason')).toHaveLength(0)
  })
})

describe('Restock expiry badges', () => {
  // The badge counts calendar days against the viewer's today, exactly like
  // shortDate — so the fixtures are relative dates, not fixed ones.
  const dayStr = (offset) => {
    const d = new Date(Date.now() + offset * 86400000)
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
  }
  const row = (over) => ({ id: 'x', name: 'Milk', onHand: 1, threshold: 2, target: 4, suggestedQuantity: 3, ...over })

  let wrapper, ui
  beforeEach(async () => {
    vi.resetAllMocks()
    const pinia = createPinia()
    setActivePinia(pinia)
    ui = useUI()
    api.get.mockImplementation(async (url) => (url === '/restock' ? {
      items: [
        row({ expiresOn: dayStr(5), isExpiringSoon: true }),
        row({ id: 'y', name: 'Salt', isExpiringSoon: false, expiresOn: null }),
        // Already expired: the server still flags it, the badge says so.
        row({ id: 'z', name: 'Yogurt', expiresOn: dayStr(-2), isExpiringSoon: true }),
      ],
    } : null))
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/restock', component: Restock },
        { path: '/:rest(.*)*', component: { render: () => null } },
      ],
    })
    router.push('/restock')
    await router.isReady()
    wrapper = mount(Restock, { global: { plugins: [pinia, router] }, attachTo: document.body })
    await flushPromises()
  })
  afterEach(() => {
    wrapper.unmount()
    ui.toasts.slice().forEach((t) => ui.dismiss(t.id))
  })

  const rowOf = (name) => wrapper.findAll('tbody tr')
    .find((tr) => tr.find('strong').text() === name)
  const nameCell = (name) => rowOf(name).findAll('td')[0]

  it('badges a row the server flags as expiring soon, and marks the row', () => {
    expect(nameCell('Milk').text()).toContain('expires in 5d')
    expect(rowOf('Milk').classes()).toContain('expiring')
  })

  it('leaves a row without an expiry unbadged and unflagged', () => {
    expect(nameCell('Salt').find('.badge').exists()).toBe(false)
    expect(rowOf('Salt').classes()).not.toContain('expiring')
  })

  it('badges an already-expired row as expired, in danger', () => {
    const badge = nameCell('Yogurt').find('.badge')
    expect(badge.text()).toBe('expired')
    expect(badge.classes()).toContain('danger')
  })
})

// ---- Queued section ----------------------------------------------------------

describe('Restock Queued section', () => {
  // A queued row is the household saying "I will buy this": it may carry no
  // policy at all (null threshold/target/suggestedQuantity), it rides after the
  // low rows under one Queued header, and it buys through the same one-tap —
  // the purchase clears the queue entry server-side, and the row is held with
  // Undo. Queue and snooze are independent controls.
  const FILTERS = {
    id: 'f', name: 'Water filters', onHand: 0, threshold: null, target: null,
    suggestedQuantity: null, expiresOn: null, isExpiringSoon: false,
    snoozedUntil: null, queued: true, addedAt: '2026-12-28T09:00:00+00:00',
    note: 'the 40-pack',
  }

  let wrapper, ui, router
  let list

  const writes = (result) => async () => {
    const value = await result
    ui.dataChanged()
    return value
  }

  beforeEach(async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.resetAllMocks()
    const pinia = createPinia()
    setActivePinia(pinia)
    ui = useUI()
    list = [BAGS, BATTERIES, FILTERS]
    api.get.mockImplementation(async (url) => {
      if (url === '/restock') return { items: list.map((r) => ({ ...r })) }
      return null
    })
    router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/restock', component: Restock },
        { path: '/:rest(.*)*', component: { render: () => null } },
      ],
    })
    router.push('/restock')
    await router.isReady()
    wrapper = mount(Restock, { global: { plugins: [pinia, router] }, attachTo: document.body })
    await flushPromises()
  })
  afterEach(() => {
    wrapper.unmount()
    ui.toasts.slice().forEach((t) => ui.dismiss(t.id))
    vi.useRealTimers()
  })

  const button = (name) => wrapper.find(`button[aria-label$=\": ${name}\"]`)
  const slots = () => wrapper.findAll('tr[data-slot]').map((tr) => tr.find('strong').text())
  const sectionRow = () => wrapper.find('tr.section-row')
  const badges = () => wrapper.findAll('.page-head .badge').map((b) => b.text())
  const amount = (name) => wrapper.find(`input[aria-label=\"Amount bought of ${name}\"]`)
  // The header sits directly above the first queued row and no other.
  const headerAbove = (name) => {
    const all = wrapper.findAll('tbody tr')
    const header = all.findIndex((tr) => tr.classes().includes('section-row'))
    const row = all.findIndex((tr) => tr.find('strong').exists() && tr.find('strong').text() === name)
    return header >= 0 && header === row - 1
  }
  async function tap(name) {
    await button(name).trigger('click')
    await flushPromises()
  }

  it('renders queued rows after the low rows, under one Queued header', () => {
    expect(slots()).toEqual(['Bags', 'AA batteries', 'Water filters'])
    expect(sectionRow().text()).toBe('Queued')
    expect(headerAbove('Water filters')).toBe(true)
    // The header is not a row: the row-under-the-pointer guarantee counts
    // data rows only, so the slot numbering is unbroken.
    expect(wrapper.findAll('tr[data-slot]')).toHaveLength(3)
    expect(wrapper.findAll('tbody tr')).toHaveLength(4)
  })

  it('badges the page head with the low and the queued count, separately', () => {
    expect(badges()).toEqual(['2 low', '1 queued'])
  })

  it('defaults a policy-less queued row to 1, shows no threshold, and never prints null', () => {
    expect(amount('Water filters').element.value).toBe('1')
    expect(button('Water filters').text()).toBe('Bought 1')
    const row = wrapper.findAll('tr[data-slot]').at(-1)
    expect(row.findAll('td')[2].text()).toBe('—')
    expect(row.text()).not.toContain('null')
  })

  it('buys a queued row through the restocked endpoint, and holds it under Queued with Undo', async () => {
    // Buying clears the queue entry in the purchase's own commit, so the next
    // list no longer carries the row — the held purchase keeps it on screen.
    list = [BAGS, BATTERIES]
    api.post.mockImplementation(writes({ ...FILTERS, queued: false, onHand: 1,
      bought: 1, previousOnHand: 0, isLow: false }))
    await tap('Water filters')
    expect(api.post).toHaveBeenCalledWith('/restock/f/restocked', { quantity: 1 })
    expect(button('Water filters').text()).toBe('Undo')
    expect(slots()).toEqual(['Bags', 'AA batteries', 'Water filters'])
    expect(headerAbove('Water filters')).toBe(true)
    expect(badges()).toEqual(['2 low']) // the held queued row left the queued count
  })

  it('a queued-only list shows the rows under the header, not the empty state', async () => {
    list = [FILTERS]
    ui.dataChanged()
    await flushPromises()
    expect(wrapper.find('.empty-state').exists()).toBe(false)
    expect(slots()).toEqual(['Water filters'])
    expect(sectionRow().text()).toBe('Queued')
    expect(badges()).toEqual(['1 queued'])
  })

  it('an empty list points at the shopping list instead of claiming nothing needs buying', async () => {
    list = []
    ui.dataChanged()
    await flushPromises()
    const empty = wrapper.find('.empty-state')
    expect(empty.exists()).toBe(true)
    expect(empty.find('h3').text()).toBe('Nothing is running low')
    expect(empty.text()).toContain('shopping list')
    expect(empty.text()).toContain('Queued')
  })

  it('snoozes a queued row without touching its queue state: the controls are independent', async () => {
    api.post.mockResolvedValue({ ...FILTERS, snoozedUntil: '2099-01-02T00:00:00+00:00' })
    await wrapper.find('button[aria-label="Snooze Water filters"]').trigger('click')
    await flushPromises()
    const row = wrapper.findAll('tr[data-slot]').at(-1)
    await row.findAll('button').find((b) => b.text() === '1 week').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/items/f/snooze', { until: addDays(localToday(), 7) })
    const snoozed = wrapper.findAll('tr[data-slot]').at(-1)
    expect(snoozed.classes()).toContain('snoozed')
    expect(slots()).toEqual(['Bags', 'AA batteries', 'Water filters'])
    expect(headerAbove('Water filters')).toBe(true)
    expect(button('Water filters').text()).toBe('Bought 1') // no purchase happened
  })

  it('moves a low row that turned queued while a purchase is held under the Queued header', async () => {
    list = [BAGS, BATTERIES, CUPS]
    api.post.mockImplementation(writes(BAGS_BOUGHT))
    await tap('Bags')
    expect(slots()).toEqual(['Bags', 'AA batteries', 'Cups'])
    // Someone queues AA batteries while the tap is still held.
    list = [BAGS, { ...BATTERIES, queued: true }, CUPS]
    ui.dataChanged()
    await flushPromises()
    expect(slots()).toEqual(['Bags', 'Cups', 'AA batteries'])
    expect(headerAbove('AA batteries')).toBe(true)
  })
})
