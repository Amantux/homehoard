// @vitest-environment happy-dom
import { describe, it, expect, vi, afterEach } from 'vitest'
import { announceResurfaced, isResurfaced, rearmResurface, todayLocal } from './snooze'
import { RESURFACED_ANNOUNCED } from './storageKeys'

// The "browser local today" the checks compare against. Passed explicitly so
// the tests never depend on the calendar day they run on.
const TODAY = '2026-12-25'

function fakeStorage(initial = {}) {
  const data = { ...initial }
  return {
    data,
    getItem: (k) => (k in data ? data[k] : null),
    setItem: (k, v) => { data[k] = String(v) },
    removeItem: (k) => { delete data[k] },
  }
}

function harness() {
  const toasts = []
  const navs = []
  return {
    toasts,
    navs,
    toast: (msg, type, opts) => toasts.push({ msg, type, opts }),
    navigate: (id) => navs.push(id),
  }
}

const item = (id, resurfaceDate, name = 'Drill') => ({ id, name, resurfaceDate })

describe('isResurfaced', () => {
  it('is false for a null date and for a future date', () => {
    expect(isResurfaced({ resurfaceDate: null }, TODAY)).toBe(false)
    expect(isResurfaced({ resurfaceDate: '2027-01-15T00:00:00+00:00' }, TODAY)).toBe(false)
    expect(isResurfaced({}, TODAY)).toBe(false)
  })

  it('is true on the date itself and for anything earlier', () => {
    expect(isResurfaced({ resurfaceDate: '2026-12-25T00:00:00+00:00' }, TODAY)).toBe(true)
    expect(isResurfaced({ resurfaceDate: '2026-06-01T00:00:00+00:00' }, TODAY)).toBe(true)
    // Date-only form (what the edit form writes back) compares the same way.
    expect(isResurfaced({ resurfaceDate: '2026-12-25' }, TODAY)).toBe(true)
  })
})

describe('announceResurfaced', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('does not announce a future-dated (still snoozed) item', () => {
    vi.stubGlobal('localStorage', fakeStorage())
    const h = harness()
    announceResurfaced([item('a', '2027-01-15T00:00:00+00:00')], h, TODAY)
    expect(h.toasts).toHaveLength(0)
  })

  it('announces a today- or past-dated item once, with a View action that navigates', () => {
    const s = fakeStorage()
    vi.stubGlobal('localStorage', s)
    const h = harness()
    announceResurfaced(
      [item('a', '2026-12-25T00:00:00+00:00'), item('b', '2026-06-01T00:00:00+00:00')],
      h, TODAY,
    )
    expect(h.toasts).toHaveLength(2)
    expect(h.toasts[0]).toMatchObject({ msg: 'Drill resurfaced', type: 'info' })
    expect(h.toasts[0].opts.action.label).toBe('View')
    h.toasts[0].opts.action.run()
    expect(h.navs).toEqual(['a'])
    // Both ids are recorded in the announced set.
    expect(JSON.parse(s.data[RESURFACED_ANNOUNCED])).toEqual(['a', 'b'])
  })

  it('is silent on a second load with the same items', () => {
    const s = fakeStorage()
    vi.stubGlobal('localStorage', s)
    const items = [item('a', '2026-06-01T00:00:00+00:00')]
    announceResurfaced(items, harness(), TODAY)
    const h2 = harness()
    announceResurfaced(items, h2, TODAY)
    expect(h2.toasts).toHaveLength(0)
  })

  it('never announces a null resurfaceDate', () => {
    vi.stubGlobal('localStorage', fakeStorage())
    const h = harness()
    announceResurfaced([item('a', null)], h, TODAY)
    expect(h.toasts).toHaveLength(0)
  })

  it('re-announces after rearmResurface (snoozed again)', () => {
    vi.stubGlobal('localStorage', fakeStorage())
    const items = [item('a', '2026-06-01T00:00:00+00:00')]
    announceResurfaced(items, harness(), TODAY)
    rearmResurface('a')
    const h2 = harness()
    announceResurfaced(items, h2, TODAY)
    expect(h2.toasts).toHaveLength(1)
  })

  it('rearmResurface leaves other announced ids alone', () => {
    const s = fakeStorage({ [RESURFACED_ANNOUNCED]: JSON.stringify(['a', 'b']) })
    vi.stubGlobal('localStorage', s)
    rearmResurface('a')
    expect(JSON.parse(s.data[RESURFACED_ANNOUNCED])).toEqual(['b'])
  })

  it('degrades silently when storage reads throw', () => {
    vi.stubGlobal('localStorage', {
      getItem: () => { throw new Error('SecurityError') },
      setItem: () => { throw new Error('SecurityError') },
    })
    const h = harness()
    expect(() => announceResurfaced([item('a', '2026-06-01T00:00:00+00:00')], h, TODAY)).not.toThrow()
    // The announcement still happens even though nothing can be recorded.
    expect(h.toasts).toHaveLength(1)
    expect(() => rearmResurface('a')).not.toThrow()
  })

  it('degrades silently when storage writes throw', () => {
    vi.stubGlobal('localStorage', {
      getItem: () => null,
      setItem: () => { throw new Error('QuotaExceededError') },
    })
    const h = harness()
    expect(() => announceResurfaced([item('a', '2026-06-01T00:00:00+00:00')], h, TODAY)).not.toThrow()
    expect(h.toasts).toHaveLength(1)
  })

  it('treats a corrupt stored value as nothing announced', () => {
    vi.stubGlobal('localStorage', fakeStorage({ [RESURFACED_ANNOUNCED]: '{not json' }))
    const h = harness()
    expect(() => announceResurfaced([item('a', '2026-06-01T00:00:00+00:00')], h, TODAY)).not.toThrow()
    expect(h.toasts).toHaveLength(1)
  })
})

describe('todayLocal', () => {
  it('formats a local date as zero-padded YYYY-MM-DD', () => {
    expect(todayLocal(new Date(2026, 0, 5))).toBe('2026-01-05')
    expect(todayLocal(new Date(2026, 11, 25))).toBe('2026-12-25')
  })
})