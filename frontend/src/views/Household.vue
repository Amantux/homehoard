<script setup>
import { ref, computed } from 'vue'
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
  if (m.id === meId.value) return "You can't remove yourself."
  if (m.builtIn) return "Built-in account: Home Assistant's connection signs in as it, so it can't be removed."
  if (isLastOwner(m)) return 'The only owner. Make someone else an owner first.'
  return null
}
function demoteBlocked(m) {
  return isLastOwner(m) ? 'The household needs an owner. Make someone else an owner first.' : null
}
// One visible reason per row (titles alone don't show on touch screens).
function rowHint(m) {
  if (isLastOwner(m)) return 'Only owner: make someone else an owner first.'
  if (m.id === meId.value) return "You can't remove yourself."
  if (m.builtIn) return 'Built-in account used by Home Assistant.'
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
        body: 'Owners can invite and remove people, change who is an owner, and manage household settings.',
        confirmLabel: 'Make owner' }
    : { title: self ? 'Step down as an owner?' : `Remove ${m.name}'s owner status?`,
        body: self
          ? "You stay in this household as a member, but you won't be able to manage people or settings. Another owner can make you an owner again."
          : `${m.name} stays in this household as a member and can no longer manage people or settings.`,
        confirmLabel: self ? 'Step down' : 'Remove owner status' })
  if (!ok) return
  await act(m, () => api.put(`/groups/members/${m.id}/owner`, { isOwner }),
    isOwner ? `${m.name} is now an owner` : (self ? 'You are no longer an owner' : `${m.name} is no longer an owner`))
}

async function removeMember(m) {
  const back = m.ha ? ' They are added back, as a member, the next time they open HomeHoard from Home Assistant.' : ''
  const ok = await confirm({
    title: `Remove ${m.name} from this household?`,
    body: `Their API keys and vault access are deleted. Their items stay.${back}`,
    confirmLabel: 'Remove from household',
    danger: true,
  })
  if (!ok) return
  await act(m, () => api.del(`/groups/members/${m.id}`), `Removed ${m.name} from the household`)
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
  if (Number(v) < 1 || Number(v) > max) return `Must be 1 to ${max} ${unit}.`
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

function copyCode() {
  navigator.clipboard.writeText(created.value.token).then(
    () => ui.toast('Code copied'),
    () => ui.error("Couldn't copy. Select the code and copy it yourself."))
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

const revokingId = ref('')
async function revoke(inv) {
  const ok = await confirm({
    title: 'Revoke this invitation?',
    body: `The code created ${day(inv.createdAt)} stops working at once. Anyone who already joined with it stays.`,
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

  <div v-if="loading" class="card"><div class="skeleton" style="height:200px"></div></div>
  <ErrorState v-else-if="error" :message="error" @retry="reload" />

  <div v-else-if="notOwner" class="card">
    <EmptyState icon="🔒" title="Only household owners can manage members"
                hint="Ask an owner of this household if you need someone added, removed or made an owner." />
  </div>

  <template v-else>
    <div class="card card-flush">
      <div class="hh-head">
        <h2>Members</h2>
        <p class="muted m-0">People who share {{ auth.user?.groupName || 'this household' }}. Owners can
          invite people, remove them and choose who else is an owner.</p>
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
      <p class="muted m-0 w-narrow">Not needed here: HomeHoard signs people in through Home Assistant,
        and anyone with access to it there joins this household as a member the first time they open it.</p>
    </div>

    <div v-else class="card">
      <h2>Invite someone</h2>
      <p class="muted w-narrow">An invitation is a code that lets someone create their own account
        in this household. Each code works a set number of times, until it expires.</p>

      <div v-if="created" class="hh-code" role="status">
        <p class="m-0"><strong>Copy this code now. It won't be shown again.</strong></p>
        <div class="hh-code-row">
          <code class="hh-token">{{ created.token }}</code>
          <button class="secondary sm" @click="copyCode">Copy code</button>
        </div>
        <p class="muted txt-sm m-0">Send it to the person you're inviting. They open HomeHoard's sign-in page,
          choose <em>Need an account? Register</em>, and enter it as their <em>Invitation code</em>.
          It works {{ created.uses === 1 ? 'once' : `${created.uses} times` }}, until {{ day(created.expiresAt) }}.</p>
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
                  hint="Create one above to let someone join this household with their own sign-in. Codes stop working once their uses run out or they expire, and you can revoke one at any time." />
      <table v-else class="hh-invites">
        <thead><tr><th>Created</th><th>Expires</th><th class="num">Uses left</th><th class="hh-actions-col"><span class="sr-only">Actions</span></th></tr></thead>
        <tbody>
          <tr v-for="inv in invitations" :key="inv.id">
            <td>{{ day(inv.createdAt) }}</td>
            <td>{{ day(inv.expiresAt) }} <span v-if="inviteState(inv)" class="badge warn">{{ inviteState(inv) }}</span>
              <div class="hh-sub hh-created-inline">Created {{ day(inv.createdAt) }}</div></td>
            <td class="num">{{ inv.uses }}</td>
            <td class="hh-actions">
              <button class="secondary sm" :disabled="revokingId === inv.id" @click="revoke(inv)">
                {{ revokingId === inv.id ? 'Revoking…' : 'Revoke' }}</button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </template>
</template>

<style scoped>
.hh-head { padding: 20px 20px 12px; }
.hh-sub { color: var(--muted); font-size: 0.82rem; margin-top: 2px; overflow-wrap: anywhere; }
.hh-role-inline, .hh-created-inline { display: none; }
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
