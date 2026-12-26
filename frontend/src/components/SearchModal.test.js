// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

vi.mock('../api', () => ({ api: { get: vi.fn() } }))
const { api } = await import('../api')
const SearchModal = (await import('./SearchModal.vue')).default

const RESULTS = [
  { type: 'item', id: '1', name: 'Cordless drill', where: 'Garage', quantity: 1 },
  { type: 'bin', id: '2', name: 'Drill box', count: 3 },
]

describe('SearchModal', () => {
  let wrapper
  let router
  beforeEach(async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    setActivePinia(createPinia())
    api.get.mockReset()
    api.get.mockResolvedValue({ results: RESULTS })
    router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/:rest(.*)*', component: { render: () => null } }],
    })
    router.push('/')
    await router.isReady()
    wrapper = mount(SearchModal, { global: { plugins: [router] }, attachTo: document.body })
    await vi.advanceTimersByTimeAsync(0)
  })
  afterEach(() => { wrapper.unmount(); vi.useRealTimers() })

  const input = () => wrapper.get('input')
  const key = (k) => input().trigger('keydown', { key: k })
  async function search(text) {
    await input().setValue(text)
    await vi.advanceTimersByTimeAsync(250)
  }

  it('arrow keys and Enter open the highlighted result and close the sheet', async () => {
    await search('drill')
    await key('ArrowDown')
    await key('ArrowDown')
    expect(input().attributes('aria-activedescendant')).toBe('search-result-1')
    await key('Enter')
    await vi.advanceTimersByTimeAsync(10)
    expect(wrapper.emitted('close')).toBeTruthy()
    expect(router.currentRoute.value.fullPath).toBe('/bins/2')
  })

  it('offers names spelled almost like it when nothing matches, and no list of matches', async () => {
    api.get.mockResolvedValue({ results: [], near: [{ type: 'item', id: '9', name: 'Hammer', where: 'Garage' }] })
    await search('hamer')
    expect(wrapper.get('.search-near').text()).toContain('Did you mean')
    expect(wrapper.find('.search-all').exists()).toBe(false)
    expect(wrapper.get('[role="option"]').text()).not.toContain('undefined')
    await key('ArrowDown')
    await key('Enter')
    await vi.advanceTimersByTimeAsync(10)
    expect(router.currentRoute.value.path).toBe('/items/9')
  })

  it('Enter with no highlight shows every match on the Items page', async () => {
    await search('drill')
    await key('Enter')
    await vi.advanceTimersByTimeAsync(10)
    expect(router.currentRoute.value.path).toBe('/items')
    expect(router.currentRoute.value.query).toEqual({ q: 'drill' })
  })

  it('a slow answer to an older query does not replace the newer one', async () => {
    let slow
    api.get.mockImplementationOnce(() => new Promise((r) => { slow = r }))
    await search('dr')
    api.get.mockResolvedValueOnce({ results: [RESULTS[1]] })
    await search('drill box')
    slow({ results: RESULTS })
    await vi.advanceTimersByTimeAsync(10)
    expect(wrapper.findAll('[role="option"]')).toHaveLength(1)
  })

  it('a failed search says so', async () => {
    api.get.mockRejectedValueOnce(new Error('Cannot reach HomeHoard.'))
    await search('drill')
    expect(wrapper.get('[role="alert"]').text()).toBe('Cannot reach HomeHoard.')
  })

  it('searches at once for the text that it opens with', async () => {
    wrapper.unmount()
    wrapper = mount(SearchModal, { props: { initial: 'drill' }, global: { plugins: [router] }, attachTo: document.body })
    await vi.advanceTimersByTimeAsync(10)
    expect(api.get).toHaveBeenCalledWith('/search?near=true&q=drill')
    expect(wrapper.findAll('[role="option"]')).toHaveLength(2)
  })
})
