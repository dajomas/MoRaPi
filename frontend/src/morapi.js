// Shared state + API client for the MoRaPi Flask backend (web_track.py).
import { reactive } from 'vue'

export const store = reactive({
  connected: false,
  state: { ok: false, tracks: [], sensors: [], points: [] },
  logs: [],
  clockSkew: 0, // server_time - local time, seconds
  toast: null,
  needToken: false,
  scripts: [],
})

const TOKEN_KEY = 'morapi.token'
export const getToken = () => localStorage.getItem(TOKEN_KEY) || ''
export function setToken(token) {
  if (token) localStorage.setItem(TOKEN_KEY, token)
  else localStorage.removeItem(TOKEN_KEY)
  store.needToken = false
  connect()
}
function authHeaders() {
  const t = getToken()
  return t ? { Authorization: `Bearer ${t}` } : {}
}

const MAX_LOGS = 500
let source = null
let lastSeq = 0

export async function connect() {
  if (source) source.close()
  source = null
  // Check the token first: EventSource cannot report a 401
  try {
    const res = await fetch('/api/state', { headers: authHeaders() })
    if (res.status === 401) { store.needToken = true; store.connected = false; return }
  } catch { /* server down: EventSource below keeps retrying */ }
  const token = getToken()
  source = new EventSource(`/api/events?since=${lastSeq}` + (token ? `&token=${encodeURIComponent(token)}` : ''))
  loadScripts()
  source.onopen = () => { store.connected = true }
  source.onerror = async () => {
    store.connected = false // EventSource retries by itself, unless the token is now wrong
    const res = await fetch('/api/state', { headers: authHeaders() }).catch(() => null)
    if (res && res.status === 401 && source) { source.close(); store.needToken = true }
  }
  source.onmessage = (ev) => {
    const { state, logs } = JSON.parse(ev.data)
    store.connected = true
    store.state = state
    if (state.server_time) store.clockSkew = state.server_time - Date.now() / 1000
    if (logs && logs.length) {
      lastSeq = logs[logs.length - 1].seq
      store.logs.push(...logs)
      if (store.logs.length > MAX_LOGS) store.logs.splice(0, store.logs.length - MAX_LOGS)
    }
  }
}

let toastTimer = null
export function notify(text, kind = 'error') {
  store.toast = { text, kind }
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => { store.toast = null }, 5000)
}

export async function request(method, path, payload, { quiet = false } = {}) {
  try {
    const res = await fetch(`/api/${path}`, {
      method,
      headers: { ...(payload !== undefined ? { 'Content-Type': 'application/json' } : {}), ...authHeaders() },
      body: payload !== undefined ? JSON.stringify(payload) : undefined,
    })
    const data = await res.json().catch(() => ({}))
    if (res.status === 401) { store.needToken = true; return { ok: false, ...data } }
    if (!res.ok) {
      if (!quiet) notify((data.errors || [`Request failed (${res.status})`]).join('\n'))
      return { ok: false, ...data }
    }
    return { ok: true, ...data }
  } catch (err) {
    notify(`Cannot reach MoRaPi: ${err.message}`)
    return { ok: false, errors: [err.message] }
  }
}

export const post = (path, payload = {}, opts) => request('POST', path, payload, opts)
export const get = (path, opts) => request('GET', path, undefined, opts)

export async function loadScripts() {
  const res = await get('scripts', { quiet: true })
  if (res.ok) store.scripts = res.scripts || []
}

export const api = {
  speed: (speed, direction, force = false) => post('speed', { speed, direction, force }),
  stop: (afterStep = false) => post('stop', { after_step: afterStep }),
  estop: () => post('estop'),
  track: (track) => post('track', { track }),
  point: (point, state = 'toggle') => post('point', { point, state }),
  script: (script) => post('script', { script }, { quiet: true }),
  resetSensors: () => post('sensors/reset'),
  mockSensor: (idx) => post(`mock/sensor/${idx}`),
  info: () => get('info'),
  runScript: (name) => post(`scripts/${encodeURIComponent(name)}/run`),
  readScript: (name) => get(`scripts/${encodeURIComponent(name)}`),
  convert: (script) => post('convert', { script }, { quiet: true }),
  remoteStarts: (enabled, reason) => post('remote-starts', { enabled, reason, source: 'dashboard' }),
  saveScript: (name, script) => request('PUT', `scripts/${encodeURIComponent(name)}`, { script }, { quiet: true }),
}

export function nowServer() {
  return Date.now() / 1000 + store.clockSkew
}
