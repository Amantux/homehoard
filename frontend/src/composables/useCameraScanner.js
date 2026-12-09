// Continuous camera scanning for the stocktake flow: native BarcodeDetector
// when the browser has it, ZXing otherwise — the same pipeline, debounce and
// late-start safety as the scanner modal (which stays as it is). Every code
// arrives trimmed of HomeHoard scan-URL wrappers; the same code within
// DEDUPE_MS is one gesture, and a code arriving while the previous one is
// still being handled is dropped (the camera keeps running either way).
import { ref, onBeforeUnmount } from 'vue'
import { prefetchZxing, resetZxing } from '../components/zxingPrefetch'

const ZXING_TIMEOUT_MS = 15000
const DEDUPE_MS = 2500

export const LOAD_ERROR = "Couldn't load the scanner. Check your connection and retry."

const NATIVE_FORMATS = [
  'qr_code', 'ean_13', 'ean_8', 'upc_a', 'upc_e',
  'code_128', 'code_39', 'code_93', 'codabar', 'itf', 'data_matrix',
]

class ScannerLoadError extends Error {}

function loadZxing() {
  let timer
  const timeout = new Promise((_, reject) => {
    timer = setTimeout(() => {
      resetZxing() // a hung request shouldn't be reused by Retry
      reject(new ScannerLoadError('timeout'))
    }, ZXING_TIMEOUT_MS)
  })
  const load = prefetchZxing().catch(() => { throw new ScannerLoadError('import failed') })
  return Promise.race([load, timeout]).finally(() => clearTimeout(timer))
}

// A scanned HomeHoard QR carries `<base>/#/t/<token>`; anything else is the
// code itself.
export function tokenFromText(text) {
  const m = String(text).match(/\/t\/([^/?#\s]+)/)
  return m ? decodeURIComponent(m[1]) : String(text).trim()
}

export function useCameraScanner(onCode) {
  const video = ref(null)
  const status = ref('off') // off | starting | scanning | error
  const error = ref('')
  const engine = ref('')    // 'native' | 'zxing'

  let stream = null
  let raf = null
  let detector = null
  let zxingControls = null
  let lastCode = ''
  let lastAt = 0
  let busy = false
  // Bumped by every start() and by stop()/unmount. Each await in the start
  // path re-checks its run id, because a getUserMedia/zxing start that
  // resolves after a stop would otherwise leave the camera running with
  // nothing left to stop it.
  let run = 0

  function stopCamera() {
    if (raf) cancelAnimationFrame(raf)
    raf = null
    detector = null
    try { zxingControls?.stop() } catch (e) { /* noop */ }
    zxingControls = null
    if (stream) stream.getTracks().forEach((t) => t.stop())
    stream = null
  }

  function stop() {
    run++
    stopCamera()
    status.value = 'off'
    error.value = ''
  }

  // Every detected code funnels through here: unwrap, debounce, then hand to
  // the caller one at a time.
  async function deliver(text) {
    const code = tokenFromText(text)
    if (!code) return
    const now = Date.now()
    if (code === lastCode && now - lastAt < DEDUPE_MS) return
    lastCode = code
    lastAt = now
    if (busy) return
    busy = true
    try {
      await onCode(code)
    } catch (e) {
      // The handler owns user-facing feedback; this is the safety net so one
      // bad code can't wedge the scanner.
      console.warn('Camera scan handler failed', e)
    } finally {
      busy = false
    }
  }

  async function startNative(my) {
    const supported = await window.BarcodeDetector.getSupportedFormats()
    if (my !== run) return
    const formats = NATIVE_FORMATS.filter((f) => supported.includes(f))
    if (!formats.length) throw new Error('no formats')
    detector = new window.BarcodeDetector({ formats })
    const s = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } })
    if (my !== run) { s.getTracks().forEach((t) => t.stop()); return }
    stream = s
    video.value.srcObject = stream
    await video.value.play()
    if (my !== run) { stopCamera(); return }
    engine.value = 'native'
    loopNative(my)
  }

  async function loopNative(my) {
    if (my !== run || !detector || !video.value) return
    try {
      const codes = await detector.detect(video.value)
      if (codes.length) deliver(codes[0].rawValue)
    } catch (e) { /* frame not ready */ }
    if (my === run) raf = requestAnimationFrame(() => loopNative(my))
  }

  async function startZxing(my) {
    const { BrowserMultiFormatReader } = await loadZxing()
    if (my !== run) return
    engine.value = 'zxing'
    const controls = await new BrowserMultiFormatReader().decodeFromConstraints(
      { video: { facingMode: 'environment' } },
      video.value,
      (result) => { if (result && my === run) deliver(result.getText()) },
    )
    if (my !== run) { try { controls.stop() } catch (e) { /* noop */ } return }
    zxingControls = controls
  }

  async function start() {
    if (status.value === 'starting' || status.value === 'scanning') return
    const my = ++run
    status.value = 'starting'
    error.value = ''
    try {
      if ('BarcodeDetector' in window) {
        try { await startNative(my) } catch (e) {
          stopCamera() // release a stream the native path got before failing
          if (my !== run) return
          await startZxing(my)
        }
      } else {
        await startZxing(my)
      }
      if (my !== run) { stopCamera(); return }
      status.value = 'scanning'
    } catch (e) {
      if (my !== run) return
      status.value = 'error'
      if (e instanceof ScannerLoadError) error.value = LOAD_ERROR
      else if (e.name === 'NotAllowedError') error.value = 'Camera permission was denied.'
      else if (!window.isSecureContext) error.value = 'Camera needs HTTPS. Use manual entry below, or open HomeHoard over HTTPS / Home Assistant.'
      else error.value = 'Could not start the camera: ' + (e.message || e.name)
    }
  }

  onBeforeUnmount(() => { run++; stopCamera() })

  return { video, status, error, engine, start, stop }
}