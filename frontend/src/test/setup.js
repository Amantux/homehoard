// Vitest global setup: give the test environment a `localStorage` global.
//
// happy-dom (the @vitest-environment happy-dom files) does not expose a
// `localStorage` global on its own in the versions we pin — without one the ui
// pinia store blows up in its state initializer (`localStorage.getItem(
// THEME)`) and any view test that touches storage fails with "Cannot read
// properties of undefined (reading 'getItem'/'clear')". Views and stores read
// through the standard global, so a single fallback here covers every suite
// without each test having to stub storage itself.
//
// Tests that need to control storage can still vi.stubGlobal('localStorage', …)
// — those stubs win over this fallback.
//
// Node 22+ also defines an inert `localStorage` global: the property exists, but
// reading it yields undefined unless the process runs with --localstorage-file.
// happy-dom only copies a window property onto the global when the global does
// not already have that key (and localStorage is not on vitest's fixed copy
// list), so on those Node versions the inert stub shadows happy-dom's working
// Storage and every read yields undefined instead of throwing. Treat a storage
// without `getItem` as absent and install the in-memory one over it.

class MemStorage {
  constructor() { this._m = new Map() }
  get length() { return this._m.size }
  getItem(k) { return this._m.has(String(k)) ? this._m.get(String(k)) : null }
  setItem(k, v) { this._m.set(String(k), String(v)) }
  removeItem(k) { this._m.delete(String(k)) }
  clear() { this._m.clear() }
  key(i) { return Array.from(this._m.keys())[i] ?? null }
}

if (typeof globalThis.localStorage?.getItem !== 'function') {
  Object.defineProperty(globalThis, 'localStorage', {
    configurable: true,
    writable: true,
    value: new MemStorage(),
  })
}
