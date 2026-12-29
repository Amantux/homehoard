// @vitest-environment happy-dom
// The queue composable behind every +queue toggle: the two idempotent writes,
// the server-truth apply, the pending guard, the Undo toast, and the failures
// that change nothing.

import { describe, it, expect, vi, beforeEach } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'

vi.mock('../api', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), del: vi.fn() },
}))
const { api } = await import('../api')
const { useUI } = await import('../stores/ui')
const { useQueue } = await import('./useQueue')

const MILK = { id: 'm', name: 'Milk' }
const apiError = (status, message) => Object.assign(new Error(message), { status })

describe('useQueue', () => {
  let ui, applied

  beforeEach(() => {
    vi.resetAllMocks()
    setActivePinia(createPinia())
    ui = useUI()
    applied = []
  })

  const setup = () => useQueue({ apply: (item, queued) => applied.push([item.id, queued]) })

  it('queueing POSTs the item and puts the server\'s answer on the surface', async () => {
    api.post.mockResolvedValue({ queued: true, itemId: 'm' })
    const { queue, queueing } = setup()
    await queue(MILK)
    expect(api.post).toHaveBeenCalledWith('/items/m/shopping-list', {})
    expect(applied).toEqual([['m', true]])
    expect(queueing.value).toEqual({})
    expect(ui.toasts.at(-1).message).toBe('"Milk" is on your shopping list')
    expect(ui.toasts.at(-1).action.label).toBe('Undo')
  })

  it('unqueueing DELETEs and puts the server\'s answer on the surface', async () => {
    api.del.mockResolvedValue({ queued: false, itemId: 'm' })
    const { unqueue } = setup()
    await unqueue(MILK)
    expect(api.del).toHaveBeenCalledWith('/items/m/shopping-list')
    expect(applied).toEqual([['m', false]])
    expect(ui.toasts.at(-1).message).toBe('"Milk" is off your shopping list')
  })

  it('the response wins over the request: a server that answers queued false unmarks', async () => {
    // Someone took it off the list while this write was in flight; the answer
    // states the queue's truth, and the surface must show that, not the request.
    api.post.mockResolvedValue({ queued: false })
    const { queue } = setup()
    await queue(MILK)
    expect(applied).toEqual([['m', false]])
  })

  it('Undo on the toast runs the opposite write', async () => {
    api.post.mockResolvedValue({ queued: true })
    api.del.mockResolvedValue({ queued: false })
    const { queue } = setup()
    await queue(MILK)
    ui.toasts.at(-1).action.run()
    await flushPromises()
    expect(api.del).toHaveBeenCalledWith('/items/m/shopping-list')
    expect(applied).toEqual([['m', true], ['m', false]])
  })

  it('a second tap while the write is pending does nothing', async () => {
    let release
    api.post.mockImplementation(() => new Promise((r) => { release = r }))
    const { queue, queueing } = setup()
    const first = queue(MILK)
    expect(queueing.value).toEqual({ m: true })
    expect(await queue(MILK)).toBeUndefined() // guarded, not queued twice
    expect(api.post).toHaveBeenCalledTimes(1)
    release({ queued: true })
    await first
    expect(queueing.value).toEqual({})
  })

  it('a 404 names the item and changes nothing', async () => {
    api.post.mockRejectedValue(apiError(404, 'not found'))
    const { queue } = setup()
    await queue(MILK)
    expect(applied).toEqual([])
    const toast = ui.toasts.at(-1)
    expect(toast.type).toBe('error')
    expect(toast.message).toBe('"Milk" is no longer available.')
  })

  it('any other failure surfaces the server\'s message, and changes nothing', async () => {
    api.del.mockRejectedValue(apiError(500, 'boom'))
    const { unqueue } = setup()
    await unqueue(MILK)
    expect(applied).toEqual([])
    expect(ui.toasts.at(-1).message).toBe('boom')
  })
})