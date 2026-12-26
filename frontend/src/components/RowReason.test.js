// @vitest-environment happy-dom
import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import RowReason from './RowReason.vue'

// The phrasing itself is covered by utils/reason.test.js; these tests are the
// component's wiring: sentence in, rule key for an unknown rule, nothing for
// a missing or malformed reason.
describe('RowReason', () => {
  it('renders the sentence for a known reason', () => {
    const w = mount(RowReason, {
      props: { reason: { rule: 'below_minimum', params: { min: 6, current: 1 } } },
    })
    expect(w.find('.row-reason').exists()).toBe(true)
    expect(w.text()).toBe('At or below the restock minimum (1 on hand, minimum 6)')
  })

  it('renders an item expiry reason like its warranty sibling', () => {
    const d = new Date()
    const p = (n) => String(n).padStart(2, '0')
    const today = `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
    const soon = mount(RowReason, {
      props: { reason: { rule: 'item_expiring_soon', params: { days: 30, expires: today } } },
    })
    expect(soon.text()).toBe('Expires today (within 30-day window)')
    const gone = mount(RowReason, {
      props: { reason: { rule: 'item_expired', params: { expires: '2020-01-01', daysExpired: 3 } } },
    })
    expect(gone.find('.row-reason').exists()).toBe(true)
    expect(gone.text()).toMatch(/^Expired \d+ days ago$/)
  })

  it('names a rule this frontend does not know yet instead of going silent', () => {
    const w = mount(RowReason, {
      props: { reason: { rule: 'some_future_rule', params: { x: 1 } } },
    })
    expect(w.text()).toBe('some_future_rule')
  })

  it('renders nothing when the row carries no reason', () => {
    const w = mount(RowReason)
    expect(w.find('.row-reason').exists()).toBe(false)
    expect(w.text()).toBe('')
  })

  it('renders nothing for a known rule whose params cannot be phrased', () => {
    const w = mount(RowReason, { props: { reason: { rule: 'below_minimum' } } })
    expect(w.find('.row-reason').exists()).toBe(false)
    expect(w.text()).toBe('')
  })

  it('passes the row along to the formatter', () => {
    // No current rule phrases from the row, but the contract carries it: a
    // reason on a row must not change what the sentence is.
    const row = { id: 'x', name: 'Bags' }
    const w = mount(RowReason, {
      props: {
        reason: { rule: 'below_minimum', params: { min: 6, current: 1 } },
        row,
      },
    })
    expect(w.text()).toBe('At or below the restock minimum (1 on hand, minimum 6)')
  })
})