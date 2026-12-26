<script setup>
import { ref } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { api } from '../api'
import { useAuth } from '../stores/auth'
import { useUI } from '../stores/ui'
import { safeRedirect } from '../utils/safeRedirect'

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
const setupCode = ref('')
const error = ref('')
const busy = ref(false)

async function toggleMode() {
  error.value = ''
  mode.value = mode.value === 'login' ? 'register' : 'login'
  if (mode.value !== 'register') return
  try {
    setupCodeRequired.value = !!(await api.get('/users/register/status')).setupCodeRequired
  } catch {
    // leave it: if the code is needed after all, the server's answer shows the field
  }
}

async function submit() {
  error.value = ''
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
      <form @submit.prevent="submit">
        <label v-if="mode === 'register'" class="field"><span>Name</span><input v-model="name" autocomplete="name" required /></label>
        <label class="field"><span>Email</span><input v-model="email" type="email" autocomplete="username" /></label>
        <label class="field"><span>Password</span><input v-model="password" type="password" :autocomplete="mode === 'login' ? 'current-password' : 'new-password'" /></label>
        <label v-if="mode === 'register' && setupCodeRequired" class="field"><span>Setup code</span>
          <input v-model="setupCode" autocomplete="one-time-code" spellcheck="false" required />
          <small class="muted txt-sm" style="display:block;margin-top:4px">The first account is the owner. Find the setup code in the container log (<code>docker compose logs homehoard</code>) or in the file <code>.setup_code</code> in the data directory (<code>/data/.setup_code</code> in the Docker image).</small>
        </label>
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
