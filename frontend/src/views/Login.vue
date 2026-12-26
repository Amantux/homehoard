<script setup>
import { ref, nextTick } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { api } from '../api'
import { useAuth } from '../stores/auth'
import { useUI } from '../stores/ui'
import { safeRedirect } from '../utils/safeRedirect'
import Field from '../components/Field.vue'

const auth = useAuth()
const router = useRouter()
const route = useRoute()
const ui = useUI()
const mode = ref('login')
const email = ref('')
const password = ref('')
const name = ref('')
// An owner's invitation code (Household page) joins their household instead of
// starting a new one.
const invite = ref('')
// A standalone install's first account takes the one-time setup code the
// server printed in its log. The server says when (never as an add-on).
const setupCodeRequired = ref(false)
const minPassword = ref(8) // the server's own number replaces it (toggleMode)
const setupCode = ref('')
const error = ref('')
const fieldErrors = ref({})
const form = ref(null)
const busy = ref(false)

async function toggleMode() {
  error.value = ''
  fieldErrors.value = {}
  mode.value = mode.value === 'login' ? 'register' : 'login'
  if (mode.value !== 'register') return
  try {
    const status = await api.get('/users/register/status')
    setupCodeRequired.value = !!status.setupCodeRequired
    if (status.minPasswordLength) minPassword.value = status.minPasswordLength
  } catch {
    // leave it: if the code is needed after all, the server's answer shows the field
  }
}

// Everything that is wrong, at once and at its field, before any request: the
// server stops at the first problem (the setup code hid the password rule).
function invalid() {
  const found = {}
  const registering = mode.value === 'register'
  if (registering && !name.value.trim()) found.name = 'Enter your name.'
  if (!email.value.trim()) found.email = 'Enter your email.'
  if (!password.value) found.password = 'Enter your password.'
  else if (registering && password.value.length < minPassword.value) {
    found.password = `The password must have at least ${minPassword.value} characters.`
  }
  if (registering && setupCodeRequired.value && !setupCode.value.trim()) found.setupCode = 'Enter the setup code.'
  fieldErrors.value = found
  if (!Object.keys(found).length) return false
  nextTick(() => form.value?.querySelector('[aria-invalid="true"]')?.focus())
  return true
}

async function submit() {
  error.value = ''
  if (busy.value || invalid()) return
  busy.value = true
  try {
    if (mode.value === 'login') await auth.login(email.value, password.value)
    else {
      const payload = { email: email.value, password: password.value, name: name.value }
      if (setupCodeRequired.value) payload.setupCode = setupCode.value.trim()
      else if (invite.value.trim()) payload.token = invite.value.trim()
      await auth.register(payload)
    }
    ui.sessionExpired = false
    // ?redirect= comes from the URL, so it is untrusted: in-app paths only.
    router.replace(safeRedirect(route.query.redirect))
  } catch (e) {
    error.value = e.message
    if (e.fields?.setupCode) setupCodeRequired.value = true
    if (e.signInInstead) {
      mode.value = 'login'
      password.value = ''
    }
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="center-screen">
    <div class="card auth-card">
      <div style="text-align:center;margin-bottom:20px">
        <div style="font-size:40px">📦</div>
        <h1>HomeHoard</h1>
        <p class="muted" style="margin:4px 0 0">{{ mode === 'login' ? 'Sign in to your inventory' : 'Create your account' }}</p>
      </div>
      <form ref="form" novalidate @submit.prevent="submit">
        <Field v-if="mode === 'register'" label="Name" :error="fieldErrors.name">
          <input v-model="name" autocomplete="name" required :aria-invalid="fieldErrors.name ? 'true' : undefined" /></Field>
        <Field label="Email" :error="fieldErrors.email">
          <input v-model="email" type="email" autocomplete="username" required :aria-invalid="fieldErrors.email ? 'true' : undefined" /></Field>
        <Field label="Password" :error="fieldErrors.password">
          <input v-model="password" type="password" required :aria-invalid="fieldErrors.password ? 'true' : undefined"
                 :autocomplete="mode === 'login' ? 'current-password' : 'new-password'" />
          <small v-if="mode === 'register' && !fieldErrors.password" class="muted txt-sm" style="display:block;margin-top:4px">Use at least {{ minPassword }} characters.</small></Field>
        <Field v-if="mode === 'register' && setupCodeRequired" label="Setup code" :error="fieldErrors.setupCode">
          <input v-model="setupCode" autocomplete="one-time-code" spellcheck="false" required :aria-invalid="fieldErrors.setupCode ? 'true' : undefined" />
          <small class="muted txt-sm" style="display:block;margin-top:4px">The first account is the owner. HomeHoard writes the setup code in its log when it starts. To read the log in Docker, run <code>docker compose logs homehoard</code>. If you did not install HomeHoard, ask the person who did. The code is also in the file <code>.setup_code</code> in the data directory (<code>/data</code> in Docker).</small>
        </Field>
        <label v-if="mode === 'register' && !setupCodeRequired" class="field"><span>Invitation code</span>
          <input v-model="invite" autocomplete="off" spellcheck="false" />
          <small class="muted txt-sm" style="display:block;margin-top:4px">If a household owner gave you a code, enter it to join that household. If not, leave this blank to start your own.</small>
        </label>
        <p v-if="error" role="alert" style="color:var(--danger);font-size:0.9rem">{{ error }}</p>
        <button type="submit" style="width:100%;justify-content:center" :disabled="busy">
          {{ mode === 'login' ? 'Sign in' : 'Create account' }}
        </button>
      </form>
      <p class="muted" style="text-align:center;margin-top:16px">
        <a href="#" @click.prevent="toggleMode">
          {{ mode === 'login' ? 'Need an account? Register' : 'Have an account? Sign in' }}</a>
      </p>
    </div>
  </div>
</template>
