// @vitest-environment happy-dom
import { it, expect, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

vi.mock('../api', () => ({
  api: { get: vi.fn(async () => [
    { id: 'k', name: 'Kids', description: '', itemCount: 1 },
    { id: 't', name: 'Tools', description: '', itemCount: 12 },
  ]) },
}))
const Labels = (await import('./Labels.vue')).default

it('shows how many items a label has and links to them', async () => {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/:rest(.*)*', component: { render: () => null } }],
  })
  const wrapper = mount(Labels, { global: { plugins: [createPinia(), router] } })
  await flushPromises()
  const links = wrapper.findAll('a.label-link')
  expect(links.map((l) => l.attributes('href'))).toEqual(['/items?label=k', '/items?label=t'])
  expect(links[0].text()).toMatch(/Kids\s*1 item →/)
  expect(links[1].text()).toContain('12 items')
})
