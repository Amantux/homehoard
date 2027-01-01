<script setup>
// An uploaded video. With sign-in on the browser cannot stream it, so the whole file
// is fetched, and only when the user asks for it.
import { onMounted, ref, watch } from 'vue'
import { getToken } from '../api'
import { useFileUrl } from '../composables/useFileUrl'
import FileLink from './FileLink.vue'

const props = defineProps({
  path: { type: String, required: true }, // '/videos/<id>/stream'
  name: { type: String, required: true },
  autoplay: Boolean, // the user already asked for it
})
const { src, failed, load, reset } = useFileUrl(() => props.path)
const signedIn = !!getToken()
const loading = ref(false)

async function play() {
  loading.value = true
  await load()
  loading.value = false
}
function start() {
  reset()
  if (!signedIn || props.autoplay) play()
}
onMounted(start)
watch(() => props.path, start)
</script>

<template>
  <video v-if="src && !failed" :src="src" controls preload="metadata" :autoplay="signedIn"
         @error="failed = signedIn"></video>
  <div v-else-if="signedIn" class="file-video">
    <p v-if="failed" role="alert">Cannot play this video here. Download it to watch it.</p>
    <button v-else type="button" class="secondary" :disabled="loading" @click="play">
      {{ loading ? 'Loading…' : '▶ Play' }}</button>
    <FileLink :path="path" :name="name" class="sub" />
  </div>
</template>

<style scoped>
video { display: block; max-width: 100%; }
.file-video { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; padding: 12px; }
.file-video p { margin: 0; }
</style>
