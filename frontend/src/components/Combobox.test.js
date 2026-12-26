// @vitest-environment happy-dom
import { describe, it, expect, vi, afterEach } from 'vitest'
import { mount } from '@vue/test-utils'
import Combobox from './Combobox.vue'

const OPTIONS = [
  { id: 'a', label: 'Garage' },
  { id: 'b', label: 'Garden shed' },
  { id: 'c', label: 'Attic' },
]

describe('Combobox', () => {
  let wrapper
  afterEach(() => {
    wrapper?.unmount()
    vi.useRealTimers()
  })

  const input = () => wrapper.get('[role="combobox"]')

  it('remote mode emits one trimmed search per typed change and does not filter locally', async () => {
    wrapper = mount(Combobox, { props: { options: OPTIONS, remote: true } })
    await input().trigger('focus')
    // Options are already present, so focus must not emit a seed search.
    expect(wrapper.emitted('search')).toBeUndefined()

    await input().setValue('  gar ')
    expect(wrapper.emitted('search')).toEqual([['gar']])
    // The parent owns matching in remote mode: non-matching options stay listed.
    expect(wrapper.findAll('[role="option"]')).toHaveLength(3)
  })

  it('ArrowDown + Enter selects the second option and emits update:modelValue', async () => {
    wrapper = mount(Combobox, { props: { options: OPTIONS } })
    await input().trigger('focus')
    await input().trigger('keydown', { key: 'ArrowDown' })
    await input().trigger('keydown', { key: 'ArrowDown' })
    await input().trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('update:modelValue')).toEqual([['b']])
    expect(input().attributes('aria-expanded')).toBe('false')
  })

  it('blur with no selection leaves the model alone and closes the listbox', async () => {
    vi.useFakeTimers()
    wrapper = mount(Combobox, {
      props: { options: OPTIONS, modelValue: 'c' },
      attachTo: document.body,
    })
    await input().trigger('focus')
    expect(input().attributes('aria-expanded')).toBe('true')
    expect(wrapper.find('[role="listbox"]').exists()).toBe(true)

    await input().trigger('focusout')
    await vi.advanceTimersByTimeAsync(200)

    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    expect(input().attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('[role="listbox"]').exists()).toBe(false)
    expect(input().element.value).toBe('Attic')
  })

  it('allowCreate offers a create row for unmatched text and Enter emits create', async () => {
    wrapper = mount(Combobox, { props: { options: OPTIONS, allowCreate: true, createNoun: 'location' } })
    await input().trigger('focus')
    await input().setValue('Cellar')
    const row = wrapper.get('.combo-create')
    expect(row.text()).toContain('Create location')
    expect(row.text()).toContain('Cellar')

    // setValue highlights row 0 (no match -> only the create row exists).
    await input().trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('create')).toEqual([['Cellar']])
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
  })

  async function typeAndLeave(text, props = {}) {
    vi.useFakeTimers()
    wrapper = mount(Combobox, { props: { options: OPTIONS, ...props }, attachTo: document.body })
    await input().trigger('focus')
    await input().setValue(text)
    await input().trigger('focusout')
    await vi.advanceTimersByTimeAsync(200)
  }

  it('text that names one option selects it on leaving the field, whatever the case and spaces', async () => {
    await typeAndLeave(' garden  SHED ')
    expect(wrapper.emitted('update:modelValue')).toEqual([['b']])
    expect(wrapper.find('.combo-pending').exists()).toBe(false)
  })

  it('a nested place is found by its own name, not only by its path', async () => {
    await typeAndLeave('kitchen', { options: [{ id: 'k', label: 'House › Kitchen', name: 'Kitchen' }] })
    expect(wrapper.emitted('update:modelValue')).toEqual([['k']])
  })

  it('two places with the same name are not guessed between', async () => {
    await typeAndLeave('Shelf', { allowCreate: true, createNoun: 'location', options: [
      { id: '1', label: 'Garage › Shelf', name: 'Shelf' }, { id: '2', label: 'Attic › Shelf', name: 'Shelf' }] })
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    expect(wrapper.get('.combo-pending').text()).toContain('More than one location')
    expect(input().element.value).toBe('Shelf')
  })

  it('unknown text stays in the field, with one tap to create it, and the old selection goes', async () => {
    await typeAndLeave('Cellar', { allowCreate: true, createNoun: 'location', modelValue: 'c' })
    expect(input().element.value).toBe('Cellar')
    expect(wrapper.emitted('update:modelValue')).toEqual([['']])
    expect(wrapper.vm.resolve()).toBe(false)
    await wrapper.get('.combo-pending button').trigger('click')
    expect(wrapper.emitted('create')).toEqual([['Cellar']])
    // Still there until the parent selects the new place: a failed save loses nothing.
    expect(input().element.value).toBe('Cellar')
    await wrapper.setProps({ creating: true })
    expect(wrapper.get('.combo-pending button').attributes('disabled')).toBeDefined()
    await wrapper.setProps({ options: [...OPTIONS, { id: 'n', label: 'Cellar' }], modelValue: 'n' })
    expect(wrapper.find('.combo-pending').exists()).toBe(false)
  })

  it('without create, unknown text says to select from the list', async () => {
    await typeAndLeave('Red')
    expect(wrapper.get('.combo-pending').text()).toBe('“Red” is not in the list. Select one from the list.')
  })

  it('text left before the options load is matched when they arrive', async () => {
    await typeAndLeave('Attic', { options: [] })
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    await wrapper.setProps({ options: OPTIONS })
    expect(wrapper.emitted('update:modelValue')).toEqual([['c']])
  })

  it('Enter on partial text takes the match, and never creates while one exists', async () => {
    wrapper = mount(Combobox, { props: { options: OPTIONS, allowCreate: true } })
    await input().trigger('focus')
    await input().setValue('Gar')
    expect(wrapper.get('.combo-create').text()).toContain('New')
    await wrapper.get('.combo-create').trigger('mouseenter') // the pointer only rests there
    await input().trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('update:modelValue')).toEqual([['a']])
    expect(wrapper.emitted('create')).toBeUndefined()
  })

  it('Enter prefers the exact match over an earlier partial one', async () => {
    wrapper = mount(Combobox, { props: { options: [{ id: '1', label: 'Garden shed' }, { id: '2', label: 'Shed' }] } })
    await input().trigger('focus')
    await input().setValue('shed')
    await input().trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('update:modelValue')).toEqual([['2']])
  })

  it('the list is not a Tab stop', async () => {
    wrapper = mount(Combobox, { props: { options: OPTIONS } })
    await input().trigger('focus')
    expect(wrapper.get('[role="listbox"]').attributes('tabindex')).toBe('-1')
  })

  it('Tab settles the text at once, before the focus moves', async () => {
    wrapper = mount(Combobox, { props: { options: OPTIONS } })
    await input().trigger('focus')
    await input().setValue('attic')
    input().trigger('keydown', { key: 'Tab' })
    expect(wrapper.emitted('update:modelValue')).toEqual([['c']])
  })

  it('the clear button names its field', () => {
    wrapper = mount(Combobox, { props: { options: OPTIONS, modelValue: 'a', createNoun: 'location' } })
    expect(wrapper.get('.combo-clear').attributes('aria-label')).toBe('Clear location')
  })

  it('a name that a nested place has comes first; a new one is offered last, as another one', async () => {
    wrapper = mount(Combobox, { props: { allowCreate: true, createNoun: 'location', options: [
      { id: 'x', label: 'Attic › Kitchen things', name: 'Kitchen things' }, { id: 'k', label: 'House › Kitchen', name: 'Kitchen' }] } })
    await input().trigger('focus')
    await input().setValue('Kitchen')
    expect(wrapper.findAll('[role="option"]').map((o) => o.text())).toEqual(
      ['House › Kitchen', 'Attic › Kitchen things', '＋ Create another location “Kitchen”New'])
    await input().trigger('keydown', { key: 'Enter' })
    expect(wrapper.emitted('update:modelValue')).toEqual([['k']])
  })

  it('a name that two places have asks to select one, and does not offer a third', async () => {
    await typeAndLeave('Shelf', { allowCreate: true, createNoun: 'location', options: [
      { id: '1', label: 'Garage › Shelf', name: 'Shelf' }, { id: '2', label: 'Attic › Shelf', name: 'Shelf' }] })
    expect(wrapper.find('.combo-pending button').exists()).toBe(false)
    wrapper.vm.resolve()
    await vi.advanceTimersByTimeAsync(10)
    expect(document.activeElement).toBe(input().element)
    expect(wrapper.find('.combo-pending').exists()).toBe(true) // the message stays
  })

  it('the focus goes to the field after Create, and the list stays closed', async () => {
    await typeAndLeave('Cellar', { allowCreate: true, createNoun: 'bin' })
    wrapper.get('.combo-pending button').element.focus()
    await wrapper.get('.combo-pending button').trigger('click')
    expect(document.activeElement).toBe(input().element)
    expect(input().attributes('aria-expanded')).toBe('false')
  })

  it('Escape closes the open list only: it does not reach the sheet', async () => {
    const outer = vi.fn()
    document.addEventListener('keydown', outer)
    wrapper = mount(Combobox, { props: { options: OPTIONS }, attachTo: document.body })
    await input().trigger('focus')
    await input().setValue('Gar')
    await input().trigger('keydown', { key: 'Escape' })
    expect(outer).not.toHaveBeenCalled()
    expect(input().element.value).toBe('Gar')
    await input().trigger('keydown', { key: 'Escape' })
    expect(outer).toHaveBeenCalledTimes(1)
    document.removeEventListener('keydown', outer)
  })

  it('keeps the list open while a pointer is down, so the pressed button does not move', async () => {
    vi.useFakeTimers()
    wrapper = mount(Combobox, { props: { options: OPTIONS }, attachTo: document.body })
    await input().trigger('focus')
    document.dispatchEvent(new Event('pointerdown'))
    await input().trigger('focusout')
    await vi.advanceTimersByTimeAsync(1000)
    expect(input().attributes('aria-expanded')).toBe('true')
    document.dispatchEvent(new Event('pointerup'))
    await vi.advanceTimersByTimeAsync(10)
    expect(input().attributes('aria-expanded')).toBe('false')
  })

  it('does not offer create when the text exactly matches an option', async () => {
    wrapper = mount(Combobox, { props: { options: OPTIONS, allowCreate: true } })
    await input().trigger('focus')
    await input().setValue('garage')
    expect(wrapper.find('.combo-create').exists()).toBe(false)
  })

  it('two options with the same name show how they differ', async () => {
    wrapper = mount(Combobox, { props: { options: [
      { id: 'a', label: 'Garage', detail: '3 items' }, { id: 'b', label: 'Garage', detail: '0 items' },
    ] } })
    await input().trigger('focus')
    expect(wrapper.findAll('[role="option"]').map((o) => o.text())).toEqual(['Garage3 items', 'Garage0 items'])
  })
})
