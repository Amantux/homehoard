// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('../api', () => ({ api: { get: vi.fn(), post: vi.fn(), del: vi.fn() } }))
const ingress = vi.hoisted(() => ({ on: false }))
vi.mock('../composables/useConfirm', () => ({ useConfirm: () => async () => true }))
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

  it('warns only when the port is open without sign-in, and says what to do', async () => {
    api.get.mockResolvedValue({ isOwner: false, authDisabled: true })
    const alert = (await open(false)).find('[role="alert"]')
    expect(alert.text()).toContain('Sign-in is off.')
    expect(alert.text()).toContain('Turn sign-in on, or close this port.')
    expect(alert.text().replace(alert.find('details').text(), '')).not.toMatch(/ingress|disable_auth/i)
    expect((await open(true)).find('[role="alert"]').exists()).toBe(false)
    api.get.mockResolvedValue({ isOwner: false, authDisabled: false })
    expect((await open(false)).find('[role="alert"]').exists()).toBe(false)
  })

  it('takes the new key off the page when that key is revoked, and only then', async () => {
    const keys = [{ id: 'old', name: 'Old', hint: 'hh_1' }, { id: 'new', name: 'Tablet', hint: 'hh_2' }]
    let failList = false
    api.get.mockImplementation(async (p) => {
      if (p === '/tokens' && failList) throw new Error('No connection.')
      return p === '/tokens' ? keys : { isOwner: true }
    })
    api.post.mockResolvedValue({ ...keys[1], token: 'hh_secret' })
    const w = await open(false)
    const press = async (text, n = 0) => {
      await w.findAll('button').filter((b) => b.text() === text)[n].trigger('click')
      await flushPromises()
    }
    await press('Create API key')
    expect(w.text()).toContain('hh_secret')
    await press('Revoke', 0)
    expect(w.text()).toContain('hh_secret')
    failList = true // the key is dead, whether the list loads or not
    await press('Revoke', 1)
    expect(w.text()).not.toContain('hh_secret')
  })
})
