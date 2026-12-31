// @vitest-environment happy-dom
import { describe, it, expect, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createRouter, createMemoryHistory } from 'vue-router'

const GettingStartedChecklist = (await import('./GettingStartedChecklist.vue')).default

function mountIt(props = {}) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: { template: '<div>home</div>' } },
      { path: '/items', component: { template: '<div>items</div>' } },
      { path: '/report', component: { template: '<div>report</div>' } },
    ],
  })
  router.push('/')
  const wrapper = mount(GettingStartedChecklist, {
    global: { plugins: [router] },
    props: { householdReady: true, itemCount: 0, ...props },
    attachTo: document.body,
  })
  return { wrapper, router }
}

describe('GettingStartedChecklist', () => {
  let wrapper
  afterEach(() => wrapper?.unmount())

  it('shows the three first-run steps with links when the household has no items', async () => {
    const { wrapper: w } = mountIt({ householdReady: false, itemCount: 0 })
    wrapper = w

    expect(wrapper.find('.gs-checklist').exists()).toBe(true)
    const steps = wrapper.findAll('.gs-step')
    expect(steps).toHaveLength(3)

    // One action link per pending step, pointing at the existing screen.
    const hrefs = wrapper.findAll('a').map((l) => l.attributes('href'))
    expect(hrefs).toEqual(['/login', '/items', '/report'])
  })

  it('hides the checklist once the household has items', async () => {
    const { wrapper: w } = mountIt({ householdReady: true, itemCount: 4 })
    wrapper = w

    expect(wrapper.find('.gs-checklist').exists()).toBe(false)
    expect(wrapper.findAll('.gs-step')).toHaveLength(0)
  })

  it('gives a member who joined no step that somebody else did, and names the household', () => {
    const { wrapper: w } = mountIt({ joined: true, householdName: 'Olga’s Group' })
    wrapper = w
    expect(wrapper.findAll('.gs-step')).toHaveLength(2)
    expect(wrapper.text()).not.toContain('Create your household')
    expect(wrapper.text()).toContain('0 of 2 steps done')
    expect(wrapper.text()).toContain('You joined the household “Olga’s Group”')
  })

  it('derives step completion from props and local report state', async () => {
    const { wrapper: w, router } = mountIt({ householdReady: true, itemCount: 0 })
    wrapper = w
    const steps = wrapper.findAll('.gs-step')
    expect(steps).toHaveLength(3)

    // Household exists -> step 1 complete (check, no action link).
    expect(steps[0].classes()).toContain('done')
    expect(steps[0].find('a').exists()).toBe(false)
    // No items yet -> step 2 still pending, with a link to the item add view.
    expect(steps[1].classes()).not.toContain('done')
    expect(steps[1].find('a').attributes('href')).toBe('/items')

    // Opening the inventory report completes step 3 (local component state).
    await router.push('/report')
    await flushPromises()
    expect(steps[2].classes()).toContain('done')
  })
})
