// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('../api', () => ({ api: { get: vi.fn() } }))
const ingress = vi.hoisted(() => ({ on: false }))
vi.mock('../utils/bugReport', () => ({ isIngress: () => ingress.on }))
const { api } = await import('../api')
const HomeAssistant = (await import('./HomeAssistant.vue')).default

async function open(on) {
  ingress.on = on
  const w = mount(HomeAssistant)
  await flushPromises()
  return w
}

describe('Home Assistant page', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    api.get.mockResolvedValue({ isOwner: false })
  })

  it('starts on the way this HomeHoard runs, with the address first', async () => {
    let w = await open(true)
    expect(w.find('[aria-selected="true"]').text()).toBe('Add-on')
    expect(w.find('.code-row code').text()).toBe('http://ADD-ON-HOSTNAME:7766/sse')
    expect(w.text()).toContain('You do not need an API key.')
    expect(w.text()).not.toContain('mcp_server.py')
    w = await open(false)
    expect(w.find('[aria-selected="true"]').text()).toBe('Standalone')
    expect(w.find('.code-row code').text()).toMatch(/:7766\/sse$/)
    expect(w.text()).toContain('mcp_server.py')
  })

  it('switches tabs with the arrow keys', async () => {
    const w = await open(false)
    await w.find('#ha-tab-standalone').trigger('keydown', { key: 'ArrowLeft' })
    expect(w.find('[aria-selected="true"]').text()).toBe('Add-on')
  })
})
