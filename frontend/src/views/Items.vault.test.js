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
const { ITEM_VIEW } = await import('../storageKeys')
const { useUI } = await import('../stores/ui')
const Items = (await import('./Items.vue')).default

describe('the Items page vault controls', () => {
  let wrapper
  beforeEach(() => {
    localStorage.clear()
    vi.clearAllMocks()
    items = []
    status = { configured: true, locked: true, hiddenCount: null, unlockedUntil: null }
    me = { isOwner: true }
    preview = { willDestroy: null, confirmed: false, points: ['This permanently deletes things.'], details: 'Chats too.' }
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
    expect(ui.confirmRequest.title).toBe('Reset the vault and delete all hidden items?')
    expect(ui.confirmRequest.points).toEqual(['This permanently deletes things.'])
    expect(ui.confirmRequest.details).toBe('Chats too.')
    expect(ui.confirmRequest.danger).toBe(true)
    ui.resolveConfirm(false)
    await flushPromises()
    expect(api.post).toHaveBeenCalledTimes(1)

    await button('Reset vault').trigger('click')
    await flushPromises()
    ui.resolveConfirm(true)
    await flushPromises()
    expect(api.post).toHaveBeenLastCalledWith('/vault/reset', { confirm: true, willDestroy: null })
    expect(ui.toasts.map((t) => t.message)).toEqual(['Vault reset. You can set a new passphrase.'])
  })

  async function confirmReset() {
    const ui = await mountItems()
    await button('Reset vault').trigger('click')
    await flushPromises()
    ui.resolveConfirm(true)
    await flushPromises()
    return ui.toasts.map((t) => [t.type, t.message])
  }

  it('says nothing about what is in a locked vault, whatever the server sent', async () => {
    status = { ...status, hiddenCount: 2 }
    confirmReply = { destroyed: 3, filesLeft: 0, confirmed: true }
    await mountItems()
    expect(wrapper.find('.vault-row').text()).not.toMatch(/\d|hidden/)
    wrapper.unmount()
    expect(await confirmReset()).toEqual([['success', 'Vault reset. You can set a new passphrase.']])
  })

  it('does not say it reset when the server only previewed', async () => {
    confirmReply = { willDestroy: null, confirmed: false, warning: 'w' }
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
    expect(ui.toasts.filter((t) => t.type === 'error').map((t) => t.message).join()).toContain('cannot delete 1 file from the disk')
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

  // The passphrase dialog (it replaced window.prompt, which showed what was typed).
  const fields = () => wrapper.findAll('[role="dialog"] input[type="password"]')
  const submit = async () => { await wrapper.find('[role="dialog"] form').trigger('submit'); await flushPromises() }

  it('explains the vault beside the button that sets it up', async () => {
    status = { configured: false, locked: true, hiddenCount: 0 }
    await mountItems()
    expect(wrapper.find('.vault-row').text()).toContain('hides items from all lists and totals')
  })

  it('sets a passphrase from two masked fields, never a browser prompt', async () => {
    status = { configured: false, locked: true, hiddenCount: 1 }
    const prompt = vi.fn()
    vi.stubGlobal('prompt', prompt)
    const ui = await mountItems()
    await button('Set vault passphrase').trigger('click')
    expect(fields()).toHaveLength(2)
    await fields()[0].setValue('open sesame')
    await fields()[1].setValue('open sesamy')
    await submit()
    expect(api.post).not.toHaveBeenCalled()
    expect(wrapper.find('[role="dialog"] .field-error').text()).toContain('not the same')

    await fields()[1].setValue('open sesame')
    await submit()
    expect(prompt).not.toHaveBeenCalled()
    expect(api.post).toHaveBeenCalledWith('/vault/passphrase', { phrase: 'open sesame' })
    expect(ui.toasts.map((t) => [t.type, t.message])).toEqual([['success', 'Vault passphrase set.']])
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
  })

  it('shows and masks what was typed', async () => {
    await mountItems()
    await button('Unlock vault').trigger('click')
    expect(fields()).toHaveLength(1)
    await wrapper.find('[role="dialog"] input[type="checkbox"]').setValue(true)
    expect(fields()).toHaveLength(0)
    await wrapper.find('[role="dialog"] input[type="checkbox"]').setValue(false)
    expect(fields()).toHaveLength(1)
  })

  it('keeps the dialog and the text after a wrong passphrase', async () => {
    const ui = await mountItems()
    await button('Unlock vault').trigger('click')
    await fields()[0].setValue('wrong')
    api.post.mockRejectedValueOnce(Object.assign(new Error('x'), { status: 403 }))
    await submit()
    expect(wrapper.find('[role="dialog"] .field-error').text()).toBe('The passphrase is not correct.')
    const field = fields()[0].element
    expect(field.value).toBe('wrong')
    expect([field.selectionStart, field.selectionEnd]).toEqual([0, 5]) // the next key replaces it
    expect(wrapper.find('[role="dialog"]').text()).toMatch(/forgot the passphrase.*Reset vault/s)
    expect(ui.toasts).toEqual([])
  })

  it('asks for the current passphrase to change it', async () => {
    await mountItems()
    await button('Change passphrase').trigger('click')
    expect(fields()).toHaveLength(3)
    await fields()[0].setValue('old one')
    await fields()[1].setValue('new passphrase')
    await fields()[2].setValue('new passphrase')
    api.post.mockRejectedValueOnce(Object.assign(new Error('The current passphrase is not correct.'), { status: 403 }))
    await submit()
    expect(api.post).toHaveBeenCalledWith('/vault/passphrase', { phrase: 'new passphrase', currentPhrase: 'old one' })
    expect(wrapper.find('[role="dialog"] .field-error').text()).toBe('The current passphrase is not correct.')
  })

  it('tells an owner how to get back items hidden with no passphrase', async () => {
    status = { configured: false, locked: true, hiddenCount: 2 }
    await mountItems()
    expect(wrapper.get('.card[role=status]').text()).toMatch(/2 hidden items cannot be shown.*Set vault passphrase/s)
    wrapper.unmount()
    status = { configured: true, locked: true, hiddenCount: 2 }
    await mountItems()
    expect(wrapper.find('.card[role=status]').exists()).toBe(false)
  })

  async function hideOne() {
    items = [{ id: 'i1', name: 'Laptop', labels: [] }]
    const ui = await mountItems()
    await wrapper.get('input[aria-label="Select Laptop"]').setValue(true)
    await wrapper.get('button[aria-label="More actions"]').trigger('click')
    await button('Hide in vault').trigger('click')
    await flushPromises()
    ui.resolveConfirm(true)
    await flushPromises()
    return ui
  }

  async function setPhrase() {
    await fields()[0].setValue('open sesame')
    await fields()[1].setValue('open sesame')
    await submit()
  }

  it('sets a first passphrase as a step of hiding', async () => {
    status = { configured: false, locked: true, hiddenCount: 0 }
    await hideOne()
    expect(api.patch).not.toHaveBeenCalled()
    await setPhrase()
    expect(api.post).toHaveBeenCalledWith('/vault/passphrase', { phrase: 'open sesame' })
    expect(api.patch).toHaveBeenCalledWith('/items/i1', { hidden: true })
  })

  it('does so in a saved table view too, where the URL does not name the view', async () => {
    localStorage.setItem(ITEM_VIEW, 'table')
    status = { configured: false, locked: true, hiddenCount: 0 }
    await hideOne()
    await new Promise((r) => setTimeout(r, 700)) // the sheet adds its history entry, after the last one is gone (500 ms at most)
    await flushPromises()
    expect(wrapper.get('input[aria-label="Select Laptop"]').element.checked).toBe(true)
    await setPhrase()
    expect(api.patch).toHaveBeenCalledWith('/items/i1', { hidden: true })
  })

  it('gives no old count of hidden items while it hides more', async () => {
    status = { configured: false, locked: true, hiddenCount: 1 }
    const ui = await hideOne()
    await setPhrase()
    expect(ui.toasts.map((t) => t.message)).toEqual(['Vault passphrase set.', 'Hidden 1 item'])
  })

  it('hides nothing if the passphrase step is cancelled, or if a member cannot set one', async () => {
    status = { configured: false, locked: true, hiddenCount: 0 }
    await hideOne()
    await wrapper.findAll('[role="dialog"] button').find((b) => b.text() === 'Cancel').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(api.patch).not.toHaveBeenCalled()
    wrapper.unmount()
    me = { isOwner: false }
    const ui = await hideOne()
    expect(api.patch).not.toHaveBeenCalled()
    expect(ui.toasts.at(-1).message).toContain('Ask a household owner')
  })

  it('takes selected hidden items out of the open vault, with Undo', async () => {
    status = { configured: true, locked: false, hiddenCount: 1, unlockedUntil: '2026-12-27T00:00:00+00:00' }
    items = [{ id: 'i1', name: 'Laptop', labels: [], hidden: true }, { id: 'i2', name: 'Saw', labels: [], hidden: false }]
    const ui = await mountItems()
    for (const name of ['Laptop', 'Saw']) await wrapper.get(`input[aria-label="Select ${name}"]`).setValue(true)
    await wrapper.get('button[aria-label="More actions"]').trigger('click')
    expect(button('Hide in vault')).toBeDefined()
    await button('Remove from the vault').trigger('click')
    await flushPromises()
    expect(api.patch.mock.calls).toEqual([['/items/i1', { hidden: false }]])
    await ui.toasts.at(-1).action.run()
    expect(api.patch).toHaveBeenLastCalledWith('/items/i1', { hidden: true })
    expect(ui.toasts.at(-1).message).toBe('Hidden again: 1 item')
  })

  it('offers no way out of the vault for items that are not in it', async () => {
    items = [{ id: 'i1', name: 'Laptop', labels: [], hidden: false }]
    await mountItems()
    await wrapper.get('input[aria-label="Select Laptop"]').setValue(true)
    await wrapper.get('button[aria-label="More actions"]').trigger('click')
    expect(button('Remove from the vault')).toBeUndefined()
  })

  it('marks hidden and archived rows in the table', async () => {
    localStorage.setItem(ITEM_VIEW, 'table')
    items = [{ id: 'i1', name: 'Laptop', labels: [], hidden: true, archived: true }]
    await mountItems()
    expect(wrapper.findAll('tbody .badge').map((b) => b.text())).toEqual(['Archived', '🔒 Hidden'])
    expect(wrapper.find('.archived').text()).toBe('Include archived')
  })

  it('asks for no passphrase when there is one', async () => {
    await hideOne()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(api.patch).toHaveBeenCalledWith('/items/i1', { hidden: true })
  })
})
