// @vitest-environment happy-dom
// A key goes only to the server it was entered for, and the page says so before Save.
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { mount, flushPromises, RouterLinkStub } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'

vi.mock('../api', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }))
const { api } = await import('../api')
const Tools = (await import('./Tools.vue')).default

const OPENAI = 'https://api.openai.com', GATEWAY = 'http://box-a:4000'
const conn = (server, keyServers, defaultServer = server) => ({ server, keyServers, defaultServer,
  baseUrl: server === defaultServer ? '' : server, model: 'saved-m' })
const area = (a) => ({ provider: '', model: '', baseUrl: '', apiKeySet: false, keyServers: [], modelNotice: null, ...a })
let saved, w
async function open(enrich = {}) {
  api.get.mockImplementation(async (p) => {
    if (p === '/settings/ai') return structuredClone(saved)
    if (p === '/settings/ai/jobs') return { enrich: area(enrich), organize: area() }
    if (p.startsWith('/jobs')) return { items: [] }
    return {}
  })
  w = mount(Tools, { global: { stubs: { RouterLink: RouterLinkStub } } })
  await flushPromises()
}
beforeEach(() => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  api.post.mockResolvedValue({ models: ['m'] })
  api.put.mockImplementation(async (p) => (p === '/settings/ai' ? structuredClone(saved) : { enrich: area(), organize: area() }))
  saved = { provider: 'openai', baseUrl: '', model: 'm', apiKeySet: true, modelNotice: null,
    validProviders: ['ollama', 'openai', 'claude'],
    connections: {
      openai: conn(OPENAI, [OPENAI]),
      ollama: conn('http://box-b:11434', [], 'http://localhost:11434'),
      claude: conn('https://api.anthropic.com', ['https://api.anthropic.com']),
    } }
})
afterEach(() => w.unmount())
const notes = () => w.findAll('.key-note').map((n) => n.text())
const url = () => w.find('input[placeholder="http://localhost:1234/v1"]')
const click = async (text) => {
  await w.findAll('button').find((b) => b.text() === text).trigger('click')
  await flushPromises()
}

test('another address says the saved key is not sent there', async () => {
  await open()
  expect(notes()).toEqual([])
  await url().setValue(GATEWAY + '/v1')
  expect(notes()).toEqual([`The API key is for ${OPENAI}. HomeHoard does not send it to ${GATEWAY}. If this server needs a key, enter it here. It replaces a saved key.`])
  const typed = w.find('input[placeholder="provider API key"]')
  await typed.setValue('typed')
  expect(notes()).toEqual([])
  await typed.setValue('')
  for (const same of ['https://API.openai.com:443/v1', 'localhost:11434', 'half typed']) {
    await url().setValue(same)
    expect(notes()).toEqual([])
  }
})

test('an emptied address is the default server: in the note, the model list and Save', async () => {
  saved.baseUrl = GATEWAY
  saved.connections.openai = conn(GATEWAY, [GATEWAY], OPENAI)
  await open()
  await url().setValue('')
  expect(notes()[0]).toContain(`does not send it to ${OPENAI}.`)
  await click('List models')
  expect(api.post).toHaveBeenLastCalledWith('/settings/ai/models', expect.objectContaining({ baseUrl: '' }))
  await click('Save')
  expect(api.put).toHaveBeenLastCalledWith('/settings/ai', { provider: 'openai', baseUrl: '' })
})

test('another provider shows its saved address, and a typed key goes only with the one shown', async () => {
  await open()
  await w.findAll('select')[0].setValue('ollama')
  const box = () => w.findAll('input').find((i) => i.element.value === 'http://box-b:11434')
  expect(box()).toBeTruthy()
  await w.find('input[placeholder="optional for a local server"]').setValue('typed')
  await click('List models')
  expect(api.post).toHaveBeenLastCalledWith('/settings/ai/models',
    { provider: 'ollama', baseUrl: 'http://box-b:11434', apiKey: 'typed' })
  await box().setValue('')
  await click('List models')
  expect(api.post.mock.lastCall[1].baseUrl).toBe('')
  await click('Save')
  expect(api.put).toHaveBeenLastCalledWith('/settings/ai',
    { provider: 'ollama', baseUrl: '', apiKey: 'typed' })
})

test('what the form fills in is not saved until it is changed', async () => {
  await open()
  await click('Save')
  expect(api.put).toHaveBeenLastCalledWith('/settings/ai', { provider: 'openai' })
  await w.findAll('select')[0].setValue('ollama')
  await click('Save')
  expect(api.put).toHaveBeenLastCalledWith('/settings/ai', { provider: 'ollama' })
})

test('a Claude task has no address box, as Claude has no address of its own', async () => {
  await open({ provider: 'claude' })
  expect(w.find('input[aria-label="AI descriptions server URL"]').exists()).toBe(false)
  expect(w.find('input[aria-label="AI descriptions API key"]').exists()).toBe(true)
})

test('a task says where a blank address leads', async () => {
  await open({ provider: 'ollama' })
  expect(w.find('input[aria-label="AI descriptions server URL"]').attributes('placeholder'))
    .toBe('server URL (blank = http://box-b:11434)')
})

test('a pasted code with a key and no address does not keep the address in use here', async () => {
  await open()
  for (const [code, sent] of [[{ apiKey: 'k' }, { baseUrl: 'https://api.openai.com/v1', apiKey: 'k' }], [{}, {}]]) {
    await w.find('input[placeholder^="AICFG1"]').setValue('AICFG2:' + btoa(JSON.stringify({ provider: 'openai', baseUrl: '', ...code })))
    api.put.mockClear()
    await click('Apply')
    expect(api.put.mock.calls[0]).toEqual(['/settings/ai', { provider: 'openai', ...sent }])
  }
})

test('a key typed for a task after Clear is saved', async () => {
  await open({ provider: 'openai', apiKeySet: true, keyServers: [GATEWAY] })
  await click('Clear')
  await w.find('input[aria-label="AI descriptions API key"]').setValue('new')
  await w.findAll('button').filter((b) => b.text() === 'Save').at(-1).trigger('click')
  await flushPromises()
  expect(api.put.mock.lastCall[1].enrich).toEqual({ provider: 'openai', model: '', baseUrl: '', apiKey: 'new' })
})

test.each([
  ['chat\'s key at its own address', { provider: 'openai', baseUrl: 'http://box-c/v1' }, 'http://box-c'],
  ['its own key after a move', { provider: 'ollama', apiKeySet: true, keyServers: ['http://box-c'] }, 'http://box-b:11434'],
  ['its own key where it belongs', { provider: 'openai', baseUrl: 'http://box-c/v1', apiKeySet: true, keyServers: ['http://box-c'] }, null],
  ['a server without any key', { provider: 'ollama', baseUrl: 'http://box-c' }, null],
  ['the same as chat, with a key left over', { apiKeySet: true, keyServers: ['http://box-c'] }, null],
  ['Claude, with an address left over', { provider: 'claude', baseUrl: 'http://box-c' }, null],
])('a task: %s', async (_, enrich, to) => {
  await open(enrich)
  expect(notes()).toHaveLength(to ? 1 : 0)
  if (to) expect(notes()[0]).toContain(`does not send it to ${to}.`)
})
