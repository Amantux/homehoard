// @vitest-environment happy-dom
import { describe, it, expect, vi } from 'vitest'
import { mount, flushPromises, RouterLinkStub } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'

vi.mock('../api', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }))
const { api } = await import('../api')
const Tools = (await import('./Tools.vue')).default

async function open(isOwner) {
  setActivePinia(createPinia())
  api.get.mockImplementation(async (p) => {
    if (p === '/me') return { isOwner }
    if (p.startsWith('/jobs')) return { items: [] }
    throw Object.assign(new Error('no'), { status: 403 })
  })
  const w = mount(Tools, { global: { stubs: { RouterLink: RouterLinkStub } } })
  await flushPromises()
  return w.findAll('button').map((b) => b.text()).join('|')
}

describe('Tools', () => {
  it('shows the background tasks only to an owner, who alone can start them', async () => {
    expect(await open(true)).toMatch(/Describe items.*Auto-categorize items.*Propose groupings/)
    const member = await open(false)
    expect(member).not.toMatch(/Describe items|Auto-categorize|Propose groupings/)
    expect(member).toContain('Run') // what a member can use stays
  })
})
