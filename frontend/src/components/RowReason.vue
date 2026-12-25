<script setup>
import { computed } from 'vue'
import { formatReason } from '../utils/reason'

// One muted text line explaining why a row is on the list. The sentence comes
// from the shared formatter (utils/reason.js), which phrases the row's
// structured reason ({rule, params}) and returns null when there is nothing
// renderable — this component then renders nothing at all, so a row without a
// reason looks exactly as it did before. Real text, not a hover title: it has
// to work on touch screens and for assistive tech.
//
// `row` is part of the formatter's contract (callers have it at hand); no
// current rule needs it, because the backend makes params self-contained.
const props = defineProps({
  reason: { type: Object, default: null },
  row: { type: Object, default: null },
})

const sentence = computed(() => formatReason(props.reason, props.row))
</script>

<template>
  <!-- A display:block span rather than a <p>: the line lands inside table
       cells and inside links, where only phrasing content is allowed. -->
  <span v-if="sentence" class="row-reason">{{ sentence }}</span>
</template>

<style scoped>
.row-reason {
  display: block;
  margin-top: 2px;
  color: var(--muted);
  font-size: 0.78rem;
  font-weight: 400;
  line-height: 1.4;
}
</style>