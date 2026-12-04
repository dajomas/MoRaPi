<script setup>
import { ref, watch, nextTick, computed } from 'vue'
import { store } from '../morapi'

const box = ref(null)
const follow = ref(true)
const clearedAt = ref(0)
const lines = computed(() => store.logs.filter((l) => l.seq > clearedAt.value))

function onScroll() {
  const el = box.value
  follow.value = el.scrollHeight - el.scrollTop - el.clientHeight < 30
}
watch(() => store.logs.length, async () => {
  if (!follow.value) return
  await nextTick()
  if (box.value) box.value.scrollTop = box.value.scrollHeight
})
const time = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour12: false })
const kind = (m) => (m.startsWith('!!') || /error|invalid|unable|fail/i.test(m) ? 'err' : m.startsWith('* Passing') ? 'sensor' : '')
function clear() { clearedAt.value = store.logs.length ? store.logs[store.logs.length - 1].seq : 0 }
</script>

<template>
  <section class="card log">
    <h2>
      Output <span class="spacer"></span>
      <button v-if="!follow" class="ghost small" @click="follow = true; box.scrollTop = box.scrollHeight">↓ Latest</button>
      <button class="ghost small" @click="clear">Clear</button>
    </h2>
    <div ref="box" class="lines mono" @scroll="onScroll">
      <div v-if="!lines.length" class="empty">Nothing yet. Messages from the track show up here.</div>
      <div v-for="l in lines" :key="l.seq" class="line" :class="kind(l.msg)">
        <span class="t">{{ time(l.ts) }}</span><span class="m">{{ l.msg }}</span>
      </div>
    </div>
  </section>
</template>

<style scoped>
.log { display: flex; flex-direction: column; min-height: 18rem; }
.lines { flex: 1; overflow: auto; max-height: 26rem; background: var(--bg); border-radius: 10px; padding: .6rem .7rem; font-size: .8rem; line-height: 1.55; }
.line { display: flex; gap: .8rem; white-space: pre-wrap; word-break: break-word; }
.t { color: var(--muted); flex: none; opacity: .7; }
.line.err .m { color: #ff8f93; }
.line.sensor .m { color: var(--info); }
</style>
