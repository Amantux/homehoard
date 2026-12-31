// @vitest-environment happy-dom
import { it, expect, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

vi.mock('../api', () => ({
  api: { get: vi.fn(async () => [
    { id: 'k', name: 'Kids', description: '', itemCount: 1 },
    { id: 't', name: 'Tools', description: '', itemCount: 12 },
  ]), post: vi.fn() },
}))
const { api } = await import('../api')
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

it('says in the form why a label was not saved, and keeps the form', async () => {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:rest(.*)*', component: { render: () => null } }] })
  const wrapper = mount(Labels, { global: { plugins: [createPinia(), router] } })
  await flushPromises()
  await wrapper.findAll('button').find((b) => b.text().includes('New label')).trigger('click')
  const save = () => wrapper.findAll('.modal button').find((b) => b.text() === 'Save').trigger('click')
  await save()
  expect(wrapper.get('.modal .field-error').text()).toBe('Enter a name for the label.')
  await wrapper.get('.modal input').setValue('Kids')
  api.post.mockRejectedValueOnce(new Error('A label with this name exists.'))
  await save()
  await flushPromises()
  expect(wrapper.get('.modal .field-error').text()).toBe('A label with this name exists.')
  expect(wrapper.get('.modal input').element.value).toBe('Kids')
})
