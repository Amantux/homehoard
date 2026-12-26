// @vitest-environment happy-dom
// While the vault is open, every list says which of its items are hidden.
import { it, expect, vi, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

vi.mock('../api', () => ({
  api: { get: vi.fn(), getReport: vi.fn(), post: vi.fn() }, apiUrl: (p) => p, getToken: () => null,
}))
const { api } = await import('../api')

const views = import.meta.glob('./*.vue')
let w
afterEach(() => { w?.unmount(); vi.clearAllMocks() })

async function open(view, path, answers, query = '') {
  setActivePinia(createPinia())
  const answer = async (url) => structuredClone(answers[url] ?? [])
  api.get.mockImplementation(answer)
  api.getReport.mockImplementation(async (id) => answer(id))
  const component = (await views[`./${view}.vue`]()).default
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path, component }, { path: '/:rest(.*)*', component: { template: '<i/>' } }] })
  await router.push(path.replace(':id', 'x').replace(':token', 'x') + query)
  w = mount(component, { global: { plugins: [router] } })
  await flushPromises()
}
// One row is hidden and one is not, so each list has the mark once.
const marked = (selector) => w.findAll(selector).map((r) => r.text().includes('🔒 Hidden'))
const two = (row) => [{ ...row, id: 'a', name: 'Ring', hidden: true }, { ...row, id: 'b', name: 'Saw', hidden: false }]

it('Maintenance', async () => {
  const job = { itemId: 'i', itemName: 'X' }
  await open('Maintenance', '/m', { '/maintenance': { costTotal: 0, entries: [
    ...two({ ...job, status: 'scheduled' }), ...two({ ...job, status: 'completed' })] } })
  expect(marked('.jobs li')).toEqual([true, false, true, false])
})

it('Duplicates', async () => {
  const items = two({ quantity: 1 }).map((i) => ({ ...i, name: 'Glue' }))
  await open('Duplicates', '/d', { '/items?pageSize=1000': { items, total: 2 } })
  expect(marked('.stack .row')).toEqual([true, false])
})

it('Trash', async () => {
  const row = { kind: 'item', deletedAt: '2026-01-01', expiresAt: '2026-02-01' }
  await open('Trash', '/t', { '/trash': { items: two(row), total: 2, retentionDays: 30, maxEntries: 9 } })
  expect(marked('.entries li')).toEqual([true, false])
})

it('Review', async () => {
  await open('Review', '/r', {
    '/suggestions?kind=categorize': { items: two({}).map((item) => ({ id: item.id, label: 'L', item })) },
    '/suggestions?kind=cluster': { items: [{ id: 'c', label: 'Kit', members: [...two({}), { id: 'c', name: 'Axe', hidden: false }] }] } })
  expect(marked('.review-row:not(.cluster)')).toEqual([true, false])
  expect(w.find('.rr-members').text().replace(/\s+/g, ' ')).toBe('Ring 🔒 Hidden, Saw, Axe')
})

it('Scan result: an item, and what is in a bin', async () => {
  const scan = (kind, target) => open('Scan', '/t/:token', {
    '/barcode/x': { status: 'registered', kind, targetId: 'a', target } }, '?action=checkout')
  await scan('item', two({})[0])
  expect(w.text()).toContain('🔒 Hidden')
  await scan('item', two({})[1])
  expect(w.text()).not.toContain('🔒 Hidden')
  await scan('bin', { id: 'a', name: 'Crate', items: two({}) })
  expect(marked('ul li')).toEqual([true, false])
})

it('a finished count: what changed and what was not applied', async () => {
  const lines = two({ from: 1, to: 2 }).map((c) => ({ ...c, lineId: c.id, itemId: c.id }))
  await open('Stocktake', '/stocktakes/:id', { '/stocktakes/x': { id: 'x', status: 'applied', finishedAt: '2026-01-01',
    place: { kind: 'bin', id: 'b', name: 'Crate', path: '' }, counted: 4, changes: lines, skipped: lines } })
  expect(marked('.changes li')).toEqual([true, false, true, false])
})

it('a report table, and not on paper', async () => {
  await open('Report', '/reports/:id', { x: { title: 'T', summary: {}, columns: [{ key: 'name', label: 'Item' }],
    rows: two({ itemId: 'i' }) } })
  expect(marked('tbody tr')).toEqual([true, false])
  expect(w.find('tbody .badge').classes()).toContain('no-print')
})

it('the inventory report: attention, due dates and items', async () => {
  const warranty = { active: 2, lifetime: 0, expiring: 0, expired: 0, none: 0 }
  await open('Report', '/reports/:id', { x: { currency: 'usd', byLocation: [], byLabel: [],
    summary: { totalItems: 2, totalValue: 1, insuredCount: 0, warranty,
      attention: two({ severity: 'expired', reasons: [], gap: 'G' }) },
    expiring: { counts: { expired: 2 }, items: two({ kind: 'warranty', bucket: 'expired', due: '2026-01-01' }) },
    items: two({ warrantyStatus: 'active' }) } })
  expect(marked('.attention-list li')).toEqual([true, false])
  expect(marked('.needs-attention tbody tr')).toEqual([true, false])
  expect(marked('.items tbody tr')).toEqual([true, false])
})

it('the review of a count: conflicts, changes and what is not counted', async () => {
  const lines = two({ from: 1, to: 2, reason: 'changed', message: 'M' }).map((c) => ({ ...c, lineId: 'l' + c.id }))
  const rows = two({ recorded: 1, lentOut: false, otherPlaces: 0, codes: [], line: null }).map((r) => ({ ...r, holdingId: r.id }))
  await open('Stocktake', '/stocktakes/:id', { '/stocktakes/x': { id: 'x', status: 'open', startedAt: '2026-01-01',
    place: { kind: 'bin', id: 'b', name: 'Crate', path: '' }, rows, total: 2, counted: 0, revision: 'r',
    changes: lines, conflicts: lines } }, '?step=review')
  expect(marked('.changes li')).toEqual([true, false, true, false])
  expect(marked('.names li')).toEqual([true, false])
})
