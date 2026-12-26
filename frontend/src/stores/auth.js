import { defineStore } from 'pinia'
import { api, setToken, getToken } from '../api'

export const useAuth = defineStore('auth', {
  state: () => ({
    user: null,
    authDisabled: false,
    ready: false,
    // Kept in memory only, from a sign-in to the page that replaces it.
    temporaryPassword: '',
  }),
  getters: {
    isAuthed: (s) => !!s.user || s.authDisabled,
    mustChangePassword: (s) => !!s.user?.mustChangePassword,
  },
  actions: {
    async bootstrap() {
      // If auth is disabled server-side, /users/self succeeds with no token.
      try {
        const res = await api.get('/users/self')
        this.user = res.item
        if (!getToken()) this.authDisabled = true
        else await this.loadHa()
      } catch (e) {
        this.user = null
      } finally {
        this.ready = true
      }
    },
    async login(email, password) {
      const res = await api.post('/users/login', { username: email, password })
      setToken(res.token)
      const self = await api.get('/users/self')
      this.user = self.item
      this.temporaryPassword = this.mustChangePassword ? password : ''
      if (!this.mustChangePassword) await this.loadHa()
    },
    passwordChanged() {
      this.user = { ...this.user, mustChangePassword: false }
      this.temporaryPassword = ''
      return this.loadHa()
    },
    // /users/self has no password-user flag; /me says whether this is
    // an HA-linked user (no password here). Unknown stays undefined, so the
    // change-password entry only appears once `ha === false` is confirmed.
    async loadHa() {
      try {
        const me = await api.get('/me')
        if (this.user) this.user.ha = !!me.ha
      } catch {
        // leave `ha` unknown; the server still enforces everything
      }
    },
    // The server answers "registered" whether or not the email already had an
    // account, so it can't be used to find out who has one here. Then signing in
    // fails only when it did, with a different password: say that, without
    // claiming the account exists, instead of a bare "invalid credentials".
    async register(payload) {
      await api.post('/users/register', payload)
      try {
        await this.login(payload.email, payload.password)
      } catch (e) {
        if (e?.status !== 401) throw e
        const err = new Error('HomeHoard cannot sign you in with that email and password. '
          + 'If you registered with this email before, sign in with the password that you used then.')
        err.signInInstead = true
        throw err
      }
    },
    // The server rejected our token (a 401; api.js has already cleared it).
    // Unlike logout() this does not navigate: the open view stays mounted and
    // App.vue shows a sign-in banner. Returns true only when a signed-in
    // session actually ended, so a 401 on the login form or during bootstrap
    // (no session yet) raises no banner. With auth disabled there is no token
    // to expire — a 401 there is an endpoint-level refusal (e.g. a wrong vault
    // passphrase), not a lost session — so the user is left in place.
    expire() {
      if (this.authDisabled || !this.user) return false
      this.user = null
      return true
    },
    logout() {
      // Sent with the token, before it goes: the server closes this user's vault
      // unlocks, and can't otherwise tell they left. Signing out must work regardless.
      api.post('/users/logout', {}).catch(() => {})
      setToken(null)
      this.user = null
      this.temporaryPassword = ''
      location.hash = '#/login'
    },
  },
})
