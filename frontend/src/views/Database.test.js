// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('../api', () => ({
  api: { get: vi.fn(), upload: vi.fn(), post: vi.fn() }, apiUrl: (p) => '/api/v1' + p, getToken: () => 'tok',
}))
const { api } = await import('../api')
const { useUI } = await import('../stores/ui')
const Database = (await import('./Database.vue')).default

const PREVIEW = {
  columns: [{ header: 'Qty', meaning: 'Quantity' }, { header: 'HB.name', meaning: 'Name' }],
  unknownColumns: ['Shoe size'], importable: 2,
  skippedCount: 25, skipped: [{ row: 3, reason: 'This row has no item name.' }],
  warningCount: 0, warnings: [],
}

describe('Database CSV import', () => {
  let w
  beforeEach(async () => {
    vi.resetAllMocks()
    setActivePinia(createPinia())
    api.get.mockImplementation(async (p) => (p === '/status' ? { dbBackend: 'sqlite' } : { backend: 'sqlite' }))
    w = mount(Database, { attachTo: document.body })
    await flushPromises()
  })
  afterEach(() => { w.unmount(); vi.unstubAllGlobals() })

  async function choose() {
    const input = w.find('input[type=file]')
    Object.defineProperty(input.element, 'files', { value: [new File(['x'], 'my.csv')], configurable: true })
    await input.trigger('change')
    await flushPromises()
  }

  it('shows what the file means and imports only after the user agrees', async () => {
    api.upload.mockResolvedValueOnce(PREVIEW)
    await choose()
    expect(api.upload.mock.calls.map((c) => c[0])).toEqual(['/items/import/preview'])
    const text = w.find('.csv-panel').text()
    expect(text).toContain('Qty')
    expect(text).toContain('Quantity')
    expect(text).toContain('1 HomeHoard or Homebox column.')
    expect(text).toContain('Shoe size')
    expect(text).toContain('skip 25 rows')
    expect(text).toContain('24 more')
    expect(document.activeElement).toBe(w.find('.csv-panel').element)

    const toast = vi.spyOn(useUI(), 'toast')
    api.upload.mockResolvedValueOnce({ ...PREVIEW, imported: 2 })
    await w.findAll('button').find((b) => b.text() === 'Import 2 items').trigger('click')
    await flushPromises()
    expect(api.upload).toHaveBeenLastCalledWith('/items/import', expect.any(FormData))
    expect(toast).toHaveBeenCalledWith('Imported 2 items. Skipped 25 rows')
    expect(w.find('.csv-panel').exists()).toBe(false)
  })

  it('keeps the reason on the page when the file cannot be used', async () => {
    api.upload.mockRejectedValue(new Error('Nothing was imported. The file has no column for the item name.'))
    await choose()
    expect(w.find('.csv-panel [role="alert"]').text()).toContain('no column for the item name')
    expect(w.findAll('button').some((b) => b.text().startsWith('Import 2'))).toBe(false)
  })

  it('keeps server settings closed and names no environment variable outside them', () => {
    const advanced = w.find('details.advanced')
    expect(advanced.element.open).toBe(false)
    expect(advanced.text()).toContain('HBOX_DATABASE_URL')
    expect(w.text().replace(advanced.text(), '')).not.toMatch(/DATABASE_URL|HB\.|Edibl/)
  })

  it('links to the restore document', () => {
    const links = w.findAll('a').map((a) => a.attributes('href'))
    expect(links).toContain('https://github.com/Amantux/homehoard/blob/main/docs/disaster-recovery.md')
  })
})
