// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { RouterLinkStub } from '@vue/test-utils'

vi.mock('../api', () => ({
  api: { get: vi.fn(), upload: vi.fn(), post: vi.fn() }, apiUrl: (p) => '/api/v1' + p, getToken: () => 'tok',
}))
const { api } = await import('../api')
const { useUI } = await import('../stores/ui')
const { useAuth } = await import('../stores/auth')
const ingress = vi.hoisted(() => ({ on: false }))
vi.mock('../utils/bugReport', () => ({ isIngress: () => ingress.on }))
const Database = (await import('./Database.vue')).default

const PREVIEW = {
  columns: [{ header: 'Qty', meaning: 'Quantity' }, { header: 'HB.name', meaning: 'Name' }],
  unknownColumns: ['Shoe size'], importable: 2,
  skippedCount: 25, skipped: [{ row: 3, reason: 'This row has no item name.' }],
  warningCount: 0, warnings: [],
}

const open = () => mount(Database, { attachTo: document.body, global: { stubs: { RouterLink: RouterLinkStub } } })
const press = (w, text) => w.findAll('button').find((b) => b.text() === text).trigger('click')

describe('Database CSV import', () => {
  let w
  beforeEach(async () => {
    vi.resetAllMocks()
    setActivePinia(createPinia())
    api.get.mockImplementation(async (p) => (p === '/status' ? { dbBackend: 'sqlite' } : { backend: 'sqlite' }))
    w = open()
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

    const ids = Array.from({ length: 120 }, (_, n) => 'i' + n)
    api.upload.mockResolvedValueOnce({ ...PREVIEW, imported: 120, itemIds: ids, createdFrom: 'A', createdTo: 'B' })
    await press(w, 'Import 2 items')
    await flushPromises()
    expect(api.upload).toHaveBeenLastCalledWith('/items/import', expect.any(FormData))
    // The result stays: a link to exactly these items, and one step back.
    expect(w.find('.csv-panel').text()).toContain('Imported 120 items. Skipped 25 rows.')
    expect(document.activeElement).toBe(w.find('.csv-panel').element)
    expect(w.findComponent(RouterLinkStub).props('to')).toEqual({ path: '/items', query: { createdFrom: 'A', createdTo: 'B' } })

    api.post.mockResolvedValueOnce({ moved: 100 }).mockRejectedValueOnce(new Error('No connection.'))
    await press(w, 'Undo import')
    await flushPromises()
    expect(useUI().toasts.at(-1).message).toContain('Moved 100 of 120 items')
    api.post.mockResolvedValueOnce({ moved: 19 }) // again: only what is left
    await press(w, 'Undo import')
    await flushPromises()
    expect(api.post.mock.calls.map(([p, body]) => [p, body.itemIds.length])).toEqual([
      ['/items/import/undo', 100], ['/items/import/undo', 20], ['/items/import/undo', 20]])
    expect(w.find('.csv-panel').text()).toContain('Moved 119 items to the Trash.')
    expect(w.find('.csv-panel').text()).toContain('did not move them')
    expect(w.findComponent(RouterLinkStub).props('to')).toBe('/trash')
    await press(w, 'Close')
    expect(w.find('.csv-panel').exists()).toBe(false)
  })

  it('keeps the way back after the user looks at the items, until Close or the next import', async () => {
    useAuth().user = { id: 'u1' }
    const result = { ...PREVIEW, imported: 2, itemIds: ['a', 'b'], createdFrom: 'A', createdTo: 'B' }
    api.upload.mockResolvedValueOnce(PREVIEW).mockResolvedValueOnce(result)
    await choose()
    await press(w, 'Import 2 items')
    await flushPromises()
    const reopen = async () => { w.unmount(); w = open(); await flushPromises() }
    await reopen()
    const panel = () => w.find('[aria-label="Import result"]')
    expect(panel().text()).toContain('Imported 2 items')
    // To choose another file, and to cancel it, is not an import.
    api.upload.mockResolvedValueOnce(PREVIEW)
    await choose()
    await press(w, 'Cancel')
    expect(panel().exists()).toBe(true)
    // Another person who signs in on this page does not see it.
    useAuth().user = { id: 'u2' }
    await flushPromises()
    expect(panel().exists()).toBe(false)
    useAuth().user = { id: 'u1' }
    await flushPromises()
    // An Undo that still runs when the user comes back cannot start twice.
    let finish
    api.post.mockReturnValueOnce(new Promise((r) => { finish = r }))
    await press(w, 'Undo import')
    await reopen()
    const busy = w.findAll('button').find((b) => b.text() === 'Moving to the Trash…')
    expect(busy.element.disabled).toBe(true)
    finish({ moved: 2 })
    await flushPromises()
    expect(panel().text()).toContain('Moved 2 items to the Trash.')
    await press(w, 'Close')
    await reopen()
    expect(panel().exists()).toBe(false)
  })

  it('names only the columns that it reads under another name', async () => {
    api.upload.mockResolvedValueOnce({ ...PREVIEW, unknownColumns: [], skippedCount: 0, columns: [
      { header: 'name', meaning: 'Name' }, { header: 'Serial_Number', meaning: 'Serial number' }, { header: 'Qty', meaning: 'Quantity' }] })
    await choose()
    expect(w.findAll('.csv-map li')).toHaveLength(1)
    expect(w.find('.csv-map').text()).toContain('Qty')
    expect(w.find('.csv-panel').text()).toContain('your other 2 columns with the same name')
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

  it('explains a restore in steps for both installs, the one in use first', async () => {
    const heads = () => w.findAll('details.more h3').map((h) => h.text())
    expect(heads()).toEqual(['Standalone install', 'Home Assistant add-on'])
    expect(w.findAll('details.more ol')).toHaveLength(2)
    expect(w.find('details.more').text()).toContain('/data')
    w.unmount()
    ingress.on = true
    w = open()
    ingress.on = false
    await flushPromises()
    expect(heads()[0]).toBe('Home Assistant add-on')
  })

  it('shows the owner-only buttons only to the person who can use them', async () => {
    const all = () => w.findAll('button').map((b) => b.text())
    expect(all()).toEqual(expect.arrayContaining(['⬇️ Download full backup', 'Copy data']))
    w.unmount()
    const answer = (status) => api.get.mockImplementation(async (p) => {
      if (p === '/status') return { dbBackend: 'sqlite' }
      throw Object.assign(new Error('Try again.'), { status })
    })
    answer(403)
    w = open()
    await flushPromises()
    expect(all().join()).not.toMatch(/full backup|Copy data/)
    expect(w.text()).toContain('Only the owner of the first household')
    expect(w.find('details').exists()).toBe(false)
    w.unmount()
    answer(500) // not known is not "no"
    w = open()
    await flushPromises()
    expect(w.text()).not.toContain('Only the owner of the first household')
    expect(w.find('.err-state, [role="alert"]').text()).toContain('Try again.')
  })
})
