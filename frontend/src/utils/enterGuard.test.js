// @vitest-environment happy-dom
import { it, expect, vi } from 'vitest'
import { installEnterGuard } from './enterGuard'

it('an Enter that went down on another element does not submit a field', () => {
  document.body.innerHTML = '<button></button><input>'
  const [button, input] = document.body.children
  const submit = vi.fn()
  input.addEventListener('keyup', submit)
  installEnterGuard()
  const key = (el, type) => el.dispatchEvent(new KeyboardEvent(type, { key: 'Enter', bubbles: true }))
  key(button, 'keydown')
  key(input, 'keyup')
  expect(submit).not.toHaveBeenCalled()
  key(input, 'keydown')
  key(input, 'keyup')
  expect(submit).toHaveBeenCalledTimes(1)
})
