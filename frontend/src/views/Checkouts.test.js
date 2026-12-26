// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

vi.mock('../api', () => ({
  api: { get: vi.fn(), post: vi.fn(async () => ({})) },
}))

const { api } = await import('../api')
const { addDays, localToday } = await import('../utils/snooze')
const Checkouts = (await import('./Checkouts.vue')).default

// One checkout row as GET /api/v1/checkouts returns it: the server computes
// `overdue` and `dueSoon` (never both); the view only renders what it is told.
function row(overrides = {}) {
  return {
    id: 'i1',
    name: 'Drill',
    checkedOutTo: 'Dana',
    checkedOutAt: '2026-11-01T09:00:00Z',
    checkoutDue: '2026-12-31T00:00:00Z',
    overdue: false,
    dueSoon: false,
    ...overrides,
  }
}

async function mountCheckouts(rows) {
  api.get.mockImplementation(async (url) =>
    url === '/checkouts' ? { items: rows, total: rows.length } : {})
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/checkouts', component: Checkouts },
      { path: '/items/:id', component: { template: '<div/>' } },
    ],
  })
  router.push('/checkouts')
  await router.isReady()
  const wrapper = mount(Checkouts, { global: { plugins: [router] } })
  await flushPromises()
  return wrapper
}

describe('Checkouts due badges', () => {
  let wrapper
  beforeEach(() => setActivePinia(createPinia()))
  afterEach(() => wrapper?.unmount())

  it('shows the Due soon badge (warn) and no plain date when dueSoon is true', async () => {
    wrapper = await mountCheckouts([row({ dueSoon: true })])
    const due = wrapper.findAll('td')[3]
    expect(due.find('.badge.warn').exists()).toBe(true)
    expect(due.find('.badge.warn').text()).toMatch(/^Due soon/)
    expect(due.find('.badge.danger').exists()).toBe(false)
    // Badge replaces the plain date, it does not sit next to it: the only
    // element in the cell is the badge (the plain date would be a bare text
    // node alongside it).
    expect(due.element.childElementCount).toBe(1)
  })

  it('leaves the Overdue badge unchanged when overdue is true', async () => {
    wrapper = await mountCheckouts([row({ overdue: true })])
    const due = wrapper.findAll('td')[3]
    expect(due.find('.badge.danger').exists()).toBe(true)
    expect(due.find('.badge.danger').text()).toMatch(/^Overdue/)
    expect(due.find('.badge.warn').exists()).toBe(false)
  })

  it('shows no Due soon badge when dueSoon is false or absent', async () => {
    wrapper = await mountCheckouts([row({ dueSoon: false }), row({ id: 'i2', dueSoon: undefined })])
    expect(wrapper.findAll('.badge.warn')).toHaveLength(0)
    // Plain due dates still render for both rows (text node, no badge element).
    for (const tr of wrapper.findAll('tbody tr')) {
      const due = tr.findAll('td')[3]
      expect(due.element.childElementCount).toBe(0)
      expect(due.text().length).toBeGreaterThan(0)
    }
  })

  it('shows a dash, not a badge, when there is no due date', async () => {
    wrapper = await mountCheckouts([row({ checkoutDue: null })])
    const due = wrapper.findAll('td')[3]
    expect(due.find('.badge.warn').exists()).toBe(false)
    expect(due.find('.badge.danger').exists()).toBe(false)
    expect(due.text()).toBe('—')
  })
})
describe('Checkouts on a phone', () => {
  let wrapper
  beforeEach(() => setActivePinia(createPinia()))
  afterEach(() => wrapper?.unmount())

  it('labels each value, because the cards have no header row, and names each button', async () => {
    wrapper = await mountCheckouts([row()])
    expect(wrapper.findAll('td').map((td) => td.attributes('data-label')))
      .toEqual([undefined, 'Who', 'Since', 'Due', undefined])
    expect(wrapper.find('.act button').attributes('aria-label')).toBe('Check in Drill')
    expect(wrapper.findAll('.act button')[1].attributes('aria-label')).toBe('Change due date: Drill')
  })
})
describe('Checkouts snooze', () => {
  let wrapper
  beforeEach(() => setActivePinia(createPinia()))
  afterEach(() => wrapper?.unmount())

  it('offers a snooze on an overdue lend only, and posts a calendar day for it', async () => {
    wrapper = await mountCheckouts([row({ id: 'late', name: 'Ladder', overdue: true }), row()])
    expect(wrapper.find('button[aria-label="Snooze Drill"]').exists()).toBe(false)
    // The answer is the item: its low-stock snooze (snoozedUntil) is not this
    // list's, so the row must dim from checkoutSnoozedUntil alone.
    api.post.mockResolvedValueOnce({ snoozedUntil: null, checkoutSnoozedUntil: '2099-01-02T00:00:00+00:00' })
    await wrapper.find('button[aria-label="Snooze Ladder"]').trigger('click')
    const day = addDays(localToday(), 30)
    await wrapper.find('input[type="date"]').setValue(day)
    await wrapper.findAll('button').find((b) => b.text() === 'Set').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/items/late/checkout/snooze', { until: day })
    expect(wrapper.find('tbody tr').classes()).toContain('snoozed')
  })
})

it('changes the due date in the list, and warns about a past one', async () => {
  setActivePinia(createPinia())
  const w = await mountCheckouts([row({ checkoutDue: '2026-01-02T00:00:00+00:00' })])
  await w.find('button[aria-label="Change due date: Drill"]').trigger('click')
  const field = w.find('[role="dialog"] input')
  expect(field.element.value).toBe('2026-01-02')
  expect(w.find('[role="dialog"]').text()).toContain('in the past')
  await field.setValue('2099-05-01')
  expect(w.find('[role="dialog"]').text()).not.toContain('in the past')
  api.patch = vi.fn(async () => ({}))
  await w.find('[role="dialog"] form').trigger('submit')
  await flushPromises()
  expect(api.patch).toHaveBeenCalledWith('/items/i1/checkout', { due: '2099-05-01' })
  expect(w.find('[role="dialog"]').exists()).toBe(false)
  w.unmount()
})
