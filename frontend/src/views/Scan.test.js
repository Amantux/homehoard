// @vitest-environment happy-dom
import { it, expect, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

vi.mock('../api', () => ({ api: { get: vi.fn(), post: vi.fn(async () => ({})) }, apiUrl: (p) => p }))
const { api } = await import('../api')
const Scan = (await import('./Scan.vue')).default

it('a scan to check out asks for the details first, and records nothing before that', async () => {
  setActivePinia(createPinia())
  api.get.mockResolvedValue({ status: 'registered', kind: 'item', targetId: 'i1', target: { id: 'i1', name: 'Drill', checkedOut: false } })
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/t/:token', component: Scan }, { path: '/:rest(.*)*', component: { template: '<i/>' } }] })
  await router.push('/t/123?action=checkout')
  const w = mount(Scan, { global: { plugins: [router] }, attachTo: document.body })
  await flushPromises()
  await w.findAll('button').find((b) => b.text().includes('Check out')).trigger('click')
  await flushPromises()
  expect(api.post).not.toHaveBeenCalled()
  await w.find('[role="dialog"] input').setValue('Mia')
  await w.find('[role="dialog"] form').trigger('submit')
  await vi.waitFor(() => expect(router.currentRoute.value.path).toBe('/items/i1'))
  expect(api.post).toHaveBeenCalledExactlyOnceWith('/items/i1/checkout', { person: 'Mia', due: null, notes: '' })
  w.unmount()
})
