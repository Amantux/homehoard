// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

let members, invitations, membersError

vi.mock('../api', () => ({
  api: {
    get: vi.fn(async (url) => {
      if (url === '/groups/members') {
        if (membersError) throw membersError
        return members
      }
      if (url === '/groups/invitations') return invitations
      return {}
    }),
    post: vi.fn(async () => ({})),
    put: vi.fn(async () => ({})),
    del: vi.fn(async () => ''),
  },
}))

const { api } = await import('../api')
const { useUI } = await import('../stores/ui')
const { useAuth } = await import('../stores/auth')
const Household = (await import('./Household.vue')).default

// Shapes as GET /groups/members and /groups/invitations return them (api/groups.py).
const member = (o = {}) => ({ id: 'u2', name: 'Sam', email: 'sam@example.com', isOwner: false,
  ha: false, builtIn: false, createdAt: '2026-11-01T09:00:00+00:00', ...o })
const ME = member({ id: 'u1', name: 'Alex', email: 'alex@example.com', isOwner: true })

describe('the Household page', () => {
  let wrapper, ui, auth
  beforeEach(() => {
    vi.clearAllMocks()
    members = [ME, member()]
    invitations = []
    membersError = null
  })
  afterEach(() => wrapper?.unmount())

  async function mountPage({ authDisabled = false } = {}) {
    const pinia = createPinia()
    setActivePinia(pinia)
    auth = useAuth()
    auth.user = { id: 'u1', name: 'Alex', groupName: 'Alex’s Group' }
    auth.authDisabled = authDisabled
    ui = useUI()
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/:rest(.*)*', component: { render: () => null } }],
    })
    router.push('/household')
    await router.isReady()
    wrapper = mount(Household, { global: { plugins: [pinia, router] }, attachTo: document.body })
    await flushPromises()
  }
  const row = (name) => wrapper.findAll('tbody tr').find((r) => r.text().includes(name))
  const btn = (scope, label) => scope.findAll('button').find((b) => b.text().trim() === label)
  async function answer(ok) {
    await flushPromises()
    ui.resolveConfirm(ok)
    await flushPromises()
  }

  it('links to who has what, also for a member who is not an owner', async () => {
    membersError = Object.assign(new Error('no'), { status: 403 })
    await mountPage()
    expect(wrapper.find('a[href="/checkouts"]').text()).toBe('Checked out')
  })

  it('resets the password of a member after a yes, and shows it until Done', async () => {
    await mountPage()
    api.post.mockResolvedValueOnce({ temporaryPassword: 'ABCD-EFGH' })
    await btn(row('Sam'), 'Reset password').trigger('click')
    await flushPromises()
    expect(ui.confirmRequest.body).toContain('signed out')
    await answer(false)
    expect(api.post).not.toHaveBeenCalled()
    await btn(row('Sam'), 'Reset password').trigger('click')
    await answer(true)
    expect(api.post).toHaveBeenCalledWith('/groups/members/u2/reset-password', {})
    expect(wrapper.text()).toContain('ABCD-EFGH')
    expect(wrapper.text()).toContain('sam@example.com')
    expect(document.activeElement).toBe(wrapper.get('.hh-temporary').element)
    await btn(wrapper, 'Done').trigger('click')
    expect(wrapper.text()).not.toContain('ABCD-EFGH')
  })

  it('offers no reset for yourself, another owner, a Home Assistant user or with auth off', async () => {
    members = [ME, member({ id: 'u3', name: 'Olga', isOwner: true }), member({ id: 'u4', name: 'Hal', ha: true }),
      member({ id: 'u5', name: 'Local', builtIn: true })]
    await mountPage()
    expect(btn(wrapper, 'Reset password')).toBeUndefined()
    wrapper.unmount()
    members = [ME, member()]
    await mountPage({ authDisabled: true })
    expect(btn(wrapper, 'Reset password')).toBeUndefined()
  })

  it('lists members with their role and marks you', async () => {
    await mountPage()
    expect(wrapper.findAll('tbody tr')).toHaveLength(2)
    expect(row('Alex').text()).toContain('alex@example.com')
    expect(row('Alex').text()).toContain('Owner')
    expect(row('Alex').text()).toContain('You')
    expect(row('Sam').text()).toContain('Member')
    expect(row('Sam').text()).not.toContain('You')
  })

  it('makes a member an owner through PUT …/owner, after a confirm naming them', async () => {
    await mountPage()
    await btn(row('Sam'), 'Make owner').trigger('click')
    await flushPromises()
    expect(ui.confirmRequest.title).toBe('Make Sam an owner?')
    ui.resolveConfirm(true)
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith('/groups/members/u2/owner', { isOwner: true })
  })

  it('revokes owner status with isOwner false', async () => {
    members = [ME, member({ isOwner: true })]
    await mountPage()
    await btn(row('Sam'), 'Remove owner status').trigger('click')
    await answer(true)
    expect(api.put).toHaveBeenCalledWith('/groups/members/u2/owner', { isOwner: false })
  })

  it('removes a member with DELETE, only once confirmed, and says what it means', async () => {
    await mountPage()
    await btn(row('Sam'), 'Remove').trigger('click')
    await flushPromises()
    expect(ui.confirmRequest.title).toBe('Remove Sam from this household?')
    expect(ui.confirmRequest.body).toContain('deletes their account, API keys and vault access')
    expect(ui.confirmRequest.body).toContain('Their items stay')
    expect(ui.confirmRequest.danger).toBe(true)
    ui.resolveConfirm(false)
    await flushPromises()
    expect(api.del).not.toHaveBeenCalled()

    await btn(row('Sam'), 'Remove').trigger('click')
    await answer(true)
    expect(api.del).toHaveBeenCalledWith('/groups/members/u2')
  })

  it('disables removing yourself and demoting the last owner, with a reason', async () => {
    await mountPage()
    const remove = btn(row('Alex'), 'Remove')
    const stepDown = btn(row('Alex'), 'Step down')
    expect(remove.attributes('disabled')).toBeDefined()
    expect(stepDown.attributes('disabled')).toBeDefined()
    expect(stepDown.attributes('title')).toMatch(/make another member an owner first/i)
    expect(row('Alex').text()).toMatch(/Only owner/)
    // The other member's actions stay available.
    expect(btn(row('Sam'), 'Remove').attributes('disabled')).toBeUndefined()
  })

  it('disables removing the last owner even when it is not you', async () => {
    members = [member({ id: 'u1', name: 'Alex', isOwner: false }), member({ isOwner: true })]
    await mountPage()
    expect(btn(row('Sam'), 'Remove').attributes('disabled')).toBeDefined()
    expect(btn(row('Sam'), 'Remove owner status').attributes('disabled')).toBeDefined()
  })

  it('lets you step down once another owner exists', async () => {
    members = [ME, member({ isOwner: true })]
    await mountPage()
    expect(btn(row('Alex'), 'Step down').attributes('disabled')).toBeUndefined()
    expect(btn(row('Alex'), 'Remove').attributes('disabled')).toBeDefined() // still yourself
  })

  it('disables removing the built-in local account', async () => {
    members = [ME, member({ id: 'u3', name: 'Local', email: 'local@easyinventory', builtIn: true })]
    await mountPage()
    expect(btn(row('Local'), 'Remove').attributes('disabled')).toBeDefined()
  })

  it('shows a member the owners-only state, not an error, on a 403', async () => {
    membersError = Object.assign(new Error('forbidden'), { status: 403 })
    await mountPage()
    expect(wrapper.text()).toContain('Only household owners can manage members')
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(api.get).not.toHaveBeenCalledWith('/groups/invitations')
  })

  it('creates an invitation and shows the code once, then never again', async () => {
    api.post.mockResolvedValueOnce({ id: 'i1', token: 'SECRET-CODE', uses: 3,
      expiresAt: '2027-01-01T00:00:00+00:00' })
    await mountPage()
    const [uses, days] = wrapper.findAll('form input')
    await uses.setValue('3')
    await days.setValue('14')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/groups/invitations', { uses: 3, expiresAt: 14 })
    expect(wrapper.text()).toContain('SECRET-CODE')
    expect(wrapper.text()).toMatch(/shows it only once/)
    expect(wrapper.text()).toContain('Invitation code')
    await btn(wrapper, 'Done').trigger('click')
    expect(wrapper.text()).not.toContain('SECRET-CODE')
  })

  it('refuses out-of-range invitation values before calling the server', async () => {
    await mountPage()
    const [uses] = wrapper.findAll('form input')
    await uses.setValue('51')
    expect(wrapper.text()).toContain('Enter 1 to 50 uses.')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(api.post).not.toHaveBeenCalled()
  })

  it('revokes an invitation with DELETE after a confirm', async () => {
    invitations = [{ id: 'i9', uses: 2, expiresAt: '2999-01-01T00:00:00+00:00',
      createdAt: '2026-12-01T00:00:00+00:00' }]
    await mountPage()
    await btn(wrapper, 'Revoke').trigger('click')
    await answer(true)
    expect(api.del).toHaveBeenCalledWith('/groups/invitations/i9')
  })

  it('offers Delete, not Revoke, for a code that nobody can use, and says why', async () => {
    const base = { expiresAt: '2999-01-01T00:00:00+00:00', createdAt: '2026-12-01T00:00:00+00:00' }
    invitations = [{ ...base, id: 'used', uses: 0 }, { ...base, id: 'old', uses: 1, expiresAt: '2020-01-01T00:00:00+00:00' }]
    await mountPage()
    const cells = wrapper.findAll('.hh-invites tbody tr').map((r) => r.findAll('td').map((c) => c.text()))
    expect(cells[0][1]).not.toContain('Used up')
    expect(cells[0][2]).toBe('Used up')
    expect(cells[1][1]).toContain('Expired')
    expect(btn(wrapper, 'Revoke')).toBeUndefined()
    await btn(wrapper, 'Delete').trigger('click')
    await flushPromises()
    expect(api.del).toHaveBeenCalledWith('/groups/invitations/used')
  })

  it('Delete also removes the code of that invitation from the page', async () => {
    const made = { id: 'new', uses: 1, expiresAt: '2999-01-01T00:00:00+00:00', createdAt: '2026-12-01T00:00:00+00:00' }
    const other = { ...made, id: 'other', uses: 0 }
    invitations = [other]
    api.post.mockResolvedValue({ ...made, token: 'SECRETCODE' })
    await mountPage()
    invitations = [other, { ...made, uses: 0 }] // somebody used it before the list came
    await btn(wrapper, 'Create invitation').trigger('click')
    await flushPromises()
    const rowDelete = (n) => wrapper.findAll('.hh-invites tbody tr button')[n]
    await rowDelete(0).trigger('click') // another one: the code stays
    await flushPromises()
    expect(wrapper.text()).toContain('SECRETCODE')
    await rowDelete(1).trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toContain('SECRETCODE')
  })

  it('teaches what an invitation is when there are none', async () => {
    await mountPage()
    expect(wrapper.text()).toContain('No invitations')
  })

  it('hides invitations under Home Assistant / open mode, and explains why', async () => {
    await mountPage({ authDisabled: true })
    expect(wrapper.find('form').exists()).toBe(false)
    expect(wrapper.text()).toMatch(/Home Assistant signs people in/)
    expect(api.get).not.toHaveBeenCalledWith('/groups/invitations')
  })

  it('shows the server message as a persistent error toast when an action fails', async () => {
    api.del.mockRejectedValueOnce(Object.assign(new Error('that is the last owner of this household'), { status: 409 }))
    await mountPage()
    await btn(row('Sam'), 'Remove').trigger('click')
    await answer(true)
    expect(ui.toasts.at(-1)).toMatchObject({ type: 'error', message: 'that is the last owner of this household' })
  })
})
