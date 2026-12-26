<script setup>
import { ref, onMounted } from 'vue'
import { api, getToken, apiUrl } from '../api'
import { useUI } from '../stores/ui'
import { useConfirm } from '../composables/useConfirm'
import ErrorState from '../components/ErrorState.vue'

const ui = useUI()
const confirm = useConfirm()
const busy = ref(false)

// Migrate to PostgreSQL: copy the whole SQLite DB into an empty Postgres.
const dbBackend = ref('sqlite')
const pgUrl = ref('')
const pgBusy = ref(false)
const pgResult = ref(null)
// DB-target helper: what this instance runs on, so the sibling add-ons can be
// pointed at the same Postgres. Owner-only; never includes user/password.
const dbTarget = ref(null)
const envVars = ['HBOX_DATABASE_URL (HomeHoard)', 'EDIBL_DATABASE_URL (Edibl)', 'MYMEAL_DATABASE_URL (myMeal)']
onMounted(async () => {
  try { dbBackend.value = (await api.get('/status')).dbBackend || 'sqlite' } catch (e) { /* leave default */ }
  await loadDbTarget()
})
const dbTargetError = ref('')
async function loadDbTarget() {
  dbTargetError.value = ''
  try { dbTarget.value = await api.get('/db/target') } catch (e) {
    // 403 = owner-only: hide the card. Anything else is a real failure — say so.
    if (e.status !== 403) dbTargetError.value = 'Cannot load the database details. ' + (e.message || 'Check your connection, then try again.')
  }
}
function copyDbCoords() {
  const t = dbTarget.value
  if (!t || t.backend !== 'postgresql') return
  navigator.clipboard.writeText(`host=${t.host} port=${t.port} database=${t.database}`).then(
    () => ui.toast('Copied the host, port and database name (no password)'),
    () => ui.error('Cannot copy to the clipboard.'))
}
async function migratePg() {
  if (!pgUrl.value.trim()) return
  if (!(await confirm({ title: 'Copy all data into this PostgreSQL database?', body: 'The PostgreSQL database must be empty. Your SQLite data does not change.', confirmLabel: 'Copy data' }))) return
  pgBusy.value = true; pgResult.value = null
  try {
    pgResult.value = await api.post('/migrate/postgres', { targetUrl: pgUrl.value.trim() })
    ui.toast(`Copied ${pgResult.value.total} rows`)
  } catch (err) {
    ui.error('Cannot copy the data. ' + (err.message || 'Try again.'))
  } finally { pgBusy.value = false }
}

async function doImport(e) {
  const file = e.target.files[0]
  if (!file) return
  busy.value = true
  try {
    const form = new FormData()
    form.append('csv', file)
    const res = await api.upload('/items/import', form)
    ui.toast(`Imported ${res.imported} items`)
  } catch (err) {
    ui.error('Cannot import the file. ' + err.message)
  } finally {
    busy.value = false
    e.target.value = ''
  }
}

const backupBusy = ref(false)
async function doBackup() {
  backupBusy.value = true
  try {
    const res = await fetch(apiUrl('/backup'), {
      headers: getToken() ? { Authorization: getToken() } : {},
    })
    if (!res.ok) {
      const body = await res.json().catch(() => ({}))
      throw new Error(body.error || `HTTP ${res.status}`)
    }
    const cd = res.headers.get('Content-Disposition') || ''
    const m = cd.match(/filename="?([^";]+)"?/)
    const url = URL.createObjectURL(await res.blob())
    const a = document.createElement('a')
    a.href = url
    a.download = m ? m[1] : 'homehoard-backup.zip'
    a.click()
    URL.revokeObjectURL(url)
    ui.toast('Backup downloaded')
  } catch (err) {
    ui.error('Cannot make the backup. ' + (err.message || 'Try again.'))
  } finally { backupBusy.value = false }
}

async function doExport() {
  const res = await fetch(apiUrl('/items/export'), {
    headers: getToken() ? { Authorization: getToken() } : {},
  })
  const url = URL.createObjectURL(await res.blob())
  const a = document.createElement('a')
  a.href = url
  a.download = 'homehoard.csv'
  a.click()
  URL.revokeObjectURL(url)
  ui.toast('Export downloaded')
}
</script>

<template>
  <div class="page-head"><h1>Database</h1></div>

  <div class="card">
    <h2>Import / Export</h2>
    <p class="muted">The CSV file uses the Homebox format (<code>HB.*</code> columns).</p>
    <div class="row wrap" style="max-width:420px">
      <label class="btn" style="flex:1;justify-content:center;cursor:pointer">
        ⬆️ Import CSV
        <input type="file" accept=".csv,.tsv" hidden @change="doImport" :disabled="busy" />
      </label>
      <button class="secondary" style="flex:1;justify-content:center" @click="doExport">⬇️ Export CSV</button>
    </div>
  </div>

  <div class="card" v-if="dbBackend === 'sqlite'">
    <h2>Full backup</h2>
    <p class="muted" style="max-width:560px">Keep this file in a safe place: it contains your <strong>hidden
      items in plain text</strong>. The backup is a ZIP file with the full database (every item, bin,
      location, user and setting) and all photos and documents. Only the owner of the first household
      can download it. If that household has hidden items, unlock the vault first. To restore a backup,
      follow the disaster recovery document. You cannot restore it from this page.</p>
    <button class="secondary" :disabled="backupBusy" @click="doBackup">
      {{ backupBusy ? 'Making backup…' : '⬇️ Download full backup' }}</button>
  </div>

  <div class="card" v-if="dbBackend === 'sqlite'">
    <h2>Move to PostgreSQL</h2>
    <p class="muted">HomeHoard uses its built-in SQLite database, which is correct for most homes. To use an
      external PostgreSQL database, enter the URL of an <strong>empty</strong> database. HomeHoard copies
      all data to it. Your SQLite data does not change. Then set <code>HBOX_DATABASE_URL</code> to the
      same URL and restart HomeHoard.</p>
    <label style="display:block;max-width:520px;margin-bottom:10px">
      <span class="muted" style="font-size:0.85rem">PostgreSQL URL</span>
      <input v-model="pgUrl" placeholder="postgresql+psycopg://user:pass@host:5432/dbname"
        style="width:100%;margin-top:4px" />
    </label>
    <button class="secondary" :disabled="pgBusy || !pgUrl.trim()" @click="migratePg">
      {{ pgBusy ? 'Copying…' : 'Copy data' }}</button>
    <p v-if="pgResult" class="muted" style="margin-top:10px">✓ Copied {{ pgResult.total }} rows. {{ pgResult.next }}</p>
  </div>
  <div class="card" v-else>
    <h2>PostgreSQL</h2>
    <p class="muted" style="margin:0">HomeHoard uses an external PostgreSQL database.</p>
  </div>

  <div class="card" v-if="dbTargetError">
    <h2>Share this database with your other apps</h2>
    <ErrorState :message="dbTargetError" @retry="loadDbTarget" />
  </div>
  <div class="card" v-else-if="dbTarget">
    <h2>Share this database with your other apps</h2>
    <template v-if="dbTarget.backend === 'postgresql'">
      <p class="muted" style="max-width:560px">Edibl, HomeHoard and myMeal can use one PostgreSQL server. They can also use one
        database, because each app has its own tables. Enter this server in the database option of
        each add-on. You can then back them up together.</p>
      <div class="row" style="gap:8px;align-items:center;max-width:560px;flex-wrap:wrap">
        <code style="padding:6px 10px;border:1px solid var(--border);border-radius:var(--radius-sm);background:var(--surface-2)">host={{ dbTarget.host }} · port={{ dbTarget.port }} · database={{ dbTarget.database }}</code>
        <button class="secondary" @click="copyDbCoords">📋 Copy</button>
      </div>
      <p class="muted" style="font-size:0.82rem;margin-top:8px">HomeHoard never shows the username or password here. Use the ones that you
        set for this app. In the configuration of each add-on, set:</p>
      <ul class="muted" style="font-size:0.82rem;margin:4px 0 0;padding-left:20px">
        <li v-for="v in envVars" :key="v"><code>{{ v }}</code></li>
      </ul>
    </template>
    <template v-else>
      <p class="muted" style="max-width:560px;margin:0">HomeHoard uses its built-in <strong>SQLite</strong> file. Edibl and myMeal cannot use this
        file. To use one database for all three apps, first move to PostgreSQL above. Then set
        <code>*_DATABASE_URL</code> in each app to the same server.</p>
    </template>
  </div>
</template>
