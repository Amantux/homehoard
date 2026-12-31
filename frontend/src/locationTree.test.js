import { describe, it, expect } from 'vitest'
import { binLabel, locationOptions } from './locationTree'

describe('selectors', () => {
  it('give the full path of a location, with children after their parent', () => {
    expect(locationOptions([
      { id: '3', name: 'Shelf', parent: { id: '2' } }, { id: '2', name: 'Garage', parent: { id: '1' } },
      { id: '4', name: 'Garage', parent: null }, { id: '1', name: 'Lake House', parent: null },
    ])).toEqual([
      { id: '4', path: 'Garage' }, { id: '1', path: 'Lake House' },
      { id: '2', path: 'Lake House › Garage' }, { id: '3', path: 'Lake House › Garage › Shelf' },
    ])
  })
  it('tell two bins with one name apart by location', () => {
    expect(binLabel({ name: 'Cables', location: { name: 'Office' } })).toBe('Cables (Office)')
    expect(binLabel({ name: 'Cables', location: null })).toBe('Cables')
  })
})
