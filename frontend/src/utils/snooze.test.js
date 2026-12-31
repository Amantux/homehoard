import { describe, it, expect } from 'vitest'
import { addDays, isSnoozed, localToday } from './snooze'

describe('snooze days', () => {
  it('formats the local day', () => {
    expect(localToday(new Date(2026, 0, 5, 23, 30))).toBe('2026-01-05')
  })
  it('adds days across a month and a year end', () => {
    expect(addDays('2026-12-28', 7)).toBe('2027-01-04')
    expect(addDays('2026-02-27', 2)).toBe('2026-03-01')
  })
  it('is quiet while the day is ahead and back on the day itself', () => {
    expect(isSnoozed('2026-06-27T00:00:00+00:00', '2026-06-26')).toBe(true)
    expect(isSnoozed('2026-06-27T00:00:00+00:00', '2026-06-27')).toBe(false)
    expect(isSnoozed(null, '2026-06-27')).toBe(false)
  })
})
