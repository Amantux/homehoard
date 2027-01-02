import { onBeforeUnmount, ref } from 'vue'
import { apiUrl, getToken } from '../api'
import { fetchFile } from '../utils/files'

// The browser opens about six connections to one server. Files use at most four, so
// a page full of photos does not hold up the other requests.
const MAX_ACTIVE = 4
let active = 0
const waiting = []
async function inTurn(run) {
  if (active < MAX_ACTIVE) active++
  else await new Promise((go) => waiting.push(go)) // gets the place of one that ended
  try { return await run() } finally {
    const next = waiting.shift()
    if (next) next()
    else active--
  }
}

// The address to show a stored file from: a blob: URL with sign-in on, the plain
// address without a token. `path` is a getter; nothing loads before load().
export function useFileUrl(path) {
  const src = ref(null)
  const failed = ref(false)
  let current = null // the AbortController of the newest load

  function reset() {
    current?.abort()
    current = null
    if (src.value?.startsWith('blob:')) URL.revokeObjectURL(src.value)
    src.value = null
    failed.value = false
  }

  async function load() {
    reset()
    if (!getToken()) { src.value = apiUrl(path()); return }
    const mine = current = new AbortController()
    try {
      const { blob } = await inTurn(() => {
        mine.signal.throwIfAborted()
        return fetchFile(path(), mine.signal)
      })
      if (mine === current) src.value = URL.createObjectURL(blob)
    } catch {
      if (mine === current) failed.value = true
    }
  }

  onBeforeUnmount(reset)
  return { src, failed, load, reset }
}
