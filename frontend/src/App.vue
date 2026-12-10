<script setup>
import { onMounted, onBeforeUnmount, ref, computed } from 'vue'
import { store, connect, api, setToken } from './morapi'
import { setSpeed, toggleDirection, stop, emergencyStop } from './throttle'
import Throttle from './components/Throttle.vue'
import TrackList from './components/TrackList.vue'
import PointList from './components/PointList.vue'
import SensorList from './components/SensorList.vue'
import ScriptRunner from './components/ScriptRunner.vue'
import LogPanel from './components/LogPanel.vue'

const showKeys = ref(false)
const tokenInput = ref('')
const pendingKey = ref(null) // 'p' waits for a point number, like the curses UI
const s = computed(() => store.state)
const ver = computed(() => s.value.version || {})
// The bundle this page runs; the server reports the bundle it now serves.
const myBuild = (import.meta.url.match(/assets\/(index-[^/?#]+\.js)/) || [])[1]
const stale = computed(() => myBuild && ver.value.ui && ver.value.ui !== myBuild)
const reload = () => window.location.reload()

// Remote starts lock: set by a sensor timeout or by hand, see controller.py
const lock = computed(() => s.value.remote_lock)
const lockSince = computed(() => lock.value && new Date(lock.value.since * 1000).toLocaleString([], { dateStyle: 'short', timeStyle: 'short' }))
async function unlockStarts() {
  if (window.confirm('Re-enable starting scripts?\n\nCheck the layout first: ' + lock.value.reason + '.')) await api.remoteStarts(true)
}
async function toggleLock() {
  if (lock.value) await unlockStarts()
  else await api.remoteStarts(false, 'locked on the dashboard')
}

function onKey(ev) {
  const tag = ev.target.tagName
  if (ev.ctrlKey || ev.metaKey || ev.altKey) return
  if (ev.key === 'Escape') { emergencyStop(); return }
  if (['INPUT', 'TEXTAREA', 'SELECT'].includes(tag)) return
  const k = ev.key.toLowerCase()

  if (pendingKey.value === 'p') {
    pendingKey.value = null
    if (/^[0-9]$/.test(k)) api.point(Number(k))
    return
  }
  if (/^[0-9]$/.test(k)) setSpeed(k === '0' ? 1 : Number(k) / 10)
  else if (k === 'd') toggleDirection()
  else if (k === 's' || k === ' ') { ev.preventDefault(); stop() }
  else if (k === 'e') emergencyStop()
  else if (k === 't' && s.value.tracks.length > 1) api.track((s.value.active_track + 1) % s.value.tracks.length)
  else if (k === 'p' && s.value.points.length) pendingKey.value = 'p'
  else if (k === '?') showKeys.value = !showKeys.value
}

onMounted(() => { connect(); window.addEventListener('keydown', onKey) })
onBeforeUnmount(() => window.removeEventListener('keydown', onKey))
</script>

<template>
  <header class="top">
    <div class="brand">
      <span class="logo">🚂</span>
      <div>
        <div class="title">MoRaPi</div>
        <div class="sub muted">{{ s.name || 'track' }}<span v-if="s.mock"> · simulated GPIO</span></div>
      </div>
      <div v-if="ver.version" class="version mono" :title="ver.commit ? `MoRaPi ${ver.version}, git commit ${ver.commit}` : `MoRaPi ${ver.version}`">
        v{{ ver.version }}<span v-if="ver.commit"> · {{ ver.commit }}</span>
      </div>
    </div>
    <div class="status">
      <span class="pill" :class="store.connected ? 'ok' : 'bad'">
        <i></i>{{ store.connected ? 'Live' : 'Reconnecting…' }}
      </span>
      <span v-if="s.busy" class="pill busy"><i></i>{{ s.busy }}<template v-if="s.queued"> +{{ s.queued }} queued</template>
        <button class="pillstop" title="Stop the program and slow down to a stop" @click="api.stop()">■ Stop</button>
      </span>
      <button class="ghost small lockbtn" :class="{ locked: lock }" @click="toggleLock"
              :title="lock ? 'Starting scripts is locked: click to re-enable' : 'Lock: refuse to start scripts (web, API, MQTT, CLI) until re-enabled'">
        {{ lock ? '🔒 Starts locked' : '🔓' }}
      </button>
      <span v-if="pendingKey === 'p'" class="pill">Point number?</span>
      <button class="ghost small" title="Keyboard shortcuts (?)" @click="showKeys = !showKeys">⌨</button>
    </div>
    <button class="estop" title="Emergency stop (E or Esc)" @click="emergencyStop">
      <span>STOP</span><small>emergency</small>
    </button>
  </header>

  <div v-if="showKeys" class="keys card">
    <span><kbd>1</kbd>–<kbd>9</kbd> 10–90%</span>
    <span><kbd>0</kbd> 100%</span>
    <span><kbd>D</kbd> reverse direction</span>
    <span><kbd>S</kbd>/<kbd>Space</kbd> stop</span>
    <span><kbd>E</kbd>/<kbd>Esc</kbd> emergency stop</span>
    <span><kbd>T</kbd> next track</span>
    <span><kbd>P</kbd> then <kbd>0</kbd>–<kbd>9</kbd> toggle point</span>
  </div>

  <div v-if="stale" class="banner update">
    MoRaPi has been updated since this page was opened.
    <button class="small primary" @click="reload">Reload</button>
  </div>

  <div v-if="lock" class="banner lock">
    <div>
      <b>Starting scripts is locked</b>: {{ lock.reason }}, {{ lockSince }}<template v-if="lock.by !== 'MoRaPi'"> (by {{ lock.by }})</template>.
      <div class="muted small-txt">Scripts from the dashboard, API, MQTT and cron are refused until you re-enable them. Stop, speed and points still work.</div>
    </div>
    <button class="small primary" @click="unlockStarts">Re-enable</button>
  </div>

  <div v-if="store.connected && !s.ok" class="banner">
    The track is not initialised. Check that pigpiod is running and the pins in your config are right, then restart MoRaPi.
  </div>

  <main class="grid">
    <Throttle class="a-throttle" />
    <TrackList class="a-tracks" />
    <PointList class="a-points" />
    <SensorList class="a-sensors" />
    <ScriptRunner class="a-script" />
    <LogPanel class="a-log" />
  </main>

  <div v-if="store.needToken" class="overlay">
    <form class="card login" @submit.prevent="setToken(tokenInput.trim()); tokenInput = ''">
      <h2>API token needed</h2>
      <p class="muted">This MoRaPi was started with an API token. Enter it to use the dashboard. It's saved in this browser.</p>
      <input v-model="tokenInput" type="password" autocomplete="current-password" placeholder="Token" autofocus />
      <button class="primary" :disabled="!tokenInput.trim()">Connect</button>
    </form>
  </div>

  <transition name="fade">
    <div v-if="store.toast" class="toast" :class="store.toast.kind" @click="store.toast = null">{{ store.toast.text }}</div>
  </transition>
</template>

<style scoped>
.top {
  position: sticky; top: 0; z-index: 10; display: flex; align-items: center; gap: 1rem;
  padding: .7rem 1.2rem; background: rgba(15, 20, 25, .88); backdrop-filter: blur(8px);
  border-bottom: 1px solid var(--border);
}
.brand { display: flex; align-items: center; gap: .7rem; }
.logo { font-size: 1.8rem; }
.version {
  font-size: .72rem; color: var(--muted); padding: .15rem .5rem; border: 1px solid var(--border);
  border-radius: 999px; margin-left: .3rem; align-self: center; white-space: nowrap;
}
.banner.lock { display: flex; align-items: center; gap: 1rem; justify-content: space-between; }
.banner.lock .small-txt { font-size: .8rem; margin-top: .2rem; }
.lockbtn.locked { color: var(--danger); border-color: var(--danger); }
.banner.update { background: rgba(76, 154, 255, .12); border-color: rgba(76, 154, 255, .45); display: flex; align-items: center; gap: 1rem; }
.title { font-weight: 700; font-size: 1.15rem; letter-spacing: .02em; }
.sub { font-size: .8rem; }
.status { flex: 1; display: flex; gap: .5rem; align-items: center; justify-content: flex-end; flex-wrap: wrap; }
.pill {
  display: inline-flex; align-items: center; gap: .4rem; font-size: .8rem; padding: .25rem .65rem;
  border-radius: 999px; background: var(--panel-2); border: 1px solid var(--border); white-space: nowrap;
  max-width: 22rem; overflow: hidden; text-overflow: ellipsis;
}
.pill.busy { padding-right: .25rem; max-width: 30rem; }
.pillstop { font-size: .72rem; padding: .1rem .5rem; border-radius: 999px; margin-left: .2rem; color: var(--rev); border-color: var(--rev); background: transparent; }
.pill i { width: .5rem; height: .5rem; border-radius: 50%; background: var(--muted); flex: none; }
.pill.ok i { background: var(--accent); box-shadow: 0 0 8px var(--accent); }
.pill.bad i { background: var(--danger); }
.pill.busy i { background: var(--info); animation: pulse 1s infinite; }
@keyframes pulse { 50% { opacity: .3; } }
.estop {
  background: var(--danger); border: none; color: #fff; border-radius: 12px; padding: .45rem 1.2rem;
  display: flex; flex-direction: column; align-items: center; line-height: 1.05;
  box-shadow: 0 0 0 3px rgba(229, 72, 77, .25), 0 4px 14px rgba(229, 72, 77, .35);
}
.estop:hover:not(:disabled) { background: #f05b60; }
.estop span { font-weight: 800; font-size: 1.1rem; letter-spacing: .08em; }
.estop small { font-size: .65rem; text-transform: uppercase; letter-spacing: .1em; opacity: .85; }
.keys { margin: 1rem 1.2rem 0; display: flex; flex-wrap: wrap; gap: .5rem 1.4rem; font-size: .85rem; }
.banner {
  margin: 1rem 1.2rem 0; padding: .8rem 1rem; border-radius: var(--radius);
  background: rgba(229, 72, 77, .12); border: 1px solid rgba(229, 72, 77, .4);
}
.grid {
  display: grid; gap: 1rem; padding: 1rem 1.2rem 2rem;
  grid-template-columns: repeat(12, minmax(0, 1fr));
  grid-template-areas:
    "th th th th th tr tr tr tr tr tr tr"
    "th th th th th po po po se se se se"
    "sc sc sc sc sc lo lo lo lo lo lo lo";
}
.a-throttle { grid-area: th; }
.a-tracks { grid-area: tr; }
.a-points { grid-area: po; }
.a-sensors { grid-area: se; }
.a-script { grid-area: sc; }
.a-log { grid-area: lo; }
@media (max-width: 1100px) {
  .grid { grid-template-areas: "th th th th th th tr tr tr tr tr tr" "po po po po po po se se se se se se" "sc sc sc sc sc sc lo lo lo lo lo lo"; }
}
@media (max-width: 760px) {
  .grid { grid-template-columns: 1fr; grid-template-areas: "th" "tr" "po" "se" "lo" "sc"; padding: .8rem; }
  .top { padding: .6rem .8rem; gap: .6rem; }
  .sub, .status button, .version { display: none; }
}
.overlay { position: fixed; inset: 0; z-index: 30; display: grid; place-items: center; background: rgba(5, 8, 12, .75); backdrop-filter: blur(4px); }
.login { width: min(92vw, 24rem); display: flex; flex-direction: column; gap: .8rem; }
.login p { margin: 0; font-size: .9rem; }
.login input { font: inherit; color: var(--text); background: var(--bg); border: 1px solid var(--border); border-radius: 10px; padding: .6rem .8rem; }
.login input:focus { outline: none; border-color: var(--info); }
.toast {
  position: fixed; bottom: 1.2rem; left: 50%; transform: translateX(-50%); z-index: 20;
  max-width: min(90vw, 36rem); padding: .75rem 1.1rem; border-radius: 12px; white-space: pre-line;
  background: #3a1d20; border: 1px solid var(--danger); box-shadow: 0 8px 30px rgba(0, 0, 0, .5); cursor: pointer;
}
.toast.info { background: #16283d; border-color: var(--info); }
.fade-enter-active, .fade-leave-active { transition: opacity .2s; }
.fade-enter-from, .fade-leave-to { opacity: 0; }
</style>
