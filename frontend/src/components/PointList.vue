<script setup>
import { computed } from 'vue'
import { store, api } from '../morapi'

const points = computed(() => store.state.points || [])
</script>

<template>
  <section class="card">
    <h2>Points <span class="spacer"></span><span class="muted">{{ points.length }}</span></h2>
    <div v-if="!points.length" class="empty">No points configured. Add them with <span class="mono">--point</span>.</div>
    <ul class="list">
      <li v-for="p in points" :key="p.index">
        <div>
          <div class="name">Point {{ p.index }}</div>
          <div class="muted mono pin">GPIO{{ p.pin }}<template v-if="p.type"> · {{ p.type }}</template></div>
        </div>
        <button class="toggle" :class="{ on: p.status == 1 }" :aria-pressed="p.status == 1"
                :title="`Toggle point ${p.index}`" @click="api.point(p.index)">
          <span class="lbl">{{ p.status == 1 ? 'State 1' : 'State 0' }}</span>
          <span class="knob"></span>
        </button>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: .5rem; }
li { display: flex; align-items: center; justify-content: space-between; padding: .55rem .7rem; border-radius: 10px; background: var(--panel-2); }
.name { font-weight: 600; }
.pin { font-size: .75rem; }
.toggle {
  position: relative; width: 7.2rem; height: 2.2rem; padding: 0 .8rem; border-radius: 999px;
  display: flex; align-items: center; justify-content: flex-end; background: var(--bg);
}
.toggle .lbl { font-size: .8rem; color: var(--muted); }
.toggle .knob {
  position: absolute; left: 4px; top: 50%; width: 1.6rem; height: 1.6rem; margin-top: -.8rem; border-radius: 50%;
  background: var(--muted); transition: transform .2s, background .2s;
}
.toggle.on { justify-content: flex-start; border-color: var(--info); background: rgba(76, 154, 255, .15); }
.toggle.on .lbl { color: var(--info); }
.toggle.on .knob { transform: translateX(5rem); background: var(--info); }
</style>
