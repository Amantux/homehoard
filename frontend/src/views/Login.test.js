// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

vi.mock('../api', () => ({
  api: { get: vi.fn(async () => ({})), post: vi.fn(async () => ({})) },
  setToken: vi.fn(),
}))

const { api } = await import('../api')
const { useAuth } = await import('../stores/auth')
const Login = (await import('./Login.vue')).default

describe('Login', () => {
  let wrapper
  let auth
  beforeEach(() => {
    setActivePinia(createPinia())
    auth = useAuth()
    auth.login = vi.fn(async () => {})
  })
  afterEach(() => wrapper?.unmount())

  async function mountAt(url) {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: { template: '<div/>' } },
        { path: '/login', component: Login },
        { path: '/items/:id', component: { template: '<div/>' } },
      ],
    })
    router.push(url)
    await router.isReady()
    wrapper = mount(Login, { global: { plugins: [router] } })
    return router
  }
  async function fillAndSubmit() {
    await wrapper.get('input[type="email"]').setValue('me@example.com')
    await wrapper.get('input[type="password"]').setValue('hunter22')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
  }

  it('explains a forgotten password without asking for an email or calling the server', async () => {
    await mountAt('/login')
    const toggle = wrapper.findAll('button').find((b) => b.text() === 'Forgot your password?')
    expect(toggle.attributes('aria-expanded')).toBe('false')
    await toggle.trigger('click')
    expect(toggle.attributes('aria-expanded')).toBe('true')
    const help = wrapper.get('#forgot-help').text()
    expect(help).toContain('ask an owner')
    expect(help).toContain('in the HomeHoard container, in the folder /app/backend')
    const commands = wrapper.findAll('#forgot-help .command').map((c) => c.text())
    expect(commands[0]).toBe('python3 -m app.reset_password EMAIL')
    expect(api.get).not.toHaveBeenCalled()
    expect(api.post).not.toHaveBeenCalled()
  })

  it('submit calls auth.login(email, password)', async () => {
    await mountAt('/login')
    await fillAndSubmit()
    expect(auth.login).toHaveBeenCalledWith('me@example.com', 'hunter22')
  })

  it('follows an in-app ?redirect=', async () => {
    const router = await mountAt('/login?redirect=/items/5')
    await fillAndSubmit()
    expect(router.currentRoute.value.fullPath).toBe('/items/5')
  })

  it('ignores an off-site ?redirect= and lands on /', async () => {
    const router = await mountAt('/login?redirect=https://evil.example')
    await fillAndSubmit()
    expect(router.currentRoute.value.fullPath).toBe('/')
  })

  it('shows a login rejection in the alert and keeps the email', async () => {
    const router = await mountAt('/login?redirect=/items/5')
    auth.login = vi.fn(async () => { throw new Error('Wrong email or password') })
    await fillAndSubmit()
    expect(wrapper.get('[role="alert"]').text()).toBe('Wrong email or password')
    expect(wrapper.get('input[type="email"]').element.value).toBe('me@example.com')
    expect(router.currentRoute.value.path).toBe('/login')
  })

  it('a wrong password is cleared and has the focus; another error keeps it', async () => {
    await mountAt('/login')
    document.body.append(wrapper.element)
    const password = () => wrapper.get('input[type="password"]').element
    auth.login = vi.fn(async () => { throw new Error('Cannot reach HomeHoard.') })
    await fillAndSubmit()
    expect(password().value).toBe('hunter22')
    auth.login = vi.fn(async () => { throw Object.assign(new Error('The email or password is not correct.'), { status: 401 }) })
    await fillAndSubmit()
    expect(password().value).toBe('')
    expect(document.activeElement).toBe(password())
    expect(wrapper.get('input[type="email"]').element.value).toBe('me@example.com')
    expect(wrapper.find('.field-error').exists()).toBe(false)
  })

  it('registers with an invitation code as the token, and without one omits it', async () => {
    auth.register = vi.fn(async () => {})
    await mountAt('/login')
    await wrapper.findAll('a').find((a) => a.text().includes('Register')).trigger('click')
    await wrapper.get('input[autocomplete="name"]').setValue('Sam')
    await wrapper.get('input[autocomplete="off"]').setValue('  CODE-123 ')
    await fillAndSubmit()
    expect(auth.register).toHaveBeenCalledWith({ email: 'me@example.com', password: 'hunter22',
      name: 'Sam', token: 'CODE-123' })
    await wrapper.get('input[autocomplete="off"]').setValue('')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(auth.register).toHaveBeenLastCalledWith({ email: 'me@example.com', password: 'hunter22', name: 'Sam' })
  })

  async function openRegister() {
    await wrapper.findAll('a').find((a) => a.text().includes('Register')).trigger('click')
    await flushPromises()
  }

  it('asks for the setup code only when the server says the first account is unclaimed', async () => {
    auth.register = vi.fn(async () => {})
    api.get.mockResolvedValueOnce({ setupCodeRequired: true })
    await mountAt('/login')
    await openRegister()
    expect(api.get).toHaveBeenCalledWith('/users/register/status')
    expect(wrapper.text()).toContain('docker compose logs homehoard')
    expect(wrapper.text()).toContain('.setup_code')
    expect(wrapper.text()).not.toContain('Invitation code')
    await wrapper.get('input[autocomplete="name"]').setValue('Sam')
    await wrapper.get('input[autocomplete="one-time-code"]').setValue(' ABCD-EFGH ')
    await fillAndSubmit()
    expect(auth.register).toHaveBeenCalledWith({ email: 'me@example.com', password: 'hunter22',
      name: 'Sam', setupCode: 'ABCD-EFGH' })
  })

  it('empty fields are named, and nothing is sent', async () => {
    await mountAt('/login')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(auth.login).not.toHaveBeenCalled()
    expect(wrapper.findAll('.field-error').map((e) => e.text())).toEqual(['Enter your email.', 'Enter your password.'])
  })

  it('registration shows the password rule first, and reports it with a missing setup code', async () => {
    auth.register = vi.fn(async () => {})
    api.get.mockResolvedValueOnce({ setupCodeRequired: true, minPasswordLength: 10 })
    await mountAt('/login')
    await openRegister()
    expect(wrapper.text()).toContain('Use at least 10 characters.')
    await wrapper.get('input[autocomplete="name"]').setValue('Sam')
    await fillAndSubmit() // 8 characters
    expect(auth.register).not.toHaveBeenCalled()
    expect(wrapper.findAll('.field-error').map((e) => e.text())).toEqual(
      ['The password must have at least 10 characters.', 'Enter the setup code.'])
  })

  it('shows no setup code field otherwise', async () => {
    api.get.mockResolvedValueOnce({ setupCodeRequired: false })
    await mountAt('/login')
    await openRegister()
    expect(wrapper.find('input[autocomplete="one-time-code"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('Invitation code')
  })

  it('shows the field if the server asks for the code after all', async () => {
    api.get.mockRejectedValueOnce(new Error('offline'))
    const err = new Error('the setup code is missing or wrong')
    err.fields = { setupCode: 'Enter the setup code from the container log' }
    auth.register = vi.fn(async () => { throw err })
    await mountAt('/login')
    await openRegister()
    await wrapper.get('input[autocomplete="name"]').setValue('Sam')
    await fillAndSubmit()
    expect(wrapper.find('input[autocomplete="one-time-code"]').exists()).toBe(true)
  })

  it('after a registration that cannot sign in, switches to sign-in with the message', async () => {
    const err = new Error('If you have registered with this email before, sign in with that password instead.')
    err.signInInstead = true
    auth.register = vi.fn(async () => { throw err })
    await mountAt('/login')
    await openRegister()
    await wrapper.get('input[autocomplete="name"]').setValue('Sam')
    await fillAndSubmit()
    expect(wrapper.get('[role="alert"]').text()).toContain('sign in with that password')
    expect(wrapper.get('button[type="submit"]').text()).toBe('Sign in')
    expect(wrapper.get('input[type="email"]').element.value).toBe('me@example.com')
    expect(wrapper.get('input[type="password"]').element.value).toBe('')
  })
})
