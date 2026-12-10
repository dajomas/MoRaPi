<script setup>
import { ref, watch, computed } from 'vue'
import { api, store, notify, loadScripts } from '../morapi'

const script = ref(localStorage.getItem('morapi.script') || '')
const name = ref(localStorage.getItem('morapi.scriptName') || '')
const selected = ref('')
const errors = ref([])
const help = ref('')
const showHelp = ref(false)
const fileInput = ref(null)

watch(() => store.scripts, (list) => {
  if (!list.includes(selected.value)) selected.value = list[0] || ''
}, { immediate: true })
watch(script, (v) => localStorage.setItem('morapi.script', v))

// Show a program in the editor as soon as it starts, wherever it was started
// from (the dropdown, morapi_cli.py, MQTT/Home Assistant).
// A short script can finish before the dashboard sees it running, so also look
// at the last finished job. Only programs newer than the last one shown count.
let shownJob = null
watch(() => [store.state.server_time !== undefined, store.state.job, store.state.last_job], ([loaded, running, last]) => {
  if (!loaded) return
  if (shownJob === null && !running) { shownJob = last ? last.id : 0; return }  // page just opened: keep the editor
  const job = running || last
  if (!job || !job.script || job.id <= (shownJob ?? -1)) return
  shownJob = job.id
  script.value = job.script
  name.value = job.name || ''
  errors.value = []
}, { immediate: true })

function clearEditor() {
  script.value = ''
  name.value = ''
  errors.value = []
}
watch(name, (v) => localStorage.setItem('morapi.scriptName', v))

const example = `# order command options...
1 set_speed 0.5 forward
2 run_until 0.4 forward 0 2
3 point_toggle 0
4 run_for 0.6 reverse 5
5 stop`

function started(what) { notify(`${what} started`, 'info') }

const running = computed(() => store.state.busy)
const locked = computed(() => !!store.state.remote_lock)
const lockedTitle = 'Starting scripts is locked. Re-enable it in the banner at the top.'
const sections = computed(() => store.state.sections || [])
const stateText = { waiting: 'not started', running: 'running', done: 'done', failed: 'failed', stopped: 'stopped', interrupted: 'stopped' }
const stopping = ref(false)
async function stopProgram(afterStep = false) {
  stopping.value = true
  await api.stop(afterStep)
  if (afterStep) notify('Stopping after the current step', 'info')
  setTimeout(() => { stopping.value = false }, 800)
}

async function runSelected() {
  if (!selected.value) return
  const res = await api.runScript(selected.value)
  if (res.ok) started(selected.value)
}

async function openSelected() {
  if (!selected.value) return
  const res = await api.readScript(selected.value)
  if (res.ok) { script.value = res.script; name.value = res.name; errors.value = [] }
}

async function runEditor() {
  errors.value = []
  const res = await api.script(script.value)
  if (!res.ok) errors.value = res.errors || []
  else started('Script')
}

async function saveToPi() {
  errors.value = []
  const res = await api.saveScript(name.value.trim(), script.value)
  if (!res.ok) { errors.value = res.errors || []; return }
  name.value = res.name
  await loadScripts()
  selected.value = res.name
  notify(`Saved ${res.name} on the Pi`, 'info')
}

async function toggleHelp() {
  showHelp.value = !showHelp.value
  if (showHelp.value && !help.value) help.value = (await api.info()).help
}

const isYaml = computed(() => /^(steps|sections)\s*:/m.test(script.value))
const beforeConvert = ref(null)
watch(script, (v) => { if (beforeConvert.value !== null && v !== convertedText) beforeConvert.value = null })
let convertedText = null

async function convertToYaml() {
  errors.value = []
  const res = await api.convert(script.value)
  if (!res.ok) { errors.value = res.errors || []; return }
  const old = script.value
  convertedText = res.script
  script.value = res.script
  beforeConvert.value = old
  notify(name.value.trim() ? `Converted to YAML. Save to Pi stores it as ${name.value.trim()}.yml` : 'Converted to YAML', 'info')
}

function undoConvert() {
  script.value = beforeConvert.value
  beforeConvert.value = null
}

function load(ev) {
  const f = ev.target.files[0]
  if (!f) return
  f.text().then((t) => { script.value = t; name.value = f.name.replace(/\.(scr|ya?ml)$/, '') })
  ev.target.value = ''
}

function download() {
  const blob = new Blob([script.value.endsWith('\n') ? script.value : script.value + '\n'], { type: 'text/plain' })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = (name.value.trim() || 'program') + (/^(steps|sections)\s*:/m.test(script.value) ? '.yml' : '.scr')
  a.click()
  URL.revokeObjectURL(a.href)
}
</script>

<template>
  <section class="card script">
    <h2>
      Programs <span class="spacer"></span>
      <button class="ghost small" :disabled="!script && !name" title="Clear the editor" @click="clearEditor">Clear</button>
      <button class="ghost small" @click="toggleHelp">{{ showHelp ? 'Hide help' : 'Help' }}</button>
    </h2>

    <div v-if="running" class="running">
      <span class="dot"></span>
      <div class="what">
        <div>Running <b>{{ running }}</b></div>
        <div v-if="store.state.queued" class="muted small-txt">{{ store.state.queued }} more queued</div>
      </div>
      <div class="stops">
        <button class="finishbtn" :disabled="stopping" title="Let the current step finish, skip the rest of the program, then slow down to a stop"
                @click="stopProgram(true)">⏭ After this step</button>
        <button class="stopbtn" :disabled="stopping" title="Cancel the program and anything queued now, then slow the train down to a stop"
                @click="stopProgram(false)">■ Stop program</button>
      </div>
    </div>

    <ul v-if="sections.length" class="sections">
      <li v-for="sec in sections" :key="sec.name" :class="sec.state">
        <span class="dot"></span>
        <b class="mono">{{ sec.name }}</b>
        <span class="muted">{{ sec.track_label }}</span>
        <span class="step mono muted">{{ sec.step || '' }}</span>
        <span class="state">{{ stateText[sec.state] || sec.state }}</span>
      </li>
    </ul>

    <div class="saved">
      <select v-model="selected" :disabled="!store.scripts.length" aria-label="Saved scripts">
        <option v-if="!store.scripts.length" value="">No scripts saved on the Pi yet</option>
        <option v-for="s in store.scripts" :key="s" :value="s">{{ s }}</option>
      </select>
      <button class="primary" :disabled="!selected || locked" :title="locked ? lockedTitle : ''" @click="runSelected">▶ Run</button>
      <button :disabled="!selected" title="Open in the editor" @click="openSelected">Open</button>
    </div>

    <pre v-if="showHelp" class="help mono">{{ help || 'Loading…' }}</pre>
    <textarea v-model="script" class="mono" spellcheck="false" :placeholder="example" rows="8"></textarea>
    <ul v-if="errors.length" class="errors">
      <li v-for="(e, i) in errors" :key="i">{{ /^\d+:/.test(e) ? 'Line ' + e : e }}</li>
    </ul>
    <div class="row">
      <button class="primary" :disabled="!script.trim() || locked" :title="locked ? lockedTitle : ''" @click="runEditor">▶ Run editor</button>
      <input v-model="name" class="name mono" placeholder="name" aria-label="Script name" />
      <button :disabled="!script.trim() || !name.trim()" title="Save in the scripts folder on the Pi" @click="saveToPi">Save to Pi</button>
      <button v-if="beforeConvert !== null" class="ghost small" title="Put the .scr script back" @click="undoConvert">Undo convert</button>
      <button v-else class="ghost small" :disabled="!script.trim() || isYaml" :title="isYaml ? 'This script is already YAML' : 'Rewrite this script as a YAML script (comments are kept)'"
              @click="convertToYaml">Convert to YAML</button>
      <span class="spacer"></span>
      <button class="ghost small" title="Load a .scr or .yml script from this computer" @click="fileInput.click()">Import</button>
      <button class="ghost small" :disabled="!script.trim()" title="Download as .scr (or .yml for a YAML script)" @click="download">Export</button>
      <input ref="fileInput" type="file" accept=".scr,.yml,.yaml,.txt,text/plain" hidden @change="load" />
    </div>
    <p class="muted hint">Programs run after anything already queued. Stop program cancels the running program and slows the train down to a stop; After this step lets the current step finish first. The emergency stop cuts power at once.
      Saved scripts can also be started with <span class="mono">morapi_cli.py run &lt;name&gt;</span> or over MQTT.</p>
  </section>
</template>

<style scoped>
.script { display: flex; flex-direction: column; gap: .7rem; }
.running {
  display: flex; align-items: center; gap: .7rem; padding: .6rem .7rem; border-radius: 10px;
  background: rgba(76, 154, 255, .1); border: 1px solid rgba(76, 154, 255, .45);
}
.running .dot { width: .6rem; height: .6rem; border-radius: 50%; background: var(--info); animation: pulse 1s infinite; flex: none; }
@keyframes pulse { 50% { opacity: .3; } }
.running .what { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; }
.small-txt { font-size: .78rem; }
.stops { display: flex; gap: .4rem; flex-wrap: wrap; justify-content: flex-end; }
.finishbtn { white-space: nowrap; }
.stopbtn { border-color: var(--rev); color: var(--rev); font-weight: 600; white-space: nowrap; }
.stopbtn:hover:not(:disabled) { background: rgba(232, 163, 61, .12); border-color: var(--rev); }
.saved { display: flex; gap: .5rem; }
.sections { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: .3rem; font-size: .85rem; }
.sections li {
  display: grid; grid-template-columns: .6rem auto auto 1fr auto; gap: .55rem; align-items: center;
  padding: .35rem .6rem; border-radius: 8px; background: var(--panel-2);
}
.sections .dot { width: .6rem; height: .6rem; border-radius: 50%; background: var(--muted); }
.sections .running .dot { background: var(--info); animation: pulse 1s infinite; }
.sections .done .dot { background: var(--accent); }
.sections .failed .dot, .sections .interrupted .dot, .sections .stopped .dot { background: var(--rev); }
.sections .step { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: .78rem; }
.sections .state { font-size: .7rem; text-transform: uppercase; letter-spacing: .06em; color: var(--muted); }
.sections .running .state { color: var(--info); }
.sections .failed .state { color: var(--danger, #e5484d); }
select, .name {
  font: inherit; color: var(--text); background: var(--bg); border: 1px solid var(--border);
  border-radius: 10px; padding: .5rem .7rem; min-width: 0;
}
select { flex: 1; }
.name { width: 8.5rem; font-size: .85rem; }
select:focus, .name:focus, textarea:focus { outline: none; border-color: var(--info); }
textarea {
  width: 100%; resize: vertical; min-height: 9rem; background: var(--bg); color: var(--text);
  border: 1px solid var(--border); border-radius: 10px; padding: .7rem; font-size: .85rem; line-height: 1.5;
}
.row { display: flex; gap: .5rem; flex-wrap: wrap; align-items: center; }
.spacer { flex: 1; }
.errors { margin: 0; padding: .6rem .8rem .6rem 1.8rem; border-radius: 10px; background: rgba(229, 72, 77, .1); border: 1px solid rgba(229, 72, 77, .4); font-size: .85rem; }
.help { max-height: 16rem; overflow: auto; font-size: .75rem; background: var(--bg); padding: .7rem; border-radius: 10px; margin: 0; }
.hint { font-size: .78rem; margin: 0; }
</style>
