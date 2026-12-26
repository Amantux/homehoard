<script setup>
// Every check out and check in of one item, newest first.
import { computed, ref } from 'vue'
import { shortDate } from '../format'

const props = defineProps({ entries: { type: Array, required: true } })
const SHORT = 3
const all = ref(false)
const shown = computed(() => (all.value ? props.entries : props.entries.slice(0, SHORT)))
</script>

<template>
  <div class="card history">
    <h2>Checkout history</h2>
    <ul>
      <li v-for="h in shown" :key="h.id">
        <span aria-hidden="true">{{ h.action === 'out' ? '📤' : '📥' }}</span>
        <span class="what">
          <strong>{{ h.action === 'out' ? 'Checked out' : 'Checked in' }}</strong>
          <template v-if="h.person">{{ h.action === 'out' ? ' to ' : ' from ' }}{{ h.person }}</template>
          <span v-if="h.due || h.notes" class="muted txt-sm more">
            {{ [h.due && 'Due ' + shortDate(h.due), h.notes].filter(Boolean).join(' · ') }}</span>
        </span>
        <span class="muted txt-sm">{{ shortDate(h.at) }}</span>
      </li>
    </ul>
    <button v-if="entries.length > SHORT" type="button" class="ghost sm" :aria-expanded="all" @click="all = !all">
      {{ all ? 'Show fewer' : `Show all ${entries.length}` }}</button>
  </div>
</template>

<style scoped>
.history { margin-top: 16px; }
ul { list-style: none; margin: 0; padding: 0; }
li { display: flex; gap: 10px; align-items: baseline; padding: 8px 0; border-bottom: 1px solid var(--border); }
li:last-child { border-bottom: none; }
.what { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.more { display: block; }
</style>
