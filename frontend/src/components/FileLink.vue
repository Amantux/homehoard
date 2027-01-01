<script setup>
// The download link of a stored file.
import { ref } from 'vue'
import { apiUrl, getToken } from '../api'
import { useUI } from '../stores/ui'
import { fetchFile, saveBlob } from '../utils/files'

const props = defineProps({
  path: { type: String, required: true },
  name: { type: String, required: true }, // the file name to save
})
const ui = useUI()
const busy = ref(false)

async function save(event) {
  if (!getToken()) return // the browser can follow the link itself
  event.preventDefault()
  if (busy.value) return
  busy.value = true
  try {
    saveBlob((await fetchFile(props.path)).blob, props.name)
  } catch (e) {
    ui.error('Cannot download the file. ' + e.message)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <a :href="apiUrl(path)" target="_blank" @click="save">{{ busy ? 'Downloading…' : 'Download ↓' }}</a>
</template>
