<script setup>
// A stored photo. With sign-in on it loads when it comes near the screen, or at once
// with `eager`. The slot is what to show if the photo cannot load.
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { getToken } from '../api'
import { useFileUrl } from '../composables/useFileUrl'

defineOptions({ inheritAttrs: false })
const props = defineProps({
  path: { type: String, required: true }, // '/documents/<id>'
  eager: Boolean,
})
const { src, failed, load, reset } = useFileUrl(() => props.path)
const img = ref(null)
const loaded = ref(false)
let observer = null

async function start() {
  observer?.disconnect()
  reset()
  loaded.value = false
  if (props.eager || !getToken()) return load()
  await nextTick() // after a failure the <img> must come back first
  if (!img.value) return
  observer?.disconnect() // the path changed again while this waited
  observer = new IntersectionObserver((entries) => {
    if (!entries.some((e) => e.isIntersecting)) return
    observer.disconnect()
    load()
  }, { rootMargin: '300px' })
  observer.observe(img.value)
}
onMounted(start)
watch(() => props.path, start)
onBeforeUnmount(() => observer?.disconnect())

// Report.vue waits for this before it prints.
defineExpose({ settled: computed(() => loaded.value || failed.value) })
</script>

<template>
  <!-- Safari sends an error for an <img> that has no address yet: that is not a failure. -->
  <img v-if="!failed" ref="img" v-bind="$attrs" :src="src" @load="loaded = true" @error="failed = !!src" />
  <slot v-else />
</template>
