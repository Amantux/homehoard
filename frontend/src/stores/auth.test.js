// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

let tokenAtPost

vi.mock('../api', () => {
  let token = 'Bearer abc'
  return {
    api: {
      get: vi.fn(),
      post: vi.fn(async () => { tokenAtPost = token }),
    },
    getToken: () => token,
    setToken: (t) => { token = t },
  }
})

const { api, setToken, getToken } = await import('../api')
const { useAuth } = await import('./auth')

describe('auth.logout', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    setToken('Bearer abc')
  })

  it('tells the server, with the token, so it can close the vault unlocks', () => {
    useAuth().logout()
    expect(api.post).toHaveBeenCalledWith('/users/logout', {})
    expect(tokenAtPost).toBe('Bearer abc')
    expect(getToken()).toBe(null)
  })

  it('signs out even if the server cannot be told', async () => {
    api.post.mockRejectedValueOnce(new Error('offline'))
    const auth = useAuth()
    auth.user = { id: 'u' }
    auth.logout()
    await Promise.resolve()
    expect(auth.user).toBe(null)
    expect(getToken()).toBe(null)
  })
})

describe('auth.register', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
  })

  it('explains a sign-in that fails after "registered" without saying the account exists', async () => {
    const auth = useAuth()
    const wrong = Object.assign(new Error('invalid credentials'), { status: 401 })
    auth.login = vi.fn(async () => { throw wrong })
    const err = await auth.register({ email: 'a@b.c', password: 'pw', name: 'A' }).catch((e) => e)
    expect(api.post).toHaveBeenCalledWith('/users/register', { email: 'a@b.c', password: 'pw', name: 'A' })
    expect(err.signInInstead).toBe(true)
    expect(err.message).not.toMatch(/invalid credentials|wrong password|already (registered|exists)/i)
    expect(err.message).toMatch(/sign in/i)
  })

  it('passes any other failure through unchanged', async () => {
    const auth = useAuth()
    const down = Object.assign(new Error("Can't reach HomeHoard."), { status: 0 })
    auth.login = vi.fn(async () => { throw down })
    await expect(auth.register({ email: 'a@b.c', password: 'pw', name: 'A' })).rejects.toBe(down)
  })
})
