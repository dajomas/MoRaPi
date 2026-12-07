<script setup>
import { computed } from 'vue'
import { store, api } from '../morapi'

const s = computed(() => store.state)
// track number -> name of the parallel section driving it
const sectionOf = computed(() => Object.fromEntries((s.value.sections || [])
  .filter((sec) => sec.state === 'running' && sec.track != null).map((sec) => [sec.track, sec.name])))
</script>

<template>
  <section class="card">
    <h2>Tracks <span class="spacer"></span><span class="muted">{{ s.tracks.length }}</span></h2>
    <div v-if="!s.tracks.length" class="empty">No tracks configured.</div>
    <ul class="list">
      <li v-for="(t, i) in s.tracks" :key="i" :class="{ active: i === s.active_track }">
        <div class="num">{{ i }}</div>
        <div class="info">
          <div class="name">
            {{ t.label || `Track ${i}` }}
            <span v-if="i === s.active_track" class="badge">driving</span>
            <span v-if="sectionOf[i]" class="badge section">section {{ sectionOf[i] }}</span>
          </div>
          <div class="muted mono pins">
            <template v-if="t.name">track {{ i }} · </template>fwd {{ t.forward_pin }} · rev {{ t.reverse_pin }}<template v-if="t.enable_pin != null"> · en {{ t.enable_pin }}</template>
          </div>
        </div>
        <div class="bar" :title="`${Math.round(t.speed * 100)}% ${t.direction_str}`">
          <div class="half left"><div class="fill rev" :style="{ width: (t.direction < 0 ? t.speed * 100 : 0) + '%' }"></div></div>
          <div class="mid"></div>
          <div class="half right"><div class="fill fwd" :style="{ width: (t.direction > 0 ? t.speed * 100 : 0) + '%' }"></div></div>
        </div>
        <div class="spd mono">{{ Math.round(t.speed * 100) }}%</div>
        <button class="small" :disabled="i === s.active_track" @click="api.track(i)">
          {{ i === s.active_track ? 'Active' : 'Drive' }}
        </button>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: .5rem; }
li {
  display: grid; grid-template-columns: 2.2rem minmax(7rem, 1fr) minmax(6rem, 1.4fr) 3rem auto; align-items: center; gap: .8rem;
  padding: .6rem .7rem; border-radius: 10px; background: var(--panel-2); border: 1px solid transparent;
}
li.active { border-color: var(--accent); background: rgba(63, 182, 139, .07); }
.num { width: 2.2rem; height: 2.2rem; border-radius: 8px; display: grid; place-items: center; background: var(--bg); font-weight: 700; }
li.active .num { background: var(--accent); color: #06130d; }
.name { font-weight: 600; display: flex; gap: .5rem; align-items: center; }
.badge { font-size: .65rem; text-transform: uppercase; letter-spacing: .08em; color: var(--accent); border: 1px solid var(--accent); border-radius: 999px; padding: 0 .4rem; }
.pins { font-size: .75rem; }
.badge.section { color: var(--info); border-color: var(--info); text-transform: none; letter-spacing: .02em; white-space: nowrap; }
.bar { display: flex; align-items: center; height: 10px; }
.half { flex: 1; height: 100%; background: var(--bg); overflow: hidden; display: flex; }
.left { border-radius: 999px 0 0 999px; justify-content: flex-end; }
.right { border-radius: 0 999px 999px 0; }
.fill { height: 100%; transition: width .35s ease; }
.fill.rev { background: var(--rev); }
.fill.fwd { background: var(--fwd); }
.mid { width: 2px; height: 16px; background: var(--muted); }
.spd { text-align: right; font-variant-numeric: tabular-nums; }
@media (max-width: 500px) {
  li { grid-template-columns: 2.2rem 1fr auto; }
  .bar { grid-column: 1 / -1; order: 5; }
  .spd { display: none; }
}
</style>
