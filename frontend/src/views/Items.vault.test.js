// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

let items, status, me, preview, confirmReply

vi.mock('../api', () => ({
  api: {
    get: vi.fn(async (url) => {
      if (url.startsWith('/items?')) return { items, total: items.length }
      if (url === '/vault/status') return status
      if (url === '/me') return me
      return []
    }),
    patch: vi.fn(async () => ({})),
    post: vi.fn(async (url, body) => {
      if (url === '/vault/reset') {
        if (!body.confirm) return preview
        if (typeof confirmReply === 'function') return confirmReply(body)
        return confirmReply || { destroyed: preview.willDestroy, filesLeft: preview.filesLeft || 0, confirmed: true }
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
    items = []
    status = { configured: true, locked: true, hiddenCount: 2 }
    me = { isOwner: true }
    preview = { willDestroy: 2, confirmed: false, warning: 'This permanently deletes things.' }
    confirmReply = undefined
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
    expect(api.post).toHaveBeenLastCalledWith('/vault/reset', { confirm: true, willDestroy: 2 })
    expect(ui.toasts.map((t) => t.message)).toEqual(['Vault reset: 2 hidden items deleted.'])
  })

  async function confirmReset() {
    const ui = await mountItems()
    await button('Reset vault').trigger('click')
    await flushPromises()
    ui.resolveConfirm(true)
    await flushPromises()
    return ui.toasts.map((t) => [t.type, t.message])
  }

  it('says what the server deleted, not what the preview counted', async () => {
    confirmReply = { destroyed: 3, filesLeft: 0, confirmed: true }
    expect(await confirmReset()).toEqual([['success', 'Vault reset: 3 hidden items deleted.']])
  })

  it('does not say it reset when the server only previewed', async () => {
    confirmReply = { willDestroy: 2, confirmed: false, warning: 'w' }
    const toasts = await confirmReset()
    expect(toasts.map(([type]) => type)).toEqual(['error'])
    expect(toasts[0][1]).toContain('It deleted nothing')
  })

  it('says nothing was deleted when the vault changed while the dialog was open', async () => {
    confirmReply = () => { throw Object.assign(new Error('changed'), { status: 409 }) }
    const toasts = await confirmReset()
    expect(toasts.map(([type]) => type)).toEqual(['error'])
    expect(toasts[0][1]).toContain('deleted nothing')
    expect(api.get).toHaveBeenLastCalledWith(expect.stringMatching(/^\/items\?/))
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

  it('offers no reset when there is no passphrase to forget, only setting one', async () => {
    status = { configured: false, locked: true, hiddenCount: 1 }
    await mountItems()
    expect(button('Set vault passphrase')).toBeDefined()
    expect(button('Reset vault')).toBeUndefined()
  })

  it('setting a passphrase ends in a success message, not an error', async () => {
    status = { configured: false, locked: true, hiddenCount: 1 }
    vi.stubGlobal('prompt', () => 'open sesame')
    const ui = await mountItems()
    await button('Set vault passphrase').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/vault/passphrase', { phrase: 'open sesame' })
    expect(ui.toasts.map((t) => [t.type, t.message])).toEqual([
      ['success', 'Vault passphrase set. To see 1 hidden item, select 🔒 1 hidden.']])
  })

  it('tells an owner how to get back items hidden with no passphrase', async () => {
    status = { configured: false, locked: true, hiddenCount: 2 }
    await mountItems()
    expect(wrapper.get('[role=status]').text()).toMatch(/2 hidden items cannot be shown.*Set vault passphrase/s)
    wrapper.unmount()
    status = { configured: true, locked: true, hiddenCount: 2 }
    await mountItems()
    expect(wrapper.find('[role=status]').exists()).toBe(false)
  })

  async function hideOne() {
    items = [{ id: 'i1', name: 'Laptop', labels: [] }]
    const ui = await mountItems()
    await wrapper.get('input[aria-label="Select Laptop"]').setValue(true)
    await button('Hide').trigger('click')
    await flushPromises()
    ui.resolveConfirm(true)
    await flushPromises()
    return ui
  }

  it('sets a first passphrase as a step of hiding', async () => {
    status = { configured: false, locked: true, hiddenCount: 0 }
    vi.stubGlobal('prompt', () => 'open sesame')
    await hideOne()
    expect(api.post).toHaveBeenCalledWith('/vault/passphrase', { phrase: 'open sesame' })
    expect(api.patch).toHaveBeenCalledWith('/items/i1', { hidden: true })
  })

  it('gives no old count of hidden items while it hides more', async () => {
    status = { configured: false, locked: true, hiddenCount: 1 }
    vi.stubGlobal('prompt', () => 'open sesame')
    const ui = await hideOne()
    expect(ui.toasts.map((t) => t.message)).toEqual(['Vault passphrase set.', 'Hidden 1 item'])
  })

  it('hides nothing if the passphrase step is cancelled, or if a member cannot set one', async () => {
    status = { configured: false, locked: true, hiddenCount: 0 }
    vi.stubGlobal('prompt', () => null)
    await hideOne()
    expect(api.patch).not.toHaveBeenCalled()
    wrapper.unmount()
    me = { isOwner: false }
    const ui = await hideOne()
    expect(api.patch).not.toHaveBeenCalled()
    expect(ui.toasts.at(-1).message).toContain('Ask a household owner')
  })

  it('asks for no passphrase when there is one', async () => {
    const prompt = vi.fn()
    vi.stubGlobal('prompt', prompt)
    await hideOne()
    expect(prompt).not.toHaveBeenCalled()
    expect(api.patch).toHaveBeenCalledWith('/items/i1', { hidden: true })
  })
})
