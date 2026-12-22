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
