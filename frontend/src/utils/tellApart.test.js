import { describe, it, expect } from 'vitest'
import { tellApart } from './tellApart'

const subs = (options) => tellApart(options).map((o) => o.sublabel)

describe('tellApart', () => {
  it('leaves rows alone that already look different', () => {
    const options = [{ label: 'Garage', detail: '1 item' }, { label: 'Drill', sublabel: 'A', detail: 'x' }, { label: 'Drill', sublabel: 'B', detail: 'y' }]
    expect(tellApart(options)).toEqual(options)
  })
  it('adds the detail to rows that look the same', () => {
    expect(subs([{ label: 'Garage', detail: '3 items' }, { label: 'garage', detail: '0 items' }])).toEqual(['3 items', '0 items'])
  })
  it('numbers rows that the detail does not separate, oldest first', () => {
    expect(subs([
      { label: 'Garage', detail: '0 items', createdAt: '2026-02-01' },
      { label: 'Garage', detail: '0 items', createdAt: '2026-01-01' },
    ])).toEqual(['0 items · 2 of 2, oldest first', '0 items · 1 of 2, oldest first'])
  })
})
