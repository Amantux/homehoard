<script setup>
// The first sign-in with a temporary password. The server refuses everything else until
// the person has a password that nobody else has seen, so this page has no way past it.
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, setToken } from '../api'
import { useAuth } from '../stores/auth'
import { useUI } from '../stores/ui'
import { safeRedirect } from '../utils/safeRedirect'
import Field from '../components/Field.vue'

const auth = useAuth()
const ui = useUI()
const router = useRouter()
const route = useRoute()

// Known if they have just signed in with it. After a page reload they enter it again.
const known = auth.temporaryPassword
const current = ref(known)
const next = ref('')
const again = ref('')
const errors = ref({})
const busy = ref(false)

async function submit() {
  if (busy.value) return
  errors.value = {}
  if (next.value !== again.value) {
    errors.value = { again: 'The passwords are not the same. Enter them again.' }
    return
  }
  busy.value = true
  try {
    const res = await api.put('/users/change-password', { current: current.value, new: next.value })
    setToken(res.token)
    auth.passwordChanged()
    ui.toast('Your new password is set')
    router.replace(safeRedirect(route.query.redirect))
  } catch (e) {
    if (e.status === 422) errors.value = { next: e.message }
    else if (e.status === 400 && !known) errors.value = { current: 'The temporary password is not correct.' }
    else if (e.status === 400 || e.status === 401) errors.value = { form: 'This temporary password does not work now. Sign out, then get a new one.' }
    else errors.value = { form: e.message }
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="center-screen">
    <div class="card auth-card">
      <h1>Choose a new password</h1>
      <p class="muted">You signed in with a temporary password. To continue, choose a password that only you know.</p>
      <form @submit.prevent="submit">
        <input type="text" name="username" class="visually-hidden" autocomplete="username"
               :value="auth.user?.email" readonly tabindex="-1" aria-hidden="true" />
        <Field v-if="!known" label="Temporary password" :error="errors.current">
          <input v-model="current" type="password" autocomplete="current-password" required
                 :aria-invalid="errors.current ? 'true' : undefined" /></Field>
        <Field label="New password" :error="errors.next">
          <input v-model="next" type="password" autocomplete="new-password" required
                 :aria-invalid="errors.next ? 'true' : undefined" /></Field>
        <Field label="New password again" :error="errors.again">
          <input v-model="again" type="password" autocomplete="new-password" required
                 :aria-invalid="errors.again ? 'true' : undefined" /></Field>
        <p v-if="errors.form" role="alert" class="field-error" style="margin-bottom:12px">{{ errors.form }}</p>
        <button type="submit" class="wide" :disabled="busy">{{ busy ? 'Saving…' : 'Set new password' }}</button>
      </form>
      <button class="ghost wide" style="margin-top:8px" @click="auth.logout()">Sign out</button>
    </div>
  </div>
</template>

<style scoped>
.wide { width: 100%; min-height: 44px; justify-content: center; }
h1 { font-size: 1.25rem; }
</style>
