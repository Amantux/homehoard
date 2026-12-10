// Node 22+ defines an inert `localStorage` global: the property exists, but
// reading it yields undefined unless the process runs with --localstorage-file.
// Vitest's happy-dom environment only copies a window property onto the global
// when the global does not already have that key (unless it is on vitest's
// fixed key list, and localStorage is not), so on those Node versions the inert
// stub shadows happy-dom's working Storage and every localStorage read in a
// test yields undefined instead of throwing. Restore it from happy-dom's own
// Storage when that happens; where happy-dom's Storage reaches the global
// intact (Node 20, our CI) this is a no-op.
import { Storage } from 'happy-dom'

if (typeof window !== 'undefined' && typeof globalThis.localStorage?.getItem !== 'function') {
  Object.defineProperty(globalThis, 'localStorage', {
    configurable: true,
    writable: true,
    value: new Storage(),
  })
}