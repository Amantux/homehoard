// @vitest-environment happy-dom
// Stored photos, downloads and videos with sign-in on: the token must go with the
// request, and a stored HTML or SVG file must not keep a type that can run as a page.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { setToken, setUnauthorizedHook, getToken } from '../api'
import { useUI } from '../stores/ui'
import FileImage from './FileImage.vue'
import FileLink from './FileLink.vue'
import FileVideo from './FileVideo.vue'

const TOKEN = 'Bearer t1'
let observers, blobs, revoked, wrappers
const show = () => { for (const o of [...observers]) o.cb([{ isIntersecting: true }]) }
const reply = (type = 'image/png', status = 200) => new Response(status === 200 ? 'data' : '{"error":"No."}', { status, headers: { 'Content-Type': type } })
const put = (component, props, slots) => {
  const w = mount(component, { props, slots, attachTo: document.body })
  wrappers.push(w)
  return w
}
const photo = (props = {}) => put(FileImage, { path: '/documents/a?thumb=1', ...props }, { default: '<i>none</i>' })

beforeEach(() => {
  setActivePinia(createPinia())
  setToken(TOKEN)
  observers = new Set(); blobs = []; revoked = []; wrappers = []
  vi.stubGlobal('IntersectionObserver', class {
    constructor(cb) { this.cb = cb }
    observe() { observers.add(this) }
    disconnect() { observers.delete(this) }
  })
  vi.stubGlobal('fetch', vi.fn(async () => reply()))
  vi.spyOn(URL, 'createObjectURL').mockImplementation((b) => `blob:${blobs.push(b)}`)
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation((u) => revoked.push(u))
})
afterEach(() => {
  wrappers.forEach((w) => w.unmount())
  setToken(null); setUnauthorizedHook(null)
  vi.restoreAllMocks(); vi.unstubAllGlobals()
})

describe('FileImage', () => {
  it('sends the token, but only when the photo is near the screen', async () => {
    const w = photo()
    await flushPromises()
    expect(fetch).not.toHaveBeenCalled()
    show()
    await flushPromises()
    expect(fetch).toHaveBeenCalledTimes(1)
    const [url, init] = fetch.mock.calls[0]
    expect(url).toMatch(/\/api\/v1\/documents\/a\?thumb=1$/)
    expect(init.headers.Authorization).toBe(TOKEN)
    expect(w.find('img').attributes('src')).toBe('blob:1')
  })

  it('without a token uses the plain address', async () => {
    setToken(null)
    const w = photo()
    await flushPromises()
    expect(w.find('img').attributes('src')).toMatch(/\/api\/v1\/documents\/a\?thumb=1$/)
    expect(fetch).not.toHaveBeenCalled()
  })

  it('releases the blob when the photo changes and when it goes away', async () => {
    const w = photo({ eager: true })
    await flushPromises()
    await w.setProps({ path: '/documents/b' })
    await flushPromises()
    expect(revoked).toEqual(['blob:1'])
    expect(w.find('img').attributes('src')).toBe('blob:2')
    w.unmount()
    expect(revoked).toEqual(['blob:1', 'blob:2'])
  })

  it('ignores an answer that comes after a change or after it is gone', async () => {
    const answers = []
    fetch.mockImplementation(() => new Promise((r) => answers.push(r)))
    const w = photo({ eager: true })
    await flushPromises()
    await w.setProps({ path: '/documents/b' })
    await flushPromises()
    expect(fetch.mock.calls[0][1].signal.aborted).toBe(true)
    answers[1](reply())
    await flushPromises()
    answers[0](reply())
    await flushPromises()
    expect(blobs).toHaveLength(1)
    expect(w.find('img').attributes('src')).toBe('blob:1')

    await w.setProps({ path: '/documents/c' })
    await flushPromises()
    w.unmount()
    answers[2](reply())
    await flushPromises()
    expect(blobs).toHaveLength(1)
  })

  it('loads at most four at once, and skips those that are gone before their turn', async () => {
    const answers = []
    fetch.mockImplementation(() => new Promise((r) => answers.push(r)))
    const all = Array.from({ length: 10 }, (_, i) => photo({ path: `/documents/${i}`, eager: true }))
    await flushPromises()
    expect(fetch).toHaveBeenCalledTimes(4)
    all.slice(4, 9).forEach((w) => w.unmount())
    answers.forEach((a) => a(reply()))
    await flushPromises()
    expect(fetch).toHaveBeenCalledTimes(5)
    expect(fetch.mock.calls[4][0]).toMatch(/documents\/9$/)
    answers[4](reply())
    await flushPromises()
  })

  it('shows the placeholder when the photo cannot load, and tries a new one', async () => {
    fetch.mockResolvedValueOnce(reply('application/json', 404))
    const w = photo({ eager: true })
    await flushPromises()
    expect(w.find('img').exists()).toBe(false)
    expect(w.text()).toBe('none')
    expect(w.vm.settled).toBe(true)
    await w.setProps({ path: '/documents/b', eager: false })
    await flushPromises()
    show()
    await flushPromises()
    expect(w.find('img').attributes('src')).toBe('blob:1')
  })

  it('does not take the error of an empty <img> (Safari) for a failure', async () => {
    const w = photo()
    await w.find('img').trigger('error')
    show()
    await flushPromises()
    expect(w.find('img').attributes('src')).toBe('blob:1')
    await w.find('img').trigger('error')
    expect(w.text()).toBe('none')
  })

  it('ends the session on a 401, like every other request', async () => {
    const ended = vi.fn()
    setUnauthorizedHook(ended)
    fetch.mockImplementation(async () => reply('application/json', 401))
    photo({ eager: true }); photo({ eager: true })
    await flushPromises()
    expect(ended).toHaveBeenCalledTimes(1)
    expect(getToken()).toBeNull()
  })

  it.each(['text/html; charset=utf-8', 'image/svg+xml', 'application/xhtml+xml', 'text/xml', ''])(
    'does not keep the type %j', async (type) => {
      fetch.mockResolvedValueOnce({ ok: true, status: 200, headers: new Headers(), blob: async () => new Blob(['<script>1</script>'], { type }) })
      photo({ eager: true })
      await flushPromises()
      expect(blobs[0].type).toBe('application/octet-stream')
    })

  it('keeps the type of a photo', async () => {
    photo({ eager: true })
    await flushPromises()
    expect(blobs[0].type).toBe('image/png')
  })
})

describe('FileLink', () => {
  const link = () => put(FileLink, { path: '/documents/a', name: 'manual.html' })

  it('fetches with the token and saves the file under its name, as plain bytes', async () => {
    fetch.mockResolvedValueOnce(reply('text/html'))
    let saved
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function () { saved = [this.href, this.download] })
    const w = link()
    const click = new MouseEvent('click', { bubbles: true, cancelable: true })
    w.element.dispatchEvent(click)
    await flushPromises()
    expect(click.defaultPrevented).toBe(true)
    expect(fetch.mock.calls[0][1].headers.Authorization).toBe(TOKEN)
    expect(saved).toEqual(['blob:1', 'manual.html'])
    expect(blobs[0].type).toBe('application/octet-stream')
    expect(revoked).toEqual(['blob:1'])
  })

  it('tells the user when the file cannot be downloaded', async () => {
    fetch.mockResolvedValueOnce(reply('application/json', 404))
    const w = link()
    await w.trigger('click')
    await flushPromises()
    expect(useUI().toasts.map((t) => t.message)).toEqual(['Cannot download the file. No.'])
    expect(w.text()).toBe('Download ↓')
  })

  it('without a token leaves the link to the browser', async () => {
    setToken(null)
    const w = link()
    w.element.addEventListener('click', (e) => { expect(e.defaultPrevented).toBe(false); e.preventDefault() })
    await w.trigger('click')
    expect(fetch).not.toHaveBeenCalled()
    expect(w.attributes('href')).toMatch(/\/api\/v1\/documents\/a$/)
  })
})

describe('FileVideo', () => {
  const video = () => put(FileVideo, { path: '/videos/v/stream', name: 'clip.mp4' })

  it('fetches with the token when the user selects Play', async () => {
    fetch.mockResolvedValueOnce(reply('video/mp4'))
    const w = video()
    await flushPromises()
    expect(fetch).not.toHaveBeenCalled()
    await w.find('button').trigger('click')
    await flushPromises()
    expect(fetch.mock.calls[0][1].headers.Authorization).toBe(TOKEN)
    expect(w.find('video').attributes('src')).toBe('blob:1')
  })

  it('offers the download when the browser cannot play it', async () => {
    const w = video()
    await w.find('button').trigger('click')
    await flushPromises()
    await w.find('video').trigger('error')
    expect(w.find('[role=alert]').text()).toContain('Cannot play this video here')
    expect(w.find('a').text()).toBe('Download ↓')
  })

  it('without a token streams from the plain address', async () => {
    setToken(null)
    const w = video()
    await flushPromises()
    expect(w.find('video').attributes('src')).toMatch(/\/api\/v1\/videos\/v\/stream$/)
    expect(fetch).not.toHaveBeenCalled()
  })
})
