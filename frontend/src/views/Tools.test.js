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

describe('a saved model that is being shut down', () => {
  const notice = { text: "OpenAI's shutdown date for gpt-4o-mini is 14 January 2027.", use: 'gpt-6-luna' }
  const area = { provider: '', model: 'gpt-4o-mini', baseUrl: '', apiKeySet: false }

  async function openSaved(modelNotice) {
    setActivePinia(createPinia())
    api.put.mockReset()
    api.get.mockImplementation(async (p) => {
      if (p === '/me') return { isOwner: true }
      if (p === '/settings/ai') {
        return { provider: 'openai', model: 'gpt-4o-mini', baseUrl: '', modelNotice,
          validProviders: ['openai', 'claude'] }
      }
      if (p === '/settings/ai/jobs') return { enrich: { ...area, modelNotice }, organize: { ...area, modelNotice: null } }
      if (p.startsWith('/jobs')) return { items: [] }
      throw Object.assign(new Error('no'), { status: 403 })
    })
    const w = mount(Tools, { attachTo: document.body, global: { stubs: { RouterLink: RouterLinkStub } } })
    await flushPromises()
    return w
  }

  it('offers the new model for chat and for the task, fills the box and does not save', async () => {
    const w = await openSaved(notice)
    const lines = w.findAll('.model-notice')
    expect(lines).toHaveLength(2)
    for (const line of lines) expect(line.text()).toContain('14 January 2027')

    await lines[0].find('button').trigger('click')
    await flushPromises()
    expect(w.find('input[list="ai-model-list"]').element.value).toBe('gpt-6-luna')
    expect(lines[0].text()).toBe('Now select Save to use gpt-6-luna.')
    expect(document.activeElement).toBe(lines[0].element)
    const task = w.find('input[aria-label$=" model"]')
    expect(task.element.value).toBe('gpt-4o-mini')      // each box has its own button
    await lines[1].find('button').trigger('click')
    expect(task.element.value).toBe('gpt-6-luna')
    expect(api.put).not.toHaveBeenCalled()
    w.unmount()
  })

  it('goes away while the box or the address differs from what is saved', async () => {
    const w = await openSaved(notice)
    const lines = () => w.findAll('.model-notice').length
    const [chat, url, task] = ['input[list="ai-model-list"]',
      'input[placeholder="http://localhost:1234/v1"]', 'input[aria-label$=" model"]'].map((s) => w.find(s))
    await chat.setValue('gpt-5.5')
    expect(lines()).toBe(1)
    await chat.setValue('gpt-4o-mini')
    await url.setValue('http://10.0.0.5:4000/v1')
    expect(lines()).toBe(1)
    await url.setValue('')
    expect(lines()).toBe(2)
    await task.setValue('')
    expect(lines()).toBe(1)
    w.unmount()
  })

  it('goes away with another provider, and is not there for a model that stays', async () => {
    const w = await openSaved(notice)
    const selects = w.findAll('select').filter((s) => s.element.value === 'openai' || s.attributes('aria-label')?.endsWith(' provider'))
    await selects[0].setValue('claude')
    expect(w.findAll('.model-notice')).toHaveLength(1)
    await selects[1].setValue('claude')
    expect(w.findAll('.model-notice')).toHaveLength(0)
    w.unmount()
    const quiet = await openSaved(null)
    expect(quiet.findAll('.model-notice')).toHaveLength(0)
    quiet.unmount()
  })
})
