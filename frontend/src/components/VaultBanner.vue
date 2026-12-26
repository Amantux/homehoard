<script setup>
// On every page while the vault is open in this session: hidden items show among the
// others, so say so, say until when, and give the way to lock it now.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useUI } from '../stores/ui'
import { useVault } from '../stores/vault'

const ui = useUI()
const vault = useVault()
const busy = ref(false)

const load = () => vault.load().catch(() => { /* the next change asks again */ })
onMounted(load)
// The chat, another tab and the Items page can open or lock the vault too.
watch(() => ui.dataVersion, load)

const until = computed(() => {
  if (!vault.unlockedUntil) return ''
  const end = new Date(vault.unlockedUntil)
  const day = end.toDateString() === new Date().toDateString() ? {} : { weekday: 'short' }
  return end.toLocaleString([], { ...day, hour: 'numeric', minute: '2-digit' })
})
// At that time the server hides the items again: take them off the screen too.
let timer = null
watch(() => vault.unlockedUntil, (end) => {
  clearTimeout(timer)
  if (end) timer = setTimeout(() => ui.dataChanged(), Math.max(0, new Date(end) - Date.now()) + 1000)
}, { immediate: true })
onBeforeUnmount(() => clearTimeout(timer))

async function lock() {
  busy.value = true
  try {
    await vault.lock()
    ui.toast('The vault is locked')
  } catch (e) {
    ui.error(e.message || 'Cannot lock the vault. Try again.')
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div v-if="!vault.locked" class="vault-banner no-print" role="status">
    <span>🔓 <strong>The vault is open.</strong> Hidden items show{{ until ? ` until ${until}` : '' }}.</span>
    <button class="secondary" :disabled="busy" @click="lock">{{ busy ? 'Locking…' : 'Lock now' }}</button>
  </div>
</template>

<style scoped>
.vault-banner {
  display: flex; align-items: center; flex-wrap: wrap; gap: 6px 14px;
  margin-bottom: 16px; padding: 8px 14px;
  background: var(--surface); border: 1px solid var(--warning); border-radius: var(--radius-sm);
}
.vault-banner span { flex: 1 1 200px; }
.vault-banner button { min-height: 44px; }
</style>
