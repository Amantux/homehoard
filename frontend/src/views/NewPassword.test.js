// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'

let token = null
vi.mock('../api', () => ({
  api: { get: vi.fn(), post: vi.fn(async () => ({ token: 'Bearer temp' })), put: vi.fn() },
  getToken: () => token,
  setToken: vi.fn((t) => { token = t }),
  apiUrl: (p) => p,
}))

const { api, setToken } = await import('../api')
const { useAuth } = await import('../stores/auth')
const router = (await import('../router')).default
const NewPassword = (await import('./NewPassword.vue')).default

let wrapper, auth, mustChange
beforeEach(() => {
  vi.clearAllMocks()
  setActivePinia(createPinia())
  auth = useAuth()
  auth.ready = true
  mustChange = true
  api.get.mockImplementation(async (url) => (url === '/me' ? { ha: false }
    : { item: { id: 'u', email: 'm@m.com', mustChangePassword: mustChange } }))
})
afterEach(() => wrapper?.unmount())

async function mountPage() {
  wrapper = mount(NewPassword, { global: { plugins: [router] }, attachTo: document.body })
  await flushPromises()
}
async function fill(...values) {
  const inputs = wrapper.findAll('input[type="password"]')
  expect(inputs).toHaveLength(values.length)
  for (const [i, v] of values.entries()) await inputs[i].setValue(v)
  await wrapper.get('form').trigger('submit')
  await flushPromises()
}

describe('a sign-in with a temporary password', () => {
  it('leads to the new password page from anywhere, and back after it', async () => {
    await auth.login('m@m.com', 'TEMP')
    await router.push('/labels')
    expect(router.currentRoute.value.path).toBe('/new-password')
    expect(router.currentRoute.value.query.redirect).toBe('/labels')

    await mountPage()
    api.put.mockResolvedValueOnce({ token: 'Bearer fresh' })
    await fill('brand-new', 'brand-new')

    expect(api.put).toHaveBeenCalledWith('/users/change-password', { current: 'TEMP', new: 'brand-new' })
    expect(setToken).toHaveBeenLastCalledWith('Bearer fresh')
    expect(auth.mustChangePassword).toBe(false)
    expect(auth.temporaryPassword).toBe('')
    await vi.waitFor(() => expect(router.currentRoute.value.path).toBe('/labels'))
    await router.push('/new-password')
    expect(router.currentRoute.value.path).toBe('/')
  })

  it('asks for the temporary password after a page reload', async () => {
    await auth.bootstrap()
    await mountPage()
    api.put.mockRejectedValueOnce(Object.assign(new Error('no'), { status: 400 }))
    await fill('WRONG', 'brand-new', 'brand-new')
    expect(api.put.mock.calls[0][1].current).toBe('WRONG')
    expect(wrapper.text()).toContain('temporary password is not correct')
  })

  it('does not send two different passwords, and shows a refused one', async () => {
    await auth.login('m@m.com', 'TEMP')
    await mountPage()
    await fill('one', 'two')
    expect(api.put).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('not the same')
    api.put.mockRejectedValueOnce(Object.assign(new Error('The password must have at least 8 characters.'), { status: 422 }))
    await fill('one', 'one')
    expect(wrapper.text()).toContain('at least 8 characters')
  })

  it('is not asked of anyone else, and the password is not kept', async () => {
    mustChange = false
    await auth.login('m@m.com', 'mine')
    expect(auth.temporaryPassword).toBe('')
    await router.push('/labels')
    expect(router.currentRoute.value.path).toBe('/labels')
  })
})
