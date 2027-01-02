// Stored files (photos, downloads, uploaded videos) for a page with sign-in on.
// A plain <img>, <a> or <video> cannot send the sign-in token, so the app fetches
// the file and shows or saves the blob.
import { ApiError, NETWORK_ERROR_MESSAGE, apiUrl, endSession, errorFromResponse, getToken } from '../api'

// A blob: URL has the origin of the app and none of the headers that make a stored
// file safe to open (backend: _send_stored). So only these types keep their type. An
// HTML or SVG file becomes plain bytes: the browser saves it and never runs it.
const SAFE_TYPES = new Set([
  'image/jpeg', 'image/png', 'image/gif', 'image/webp', 'image/avif', 'image/bmp', 'image/heic', 'image/heif',
  'application/pdf',
  'video/mp4', 'video/webm', 'video/ogg', 'video/quicktime', 'video/x-matroska',
])

export function safeBlob(blob) {
  const type = blob.type.split(';')[0].trim().toLowerCase()
  return SAFE_TYPES.has(type) ? blob : blob.slice(0, blob.size, 'application/octet-stream')
}

// GET a file with the sign-in token. Gives { blob, headers }, or throws an ApiError.
export async function fetchFile(path, signal) {
  const token = getToken()
  const unreachable = () => new ApiError({ status: 0, message: NETWORK_ERROR_MESSAGE })
  let res
  try {
    res = await fetch(apiUrl(path), { headers: token ? { Authorization: token } : {}, signal })
  } catch { throw unreachable() }
  if (res.status === 401) endSession(token)
  if (!res.ok) throw errorFromResponse(res.status, await res.json().catch(() => null))
  try {
    return { blob: safeBlob(await res.blob()), headers: res.headers }
  } catch { throw unreachable() }
}

export function saveBlob(blob, name) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.click()
  URL.revokeObjectURL(url)
}
