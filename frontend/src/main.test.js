// @vitest-environment happy-dom
import { it, expect, vi } from 'vitest'

const submit = vi.fn()
vi.mock('./router', () => ({ default: { install() {} } }))
vi.mock('./App.vue', async () => {
  const { h } = await import('vue')
  return { default: { render: () => [h('button'), h('input', { onKeyup: submit })] } }
})

it('the app starts with the Enter guard on', async () => {
  document.body.innerHTML = '<div id="app"></div>'
  await import('./main')
  const key = (sel, type) => document.querySelector(sel)
    .dispatchEvent(new KeyboardEvent(type, { key: 'Enter', bubbles: true }))
  key('button', 'keydown')
  key('input', 'keyup') // the focus moved while the key was down
  expect(submit).not.toHaveBeenCalled()
  key('input', 'keydown')
  key('input', 'keyup')
  expect(submit).toHaveBeenCalledTimes(1)
})
