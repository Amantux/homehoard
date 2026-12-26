// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

vi.mock('../api', () => ({ api: { get: vi.fn() } }))
const { api } = await import('../api')
const McpStatusCard = (await import('./McpStatusCard.vue')).default

const base = { enabled: true, running: true, keyRequired: false, exposeExternal: false, refusal: null }

async function mountWith(payload) {
  if (payload instanceof Error) api.get.mockRejectedValue(payload)
  else api.get.mockResolvedValue(payload)
  const w = mount(McpStatusCard)
  await flushPromises()
  return w
}

describe('McpStatusCard', () => {
  beforeEach(() => api.get.mockReset())

  it('asks the owner-only status endpoint', async () => {
    await mountWith(base)
    expect(api.get).toHaveBeenCalledWith('/mcp/status')
  })

  it('shows the cause and the exact fix when MCP is enabled but down', async () => {
    const w = await mountWith({
      ...base, running: false,
      refusal: { code: 'port_published', message: 'Port 7766 is published.',
                 fix: 'Turn on mcp_expose_external and create an MCP API key.' },
    })
    const card = w.get('[data-testid="mcp-down"]')
    expect(card.attributes('role')).toBe('alert')
    expect(card.text()).toContain('Port 7766 is published.')
    expect(card.text()).toContain('Turn on mcp_expose_external and create an MCP API key.')
    expect(w.find('[data-testid="mcp-ok"]').exists()).toBe(false)
  })

  it('still warns, without inventing a cause, when none was recorded', async () => {
    const w = await mountWith({ ...base, running: false })
    expect(w.get('[data-testid="mcp-down"]').text()).toContain('HomeHoard has no record of the cause')
  })

  it('gives the restart steps for the way HomeHoard runs', async () => {
    let w = await mountWith({ ...base, running: false, addon: true })
    expect(w.text()).toContain('Check the add-on log, then restart the add-on.')
    w = await mountWith({ ...base, running: false, addon: false })
    expect(w.text()).not.toContain('add-on')
    expect(w.text()).toContain('Check the server log, then restart the container or mcp_server.py.')
  })

  it('is quiet when running, and says whether keys are required', async () => {
    let w = await mountWith(base)
    expect(w.find('[data-testid="mcp-down"]').exists()).toBe(false)
    expect(w.get('[data-testid="mcp-ok"]').text()).toContain('do not need a key')
    w = await mountWith({ ...base, keyRequired: true })
    expect(w.get('[data-testid="mcp-ok"]').text()).toContain('needs an MCP API key')
  })

  it('shows no warning when MCP is turned off', async () => {
    const w = await mountWith({ ...base, enabled: false, running: false })
    expect(w.find('[data-testid="mcp-down"]').exists()).toBe(false)
    expect(w.get('[data-testid="mcp-off"]').exists()).toBe(true)
  })

  it('shows a retryable error rather than a false all-clear when the check fails', async () => {
    const w = await mountWith(new Error('boom'))
    expect(w.text()).toContain('boom')
    expect(w.find('[data-testid="mcp-ok"]').exists()).toBe(false)
    api.get.mockResolvedValue(base)
    await w.get('button').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="mcp-ok"]').exists()).toBe(true)
  })
})
