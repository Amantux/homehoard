// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'

let status
vi.mock('../api', () => ({ api: {
  get: vi.fn(async () => status),
  post: vi.fn(async () => { status = { configured: true, locked: true, hiddenCount: null, unlockedUntil: null } }),
} }))
const { api } = await import('../api')
const { useUI } = await import('../stores/ui')
const VaultBanner = (await import('./VaultBanner.vue')).default
const ItemCard = (await import('./ItemCard.vue')).default

describe('VaultBanner', () => {
  let w
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.useFakeTimers({ now: new Date('2026-12-26T10:00:00') })
    status = { configured: true, locked: false, hiddenCount: 1,
      unlockedUntil: new Date('2026-12-26T21:30:00').toISOString() }
  })
  afterEach(() => { w?.unmount(); vi.useRealTimers() })
  const show = async () => { w = mount(VaultBanner); await flushPromises() }

  it('says that the vault is open and until when, and locks it', async () => {
    await show()
    expect(w.text()).toMatch(/The vault is open\..*until .*9:30|21:30/)
    await w.find('button').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/vault/lock', {})
    expect(w.find('.vault-banner').exists()).toBe(false)
  })

  it('leaves the keyboard on the page when its button goes away', async () => {
    w = mount({ components: { VaultBanner }, template: '<main><VaultBanner /></main>' }, { attachTo: document.body })
    await flushPromises()
    w.find('button').element.focus()
    await w.find('button').trigger('click')
    await flushPromises()
    expect(document.activeElement).toBe(w.find('main').element)
  })

  it('shows nothing while the vault is locked', async () => {
    status = { configured: true, locked: true, hiddenCount: null, unlockedUntil: null }
    await show()
    expect(w.text()).toBe('')
  })

  it('takes hidden items off a page when another tab locked the vault', async () => {
    await show()
    const before = useUI().dataVersion
    window.dispatchEvent(new Event('focus'))
    await flushPromises()
    expect(useUI().dataVersion).toBe(before)
    status = { configured: true, locked: true, hiddenCount: null, unlockedUntil: null }
    window.dispatchEvent(new Event('focus'))
    await flushPromises()
    expect(useUI().dataVersion).toBeGreaterThan(before)
    expect(w.text()).toBe('')
  })

  it('refreshes the page when the unlock ends', async () => {
    await show()
    const before = useUI().dataVersion
    vi.advanceTimersByTime(11.4 * 3600 * 1000)
    expect(useUI().dataVersion).toBe(before)
    vi.advanceTimersByTime(0.2 * 3600 * 1000)
    expect(useUI().dataVersion).toBe(before + 1)
  })
})

it('an item card carries a mark when the item is hidden or archived', () => {
  const card = (over) => mount(ItemCard, { props: { item: { id: 'i', name: 'Ring', labels: [], quantity: 1, ...over } },
    global: { stubs: { RouterLink: true } } }).findAll('.badge').map((b) => b.text())
  expect(card({ hidden: true, archived: true })).toEqual(['Archived', '🔒 Hidden'])
  expect(card({})).toEqual([])
})
