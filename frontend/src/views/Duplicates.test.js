// @vitest-environment happy-dom
import { describe, it, expect, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('../api', () => ({ api: { get: vi.fn(), post: vi.fn() } }))
const confirm = vi.hoisted(() => vi.fn())
vi.mock('../composables/useConfirm', () => ({ useConfirm: () => confirm }))
const { api } = await import('../api')
const { useUI } = await import('../stores/ui')
const Duplicates = (await import('./Duplicates.vue')).default

describe('Duplicates', () => {
  it('says which item stays, which goes, and the resulting quantity', async () => {
    setActivePinia(createPinia())
    api.get.mockResolvedValue({ items: [
      { id: 'a', name: 'Drill', quantity: 1, createdAt: '2026-01-01', location: { name: 'Workbench' } },
      { id: 'b', name: 'Drill', quantity: 2, createdAt: '2026-02-01', location: null }], total: 2 })
    api.post.mockResolvedValue({ quantity: 3, placementCount: 2, undo: {} })
    confirm.mockResolvedValue(true)
    const w = mount(Duplicates, { global: { stubs: { 'router-link': true } } })
    await flushPromises()
    const toast = vi.spyOn(useUI(), 'toast')
    await w.findAll('button').find((b) => b.text() === 'Merge into oldest').trigger('click')
    await flushPromises()
    const { body } = confirm.mock.calls[0][0]
    expect(body).toContain('keeps the item in Workbench (the oldest)')
    expect(body).toContain('deletes the item with no location')
    expect(body).toContain('The total quantity will be 3.')
    expect(api.post).toHaveBeenCalledWith('/items/a/merge', { sourceId: 'b' })
    expect(toast.mock.calls[0][0]).toBe('Merged. “Drill” is now one item: quantity 3 in 2 places')
  })
})
