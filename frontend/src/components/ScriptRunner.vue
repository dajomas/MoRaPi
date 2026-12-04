<script setup>
import { ref } from 'vue'
import { api, store } from '../morapi'

const script = ref(localStorage.getItem('morapi.script') || '')
const errors = ref([])
const help = ref('')
const showHelp = ref(false)
const fileInput = ref(null)

const example = `# order command options...
1 set_speed 0.5 forward
2 run_until 0.4 forward 0 2
3 point_toggle 0
4 run_for 0.6 reverse 5
5 stop`

async function run() {
  localStorage.setItem('morapi.script', script.value)
  errors.value = []
  const res = await api.script(script.value)
  if (!res.ok) errors.value = res.errors || []
  else { store.toast = { text: 'Script started', kind: 'info' }; setTimeout(() => { store.toast = null }, 2000) }
}

async function toggleHelp() {
  showHelp.value = !showHelp.value
  if (showHelp.value && !help.value) help.value = (await api.info()).help
}

function load(ev) {
  const f = ev.target.files[0]
  if (!f) return
  f.text().then((t) => { script.value = t })
  ev.target.value = ''
}

function save() {
  const blob = new Blob([script.value.endsWith('\n') ? script.value : script.value + '\n'], { type: 'text/plain' })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = 'program.scr'
  a.click()
  URL.revokeObjectURL(a.href)
}
</script>

<template>
  <section class="card script">
    <h2>
      Program <span class="spacer"></span>
      <button class="ghost small" @click="toggleHelp">{{ showHelp ? 'Hide help' : 'Help' }}</button>
    </h2>
    <pre v-if="showHelp" class="help mono">{{ help || 'Loading…' }}</pre>
    <textarea v-model="script" class="mono" spellcheck="false" :placeholder="example" rows="8"></textarea>
    <ul v-if="errors.length" class="errors">
      <li v-for="(e, i) in errors" :key="i">Line {{ e }}</li>
    </ul>
    <div class="row">
      <button class="primary" :disabled="!script.trim()" @click="run">▶ Run</button>
      <button @click="fileInput.click()">Load .scr</button>
      <button :disabled="!script.trim()" @click="save">Save</button>
      <input ref="fileInput" type="file" accept=".scr,.txt,text/plain" hidden @change="load" />
    </div>
    <p class="muted hint">Runs after anything already queued. The emergency stop also cancels a running program.</p>
  </section>
</template>

<style scoped>
.script { display: flex; flex-direction: column; gap: .7rem; }
textarea {
  width: 100%; resize: vertical; min-height: 9rem; background: var(--bg); color: var(--text);
  border: 1px solid var(--border); border-radius: 10px; padding: .7rem; font-size: .85rem; line-height: 1.5;
}
textarea:focus { outline: none; border-color: var(--info); }
.row { display: flex; gap: .5rem; flex-wrap: wrap; }
.errors { margin: 0; padding: .6rem .8rem .6rem 1.8rem; border-radius: 10px; background: rgba(229, 72, 77, .1); border: 1px solid rgba(229, 72, 77, .4); font-size: .85rem; }
.help { max-height: 16rem; overflow: auto; font-size: .75rem; background: var(--bg); padding: .7rem; border-radius: 10px; margin: 0; }
.hint { font-size: .78rem; margin: 0; }
</style>
