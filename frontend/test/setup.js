// Vitest setup, run inside every test file's environment before its tests.
//
// Node >= 22 defines experimental `localStorage`/`sessionStorage` globals
// that resolve to undefined unless the process runs with --localstorage-file.
// Vitest's happy-dom environment only populates a global when Node does not
// already define it, so on those Node versions the environment's real
// storage never lands: every `localStorage` read in a DOM test explodes
// (the suite is green on Node 20, where the globals do not exist). When the
// environment could not provide storage, install a plain in-memory Storage;
// everywhere storage already works this is a no-op.
function memoryStorage() {
  const map = new Map()
  return {
    get length() {
      return map.size
    },
    clear() {
      map.clear()
    },
    getItem(key) {
      const k = String(key)
      return map.has(k) ? map.get(k) : null
    },
    key(index) {
      const keys = [...map.keys()]
      return index >= 0 && index < keys.length ? keys[index] : null
    },
    removeItem(key) {
      map.delete(String(key))
    },
    setItem(key, value) {
      map.set(String(key), String(value))
    },
  }
}

// Only patch DOM-ish environments: node-environment tests must not silently
// grow browser globals.
if (typeof document !== 'undefined') {
  for (const name of ['localStorage', 'sessionStorage']) {
    let available
    try {
      available = globalThis[name] != null
    } catch {
      available = false
    }
    if (!available) {
      Object.defineProperty(globalThis, name, {
        value: memoryStorage(),
        configurable: true,
        writable: true,
      })
    }
  }
}