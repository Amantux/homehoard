// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

// Mock the api module before importing the component so no real requests fire.
vi.mock('../api', () => {
  class ApiError extends Error {
    constructor({ status, message, fields = {}, requestId = null }) {
      super(message)
      this.name = 'ApiError'
      this.status = status
      this.fields = fields
      this.requestId = requestId
    }
  }
  return {
    ApiError,
    api: {
      get: vi.fn(async () => []),
      post: vi.fn(async () => ({})),
    },
  }
})

const { api } = await import('../api')
const NotifierSettings = (await import('./NotifierSettings.vue')).default

const hoursAgo = (h) => new Date(Date.now() - h * 3600 * 1000).toISOString()
const notifier = (over = {}) => ({
  id: 'n1',
  name: 'Phone',
  url: 'https://ntfy.sh/example',
  isActive: true,
  lastSentAt: hoursAgo(2),
  lastOk: true,
  lastError: null,
  consecutiveFailures: 0,
  ...over,
})

async function mountIt(list = [notifier()]) {
  api.get.mockResolvedValue(list)
  const wrapper = mount(NotifierSettings, { attachTo: document.body })
  await flushPromises() // onMounted -> load()
  return wrapper
}

describe('NotifierSettings', () => {
  let wrapper
  beforeEach(() => {
    api.get.mockClear()
    api.post.mockClear()
    api.post.mockResolvedValue({})
  })
  afterEach(() => wrapper?.unmount())

  it('loads notifiers from GET /notifiers', async () => {
    wrapper = await mountIt()
    expect(api.get).toHaveBeenCalledWith('/notifiers')
    expect(wrapper.text()).toContain('Phone')
  })

  it('shows the delivered date when lastOk', async () => {
    wrapper = await mountIt([notifier({ lastOk: true, lastSentAt: hoursAgo(2) })])
    const row = wrapper.get('.notifier-row').text()
    expect(row).toContain('Last digest: delivered')
    expect(row).not.toContain('never sent')
    // A healthy, recent row must not carry the flag.
    expect(row).not.toContain('Needs attention')
  })

  it('shows the failure and its reason when lastOk is false', async () => {
    wrapper = await mountIt([notifier({
      lastOk: false, lastSentAt: hoursAgo(2), lastError: 'ConnectionError (ntfy)',
    })])
    const row = wrapper.get('.notifier-row').text()
    expect(row).toContain('Last digest: failed')
    expect(row).toContain('ConnectionError (ntfy)')
  })

  it('never shows a never-sent notifier as delivered', async () => {
    wrapper = await mountIt([notifier({
      lastSentAt: null, lastOk: null, lastError: null, consecutiveFailures: 0,
    })])
    const row = wrapper.get('.notifier-row').text()
    expect(row).toContain('never sent - no delivery recorded')
    expect(row).not.toContain('delivered')
  })

  it('flags a row at two consecutive failures, with icon and text', async () => {
    wrapper = await mountIt([notifier({ consecutiveFailures: 2 })])
    const row = wrapper.get('.notifier-row').text()
    expect(row).toContain('⚠️')
    expect(row).toContain('Needs attention')
    expect(row).toContain('2 consecutive failures')
  })

  it('does not flag a single failure', async () => {
    wrapper = await mountIt([notifier({ consecutiveFailures: 1 })])
    expect(wrapper.get('.notifier-row').text()).not.toContain('Needs attention')
  })

  it('flags a delivery older than the 26-hour window', async () => {
    wrapper = await mountIt([notifier({ lastSentAt: hoursAgo(30), lastOk: true })])
    const row = wrapper.get('.notifier-row').text()
    expect(row).toContain('⚠️')
    expect(row).toContain('no delivery in the last 26 hours')
  })

  it('does not flag a delivery inside the 26-hour window', async () => {
    wrapper = await mountIt([notifier({ lastSentAt: hoursAgo(25), lastOk: true })])
    expect(wrapper.get('.notifier-row').text()).not.toContain('Needs attention')
  })

  it('says so when no notifiers are configured', async () => {
    wrapper = await mountIt([])
    expect(wrapper.text()).toContain('No notifiers configured')
  })

  it('shows a retryable error state when the list fails to load', async () => {
    api.get.mockRejectedValue(new Error('offline'))
    wrapper = mount(NotifierSettings, { attachTo: document.body })
    await flushPromises()
    expect(wrapper.text()).toContain('offline')
    // Retry re-runs the load.
    api.get.mockResolvedValue([notifier()])
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(api.get).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('Phone')
  })

  it('Send test posts the notifier URL and labels an undelivered validation honestly', async () => {
    api.post.mockResolvedValue({ delivered: false, validated: true })
    wrapper = await mountIt([notifier()])
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/notifiers/test', { url: 'https://ntfy.sh/example' })
    expect(wrapper.get('[role="status"]').text()).toBe('URL valid, delivery untested')
  })

  it('labels a delivered test result', async () => {
    api.post.mockResolvedValue({ delivered: true, validated: true })
    wrapper = await mountIt([notifier()])
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="status"]').text()).toBe('delivered')
  })

  it('does not call an undelivered send "untested" when the send failed with a reason', async () => {
    api.post.mockResolvedValue({ delivered: false, validated: true, error: 'ConnectionError (ntfy)' })
    wrapper = await mountIt([notifier()])
    await wrapper.get('button').trigger('click')
    await flushPromises()
    const out = wrapper.get('[role="status"]').text()
    expect(out).toContain('delivery failed')
    expect(out).toContain('ConnectionError (ntfy)')
    expect(out).not.toContain('untested')
  })

  it('surfaces an API rejection from Send test', async () => {
    api.post.mockRejectedValue(new Error('notifier URL is not allowed'))
    wrapper = await mountIt([notifier()])
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="status"]').text()).toBe('notifier URL is not allowed')
  })
})