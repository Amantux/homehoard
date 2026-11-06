// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

let status, me, preview

vi.mock('../api', () => ({
  api: {
    get: vi.fn(async (url) => {
      if (url.startsWith('/items?')) return { items: [], total: 0 }
      if (url === '/vault/status') return status
      if (url === '/me') return me
      return []
    }),
    post: vi.fn(async (url, body) => {
      if (url === '/vault/reset') {
        return body.confirm ? { destroyed: preview.willDestroy, filesLeft: preview.filesLeft || 0 } : preview
      }
      return {}
    }),
  },
}))

const { api } = await import('../api')
const { useUI } = await import('../stores/ui')
const Items = (await import('./Items.vue')).default

describe('the Items page vault controls', () => {
  let wrapper
  beforeEach(() => {
    localStorage.clear()
    vi.clearAllMocks()
    status = { configured: true, locked: true, hiddenCount: 2 }
    me = { isOwner: true }
    preview = { willDestroy: 2, confirmed: false, warning: 'This permanently deletes things.' }
  })
  afterEach(() => { wrapper?.unmount(); vi.unstubAllGlobals() })

  async function mountItems() {
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/:rest(.*)*', component: { render: () => null } }],
    })
    router.push('/items')
    await router.isReady()
    wrapper = mount(Items, {
      global: { plugins: [pinia, router], stubs: { ItemCard: true } },
      attachTo: document.body,
    })
    await flushPromises()
    return useUI()
  }
  const button = (label) => wrapper.findAll('button').find((b) => b.text().includes(label))

  it('offers an owner the reset, with the preview, and only confirming deletes', async () => {
    const ui = await mountItems()
    await button('Reset vault').trigger('click')
    await flushPromises()

    expect(api.post).toHaveBeenCalledTimes(1)
    expect(api.post).toHaveBeenCalledWith('/vault/reset', {})
    expect(ui.confirmRequest.title).toContain('delete 2 hidden items')
    expect(ui.confirmRequest.body).toBe('This permanently deletes things.')
    expect(ui.confirmRequest.danger).toBe(true)
    ui.resolveConfirm(false)
    await flushPromises()
    expect(api.post).toHaveBeenCalledTimes(1)

    await button('Reset vault').trigger('click')
    await flushPromises()
    ui.resolveConfirm(true)
    await flushPromises()
    expect(api.post).toHaveBeenLastCalledWith('/vault/reset', { confirm: true })
    expect(ui.toasts.map((t) => t.message)).toEqual(['Vault reset: 2 hidden items deleted.'])
  })

  it('says when a reset could not remove a file', async () => {
    preview.filesLeft = 1
    const ui = await mountItems()
    await button('Reset vault').trigger('click')
    await flushPromises()
    ui.resolveConfirm(true)
    await flushPromises()
    expect(ui.toasts.filter((t) => t.type === 'error').map((t) => t.message).join()).toContain('1 of their files')
  })

  it('offers it to nobody else, and not while unlocked', async () => {
    me = { isOwner: false }
    await mountItems()
    expect(button('Reset vault')).toBeUndefined()
    wrapper.unmount()
    me = { isOwner: true }
    status = { configured: true, locked: false, hiddenCount: 2 }
    await mountItems()
    expect(button('Reset vault')).toBeUndefined()
  })

  it('offers an owner a passphrase on a fresh install, with nothing hidden yet', async () => {
    status = { configured: false, locked: true, hiddenCount: 0 }
    await mountItems()
    expect(button('Set vault passphrase')).toBeDefined()
    expect(button('Reset vault')).toBeUndefined()
    wrapper.unmount()
    me = { isOwner: false }
    await mountItems()
    expect(button('Set vault passphrase')).toBeUndefined()
  })

  it('setting a passphrase ends in a success message, not an error', async () => {
    status = { configured: false, locked: true, hiddenCount: 1 }
    vi.stubGlobal('prompt', () => 'open sesame')
    const ui = await mountItems()
    await button('Set vault passphrase').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/vault/passphrase', { phrase: 'open sesame' })
    expect(ui.toasts.map((t) => [t.type, t.message])).toEqual([['success', 'Vault passphrase set.']])
  })
})
