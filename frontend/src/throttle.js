// Throttle intent for the active track, shared by the throttle card and keyboard shortcuts.
import { reactive, watch } from 'vue'
import { store, api } from './morapi'

export const throttle = reactive({
  speed: 0,       // target speed 0..1
  direction: 1,   // 1 forward, -1 reverse
  instant: false, // skip the acceleration ramp
  dragging: false,
})

// Follow the trains when nothing is queued, so the controls never lie after
// an emergency stop, a script or another browser changing things.
watch(
  () => [store.state.busy, store.state.queued, store.state.speed, store.state.direction, store.state.active_track],
  ([busy, queued, speed, direction]) => {
    if (throttle.dragging) return
    // While our own speed change ramps, keep showing its target. Programs drive
    // the speed themselves, so then the controls follow the train.
    const manual = busy && (busy.startsWith('set speed') || busy.startsWith('stop'))
    if (manual || (!busy && queued)) return
    throttle.speed = speed ?? 0
    if (direction) throttle.direction = direction
  },
)

export function setSpeed(speed) {
  speed = Math.max(0, Math.min(1, Math.round(speed * 100) / 100))
  throttle.speed = speed
  return speed === 0 ? api.stop() : api.speed(speed, throttle.direction, throttle.instant)
}

export function setDirection(direction) {
  if (direction === throttle.direction) return
  throttle.direction = direction
  // Moving? Then the backend slows down, reverses and speeds up again.
  if (throttle.speed > 0 && store.state.speed > 0) return api.speed(throttle.speed, direction, throttle.instant)
}

export const toggleDirection = () => setDirection(-throttle.direction)
export const stop = () => { throttle.speed = 0; return api.stop() }
export const emergencyStop = () => { throttle.speed = 0; return api.estop() }
