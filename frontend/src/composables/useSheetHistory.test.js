// @vitest-environment happy-dom
import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { defineComponent, h, ref } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'
import BaseModal from '../components/BaseModal.vue'
import ConfirmDialog from '../components/ConfirmDialog.vue'
import { useUI } from '../stores/ui'

// Real timers: the composable gives way to the browser with setTimeout(0).
const settle = async () => { await new Promise((r) => setTimeout(r, 25)); await flushPromises() }

describe('a sheet and the browser history', () => {
  let router
  let wrapper
  let open
  let dirty
  let ui
  const path = () => router.currentRoute.value.path

  beforeEach(async () => {
    router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/:rest(.*)*', component: { render: () => null } }],
    })
    await router.push('/')
    await router.push('/items')
    open = ref(false)
    dirty = ref(false)
    const Host = defineComponent(() => () => [
      open.value && h(BaseModal, { ariaLabel: 'Sheet', dirty: dirty.value, onClose: () => { open.value = false } },
        { default: () => h('button', 'x') }),
      h(ConfirmDialog),
    ])
    const pinia = createPinia()
    wrapper = mount(Host, { global: { plugins: [pinia, router] }, attachTo: document.body })
    ui = useUI(pinia)
    open.value = true
    await settle()
  })
  afterEach(async () => { wrapper.unmount(); await settle() })

  it('Back closes the sheet and stays on the page; the next Back leaves', async () => {
    router.back()
    await settle()
    expect(open.value).toBe(false)
    expect(path()).toBe('/items')
    router.back()
    await settle()
    expect(path()).toBe('/')
  })

  it('closing another way takes the extra entry off again', async () => {
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await settle()
    expect(open.value).toBe(false)
    router.back()
    await settle()
    expect(path()).toBe('/')
  })

  it('with typed data Back asks; Keep editing keeps the sheet and its entry', async () => {
    dirty.value = true
    await settle()
    router.back()
    await settle()
    expect(open.value).toBe(true)
    expect(ui.confirmRequest).toBeTruthy()
    router.back() // Back on the question means "keep editing"
    await settle()
    expect(ui.confirmRequest).toBeNull()
    expect(open.value).toBe(true)
    expect(path()).toBe('/items')

    router.back()
    await settle()
    ui.resolveConfirm(true)
    await settle()
    expect(open.value).toBe(false)
    expect(path()).toBe('/items')
    router.back()
    await settle()
    expect(path()).toBe('/')
  })

  it('a navigation closes the sheet, and Back from the new page skips the entry', async () => {
    router.push('/bins')
    await settle()
    expect(open.value).toBe(false)
    expect(path()).toBe('/bins')
    router.back()
    await settle()
    expect(path()).toBe('/items')
    router.back()
    await settle()
    expect(path()).toBe('/')
  })

  it('close, then navigate, is one step too (a view that saves and opens the record)', async () => {
    open.value = false
    router.push('/bins/1?tab=x')
    await settle()
    expect(router.currentRoute.value.fullPath).toBe('/bins/1?tab=x')
    router.back()
    await settle()
    expect(path()).toBe('/items')
  })

  it('a navigation with typed data asks first, and goes on after Discard', async () => {
    dirty.value = true
    await settle()
    router.push('/bins')
    await settle()
    expect(path()).toBe('/items')
    expect(open.value).toBe(true)
    ui.resolveConfirm(true)
    await settle()
    expect(open.value).toBe(false)
    expect(path()).toBe('/bins')
  })
})
