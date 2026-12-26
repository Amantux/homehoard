// Continuous camera scanning, shared by the scanner modal and the stocktake page:
// the native BarcodeDetector when the browser has it, ZXing otherwise.
//
//   const { status, error, engine, start, stop, onCode } =
//     useCameraScanner({ video, handle, onError })
//
// `video` is the ref of the <video>, `handle(code, format)` gets each code once and
// `onError` whatever it throws. Call start() when the <video> is in the page; the
// camera stops by itself when the component goes away. onCode() is also the way in
// for a typed or pasted code, so both are treated alike.
import { ref, onBeforeUnmount } from 'vue'
import { prefetchZxing, resetZxing } from '../components/zxingPrefetch'

const ZXING_TIMEOUT_MS = 15000
export const LOAD_ERROR = 'Cannot load the scanner. Check your connection, then try again.'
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

const NATIVE_FORMATS = [
  'qr_code', 'ean_13', 'ean_8', 'upc_a', 'upc_e',
  'code_128', 'code_39', 'code_93', 'codabar', 'itf', 'data_matrix',
]

function tokenFromText(text) {
  const m = String(text).match(/\/t\/([^/?#\s]+)/)
  return m ? decodeURIComponent(m[1]) : String(text).trim()
}

export function useCameraScanner({ video, handle, onError }) {
  const status = ref('starting') // starting | scanning | error
  const error = ref('')
  const engine = ref('')

  let stream = null
  let raf = null
  let detector = null
  let zxingControls = null
  let zxingReader = null
  let lastCode = ''
  let lastAt = 0
  let busy = false
  // Set on unmount. Every await in the camera start path re-checks it, because a
  // getUserMedia/zxing start that resolves after close would otherwise leave the
  // camera running with nothing left to stop it.
  let disposed = false

  function stop() {
    if (raf) cancelAnimationFrame(raf)
    raf = null
    detector = null
    try { zxingControls?.stop() } catch (e) { /* noop */ }
    zxingControls = null
    if (stream) stream.getTracks().forEach((t) => t.stop())
    stream = null
  }

  // Every detected code funnels through here. Continuous: the camera keeps
  // running; we debounce the same code so one barcode isn't processed 30×/s.
  async function onCode(text, format) {
    const code = tokenFromText(text)
    if (!code) return
    const now = Date.now()
    if (code === lastCode && now - lastAt < 2500) return
    lastCode = code
    lastAt = now
    if (busy) return
    busy = true
    try {
      await handle(code, format)
    } catch (e) {
      onError(e)
    } finally {
      busy = false
    }
  }

  async function startNative() {
    const supported = await window.BarcodeDetector.getSupportedFormats()
    if (disposed) return
    const formats = NATIVE_FORMATS.filter((f) => supported.includes(f))
    if (!formats.length) throw new Error('no formats')
    detector = new window.BarcodeDetector({ formats })
    const s = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } })
    if (disposed) { s.getTracks().forEach((t) => t.stop()); return }
    stream = s
    video.value.srcObject = stream
    await video.value.play()
    if (disposed) { stop(); return }
    engine.value = 'native'
    loopNative()
  }
  async function loopNative() {
    if (!detector || !video.value) return
    try {
      const codes = await detector.detect(video.value)
      if (codes.length) onCode(codes[0].rawValue, codes[0].format)
    } catch (e) { /* frame not ready */ }
    raf = requestAnimationFrame(loopNative)
  }

  async function startZxing() {
    const { BrowserMultiFormatReader } = await loadZxing()
    if (disposed) return
    zxingReader = new BrowserMultiFormatReader()
    engine.value = 'zxing'
    const controls = await zxingReader.decodeFromConstraints(
      { video: { facingMode: 'environment' } },
      video.value,
      (result) => { if (result) onCode(result.getText()) },
    )
    if (disposed) { try { controls.stop() } catch (e) { /* noop */ } return }
    zxingControls = controls
  }

  async function start() {
    status.value = 'starting'
    error.value = ''
    try {
      if ('BarcodeDetector' in window) {
        try { await startNative() } catch (e) {
          stop() // release a stream the native path got before failing
          if (disposed) return
          await startZxing()
        }
      } else {
        await startZxing()
      }
      if (disposed) return
      status.value = 'scanning'
    } catch (e) {
      if (disposed) return
      status.value = 'error'
      if (e instanceof ScannerLoadError) error.value = LOAD_ERROR
      else if (e.name === 'NotAllowedError') error.value = 'The browser blocked the camera. Allow the camera for this page, then try again.'
      else if (!window.isSecureContext) error.value = 'The camera needs HTTPS. Open HomeHoard over HTTPS, or enter the code below.'
      else error.value = 'Cannot start the camera: ' + (e.message || e.name)
    }
  }

  onBeforeUnmount(() => {
    disposed = true
    stop()
  })

  return { status, error, engine, start, stop, onCode }
}
