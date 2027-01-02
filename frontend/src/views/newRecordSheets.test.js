// @vitest-environment happy-dom
// The "New ..." sheets of the list pages: typed data is not lost without a question.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

vi.mock('../api', () => ({
  api: { get: vi.fn(async () => []), post: vi.fn(async () => ({ id: 'n' })), put: vi.fn(async () => ({})) }, apiUrl: (p) => p,
}))
const { useUI } = await import('../stores/ui')

describe.each([['Bins', 'bin'], ['Locations', 'location'], ['Labels', 'label']])('%s: New %s', (file, noun) => {
  let wrapper, ui, router
  const sheet = () => wrapper.find('[role="dialog"]')
  const button = (text) => wrapper.findAll('button').find((b) => b.text().includes(text))
  const settle = async () => { await new Promise((r) => setTimeout(r, 20)); await flushPromises() }
  beforeEach(async () => {
    setActivePinia(createPinia())
    ui = useUI()
    router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:rest(.*)*', component: { render: () => null } }] })
    await router.push('/start')
    await router.push('/list')
    const View = (await import(`./${file}.vue`)).default
    wrapper = mount(View, { global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
    await button(`New ${noun}`).trigger('click')
    await settle()
  })
  // Close the sheet first: a router with no app gets no "back" for the sheet's entry.
  afterEach(async () => {
    if (sheet().exists()) {
      await button('Cancel').trigger('click')
      ui.resolveConfirm(true)
    }
    await settle()
    wrapper.unmount()
  })

  it('closes at once when nothing is typed', async () => {
    await button('Cancel').trigger('click')
    expect(ui.confirmRequest).toBeNull()
    expect(sheet().exists()).toBe(false)
  })

  it.each([
    ['Cancel', () => button('Cancel').trigger('click')],
    ['the X button', () => sheet().get('[aria-label="Close"]').trigger('click')],
    ['the backdrop', () => wrapper.get('.modal-backdrop').trigger('click')],
    ['Back', () => router.back()],
  ])('%s asks before it drops a typed name, and keeps the name', async (_, leave) => {
    await sheet().get('input').setValue('Precious')
    leave()
    await settle()
    await vi.waitFor(() => expect(ui.confirmRequest?.title).toBe(`Discard this ${noun}?`))
    ui.resolveConfirm(false)
    await settle()
    expect(router.currentRoute.value.path).toBe('/list')
    expect(sheet().get('input').element.value).toBe('Precious')
  })

  it('a discarded name does not come back', async () => {
    await sheet().get('input').setValue('Precious')
    await button('Cancel').trigger('click')
    ui.resolveConfirm(true)
    await settle()
    expect(sheet().exists()).toBe(false)
    await button(`New ${noun}`).trigger('click')
    expect(sheet().get('input').element.value).toBe('')
  })

  it('a save closes it with no question', async () => {
    await sheet().get('input').setValue('Precious')
    await sheet().findAll('button').at(-1).trigger('click')
    await settle()
    expect(ui.confirmRequest).toBeNull()
    expect(sheet().exists()).toBe(false)
  })
})
