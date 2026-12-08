// Vitest global setup — runs once per test file inside that file's environment.
//
// The SPA reads browser storage (theme, item view, auth token, …) through the
// standard `localStorage` global at module/store init time. happy-dom exposes it
// on its Window, but the wiring between happy-dom's window and the Node global
// the test code runs against has to be made explicit — without this, every test
// that mounts a component backed by the ui store / api layer crashes at store
// creation with "Cannot read properties of undefined (reading 'getItem')".
//
// Tests that need a specific store can still override via `vi.stubGlobal` /
// `vi.spyOn` — this only fills the gap when nothing else has.
import { vi } from 'vitest'

const memoryStorage = () => {
  const data = new Map()
  return {
    getItem: (k) => (data.has(String(k)) ? data.get(String(k)) : null),
    setItem: (k, v) => void data.set(String(k), String(v)),
    removeItem: (k) => void data.delete(String(k)),
    clear: () => void data.clear(),
    key: (i) => Array.from(data.keys())[i] ?? null,
    get length() {
      return data.size
    },
  }
}

if (typeof globalThis.localStorage === 'undefined') {
  globalThis.localStorage = memoryStorage()
}
if (typeof globalThis.sessionStorage === 'undefined') {
  globalThis.sessionStorage = memoryStorage()
}

// The api layer reads the token through the same global; keep it truthful.
if (typeof globalThis.localStorage !== 'undefined') {
  vi.stubGlobal('localStorage', globalThis.localStorage)
}

export {}
