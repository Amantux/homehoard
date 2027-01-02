// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

vi.mock('./api', () => ({
  api: { get: vi.fn(async () => ({ results: [] })), post: vi.fn(async () => ({})) },
  setWriteHook: vi.fn(), setUnauthorizedHook: vi.fn(), setToken: vi.fn(), getToken: () => null,
}))
const App = (await import('./App.vue')).default

describe('App search sheet', () => {
  let wrapper
  const sheet = () => document.querySelector('[role="dialog"][aria-label="Search"]')
  const opened = () => vi.waitFor(() => expect(sheet()).toBeTruthy(), 5000)
  const pause = () => new Promise((r) => setTimeout(r, 40))
  const header = () => wrapper.get('.topbar .search input')

  beforeEach(async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/:rest(.*)*', component: { render: () => null } }],
    })
    await router.push('/')
    wrapper = mount(App, {
      global: { plugins: [pinia, router], stubs: { ChatAssistant: true } }, attachTo: document.body,
    })
  })
  afterEach(async () => { wrapper.unmount(); await pause() })

  it('Escape closes it, focus returns to the header field, and it stays closed', async () => {
    header().element.focus()
    await pause()
    expect(sheet()).toBeNull() // focus alone does not open it
    await header().trigger('click')
    await opened()
    await pause()
    document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await pause()
    expect(sheet()).toBeNull()
    expect(document.activeElement).toBe(header().element)
  })

  it('the keyboard opens it from the header field', async () => {
    await header().trigger('keydown', { key: 'Tab' })
    await pause()
    expect(sheet()).toBeNull()
    await header().trigger('keydown', { key: 'Enter' })
    await opened()
  })

  it('text typed in the header field goes into the sheet, from the first letter', async () => {
    header().element.focus()
    for (const key of 'ham') await header().trigger('keydown', { key })
    await opened()
    await pause()
    const input = sheet().querySelector('input')
    expect(input.value).toBe('ham')
    expect(document.activeElement).toBe(input)
  })

  it('"/" in the header field opens an empty sheet', async () => {
    await header().trigger('keydown', { key: '/' })
    await opened()
    expect(sheet().querySelector('input').value).toBe('')
  })
})
