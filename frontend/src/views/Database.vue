<script setup>
import { ref, computed, nextTick, onMounted } from 'vue'
import { api, getToken, apiUrl } from '../api'
import { useUI } from '../stores/ui'
import { useAuth } from '../stores/auth'
import { useConfirm } from '../composables/useConfirm'
import ErrorState from '../components/ErrorState.vue'
import { downloadFile } from '../utils/report'
import { isIngress } from '../utils/bugReport'

const ui = useUI()
const auth = useAuth()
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
// Only the owner of the first household gets an answer here. The full backup and the move
// to PostgreSQL ask for the same person, so only that person sees their buttons.
const isAdmin = computed(() => !!dbTarget.value)
const adminKnown = ref(false)
async function loadDbTarget() {
  dbTargetError.value = ''
  try { dbTarget.value = await api.get('/db/target') } catch (e) {
    // 403 = owner-only: hide the card. Anything else is a real failure — say so.
    if (e.status !== 403) dbTargetError.value = 'Cannot load the database details. ' + (e.message || 'Check your connection, then try again.')
  }
  adminKnown.value = !dbTargetError.value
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

// CSV import, in two steps: the server reads the file and says what it means
// (POST /items/import/preview changes nothing), then the user imports it.
const fileInput = ref(null)
const csvPanel = ref(null)
const csv = ref(null) // { file, error, ...the server's report }
async function readCsv(path) {
  const form = new FormData()
  form.append('csv', csv.value.file)
  busy.value = true
  try { return await api.upload(path, form) }
  catch (err) { csv.value = { file: csv.value.file, error: err.message || 'Try again.' }; return null }
  finally { busy.value = false }
}
async function chooseCsv(e) {
  const file = e.target.files[0]
  e.target.value = '' // so the same file can be chosen again after a fix
  if (!file) return
  csv.value = { file }
  const report = await readCsv('/items/import/preview')
  if (report) csv.value = { file, ...report }
  await nextTick()
  csvPanel.value?.focus()
}
async function doImport() {
  const res = await readCsv('/items/import')
  if (!res) return
  csv.value = null
  ui.importResult = { userId: auth.user?.id, undoing: false, imported: res.imported, skipped: res.skippedCount, left: res.itemIds || [], moved: 0,
    link: { path: '/items', query: { createdFrom: res.createdFrom, createdTo: res.createdTo } } }
  await nextTick()
  donePanel.value?.focus()
}

// What the last import added: a link, and one step back. It stays until the user closes it or
// imports again, also when the user goes to another page and back. Only for who imported.
// { userId, imported, skipped, link, left: item ids that Undo still moves, moved, undoing, undone }
const done = computed(() => (ui.importResult?.userId === auth.user?.id ? ui.importResult : null))
const donePanel = ref(null)
const UNDO_BATCH = 100 // the most that one request takes (api/misc.py)
async function undoImport() {
  const d = done.value
  if (d.undoing) return
  d.undoing = true
  try {
    while (d.left.length) {
      d.moved += (await api.post('/items/import/undo', { itemIds: d.left.slice(0, UNDO_BATCH) })).moved
      d.left = d.left.slice(UNDO_BATCH)
    }
    d.undone = true
    await nextTick()
    donePanel.value?.focus()
  } catch (e) {
    ui.error(`Moved ${d.moved} of ${items(d.imported)} to the Trash, then an error stopped the action: ${e.message || 'Try again.'}`)
  } finally { d.undoing = false }
}
const items = (n) => `${n} item${n === 1 ? '' : 's'}`
const rows = (n) => `${n} row${n === 1 ? '' : 's'}`
// A Homebox file needs no translation; name only what HomeHoard had to interpret.
const plainColumns = computed(() => (csv.value?.columns || []).filter((c) => !/^hb\./i.test(c.header)))
const homeboxColumns = computed(() => (csv.value?.columns || []).length - plainColumns.value.length)
const words = (text) => text.toLowerCase().replace(/[\W_]+/g, ' ').trim()
const renamedColumns = computed(() => plainColumns.value.filter((c) => words(c.header) !== words(c.meaning)))
const sameColumns = computed(() => plainColumns.value.length - renamedColumns.value.length)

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

async function download(path, name, done) {
  try { await downloadFile(path, name); ui.toast(done) }
  catch (e) { ui.error('Cannot download the file. Check your connection, then try again.') }
}
// The way this HomeHoard runs comes first.
const installs = isIngress() ? ['addon', 'standalone'] : ['standalone', 'addon']
const DOCS = 'https://github.com/Amantux/homehoard/blob/main/'
</script>

<template>
  <div class="page-head"><h1>Database</h1></div>

  <div class="card">
    <h2>Import / Export</h2>
    <p class="muted">Import a HomeHoard or Homebox CSV file, or your own list. Your own list needs one column
      with the title <strong>Name</strong>. It can also have Quantity, Location, Labels and Price.
      Put a semicolon between two labels.</p>
    <div class="row wrap csv-buttons">
      <button :disabled="busy" @click="fileInput.click()">⬆️ {{ busy ? 'Reading…' : 'Import CSV' }}</button>
      <button class="secondary" @click="download('/items/export', 'homehoard.csv', 'Export downloaded')">⬇️ Export CSV</button>
      <button class="secondary" @click="download('/items/import/sample', 'homehoard-sample.csv', 'Sample downloaded')">⬇️ Sample CSV</button>
      <input ref="fileInput" type="file" accept=".csv,.tsv,.txt" hidden aria-label="CSV file" @change="chooseCsv" />
    </div>

    <section v-if="csv && (csv.error || csv.columns)" ref="csvPanel" tabindex="-1" class="csv-panel"
             :class="{ bad: csv.error }" aria-label="CSV file check">
      <h3>{{ csv.file.name }}</h3>
      <p v-if="csv.error" role="alert">{{ csv.error }}</p>
      <template v-else>
        <p v-if="homeboxColumns">HomeHoard found {{ homeboxColumns }} HomeHoard or Homebox column{{ homeboxColumns === 1 ? '' : 's' }}.</p>
        <template v-if="renamedColumns.length">
          <p>HomeHoard uses another name for {{ renamedColumns.length === 1 ? 'this column' : 'these columns' }}:</p>
          <ul class="csv-map">
            <li v-for="c in renamedColumns" :key="c.header">{{ c.header }} <span aria-hidden="true">→</span><span class="sr-only"> means </span> <strong>{{ c.meaning }}</strong></li>
          </ul>
        </template>
        <p v-if="sameColumns">HomeHoard uses {{ renamedColumns.length ? 'your other' : 'your' }}
          {{ sameColumns === 1 ? 'column' : `${sameColumns} columns` }} with the same name.</p>
        <p v-if="csv.unknownColumns.length">HomeHoard does not know these columns and ignores them:
          <strong>{{ csv.unknownColumns.join(', ') }}</strong>.</p>
        <template v-if="csv.skippedCount">
          <p>HomeHoard will skip {{ rows(csv.skippedCount) }}:</p>
          <ul>
            <li v-for="p in csv.skipped" :key="p.row">Row {{ p.row }}: {{ p.reason }}</li>
            <li v-if="csv.skippedCount > csv.skipped.length">{{ csv.skippedCount - csv.skipped.length }} more</li>
          </ul>
        </template>
        <template v-if="csv.warningCount">
          <p>HomeHoard cannot read some values:</p>
          <ul>
            <li v-for="(p, n) in csv.warnings" :key="n">Row {{ p.row }}: {{ p.reason }}</li>
            <li v-if="csv.warningCount > csv.warnings.length">{{ csv.warningCount - csv.warnings.length }} more</li>
          </ul>
        </template>
      </template>
      <div class="row wrap">
        <button v-if="!csv.error" :disabled="busy" @click="doImport">{{ busy ? 'Importing…' : `Import ${items(csv.importable)}` }}</button>
        <button class="secondary" :disabled="busy" @click="csv = null">{{ csv.error ? 'Close' : 'Cancel' }}</button>
      </div>
    </section>

    <section v-if="done" ref="donePanel" tabindex="-1" class="csv-panel" aria-label="Import result">
      <template v-if="done.undone">
        <p><strong>Moved {{ items(done.moved) }} to the Trash.</strong> You can restore them from there for 30 days.
          New locations and labels stay.</p>
        <p v-if="done.moved < done.imported">The other imported items are not in your lists now, so HomeHoard did not move them.</p>
      </template>
      <template v-else>
        <p><strong>Imported {{ items(done.imported) }}.</strong>
          <template v-if="done.skipped"> Skipped {{ rows(done.skipped) }}.</template></p>
        <p v-if="!done.left.length" class="muted">This import is too large to undo.</p>
      </template>
      <div class="row wrap">
        <router-link v-if="done.undone" to="/trash" class="btn">Open the Trash</router-link>
        <template v-else>
          <router-link :to="done.link" class="btn">View imported items</router-link>
          <button v-if="done.left.length" class="secondary" :disabled="done.undoing" @click="undoImport">
            {{ done.undoing ? 'Moving to the Trash…' : 'Undo import' }}</button>
        </template>
        <button class="ghost" :disabled="done.undoing" @click="ui.importResult = null">Close</button>
      </div>
    </section>
  </div>

  <div class="card" v-if="dbBackend === 'sqlite'">
    <h2>Full backup</h2>
    <p v-if="adminKnown && !isAdmin" class="muted m-0">Only the owner of the first household can download a full
      backup. Ask that person for one.</p>
    <ErrorState v-else-if="dbTargetError" :message="dbTargetError" @retry="loadDbTarget" />
    <template v-else-if="isAdmin">
    <p class="muted" style="max-width:560px">Keep this file in a safe place: it contains your <strong>hidden
      items in plain text</strong>. The backup is a ZIP file with the full database (every item, bin,
      location, user and setting) and all photos and documents. If your household has a vault passphrase, unlock the vault first.</p>
    <button class="secondary" :disabled="backupBusy" @click="doBackup">
      {{ backupBusy ? 'Making backup…' : '⬇️ Download full backup' }}</button>
    <details class="more">
      <summary>How to restore a backup</summary>
      <section v-for="kind in installs" :key="kind">
        <template v-if="kind === 'addon'">
          <h3>Home Assistant add-on</h3>
          <p>Use a Home Assistant backup. It includes all HomeHoard data. Home Assistant cannot restore the ZIP
            file from this page.</p>
          <ol>
            <li>To make a backup, open <strong>Settings → System → Backups</strong> in Home Assistant and make a
              backup that includes the HomeHoard add-on. Do this before you need it.</li>
            <li>To restore, open <strong>Settings → Apps → HomeHoard</strong> (<strong>Add-ons</strong> in
              older versions) and stop HomeHoard.</li>
            <li>Open <strong>Settings → System → Backups</strong> and select the backup.</li>
            <li>Select only the HomeHoard add-on, then restore it.</li>
            <li>Start the add-on and check your items.</li>
          </ol>
          <p>Read more in <a :href="DOCS + 'homehoard/DOCS.md#backup-and-restore'" target="_blank" rel="noopener">Backup
            and restore</a> in the add-on documentation.</p>
        </template>
        <template v-else>
          <h3>Standalone install</h3>
          <p>Use the ZIP file from this page. The data folder is the volume or folder that Docker connects to
            <code>/data</code>. Without Docker, it is the folder in the setting <code>HBOX_DATA_DIR</code>. It
            contains the file <code>homehoard.db</code>.</p>
          <ol>
            <li>Stop HomeHoard, for example with <code>docker stop homehoard</code>.</li>
            <li>In the data folder, move <code>homehoard.db</code> to a safe place. If <code>homehoard.db-wal</code>
              and <code>homehoard.db-shm</code> are there, move them too: they can contain most of your data.</li>
            <li>Extract the ZIP file into the data folder. If it asks, replace the
              <code>attachments</code> folder.</li>
            <li>Start HomeHoard, for example with <code>docker start homehoard</code>, and check your items.</li>
          </ol>
          <p>For checks and file permissions, read the
            <a :href="DOCS + 'docs/runbooks/restore-failure.md'" target="_blank" rel="noopener">restore steps</a> and the
            <a :href="DOCS + 'docs/disaster-recovery.md'" target="_blank" rel="noopener">disaster recovery document</a>.</p>
        </template>
      </section>
    </details>
    </template>
  </div>

  <details v-if="isAdmin || (dbTargetError && dbBackend !== 'sqlite')" class="card advanced">
  <summary><h2>Advanced: database server</h2>
    <span class="muted">PostgreSQL, and one database for more apps. Most homes do not need this.</span></summary>
  <div v-if="dbBackend === 'sqlite'">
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
  <div v-else>
    <h2>PostgreSQL</h2>
    <p class="muted" style="margin:0">HomeHoard uses an external PostgreSQL database.</p>
  </div>

  <div v-if="dbTargetError">
    <h2>Share this database with your other apps</h2>
    <ErrorState :message="dbTargetError" @retry="loadDbTarget" />
  </div>
  <div v-else-if="dbTarget">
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
  </details>
</template>

<style scoped>
.csv-buttons > button { flex: 1 1 150px; max-width: 220px; justify-content: center; min-height: 44px; }
.csv-panel { margin-top: 16px; padding: 14px; border: 1px solid var(--border); border-radius: var(--radius-sm); background: var(--surface-2); overflow-wrap: anywhere; }
.csv-panel.bad { border-color: var(--danger); }
.csv-panel p { margin: 10px 0 4px; }
.csv-panel ul { margin: 0 0 8px; padding-left: 20px; }
.csv-panel .row { margin-top: 14px; }
.csv-panel button, .csv-panel .btn { min-height: 44px; }
.csv-map { columns: 2 180px; }
summary { cursor: pointer; min-height: 44px; }
@media (pointer: coarse) { button { min-height: 44px; } }
.more { margin-top: 10px; }
.more summary { display: list-item; padding: 10px 0; color: var(--accent); }
.more h3 { margin: 14px 0 4px; }
.more code { overflow-wrap: anywhere; }
.more ol { margin: 0; padding-left: 20px; }
.advanced > summary h2 { display: inline; }
.advanced > summary .muted { display: block; margin-top: 4px; font-size: 0.85rem; }
.advanced > div { margin-top: 20px; }
.advanced code, .advanced li { overflow-wrap: anywhere; }
</style>
