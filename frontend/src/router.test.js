// @vitest-environment happy-dom
import { it, expect, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('./api', () => ({ api: { get: vi.fn(async () => ({ item: { id: 'u' } })) }, apiUrl: (p) => p, getToken: () => null, setToken: vi.fn() }))

it.each([['items', 'item'], ['bins', 'bin'], ['locations', 'location']])('/%s/new opens the Create sheet over the list', async (list, kind) => {
  setActivePinia(createPinia())
  const router = (await import('./router')).default
  const ui = (await import('./stores/ui')).useUI()
  await router.push(`/${list}/new`)
  expect(router.currentRoute.value.path).toBe(`/${list}`)
  expect(ui.createKind).toBe(kind)
  ui.closeCreate()
  await router.push(`/${list}/new`) // also from the list itself
  expect(ui.createKind).toBe(kind)
})
