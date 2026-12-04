<script setup>
import { computed, ref, onMounted, onBeforeUnmount } from 'vue'
import { store, api, nowServer } from '../morapi'

const sensors = computed(() => store.state.sensors || [])
const now = ref(nowServer())
let timer
onMounted(() => { timer = setInterval(() => { now.value = nowServer() }, 500) })
onBeforeUnmount(() => clearInterval(timer))

function ago(ts) {
  if (!ts) return '—'
  const s = Math.max(0, Math.floor(now.value - ts))
  if (s < 60) return `${s}s ago`
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s ago`
  return `${Math.floor(s / 3600)}h ago`
}
function lap(sec) {
  if (sec == null) return '—'
  const m = Math.floor(sec / 60)
  const s = (sec % 60).toFixed(1)
  return m ? `${m}:${s.padStart(4, '0')}` : `${s}s`
}
const fresh = (st) => st && st.last && now.value - st.last < 1.5
</script>

<template>
  <section class="card">
    <h2>
      Sensors <span class="spacer"></span>
      <button v-if="sensors.length" class="ghost small" title="Reset lap counters" @click="api.resetSensors()">Reset</button>
    </h2>
    <div v-if="!sensors.length" class="empty">No sensors configured. Add them with <span class="mono">--sensor</span>.</div>
    <table v-else>
      <thead><tr><th>Sensor</th><th>Last</th><th>Lap</th><th class="r">Laps</th><th v-if="store.state.mock"></th></tr></thead>
      <tbody>
        <tr v-for="sn in sensors" :key="sn.index" :class="{ fresh: fresh(sn.stats) }">
          <td><span class="dot"></span>{{ sn.index }} <span class="muted mono">GPIO{{ sn.pin }}</span></td>
          <td class="muted">{{ ago(sn.stats?.last) }}</td>
          <td class="mono">{{ lap(sn.stats?.lap) }}</td>
          <td class="r mono">{{ sn.stats?.laps ?? 0 }}</td>
          <td v-if="store.state.mock" class="r">
            <button class="small ghost" title="Simulate a train passing" @click="api.mockSensor(sn.index)">Pass</button>
          </td>
        </tr>
      </tbody>
    </table>
  </section>
</template>

<style scoped>
table { width: 100%; border-collapse: collapse; font-size: .9rem; }
th { text-align: left; font-weight: 500; color: var(--muted); font-size: .75rem; padding: 0 .4rem .4rem; }
td { padding: .5rem .4rem; border-top: 1px solid var(--border); white-space: nowrap; }
.r { text-align: right; }
.dot { display: inline-block; width: .55rem; height: .55rem; border-radius: 50%; background: var(--panel-2); border: 1px solid var(--muted); margin-right: .45rem; transition: background .2s; }
tr.fresh .dot { background: var(--info); border-color: var(--info); box-shadow: 0 0 10px var(--info); }
tr.fresh td { background: rgba(76, 154, 255, .06); }
</style>
