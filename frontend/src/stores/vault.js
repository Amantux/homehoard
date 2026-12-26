import { defineStore } from 'pinia'
import { api } from '../api'

// The state of the vault for this session, from GET /vault/status. While the vault is
// locked the server sends no count, and nothing here may show that items are hidden.
export const useVault = defineStore('vault', {
  state: () => ({ configured: false, locked: true, hiddenCount: null, unlockedUntil: null }),
  actions: {
    async load() {
      const { configured, locked, hiddenCount, unlockedUntil = null } = await api.get('/vault/status')
      this.$patch({ configured, locked, hiddenCount, unlockedUntil })
    },
    // The write signals "data changed" (App.vue), so each open view loads again.
    async lock() {
      await api.post('/vault/lock', {})
      this.locked = true
      await this.load()
    },
  },
})
