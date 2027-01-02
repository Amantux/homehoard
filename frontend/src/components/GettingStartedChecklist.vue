<script setup>
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

// First-run checklist. The home view renders this while the household has zero
// items; once an item lands, the checklist stops rendering and the app behaves
// exactly as before.
//
// Progress is derived from existing data only — no backend fields, no persistence:
//   · create household → the household + settings payload (householdReady)
//   · add first item  → the existing inventory item count (itemCount)
//   · open report     → this component's local state, set once the report view
//                       has been opened (the user landed on /report, which loads it)
const props = defineProps({
  householdReady: { type: Boolean, default: true },
  joined: { type: Boolean, default: false }, // into a household that someone else made
  householdName: { type: String, default: '' },
  itemCount: { type: Number, default: 0 },
})

const route = useRoute()
// Local-only flag: set when the user opens the inventory report. Component state
// lives and dies with the checklist — nothing is persisted.
const reportOpened = ref(false)
watch(() => route.fullPath, (path) => {
  if (path === '/report') reportOpened.value = true
})

const steps = computed(() => [
  // Not a step for a member who joined: somebody else did it.
  ...(props.joined ? [] : [{
    key: 'household',
    icon: '🏠',
    title: 'Create your household',
    hint: 'The household holds your inventory.',
    to: '/login',
    cta: 'Create household',
    done: !!props.householdReady,
  }]),
  {
    key: 'item',
    icon: '📦',
    title: 'Add your first item',
    hint: 'An item is a thing that you own.',
    to: '/items',
    cta: 'Add your first item',
    done: props.itemCount > 0,
  },
  {
    key: 'report',
    icon: '📄',
    title: 'Open your inventory report',
    hint: 'The report lists what you own, for your records and your insurer.',
    to: '/report',
    cta: 'Open inventory report',
    done: reportOpened.value,
  },
])

const visible = computed(() => props.itemCount === 0)
const doneCount = computed(() => steps.value.filter((s) => s.done).length)
</script>

<template>
  <div v-if="visible" class="card gs-checklist">
    <div class="row top" style="align-items:flex-start">
      <span class="gs-ico" aria-hidden="true">🚀</span>
      <div class="grow">
        <h2 style="margin:0 0 2px">Getting started</h2>
        <div class="muted txt-sm">{{ doneCount }} of {{ steps.length }} steps done</div>
        <p v-if="joined" class="gs-joined">You joined {{ householdName ? `the household “${householdName}”` : 'a household' }}.
          You and the other members share one inventory.</p>
      </div>
    </div>

    <ol class="gs-steps">
      <li v-for="s in steps" :key="s.key" class="gs-step" :class="{ done: s.done }">
        <span class="gs-step-ico" :aria-hidden="s.done">{{ s.done ? '✓' : s.icon }}</span>
        <div class="gs-step-body">
          <strong>{{ s.title }}<span v-if="s.done" class="sr-only"> — done</span></strong>
          <div class="muted txt-sm">{{ s.hint }}</div>
        </div>
        <router-link v-if="!s.done" class="gs-step-link" :to="s.to">{{ s.cta }}</router-link>
      </li>
    </ol>
  </div>
</template>

<style scoped>
.gs-joined { margin: 6px 0 0; overflow-wrap: anywhere; }
.gs-checklist {
  margin-bottom: 16px;
}
.gs-steps {
  list-style: none;
  margin: 14px 0 0;
  padding: 0;
  display: grid;
  gap: 10px;
}
.gs-step {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
}
.gs-step.done {
  opacity: 0.72;
}
.gs-step-ico {
  flex: none;
  width: 34px;
  height: 34px;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: 999px;
  background: var(--surface);
  border: 1px solid var(--border);
  font-size: 1rem;
}
.gs-step.done .gs-step-ico {
  background: var(--success);
  border-color: var(--success);
  color: #fff;
}
.gs-step-body {
  flex: 1;
  min-width: 0;
}
.gs-step-body strong {
  display: block;
}
.gs-step-link {
  flex: none;
}
@media (max-width: 480px) {
  /* The link goes below the text, so the text keeps the full width. */
  .gs-step { flex-wrap: wrap; }
  .gs-step-body { flex: 1 1 calc(100% - 46px); }
  .gs-step-link { flex: 1 1 100%; padding-left: 46px; min-height: 44px; display: flex; align-items: center; }
}
</style>
