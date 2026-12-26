<script setup>
// The tab row of a detail page. On a phone the row scrolls, so it fades at each
// edge that has more tabs behind it, and the selected tab scrolls into view.
import { onBeforeUnmount, onMounted, onUpdated, ref } from 'vue'

const bar = ref(null)
const moreLeft = ref(false)
const moreRight = ref(false)
let shown = null // the active tab the row last scrolled to
let observer = null

function measure() {
  const el = bar.value
  if (!el) return
  moreLeft.value = el.scrollLeft > 1
  moreRight.value = el.scrollLeft + el.clientWidth < el.scrollWidth - 1
}
function sync() {
  const active = bar.value?.querySelector('.tab.active')
  // Only when the selection changes: a new count in a badge must not undo a
  // scroll the user made.
  if (active && active !== shown) {
    shown = active
    bar.value.scrollLeft = active.offsetLeft - (bar.value.clientWidth - active.offsetWidth) / 2
  }
  measure()
}
onMounted(() => {
  sync()
  if (typeof ResizeObserver !== 'undefined') {
    observer = new ResizeObserver(measure)
    observer.observe(bar.value)
  }
})
onUpdated(sync)
onBeforeUnmount(() => observer?.disconnect())
</script>

<template>
  <div class="tab-bar" :class="{ 'more-left': moreLeft, 'more-right': moreRight }">
    <div ref="bar" class="tabs" @scroll.passive="measure"><slot /></div>
  </div>
</template>

<style scoped>
.tab-bar { position: relative; margin-bottom: 18px; }
.tabs { position: relative; margin-bottom: 0; scrollbar-width: none; }
.tabs::-webkit-scrollbar { display: none; }
.tab-bar::before, .tab-bar::after {
  position: absolute; top: 0; bottom: 1px; width: 52px; z-index: 1; pointer-events: none;
  display: none; align-items: center; color: var(--accent); font-size: 1.3rem; font-weight: 700;
}
/* The empty text after "/" keeps the arrow out of what a screen reader says. */
.tab-bar::before {
  content: "‹"; content: "‹" / ""; left: 0; justify-content: flex-start;
  background: linear-gradient(to left, transparent, var(--bg) 65%);
}
.tab-bar::after {
  content: "›"; content: "›" / ""; right: 0; justify-content: flex-end;
  background: linear-gradient(to right, transparent, var(--bg) 65%);
}
.tab-bar.more-left::before, .tab-bar.more-right::after { display: flex; }
</style>
