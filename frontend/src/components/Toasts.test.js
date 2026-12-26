// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { nextTick } from 'vue'
import Toasts from './Toasts.vue'
import { useUI } from '../stores/ui'

describe('Toasts', () => {
  let ui
  let w
  beforeEach(() => {
    vi.useFakeTimers()
    setActivePinia(createPinia())
    ui = useUI()
    w = mount(Toasts)
  })
  afterEach(() => {
    // The pause flag is module-level in the store; leave it released.
    ui.resumeToasts()
    ui.toasts.slice().forEach((t) => ui.dismiss(t.id))
    w.unmount()
    vi.useRealTimers()
  })

  it('errors persist past 10s; success dismisses after 3.2s', async () => {
    ui.toast('Saved', 'success')
    ui.error('Broke')
    await nextTick()
    vi.advanceTimersByTime(3100)
    expect(ui.toasts.map((t) => t.message)).toEqual(['Saved', 'Broke'])
    vi.advanceTimersByTime(200)
    await nextTick()
    expect(ui.toasts.map((t) => t.message)).toEqual(['Broke'])
    vi.advanceTimersByTime(10000)
    await nextTick()
    expect(ui.toasts.map((t) => t.message)).toEqual(['Broke'])
  })

  it('hover pauses the auto-dismiss timer and mouseleave resumes it', async () => {
    ui.toast('Saved', 'success')
    await nextTick()
    await w.find('.toast-wrap').trigger('mouseenter')
    vi.advanceTimersByTime(20000)
    expect(ui.toasts).toHaveLength(1)
    await w.find('.toast-wrap').trigger('mouseleave')
    vi.advanceTimersByTime(3300)
    await nextTick()
    expect(ui.toasts).toHaveLength(0)
  })

  it('clearErrorToasts removes only errors', async () => {
    ui.toast('Saved', 'success')
    ui.error('Broke')
    ui.clearErrorToasts()
    await nextTick()
    expect(ui.toasts.map((t) => t.message)).toEqual(['Saved'])
  })

  it('the same message again replaces the toast, and does not stack', async () => {
    ui.error('Broke')
    const first = ui.toasts[0].id
    ui.error('Broke')
    ui.toast('Broke', 'info')
    expect(ui.toasts.map((t) => t.type)).toEqual(['error', 'info'])
    expect(ui.toasts[0].id).not.toBe(first) // a new toast: it is announced again
  })

  it('the error of an action goes when the same action works, and no other error goes', async () => {
    ui.writeFailed('PUT /items/1', 'Too large.')
    ui.error('Too large.')
    ui.writeFailed('POST /qr-tags', 'Taken.')
    ui.error('HomeHoard created the record, but cannot link the code: Taken.')
    ui.writeDone('POST /qr-tags')
    ui.writeDone('POST /items')
    expect(ui.toasts).toHaveLength(2)
    ui.writeDone('PUT /items/1')
    expect(ui.toasts.map((t) => t.message)).toEqual(['HomeHoard created the record, but cannot link the code: Taken.'])
  })

  it('all but the newest two errors go behind a count', async () => {
    ui.error('One')
    ui.error('Two')
    await nextTick()
    expect(w.find('.more-errors').exists()).toBe(false)
    ui.error('Three')
    await nextTick()
    const older = () => w.findAll('.toast.older').map((t) => t.find('span').text())
    expect(older()).toEqual(['One'])
    expect(w.get('.more-errors').text()).toBe('Show 1 more error')
    await w.get('.more-errors').trigger('click')
    expect(older()).toEqual([])
  })

  it('two toasts with an action stay apart: each Undo is its own', () => {
    ui.toast('Deleted', 'success', { action: { label: 'Undo', run: () => {} } })
    ui.toast('Deleted', 'success', { action: { label: 'Undo', run: () => {} } })
    expect(ui.toasts).toHaveLength(2)
  })

  it('the dismiss button removes its own toast', async () => {
    ui.error('One')
    ui.error('Two')
    await nextTick()
    await w.findAll('.toast-close')[0].trigger('click')
    expect(ui.toasts.map((t) => t.message)).toEqual(['Two'])
  })

  it('renders errors in role=alert and notices in role=status', async () => {
    ui.error('Broke')
    ui.toast('Saved', 'success')
    await nextTick()
    expect(w.find('[role="alert"]').text()).toContain('Broke')
    expect(w.find('[role="alert"]').text()).not.toContain('Saved')
    expect(w.find('[role="status"]').text()).toContain('Saved')
    expect(w.find('[role="status"]').text()).not.toContain('Broke')
  })
})
