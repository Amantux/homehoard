// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

vi.mock('../api', () => {
  class ApiError extends Error {
    constructor({ status, message, fields = {}, requestId = null }) {
      super(message)
      this.name = 'ApiError'
      this.status = status
      this.fields = fields
      this.requestId = requestId
    }
  }
  return {
    ApiError,
    api: {
      get: vi.fn(async () => []),
      post: vi.fn(async () => ({ id: 'new1' })),
      upload: vi.fn(async () => ({})),
    },
  }
})

const { api, ApiError } = await import('../api')
const QuickCreate = (await import('./QuickCreate.vue')).default
const { useUI } = await import('../stores/ui')

describe('QuickCreate', () => {
  let wrapper
  beforeEach(() => {
    setActivePinia(createPinia())
    api.get.mockClear()
    api.post.mockClear()
    api.get.mockImplementation(async () => [])
    api.post.mockImplementation(async () => ({ id: 'new1' }))
  })
  afterEach(() => wrapper?.unmount())

  async function mountIt(props = {}) {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: { template: '<div/>' } },
        { path: '/items/:id', component: { template: '<div/>' } },
        { path: '/maintenance', component: { template: '<div/>' } },
      ],
    })
    router.push('/')
    await router.isReady()
    wrapper = mount(QuickCreate, { props, global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
    return router
  }
  const nameInput = () => wrapper.get('input[aria-label="Name"]')
  const createBtn = () => wrapper.findAll('button').find((b) => /^Create item/.test(b.text()))

  const posts = () => api.post.mock.calls.map(([url, body]) => [url, body])
  const button = (re) => wrapper.findAll('button').find((b) => re.test(b.text()))
  const PLACES = {
    '/locations': [{ id: 'h', name: 'House' }, { id: 'k', name: 'Kitchen', parent: { id: 'h', name: 'House' } }],
    '/bins': [{ id: 'b', name: 'Red toolbox', location: { id: 'h', name: 'House' } }],
  }
  const withPlaces = () => api.get.mockImplementation(async (url) => PLACES[url] || [])

  it('a typed location that exists is used, though nobody selected it from the list', async () => {
    withPlaces()
    await mountIt()
    await nameInput().setValue('Kettle')
    await wrapper.get('input[aria-label="Location"]').trigger('focus')
    await wrapper.get('input[aria-label="Location"]').setValue('kitchen ')
    await createBtn().trigger('click')
    await flushPromises()
    expect(posts()[0][1].locationId).toBe('k')
  })

  it('a typed location or bin that does not exist stops the save, stays, and is one tap from existing', async () => {
    withPlaces()
    await mountIt()
    await nameInput().setValue('Kettle')
    const loc = wrapper.get('input[aria-label="Location"]')
    await loc.trigger('focus')
    await loc.setValue('Pantry')
    await createBtn().trigger('click')
    await flushPromises()
    expect(api.post).not.toHaveBeenCalled()
    expect(loc.element.value).toBe('Pantry')
    expect(wrapper.text()).toContain('There is no location with the name “Pantry”.')

    api.post.mockImplementationOnce(async () => { throw new Error('offline') })
    await button(/^Create “Pantry”/).trigger('click')
    await flushPromises()
    expect(loc.element.value).toBe('Pantry') // a failed create keeps the text

    api.post.mockImplementationOnce(async () => ({ id: 'p' }))
    await button(/^Create “Pantry”/).trigger('click')
    await flushPromises()
    await createBtn().trigger('click')
    await flushPromises()
    expect(posts().at(-1)[1].locationId).toBe('p')
  })

  it('the same holds for the location of a new bin', async () => {
    withPlaces()
    await mountIt({ initialKind: 'bin' })
    await nameInput().setValue('Box A')
    await wrapper.get('input[aria-label="Location"]').setValue('Pantry')
    await button(/^Create bin/).trigger('click')
    await flushPromises()
    expect(api.post).not.toHaveBeenCalled()
    await wrapper.get('input[aria-label="Location"]').setValue('Kitchen')
    await button(/^Create bin/).trigger('click')
    await flushPromises()
    expect(posts()).toEqual([['/bins', { name: 'Box A', description: '', locationId: 'k' }]])
  })

  it('a quick-add place that does not exist is not dropped in silence', async () => {
    withPlaces()
    await mountIt()
    const quick = wrapper.get('input[aria-label="Quick add"]')
    await quick.setValue('Book on gardening')
    await quick.trigger('keyup', { key: 'Enter' })
    await flushPromises()
    expect(api.post).not.toHaveBeenCalled()
    await button(/^Continue without it/).trigger('click')
    await createBtn().trigger('click')
    await flushPromises()
    expect(posts()[0][1].name).toBe('Book')
  })

  it('says when the place is kept for the next item, and clears it in one tap', async () => {
    withPlaces()
    await mountIt()
    await nameInput().setValue('Kettle')
    await wrapper.get('input[aria-label="Location"]').setValue('Kitchen')
    await button(/^Save/).trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('This is the same place as the last item.')
    await button(/^Clear place$/).trigger('click')
    expect(wrapper.text()).not.toContain('same place as the last item')
    await nameInput().setValue('Toaster')
    await createBtn().trigger('click')
    await flushPromises()
    expect(posts().at(-1)[1].locationId).toBeNull()
  })

  it('Escape asks before it discards typed data, and only then', async () => {
    await mountIt()
    const esc = () => document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    const ui = useUI()
    await nameInput().setValue('Kettle')
    esc()
    await flushPromises()
    expect(wrapper.emitted('close')).toBeUndefined()
    expect(ui.confirmRequest.title).toBe('Discard this item?')
    ui.resolveConfirm(false)
    await flushPromises()
    expect(wrapper.emitted('close')).toBeUndefined()
    expect(nameInput().element.value).toBe('Kettle')

    await nameInput().setValue('')
    esc()
    await flushPromises()
    expect(ui.confirmRequest).toBeNull()
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('warns about a past expiry date but does not block it', async () => {
    await mountIt()
    await nameInput().setValue('Milk')
    await wrapper.get('input[type="date"]').setValue('2999-01-01')
    expect(wrapper.text()).not.toContain('This date is in the past.')
    await wrapper.get('input[type="date"]').setValue('2020-01-01')
    expect(wrapper.text()).toContain('This date is in the past.')
    await createBtn().trigger('click')
    await flushPromises()
    expect(posts()[0][1].expiresOn).toBe('2020-01-01')
  })

  it('shows a quantity error at the quantity', async () => {
    await mountIt()
    api.post.mockImplementationOnce(async () => {
      throw new ApiError({ status: 422, message: 'x', fields: { quantity: 'The quantity is too large.' } })
    })
    await nameInput().setValue('Nuts')
    await createBtn().trigger('click')
    await flushPromises()
    expect(wrapper.get('input[type="number"]').attributes('aria-invalid')).toBe('true')
    expect(wrapper.get('.field-error').text()).toBe('The quantity is too large.')
  })

  it('creates a maintenance task for the item that it asks for', async () => {
    vi.useFakeTimers()
    api.get.mockImplementation(async (url) => (url.startsWith('/items?')
      ? { items: [{ id: 'i1', name: 'Boiler' }] } : []))
    const router = await mountIt({ initialKind: 'task' })
    await nameInput().setValue('Change the filter')
    await button(/^Create task/).trigger('click')
    expect(api.post).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('Select the item that needs this task.')
    await wrapper.get('input[aria-label="Item"]').setValue('boiler')
    await vi.advanceTimersByTimeAsync(300)
    vi.useRealTimers()
    await button(/^Create task/).trigger('click')
    await flushPromises()
    expect(posts()).toEqual([['/items/i1/maintenance', { name: 'Change the filter', description: '', scheduledDate: null, recurMonths: null }]])
    await vi.waitFor(() => expect(router.currentRoute.value.path).toBe('/maintenance'))
  })

  it('a maintenance task can repeat', async () => {
    vi.useFakeTimers()
    api.get.mockImplementation(async (url) => (url.startsWith('/items?')
      ? { items: [{ id: 'i1', name: 'Boiler' }] } : []))
    await mountIt({ initialKind: 'task' })
    await nameInput().setValue('Change the filter')
    await wrapper.get('input[aria-label="Item"]').setValue('boiler')
    await vi.advanceTimersByTimeAsync(300)
    vi.useRealTimers()
    const repeat = wrapper.findAll('label').find((l) => l.text().includes('Repeat every N months'))
    await repeat.get('input').setValue(-6)
    await button(/^Create task/).trigger('click')
    expect(repeat.text()).toContain('whole number from 1 to 1200')
    expect(document.activeElement).toBe(repeat.get('input').element)
    expect(posts()).toEqual([])
    await repeat.get('input').setValue(6)
    await button(/^Create task/).trigger('click')
    await flushPromises()
    expect(posts()[0][1]).toMatchObject({ recurMonths: 6 })
  })

  it('with no camera API, Add photo opens the file picker at once', async () => {
    await mountIt()
    const click = vi.spyOn(wrapper.get('input[type="file"]').element, 'click').mockImplementation(() => {})
    vi.stubGlobal('navigator', { ...navigator, mediaDevices: undefined })
    await button(/Add photo/).trigger('click')
    await nextTick()
    expect(click).toHaveBeenCalledTimes(1)
    vi.stubGlobal('navigator', window.navigator)
  })

  it('an empty name is not submitted, and the form says why', async () => {
    await mountIt()
    await createBtn().trigger('click')
    expect(wrapper.get('.field-error').text()).toBe('Enter a name for the item.')
    expect(document.activeElement).toBe(nameInput().element)
    await nameInput().trigger('keyup', { key: 'Enter' })
    await flushPromises()
    expect(api.post).not.toHaveBeenCalled()
    expect(wrapper.emitted('created')).toBeUndefined()
  })

  it('submits a valid item to /items with name + quantity and emits created', async () => {
    const router = await mountIt()
    await nameInput().setValue('Cordless drill')
    await wrapper.get('input[type="number"]').setValue('3')
    await createBtn().trigger('click')
    await flushPromises()

    expect(api.post).toHaveBeenCalledTimes(1)
    const [url, body] = api.post.mock.calls[0]
    expect(url).toBe('/items')
    expect(body.name).toBe('Cordless drill')
    expect(body.quantity).toBe(3)
    expect(wrapper.emitted('created')).toHaveLength(1)
    expect(wrapper.emitted('close')).toHaveLength(1)
    await vi.waitFor(() => expect(router.currentRoute.value.path).toBe('/items/new1'))
  })

  it('maps an ApiError with fields onto the field error beside the input', async () => {
    await mountIt()
    api.post.mockImplementationOnce(async () => {
      throw new ApiError({ status: 422, message: 'Invalid', fields: { name: 'Name is already taken' } })
    })
    await nameInput().setValue('Cordless drill')
    await createBtn().trigger('click')
    await flushPromises()

    const err = wrapper.get('.field-error')
    expect(err.text()).toBe('Name is already taken')
    expect(err.attributes('role')).toBe('alert')
    expect(nameInput().attributes('aria-invalid')).toBe('true')
    expect(wrapper.emitted('created')).toBeUndefined()
    expect(wrapper.emitted('close')).toBeUndefined()
  })

  it('submits the expiry date as expiresOn — the field rides with the consumables row', async () => {
    await mountIt()
    await nameInput().setValue('Milk')
    await wrapper.get('input[type="date"]').setValue('2026-12-25')
    await createBtn().trigger('click')
    await flushPromises()

    expect(api.post).toHaveBeenCalledTimes(1)
    const [url, body] = api.post.mock.calls[0]
    expect(url).toBe('/items')
    expect(body.expiresOn).toBe('2026-12-25')
  })

  it('sends a null expiry when no date is set', async () => {
    await mountIt()
    await nameInput().setValue('Cordless drill')
    await createBtn().trigger('click')
    await flushPromises()

    const [, body] = api.post.mock.calls[0]
    expect(body.expiresOn).toBeNull()
  })

  it('asks about typed text only while its field is on the screen', async () => {
    await mountIt()
    const ui = useUI()
    const kind = (name) => wrapper.findAll('.type-picker button').find((b) => b.text().includes(name)).trigger('click')
    await wrapper.get('input[aria-label="Location"]').setValue('zzz')
    await button(/^Cancel/).trigger('click')
    expect(ui.confirmRequest?.title).toBe('Discard this item?')
    ui.resolveConfirm(false)
    await flushPromises()
    await kind('Label')
    await button(/^Cancel/).trigger('click')
    expect(ui.confirmRequest).toBeNull()
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  const quickPlace = async () => {
    withPlaces()
    await mountIt()
    await wrapper.get('input[aria-label="Quick add"]').setValue('3 AA batteries in the kitchen drawer')
  }
  it.each([['location', '/locations', 'locationId'], ['bin', '/bins', 'binId']])(
    'an unknown quick-add place can become a %s', async (kind, url, field) => {
      await quickPlace()
      api.post.mockImplementationOnce(async () => {
        PLACES[url].push({ id: 'made', name: 'kitchen drawer' })
        return { id: 'made' }
      })
      await button(new RegExp(`^Create ${kind}$`)).trigger('click')
      await flushPromises()
      PLACES[url].pop()
      expect(posts()[0][0]).toBe(url)
      expect(posts()[0][1].name).toBe('kitchen drawer')
      expect(document.activeElement).toBe(wrapper.get('input[aria-label="Quick add"]').element)
      await createBtn().trigger('click')
      await flushPromises()
      expect(posts()[1][1][field]).toBe('made')
    })

  it('a quick-add place with an exact name wins over one that only contains it', async () => {
    api.get.mockImplementation(async (url) => ({
      '/locations': [{ id: 'p', name: 'Kitchen annex' }, { id: 'h', name: 'House' }, { id: 'k', name: 'Kitchen', parent: { id: 'h', name: 'House' } }],
      '/bins': [{ id: 'b', name: 'Kitchen stuff' }],
    }[url] || []))
    await mountIt()
    await wrapper.get('input[aria-label="Quick add"]').setValue('Kettle in the kitchen')
    await createBtn().trigger('click')
    await flushPromises()
    expect(posts()[0][1]).toMatchObject({ locationId: 'k', binId: null })
  })

  it('suggested places are called that, and go while a place is typed', async () => {
    vi.useFakeTimers()
    api.get.mockImplementation(async (url) => (url.includes('suggest-placement')
      ? { suggestions: [{ type: 'location', id: 'k', name: 'Hall closet' }] } : []))
    await mountIt()
    await nameInput().setValue('Umbrella')
    await vi.advanceTimersByTimeAsync(400)
    vi.useRealTimers()
    expect(wrapper.get('.suggest-row').text()).toContain('Suggested place:')
    await wrapper.get('input[aria-label="Location"]').setValue('Gar')
    expect(wrapper.find('.suggest-row').exists()).toBe(false)
  })

  it('the name error goes when a name is typed', async () => {
    await mountIt()
    await createBtn().trigger('click')
    expect(wrapper.find('.field-error').exists()).toBe(true)
    await nameInput().setValue('K')
    expect(wrapper.find('.field-error').exists()).toBe(false)
  })

  it('a refused save goes to the field that is wrong', async () => {
    await mountIt()
    api.post.mockImplementationOnce(async () => {
      throw new ApiError({ status: 422, message: 'x', fields: { quantity: 'Too large.' } })
    })
    await nameInput().setValue('Nuts')
    await createBtn().trigger('click')
    await flushPromises()
    expect(document.activeElement).toBe(wrapper.get('input[type="number"]').element)
  })

  describe('a code', () => {
    const codeInput = () => wrapper.get('input[placeholder="Scan or enter a code"]')
    const held = (answer) => api.get.mockImplementation(async (url) => (url.startsWith('/barcode/') ? answer : []))
    const BIN = { status: 'registered', kind: 'bin', targetId: 'b', target: { name: 'Red toolbox' } }

    it('becomes the barcode of the new item', async () => {
      held({ status: 'not_found' })
      await mountIt()
      await nameInput().setValue('Garden gloves')
      await codeInput().setValue(' 4006381333931 ')
      await createBtn().trigger('click')
      await flushPromises()
      expect(posts()).toHaveLength(1)
      expect(posts()[0][1].barcode).toBe('4006381333931')
    })

    it('that is too long for the Barcode field is linked', async () => {
      await mountIt()
      await nameInput().setValue('Garden gloves')
      await codeInput().setValue('x'.repeat(65))
      await createBtn().trigger('click')
      await flushPromises()
      expect(posts()[0][1].barcode).toBe('')
      expect(posts()[1]).toEqual(['/qr-tags', expect.objectContaining({ targetId: 'new1', code: 'x'.repeat(65) })])
    })

    it('that something else has stops the first save of a scanner, says where it is, and can go on', async () => {
      held(BIN)
      await mountIt()
      await nameInput().setValue('Blender')
      await codeInput().setValue('012345678905')
      await codeInput().trigger('keyup', { key: 'Enter' })
      await flushPromises()
      expect(api.post).not.toHaveBeenCalled()
      expect(wrapper.get('.warn-note').text()).toContain('The bin “Red toolbox” already has this code.')
      await codeInput().trigger('keyup', { key: 'Enter' })
      expect(document.activeElement).toBe(button(/^Create anyway/).element)
      await button(/^Create anyway/).trigger('click')
      await flushPromises()
      expect(posts()[0][1].barcode).toBe('012345678905')
    })

    it('that the last item has just used warns for the next item', async () => {
      held({ status: 'not_found' })
      await mountIt()
      await nameInput().setValue('Can A')
      await codeInput().setValue('4440001112225')
      await button(/^Save/).trigger('click')
      await flushPromises()
      expect(posts()).toHaveLength(1)
      held({ status: 'item', targetId: 'new1', target: { name: 'Can A' } })
      await nameInput().setValue('Can B')
      await codeInput().setValue('4440001112225')
      await vi.waitFor(() => expect(wrapper.find('.warn-note').exists()).toBe(true)) // while the user types
      expect(wrapper.get('.warn-note').text()).toContain('The item “Can A” already has this code.')
      expect(button(/^Create anyway/)).toBeTruthy()
    })

    it('that was free when it was typed is looked up again at the save', async () => {
      held({ status: 'not_found' })
      await mountIt()
      await nameInput().setValue('Can B')
      await codeInput().setValue('4440001112225')
      await vi.waitFor(() => expect(api.get).toHaveBeenCalledWith('/barcode/4440001112225'))
      await flushPromises()
      held({ status: 'item', targetId: 'a', target: { name: 'Can A' } })
      await createBtn().trigger('click')
      await flushPromises()
      expect(api.post).not.toHaveBeenCalled()
      expect(wrapper.get('.warn-note').text()).toContain('Can A')
    })

    it('brings its warning into view when the warning comes up', async () => {
      held(BIN)
      await mountIt()
      const scroll = vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(() => {})
      await codeInput().setValue('012345678905')
      await vi.waitFor(() => expect(scroll.mock.contexts).toContain(wrapper.get('.warn-note').element))
      scroll.mockRestore()
    })

    it('stays in view when late suggestions push it down', async () => {
      let answer
      api.get.mockImplementation((url) => (url.includes('suggest-placement')
        ? new Promise((resolve) => { answer = resolve }) : Promise.resolve([])))
      await mountIt()
      await nameInput().setValue('Hammer')
      await vi.waitFor(() => expect(answer).toBeTruthy())
      const scroll = vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(() => {})
      codeInput().element.focus()
      answer({ suggestions: [{ type: 'location', id: 'k', name: 'Hall closet' }] })
      await flushPromises()
      expect(scroll.mock.contexts).toContain(codeInput().element)
      scroll.mockRestore()
    })

    it('that something else has cannot go on a new bin', async () => {
      held(BIN)
      await mountIt({ initialKind: 'bin' })
      await nameInput().setValue('Box')
      await codeInput().setValue('012345678905')
      for (let i = 0; i < 2; i++) {
        await button(/^Create bin/).trigger('click')
        await flushPromises()
      }
      expect(api.post).not.toHaveBeenCalled()
      expect(wrapper.get('.warn-note').text()).toContain('Enter a different code, or clear the field.')
    })
  })

  it('a new bin with the name of a bin in the same place warns before it is saved', async () => {
    withPlaces()
    PLACES['/bins'][0].locationId = 'h'
    await mountIt({ initialKind: 'bin' })
    await nameInput().setValue('red toolbox')
    expect(wrapper.find('.twin').exists()).toBe(false) // no location: another place
    await wrapper.get('input[aria-label="Location"]').setValue('House')
    await button(/^Create bin/).trigger('click') // the text becomes the location only now
    await flushPromises()
    expect(api.post).not.toHaveBeenCalled()
    expect(wrapper.get('.twin').text()).toBe(
      '“House” already has a bin with the name “Red toolbox”. Enter a different name, or select Create anyway.')
    await nameInput().trigger('keyup', { key: 'Enter' })
    expect(api.post).not.toHaveBeenCalled()
    await button(/^Create anyway/).trigger('click')
    await flushPromises()
    expect(posts()[0][0]).toBe('/bins')
  })

  it('the next bin after "Save & add another" warns about the bin that was just saved', async () => {
    withPlaces()
    await mountIt({ initialKind: 'bin' })
    api.post.mockImplementationOnce(async () => ({ id: 'z', name: 'Shelf Z', locationId: 'h', location: { id: 'h', name: 'House' } }))
    await nameInput().setValue('Shelf Z')
    await wrapper.get('input[aria-label="Location"]').setValue('House')
    await button(/^Save/).trigger('click')
    await flushPromises()
    expect(wrapper.find('.twin').exists()).toBe(false)
    await nameInput().setValue('shelf z')
    expect(wrapper.get('.twin').text()).toContain('“House” already has a bin with the name “Shelf Z”.')
    expect(button(/^Create anyway/)).toBeTruthy()
  })

  it('a location from "Save & add another" can hold the next item', async () => {
    await mountIt({ initialKind: 'location' })
    api.post.mockImplementationOnce(async () => ({ id: 'p', name: 'Pantry', parent: null }))
    await nameInput().setValue('Pantry')
    await button(/^Save/).trigger('click')
    await flushPromises()
    await wrapper.findAll('.type-picker button').find((b) => b.text().includes('Item')).trigger('click')
    await nameInput().setValue('Rice')
    await wrapper.get('input[aria-label="Location"]').setValue('Pantry')
    await createBtn().trigger('click')
    await flushPromises()
    expect(posts().at(-1)[1].locationId).toBe('p')
  })

  it('a selected bin replaces the text typed as the location', async () => {
    withPlaces()
    await mountIt()
    await wrapper.get('input[aria-label="Location"]').setValue('zzz')
    await wrapper.get('input[aria-label="Bin"]').setValue('red toolbox')
    await wrapper.get('input[aria-label="Bin"]').trigger('keydown', { key: 'Enter' })
    await button(/^Cancel/).trigger('click')
    expect(useUI().confirmRequest).toBeNull()
    expect(wrapper.emitted('close')).toHaveLength(1)
  })
})
