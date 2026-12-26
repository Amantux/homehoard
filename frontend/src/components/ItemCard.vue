<script setup>
import { apiUrl } from '../api'

const props = defineProps({ item: { type: Object, required: true } })

function thumb() {
  if (!props.item.imageId) return null
  // ?thumb=1 serves the 400px JPEG; the server falls back to the original
  // for photos that predate the thumbnail pipeline.
  return apiUrl(`/documents/${props.item.imageId}?thumb=1`)
}
</script>

<template>
  <!-- A picture card on a wide screen, a compact row on a phone (the style below). -->
  <div class="item-card item-row">
    <div class="thumb" :class="{ 'no-photo': !item.imageId }">
      <img v-if="item.imageId" :src="thumb()" alt="" @error="$event.target.style.display='none'" />
      <span v-else aria-hidden="true">📦</span>
    </div>
    <span v-if="item.checkedOut" class="badge danger out">📤 Out</span>
    <div class="body">
      <!-- A real link (keyboard, middle-click / open-in-new-tab); .stretched-link
           makes the whole card its click target. The place link sits above it. -->
      <router-link class="title stretched-link" :to="'/items/' + item.id">{{ item.name }}</router-link>
      <div class="facts">
        <div class="sub">
          <router-link v-if="item.bin" :to="'/bins/' + item.bin.id">🗃️ {{ item.bin.name }}</router-link>
          <router-link v-else-if="item.location" :to="'/locations/' + item.location.id">📍 {{ item.location.name }}</router-link>
          <template v-else>No location</template>
        </div>
        <div class="sub qty" v-if="item.quantityHere !== undefined">
          Qty here: {{ item.quantityHere }}
          <span v-if="item.placementCount > 1" class="muted">· of {{ item.quantity }} in {{ item.placementCount }} places</span>
        </div>
        <div class="sub qty" v-else-if="Number(item.quantity) !== 1 || item.placementCount > 1">
          Qty: {{ item.quantity }}
          <span v-if="item.placementCount > 1" class="muted">· in {{ item.placementCount }} places</span>
        </div>
      </div>
      <div class="labels">
        <slot />
        <span v-for="l in item.labels" :key="l.id" class="chip"
              :style="l.color ? { background: l.color + '22', color: l.color } : {}">
          {{ l.name }}
        </span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.out { position: absolute; top: 6px; right: 6px; background: var(--surface); }
.facts { display: flex; flex-direction: column; gap: 5px; min-width: 0; }

@media (max-width: 720px) {
  .item-row { flex-direction: row; align-items: center; min-height: 64px; }
  .item-row .thumb {
    flex: none; width: 48px; aspect-ratio: 1; margin-left: 8px;
    border: none; border-radius: var(--radius-sm); font-size: 20px;
  }
  .item-row .thumb.no-photo { width: 36px; }
  .item-row .body { min-width: 0; gap: 1px; padding: 8px 12px 8px 10px; }
  .item-row .title { -webkit-line-clamp: 1; }
  .facts { flex-direction: row; gap: 10px; }
  .facts .sub:first-child { flex: 0 1 auto; }
  .facts .qty { flex: 1 1 auto; }
  /* One line of labels: the rest is on the item's own page. */
  .item-row .labels { flex-wrap: nowrap; overflow: hidden; margin: 0; padding: 0; }
  .item-row .labels:not(:empty) { padding-top: 2px; }
  .item-row .labels > * { flex: none; }
  .out { position: static; order: 1; margin-right: 10px; flex: none; }
}
</style>
<style>
@media (max-width: 720px) {
  .card-grid:has(.item-row) { grid-template-columns: minmax(0, 1fr); gap: 8px; }
}
</style>
