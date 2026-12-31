// Vitest global setup — runs once per test file inside that file's environment.
//
// The SPA reads browser storage (theme, item view, auth token, …) through the
// standard `localStorage` / `sessionStorage` globals at module/store init time.
// happy-dom exposes them on its Window, but the wiring between happy-dom's window
// and the Node global the test code runs against has to be made explicit —
// without this, every test that mounts a component backed by the ui store / api
// layer crashes at store creation with "Cannot read properties of undefined
// (reading 'getItem')".
//
// Tests that need a specific store can still override via `vi.stubGlobal` /
// `vi.spyOn` — those win over this fallback.
//
// Node 22+ also defines an inert `localStorage` global: the property exists, but
// reading it yields undefined unless the process runs with --localstorage-file.
// happy-dom only copies a window property onto the global when the global does
// not already have that key (and localStorage is not on vitest's fixed copy
// list), so on those Node versions the inert stub shadows happy-dom's working
// Storage and every read yields undefined instead of throwing. Treat a storage
// without `getItem` as absent and install the in-memory one over it.
import { vi } from 'vitest'

class MemStorage {
  constructor() { this._m = new Map() }
  get length() { return this._m.size }
  getItem(k) { return this._m.has(String(k)) ? this._m.get(String(k)) : null }
  setItem(k, v) { this._m.set(String(k), String(v)) }
  removeItem(k) { this._m.delete(String(k)) }
  clear() { this._m.clear() }
  key(i) { return Array.from(this._m.keys())[i] ?? null }
}

// Install an in-memory fallback for `name` unless the environment already has a
// usable Storage there (happy-dom's real one, or a test's own stub).
const ensureStorage = (name) => {
  if (typeof globalThis[name]?.getItem === 'function') return
  Object.defineProperty(globalThis, name, {
    configurable: true,
    writable: true,
    value: new MemStorage(),
  })
}

ensureStorage('localStorage')
ensureStorage('sessionStorage')

// The api layer reads the token through the same global; keep it truthful.
vi.stubGlobal('localStorage', globalThis.localStorage)

export {}
