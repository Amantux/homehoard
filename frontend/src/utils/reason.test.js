import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { formatReason, headerFor } from './reason'

// The formatter measures days against the viewer's local today, so freeze
// the clock: "today" is 2026-12-09 at local noon (no midnight ambiguity).
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date(2026, 11, 9, 12, 0))
})
afterEach(() => {
  vi.useRealTimers()
})

// ISO calendar date `offset` days from the frozen today.
function iso(offset) {
  const d = new Date(2026, 11, 9 + offset)
  const p = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

describe('formatReason: known rules', () => {
  it('phrases below_minimum with the exact numbers from params', () => {
    expect(formatReason({ rule: 'below_minimum', params: { min: 5, current: 2 } }))
      .toBe('At or below the restock minimum (2 on hand, minimum 5)')
  })

  it('keeps fractional quantities as they are', () => {
    expect(formatReason({ rule: 'below_minimum', params: { min: 2.5, current: 1.25 } }))
      .toBe('At or below the restock minimum (1.25 on hand, minimum 2.5)')
  })

  it('phrases a future warranty expiry with days-left and the window', () => {
    expect(formatReason({ rule: 'warranty_expiring_soon', params: { days: 30, expires: iso(12) } }))
      .toBe('Warranty expires in 12 days (within 30-day window)')
  })

  it('uses the singular for one day left', () => {
    expect(formatReason({ rule: 'warranty_expiring_soon', params: { days: 30, expires: iso(1) } }))
      .toBe('Warranty expires in 1 day (within 30-day window)')
  })

  it('phrases an expiry that lands today', () => {
    expect(formatReason({ rule: 'warranty_expiring_soon', params: { days: 30, expires: iso(0) } }))
      .toBe('Warranty expires today (within 30-day window)')
  })

  it('phrases an already-expired warranty truthfully (never "in -3 days")', () => {
    expect(formatReason({ rule: 'warranty_expiring_soon', params: { days: 30, expires: iso(-3) } }))
      .toBe('Warranty expired 3 days ago')
    expect(formatReason({ rule: 'warranty_expiring_soon', params: { days: 30, expires: iso(-1) } }))
      .toBe('Warranty expired 1 day ago')
  })

  it('phrases warranty_expired in the past tense', () => {
    expect(formatReason({ rule: 'warranty_expired', params: { expires: iso(-3) } }))
      .toBe('Warranty expired 3 days ago')
    // The expiry day is not expired: a row flagged on it here was flagged in a
    // household zone ahead of the viewer's.
    expect(formatReason({ rule: 'warranty_expired', params: { expires: iso(0) } }))
      .toBe('Warranty has expired')
  })

  it('phrases overdue checkouts from the due date, not a stale day count', () => {
    expect(formatReason({ rule: 'overdue_checkout', params: { due: iso(-3), daysOverdue: 1 } }))
      .toBe('Overdue by 3 days')
    expect(formatReason({ rule: 'overdue_checkout', params: { due: iso(-1) } }))
      .toBe('Overdue by 1 day')
  })

  it('never contradicts the server flag when the household zone is a day ahead', () => {
    // Server today (household zone) is already the day after the due date;
    // the viewer's today is still the due date.
    expect(formatReason({ rule: 'overdue_checkout', params: { due: iso(0), daysOverdue: 1 } }))
      .toBe('Overdue by 1 day')
    expect(formatReason({ rule: 'maintenance_overdue', params: { scheduled: iso(0), daysOverdue: 1 } }))
      .toBe('Overdue by 1 day')
    // Without a server count the viewer's own day still phrases it.
    expect(formatReason({ rule: 'overdue_checkout', params: { due: iso(0) } })).toBe('Due today')
  })

  it('falls back to the row day count when the due date is unusable', () => {
    expect(formatReason({ rule: 'overdue_checkout', params: { daysOverdue: 5 } }))
      .toBe('Overdue by 5 days')
  })

  it('phrases an item expiring soon with days-left and the window', () => {
    expect(formatReason({ rule: 'item_expiring_soon', params: { days: 30, expires: iso(12) } }))
      .toBe('Expires in 12 days (within 30-day window)')
    expect(formatReason({ rule: 'item_expiring_soon', params: { days: 30, expires: iso(1) } }))
      .toBe('Expires in 1 day (within 30-day window)')
    // The expiry day itself is expiring, not expired (report_dates.is_past_due).
    expect(formatReason({ rule: 'item_expiring_soon', params: { days: 30, expires: iso(0) } }))
      .toBe('Expires today (within 30-day window)')
  })

  it('phrases an expiring item whose date has since passed truthfully', () => {
    expect(formatReason({ rule: 'item_expiring_soon', params: { days: 30, expires: iso(-2) } }))
      .toBe('Expired 2 days ago')
  })

  it('phrases item_expired in the past tense from the date', () => {
    expect(formatReason({ rule: 'item_expired', params: { expires: iso(-3), daysExpired: 1 } }))
      .toBe('Expired 3 days ago')
    expect(formatReason({ rule: 'item_expired', params: { expires: iso(-1), daysExpired: 1 } }))
      .toBe('Expired 1 day ago')
  })

  it('never contradicts an expired flag set in a household zone a day ahead', () => {
    // Server today is the day after the expiry; the viewer's is the expiry day.
    expect(formatReason({ rule: 'item_expired', params: { expires: iso(0), daysExpired: 1 } }))
      .toBe('Expired 1 day ago')
    expect(formatReason({ rule: 'item_expired', params: { expires: iso(0) } }))
      .toBe('Has expired')
    // No usable date: the row's own day count still phrases it.
    expect(formatReason({ rule: 'item_expired', params: { daysExpired: 4 } }))
      .toBe('Expired 4 days ago')
  })

  it('phrases overdue maintenance the same way', () => {
    expect(formatReason({ rule: 'maintenance_overdue', params: { scheduled: iso(-2) } }))
      .toBe('Overdue by 2 days')
    expect(formatReason({ rule: 'maintenance_overdue', params: { daysOverdue: 5 } }))
      .toBe('Overdue by 5 days')
  })
})

describe('formatReason: degradation, never a crash', () => {
  it('returns the rule key for a rule it does not know', () => {
    expect(formatReason({ rule: 'widget_exploded', params: {} })).toBe('widget_exploded')
    expect(formatReason({ rule: 'whatever' })).toBe('whatever')
  })

  it('returns null for a missing or malformed reason', () => {
    expect(formatReason(null)).toBeNull()
    expect(formatReason(undefined, { id: 1 })).toBeNull()
    expect(formatReason({})).toBeNull()
    expect(formatReason('below_minimum')).toBeNull()
    expect(formatReason({ rule: 42 })).toBeNull()
    expect(formatReason({ rule: '' })).toBeNull()
  })

  it('returns null for a known rule with missing or invalid params', () => {
    expect(formatReason({ rule: 'below_minimum' })).toBeNull()
    expect(formatReason({ rule: 'below_minimum', params: { min: 5 } })).toBeNull()
    expect(formatReason({ rule: 'below_minimum', params: { min: 'five', current: 2 } })).toBeNull()
    expect(formatReason({ rule: 'warranty_expiring_soon', params: { days: 30 } })).toBeNull()
    expect(formatReason({ rule: 'warranty_expiring_soon', params: { days: '30', expires: iso(5) } })).toBeNull()
    expect(formatReason({ rule: 'warranty_expiring_soon', params: { days: 0, expires: iso(5) } })).toBeNull()
    expect(formatReason({ rule: 'warranty_expired', params: { expires: 'not-a-date' } })).toBeNull()
    expect(formatReason({ rule: 'overdue_checkout', params: {} })).toBeNull()
    expect(formatReason({ rule: 'maintenance_overdue', params: { scheduled: '2026-13-40' } })).toBeNull()
    expect(formatReason({ rule: 'item_expiring_soon', params: { days: 30 } })).toBeNull()
    expect(formatReason({ rule: 'item_expiring_soon', params: { days: 0, expires: iso(5) } })).toBeNull()
    expect(formatReason({ rule: 'item_expired', params: { expires: 'not-a-date' } })).toBeNull()
    expect(formatReason({ rule: 'item_expired', params: {} })).toBeNull()
    expect(formatReason({ rule: 'item_expired' })).toBeNull()
  })

  it('drops the window clause when a row sits beyond its own window', () => {
    // Only reachable through clock or data skew, but the sentence must not
    // contradict itself.
    expect(formatReason({ rule: 'warranty_expiring_soon', params: { days: 30, expires: iso(45) } }))
      .toBe('Warranty expires in 45 days')
  })

  it('phrases a warranty_expired row whose date is (impossibly) in the future', () => {
    expect(formatReason({ rule: 'warranty_expired', params: { expires: iso(5) } }))
      .toBe('Warranty expires in 5 days')
    expect(formatReason({ rule: 'item_expired', params: { expires: iso(5), daysExpired: 1 } }))
      .toBe('Expires in 5 days')
    expect(formatReason({ rule: 'item_expiring_soon', params: { days: 30, expires: iso(45) } }))
      .toBe('Expires in 45 days')
  })

  it('phrases a due date that has not passed honestly', () => {
    expect(formatReason({ rule: 'overdue_checkout', params: { due: iso(0) } })).toBe('Due today')
    expect(formatReason({ rule: 'maintenance_overdue', params: { scheduled: iso(2) } }))
      .toBe('Due in 2 days')
  })

  it('accepts the row argument without needing it', () => {
    const reason = { rule: 'below_minimum', params: { min: 5, current: 2 } }
    expect(formatReason(reason, { id: 1, name: 'Bags' })).toBe(formatReason(reason))
  })
})

describe('headerFor', () => {
  it('returns null for no rows and for rows without reasons', () => {
    expect(headerFor([])).toBeNull()
    expect(headerFor(null)).toBeNull()
    expect(headerFor([{ id: 1 }, { id: 2, reason: null }])).toBeNull()
  })

  it('composes one line from the rules present', () => {
    const rows = [
      { reason: { rule: 'below_minimum', params: { min: 5, current: 2 } } },
      { reason: { rule: 'warranty_expiring_soon', params: { days: 30, expires: iso(12) } } },
    ]
    expect(headerFor(rows))
      .toBe('What counts here: items at or below their restock minimum; warranties expiring within 30-day window.')
  })

  it('pulls the window from the rows, never a hardcoded one', () => {
    const rows = [{ reason: { rule: 'warranty_expiring_soon', params: { days: 90, expires: iso(12) } } }]
    expect(headerFor(rows)).toBe('What counts here: warranties expiring within 90-day window.')
  })

  it('names every rule once, in canonical order, whatever order the rows arrive in', () => {
    const rows = [
      { reason: { rule: 'maintenance_overdue', params: { scheduled: iso(-2) } } },
      { reason: { rule: 'warranty_expired', params: { expires: iso(-3) } } },
      { reason: { rule: 'below_minimum', params: { min: 5, current: 2 } } },
      { reason: { rule: 'overdue_checkout', params: { due: iso(-3) } } },
      { reason: { rule: 'below_minimum', params: { min: 4, current: 4 } } },
      { reason: { rule: 'warranty_expiring_soon', params: { days: 30, expires: iso(1) } } },
      { reason: { rule: 'item_expired', params: { expires: iso(-2), daysExpired: 2 } } },
      { reason: { rule: 'item_expiring_soon', params: { days: 30, expires: iso(4) } } },
    ]
    expect(headerFor(rows)).toBe(
      'What counts here: items at or below their restock minimum; warranties expiring within 30-day window; '
      + 'warranties already expired; checkouts past their due date; maintenance past its scheduled date; '
      + 'items expiring within 30-day window; items past their expiry date.')
  })

  it('phrases the expiry header from the rows, without a number when none has one', () => {
    expect(headerFor([{ reason: { rule: 'item_expiring_soon', params: { days: 30, expires: iso(4) } } }]))
      .toBe('What counts here: items expiring within 30-day window.')
    expect(headerFor([{ reason: { rule: 'item_expiring_soon', params: { expires: iso(4) } } }]))
      .toBe('What counts here: items expiring soon.')
  })

  it('names a rule without a number when no row carries a usable window', () => {
    const rows = [{ reason: { rule: 'warranty_expiring_soon', params: { expires: iso(12) } } }]
    expect(headerFor(rows)).toBe('What counts here: warranties expiring soon.')
  })

  it('uses the first row with a usable window', () => {
    const rows = [
      { reason: { rule: 'warranty_expiring_soon', params: { days: 'x', expires: iso(12) } } },
      { reason: { rule: 'warranty_expiring_soon', params: { days: 90, expires: iso(12) } } },
    ]
    expect(headerFor(rows)).toBe('What counts here: warranties expiring within 90-day window.')
  })

  it('names unknown rules the way formatReason does', () => {
    const rows = [
      { reason: { rule: 'widget_exploded', params: {} } },
      { reason: { rule: 'below_minimum', params: { min: 5, current: 2 } } },
    ]
    expect(headerFor(rows))
      .toBe('What counts here: items at or below their restock minimum; widget_exploded.')
  })

  it('tolerates junk rows mixed in with real ones', () => {
    const rows = [
      null,
      {},
      { reason: { rule: 'overdue_checkout', params: { due: iso(-1) } } },
    ]
    expect(headerFor(rows)).toBe('What counts here: checkouts past their due date.')
  })
})