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
const showForgot = ref(false)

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
      <template v-if="mode === 'login'">
        <button type="button" class="ghost forgot" :aria-expanded="showForgot ? 'true' : 'false'"
                aria-controls="forgot-help" @click="showForgot = !showForgot">Forgot your password?</button>
        <div v-if="showForgot" id="forgot-help" class="forgot-help txt-sm">
          <p><strong>If you are a member:</strong> ask an owner of your household. The owner opens
            <em>Household</em> and selects <em>Reset password</em> next to your name. You get a temporary password.</p>
          <p><strong>If you are an owner:</strong> the person who runs the server can reset your password. They
            run this command in the HomeHoard container, in the folder <code>/app/backend</code>. Replace EMAIL
            with your email.</p>
          <code class="command">python3 -m app.reset_password EMAIL</code>
          <p>With Docker Compose, the full command is usually:</p>
          <code class="command">docker compose exec -w /app/backend homehoard python3 -m app.reset_password EMAIL</code>
          <p><strong>If you use Home Assistant:</strong> open HomeHoard from the Home Assistant sidebar. You do
            not need a HomeHoard password there. The add-on documentation has the reset command for the add-on.</p>
        </div>
      </template>
      <p class="muted" style="text-align:center;margin-top:16px">
        <a href="#" @click.prevent="toggleMode">
          {{ mode === 'login' ? 'Need an account? Register' : 'Have an account? Sign in' }}</a>
      </p>
    </div>
  </div>
</template>

<style scoped>
.forgot { width: 100%; min-height: 44px; justify-content: center; margin-top: 8px; color: var(--accent); }
.forgot-help { padding: 12px; background: var(--surface-2); border: 1px solid var(--border); border-radius: var(--radius-sm); }
.forgot-help p { margin: 0 0 8px; }
.forgot-help p:last-child { margin-bottom: 0; }
.forgot-help code { overflow-wrap: anywhere; }
.forgot-help .command { display: block; margin-bottom: 12px; user-select: all; }
</style>
