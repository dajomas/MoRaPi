// Shared state + API client for the MoRaPi Flask backend (web_track.py).
import { reactive } from 'vue'

export const store = reactive({
  connected: false,
  state: { ok: false, tracks: [], sensors: [], points: [] },
  logs: [],
  clockSkew: 0, // server_time - local time, seconds
  toast: null,
})

const MAX_LOGS = 500
let source = null
let lastSeq = 0

export function connect() {
  if (source) source.close()
  source = new EventSource(`/api/events?since=${lastSeq}`)
  source.onopen = () => { store.connected = true }
  source.onerror = () => { store.connected = false } // EventSource retries by itself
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

export async function post(path, payload = {}, { quiet = false } = {}) {
  try {
    const res = await fetch(`/api/${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
    const data = await res.json().catch(() => ({}))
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

export const api = {
  speed: (speed, direction, force = false) => post('speed', { speed, direction, force }),
  stop: () => post('stop'),
  estop: () => post('estop'),
  track: (track) => post('track', { track }),
  point: (point, state = 'toggle') => post('point', { point, state }),
  script: (script) => post('script', { script }, { quiet: true }),
  resetSensors: () => post('sensors/reset'),
  mockSensor: (idx) => post(`mock/sensor/${idx}`),
  info: () => fetch('/api/info').then((r) => r.json()),
}

export function nowServer() {
  return Date.now() / 1000 + store.clockSkew
}
