<script setup>
import { ref, computed, nextTick } from 'vue'
import { api } from '../api'
import { useAuth } from '../stores/auth'
import { useUI } from '../stores/ui'
import { useConfirm } from '../composables/useConfirm'
import { useLoader } from '../components/useLoader'
import EmptyState from '../components/EmptyState.vue'
import ErrorState from '../components/ErrorState.vue'
import Field from '../components/Field.vue'

const auth = useAuth()
const ui = useUI()
const confirm = useConfirm()

// Bounds the server enforces on an invitation (api/groups.py); mirrored here only
// so the form can say so before submitting. The server stays the authority.
const MAX_USES = 50
const MAX_DAYS = 30

const members = ref([])
const invitations = ref([])
// GET /groups/members is owner-only: a member gets a 403, which is a role, not a failure.
const notOwner = ref(false)
// With auth disabled (open mode / HA ingress) people are provisioned by Home
// Assistant, and there is no sign-in page for an invitee to use a code on.
const invitesApply = computed(() => !auth.authDisabled)

const { loading, error, reload, refresh } = useLoader(async () => {
  try {
    members.value = await api.get('/groups/members')
  } catch (e) {
    if (e.status === 403) { notOwner.value = true; return }
    throw e
  }
  notOwner.value = false
  if (invitesApply.value) invitations.value = await api.get('/groups/invitations')
})

const meId = computed(() => auth.user?.id)
const ownerCount = computed(() => members.value.filter((m) => m.isOwner).length)
const isLastOwner = (m) => m.isOwner && ownerCount.value <= 1

// Why the server would refuse removing / demoting this person (null = it won't).
function removeBlocked(m) {
  if (m.id === meId.value) return 'You cannot remove yourself.'
  if (m.builtIn) return 'You cannot remove this built-in account. Home Assistant uses it to connect.'
  if (isLastOwner(m)) return 'This is the only owner. Make another member an owner first.'
  return null
}
function demoteBlocked(m) {
  return isLastOwner(m) ? 'A household must have an owner. Make another member an owner first.' : null
}
// One visible reason per row (titles alone don't show on touch screens).
function rowHint(m) {
  if (isLastOwner(m)) return 'Only owner. Make another member an owner first.'
  if (m.id === meId.value) return 'You cannot remove yourself.'
  if (m.builtIn) return 'Home Assistant uses this built-in account.'
  return ''
}
function signIn(m) {
  if (m.ha) return 'Home Assistant'
  if (m.builtIn) return 'Built-in account'
  return m.email
}

const busyId = ref('')
async function act(m, run, success) {
  busyId.value = m.id
  try {
    await run()
    ui.toast(success)
    await refresh()
  } catch (e) {
    ui.error(e.message)
  } finally {
    busyId.value = ''
  }
}

async function setOwner(m, isOwner) {
  const self = m.id === meId.value
  const ok = await confirm(isOwner
    ? { title: `Make ${m.name} an owner?`,
        body: 'Owners can invite and remove people, change who is an owner and change household settings.',
        confirmLabel: 'Make owner' }
    : { title: self ? 'Step down as an owner?' : `Remove ${m.name}'s owner status?`,
        body: self
          ? 'You stay in this household as a member, but you cannot manage people or settings. Another owner can make you an owner again.'
          : `${m.name} stays in this household as a member, but cannot manage people or settings.`,
        confirmLabel: self ? 'Step down' : 'Remove owner status' })
  if (!ok) return
  await act(m, () => api.put(`/groups/members/${m.id}/owner`, { isOwner }),
    isOwner ? `${m.name} is now an owner` : (self ? 'You are no longer an owner' : `${m.name} is no longer an owner`))
}

async function removeMember(m) {
  const back = m.ha ? ' If they open HomeHoard from Home Assistant again, they become a member again.' : ''
  const ok = await confirm({
    title: `Remove ${m.name} from this household?`,
    body: `This deletes their account, API keys and vault access. Their items stay.${back}`,
    confirmLabel: 'Remove from household',
    danger: true,
  })
  if (!ok) return
  await act(m, () => api.del(`/groups/members/${m.id}`), `Removed ${m.name} from the household`)
}

// --- forgotten passwords ------------------------------------------------------

// Who has a HomeHoard password that an owner may reset (api/groups.py): not another
// owner's, and nobody's with auth disabled.
const canReset = (m) => invitesApply.value && !m.isOwner && !m.ha && !m.builtIn && m.id !== meId.value
// Like an invitation code: it exists only in the response, so it stays here until dismissed.
const temporary = ref(null)
const temporaryBox = ref(null)

async function resetPassword(m) {
  const ok = await confirm({
    title: `Reset the password of ${m.name}?`,
    body: `${m.name} is signed out on every device. You get a temporary password to give to them. They choose a new password when they sign in.`,
    confirmLabel: 'Reset password',
    danger: true,
  })
  if (!ok) return
  busyId.value = m.id
  try {
    const { temporaryPassword } = await api.post(`/groups/members/${m.id}/reset-password`, {})
    temporary.value = { name: m.name, email: m.email, password: temporaryPassword }
    await nextTick()
    temporaryBox.value?.focus()
  } catch (e) {
    ui.error(e.message)
  } finally {
    busyId.value = ''
  }
}

// --- invitations -------------------------------------------------------------

const form = ref({ uses: 1, days: 7 })
const fieldErrors = ref({})
const creating = ref(false)
// The code exists only in this response (the server keeps a hash), so it lives
// here until the owner dismisses it.
const created = ref(null)

function rangeError(v, max, unit) {
  if (v === '' || v === null || !Number.isInteger(Number(v))) return `Enter a whole number from 1 to ${max}.`
  if (Number(v) < 1 || Number(v) > max) return `Enter 1 to ${max} ${unit}.`
  return ''
}
const usesError = computed(() => fieldErrors.value.uses || rangeError(form.value.uses, MAX_USES, 'uses'))
const daysError = computed(() => fieldErrors.value.expiresAt || rangeError(form.value.days, MAX_DAYS, 'days'))

async function createInvite() {
  fieldErrors.value = {}
  if (usesError.value || daysError.value) return
  creating.value = true
  try {
    created.value = await api.post('/groups/invitations',
      { uses: Number(form.value.uses), expiresAt: Number(form.value.days) })
    await refresh()
  } catch (e) {
    if (e.fields && Object.keys(e.fields).length) fieldErrors.value = e.fields
    else ui.error(e.message)
  } finally {
    creating.value = false
  }
}

function copy(text, done) {
  const failed = () => ui.error('Cannot copy. Select the text and copy it yourself.')
  // No clipboard on a plain http address.
  if (!navigator.clipboard) return failed()
  return navigator.clipboard.writeText(text).then(() => ui.toast(done), failed)
}

const now = () => Date.now()
function inviteState(inv) {
  if (inv.uses <= 0) return 'Used up'
  if (inv.expiresAt && new Date(inv.expiresAt).getTime() < now()) return 'Expired'
  return ''
}
function day(v) {
  return v ? new Date(v).toLocaleDateString() : '—'
}

// A code that nobody can use any more is only a line in the list: no question first.
async function deleteInvite(inv) {
  revokingId.value = inv.id
  try {
    await api.del(`/groups/invitations/${inv.id}`)
    if (created.value?.id === inv.id) created.value = null
    ui.toast('Invitation deleted')
    await refresh()
  } catch (e) {
    ui.error(e.message)
  } finally {
    revokingId.value = ''
  }
}

const revokingId = ref('')
async function revoke(inv) {
  const ok = await confirm({
    title: 'Revoke this invitation?',
    body: `The code created ${day(inv.createdAt)} stops working immediately. People who joined with it stay.`,
    confirmLabel: 'Revoke',
    danger: true,
  })
  if (!ok) return
  revokingId.value = inv.id
  try {
    await api.del(`/groups/invitations/${inv.id}`)
    if (created.value?.id === inv.id) created.value = null
    ui.toast('Invitation revoked')
    await refresh()
  } catch (e) {
    ui.error(e.message)
  } finally {
    revokingId.value = ''
  }
}
</script>

<template>
  <div class="page-head"><h1>Household</h1></div>
  <p class="muted hh-lent">To see who has an item, open <router-link to="/checkouts">Checked out</router-link>.</p>

  <div v-if="loading" class="card"><div class="skeleton" style="height:200px"></div></div>
  <ErrorState v-else-if="error" :message="error" @retry="reload" />

  <div v-else-if="notOwner" class="card">
    <EmptyState icon="🔒" title="Only household owners can manage members"
                hint="To add or remove a member, ask an owner of this household." />
  </div>

  <template v-else>
    <div class="card card-flush">
      <div class="hh-head">
        <h2>Members</h2>
        <p class="muted m-0">People who share {{ auth.user?.groupName || 'this household' }}. Owners can
          invite people, remove them and make other members owners.</p>
      </div>
      <div v-if="temporary" ref="temporaryBox" class="hh-code hh-temporary" role="status" tabindex="-1">
        <p class="m-0"><strong>Copy this temporary password now. HomeHoard shows it only once.</strong></p>
        <div class="hh-code-row">
          <code class="hh-token">{{ temporary.password }}</code>
          <button class="secondary sm" @click="copy(temporary.password, 'Password copied')">Copy password</button>
        </div>
        <p class="muted txt-sm m-0">Give it to {{ temporary.name }}. They sign in with {{ temporary.email }} and this
          password. Then HomeHoard asks them to choose a new one.</p>
        <div><button class="secondary sm" @click="temporary = null">Done</button></div>
      </div>
      <table class="hh-members">
        <thead><tr><th>Member</th><th>Role</th><th class="hh-actions-col"><span class="sr-only">Actions</span></th></tr></thead>
        <tbody>
          <tr v-for="m in members" :key="m.id">
            <td>
              <strong>{{ m.name }}</strong>
              <span v-if="m.id === meId" class="badge hh-you">You</span>
              <div class="hh-sub">{{ signIn(m) }}</div>
              <!-- Phones drop the Role column; the role rides under the name instead. -->
              <span class="badge hh-role-inline" :class="{ 'hh-owner': m.isOwner }">{{ m.isOwner ? 'Owner' : 'Member' }}</span>
            </td>
            <td><span class="badge" :class="{ 'hh-owner': m.isOwner }">{{ m.isOwner ? 'Owner' : 'Member' }}</span></td>
            <td class="hh-actions">
              <div class="hh-btns">
                <button v-if="!m.isOwner" class="secondary sm" :disabled="busyId === m.id"
                        @click="setOwner(m, true)">Make owner</button>
                <button v-else class="secondary sm" :disabled="busyId === m.id || !!demoteBlocked(m)"
                        :title="demoteBlocked(m) || undefined" @click="setOwner(m, false)">
                  {{ m.id === meId ? 'Step down' : 'Remove owner status' }}</button>
                <button v-if="canReset(m)" class="secondary sm" :disabled="busyId === m.id"
                        @click="resetPassword(m)">Reset password</button>
                <button class="secondary sm" :disabled="busyId === m.id || !!removeBlocked(m)"
                        :title="removeBlocked(m) || undefined" @click="removeMember(m)">Remove</button>
              </div>
              <div v-if="rowHint(m)" class="hh-sub">{{ rowHint(m) }}</div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-if="!invitesApply" class="card">
      <h2>Invitations</h2>
      <p class="muted m-0 w-narrow">You do not need invitations here. Home Assistant signs people in. When a person
        first opens HomeHoard from Home Assistant, they become a member of this household.</p>
    </div>

    <div v-else class="card">
      <h2>Invite someone</h2>
      <p class="muted w-narrow">With an invitation code, a person can create an account in this household. You set how
        many times the code works and when it expires.</p>

      <div v-if="created" class="hh-code" role="status">
        <p class="m-0"><strong>Copy this code now. HomeHoard shows it only once.</strong></p>
        <div class="hh-code-row">
          <code class="hh-token">{{ created.token }}</code>
          <button class="secondary sm" @click="copy(created.token, 'Code copied')">Copy code</button>
        </div>
        <p class="muted txt-sm m-0">Send the code to the person. On the sign-in page, they select
          <em>Need an account? Register</em> and enter the code in <em>Invitation code</em>.
          The code works {{ created.uses === 1 ? 'once' : `${created.uses} times` }}, until {{ day(created.expiresAt) }}.</p>
        <div><button class="secondary sm" @click="created = null">Done</button></div>
      </div>

      <form v-else class="hh-form" novalidate @submit.prevent="createInvite">
        <Field label="Uses" :error="usesError">
          <input v-model="form.uses" type="number" min="1" :max="MAX_USES" inputmode="numeric"
                 @input="fieldErrors = {}" />
        </Field>
        <Field label="Expires in (days)" :error="daysError">
          <input v-model="form.days" type="number" min="1" :max="MAX_DAYS" inputmode="numeric"
                 @input="fieldErrors = {}" />
        </Field>
        <div class="hh-submit">
          <button type="submit" :disabled="creating || !!usesError || !!daysError">
            {{ creating ? 'Creating…' : 'Create invitation' }}</button>
        </div>
      </form>
    </div>

    <div v-if="invitesApply" class="card card-flush">
      <div class="hh-head"><h2 class="m-0">Invitations</h2></div>
      <EmptyState v-if="!invitations.length" icon="✉️" title="No invitations"
                  hint="To let a person join this household, create an invitation above. You can revoke it at any time." />
      <table v-else class="hh-invites">
        <thead><tr><th>Created</th><th>Expires</th><th class="num">Uses left</th><th class="hh-actions-col"><span class="sr-only">Actions</span></th></tr></thead>
        <tbody>
          <tr v-for="inv in invitations" :key="inv.id">
            <td>{{ day(inv.createdAt) }}</td>
            <td>{{ day(inv.expiresAt) }} <span v-if="inviteState(inv) === 'Expired'" class="badge warn">Expired</span>
              <div class="hh-sub hh-created-inline">Created {{ day(inv.createdAt) }}</div></td>
            <td class="num"><span v-if="inviteState(inv) === 'Used up'" class="badge hh-nowrap">Used up</span>
              <template v-else>{{ inv.uses }}</template></td>
            <td class="hh-actions">
              <button v-if="inviteState(inv)" class="secondary sm" :disabled="revokingId === inv.id"
                      @click="deleteInvite(inv)">{{ revokingId === inv.id ? 'Deleting…' : 'Delete' }}</button>
              <button v-else class="secondary sm" :disabled="revokingId === inv.id" @click="revoke(inv)">
                {{ revokingId === inv.id ? 'Revoking…' : 'Revoke' }}</button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </template>
</template>

<style scoped>
.hh-lent { margin: -14px 0 14px; }
.hh-lent a { display: inline-block; padding: 11px 0; }
.hh-head { padding: 20px 20px 12px; }
.hh-sub { color: var(--muted); font-size: 0.82rem; margin-top: 2px; overflow-wrap: anywhere; }
.hh-role-inline, .hh-created-inline { display: none; }
.hh-nowrap { white-space: nowrap; }
.hh-you { margin-left: 6px; }
.hh-owner { color: var(--text); }
.hh-actions-col { width: 1%; }
.hh-actions { text-align: right; white-space: nowrap; }
.hh-actions .hh-sub { white-space: normal; }
.hh-btns { display: inline-flex; gap: 8px; }
.num { text-align: right; font-variant-numeric: tabular-nums; }
.hh-form { display: grid; grid-template-columns: repeat(2, minmax(0, 160px)) auto; gap: 0 16px; align-items: start; }
.hh-submit { padding-top: 21px; }
.hh-code {
  display: grid; gap: 12px; max-width: 560px; padding: 16px;
  background: var(--surface-2); border: 1px solid var(--border);
  border-left: 3px solid var(--warning); border-radius: var(--radius-sm);
}
.hh-temporary { margin: 0 20px 16px; }
.hh-code-row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.hh-token {
  flex: 1 1 260px; min-width: 0; padding: 8px 10px; overflow-wrap: anywhere;
  background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius-sm);
  font-size: 0.95rem; user-select: all;
}
@media (max-width: 720px) {
  .hh-head { padding: 16px 14px 10px; }
  .hh-members th:nth-child(2), .hh-members td:nth-child(2),
  .hh-invites th:nth-child(1), .hh-invites td:nth-child(1) { display: none; }
  .hh-role-inline { display: inline-flex; margin-top: 6px; }
  .hh-created-inline { display: block; }
  th, td { padding-left: 12px; padding-right: 12px; }
  .hh-actions { white-space: normal; }
  .hh-btns { flex-direction: column; align-items: flex-end; }
  .hh-form { grid-template-columns: 1fr 1fr; }
  .hh-submit { grid-column: 1 / -1; padding-top: 0; }
  .hh-submit button { width: 100%; justify-content: center; }
}
</style>
