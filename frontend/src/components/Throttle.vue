<script setup>
import { computed } from 'vue'
import { store } from '../morapi'
import { throttle, setSpeed, setDirection, stop } from '../throttle'

const s = computed(() => store.state)
const actual = computed(() => s.value.speed || 0)
const moving = computed(() => actual.value > 0)
const dirColor = computed(() => (s.value.direction < 0 ? 'var(--rev)' : 'var(--fwd)'))
const quick = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1]

// 240° gauge arc
const R = 80, C = 2 * Math.PI * R, ARC = C * (240 / 360)
const fill = computed(() => ARC * actual.value)
const targetAngle = computed(() => -120 + 240 * throttle.speed)

const sliderPct = computed({
  get: () => Math.round(throttle.speed * 100),
  set: (v) => { throttle.speed = v / 100 },
})
function commitSlider() {
  throttle.dragging = false
  setSpeed(throttle.speed)
}
</script>

<template>
  <section class="card throttle">
    <h2>Throttle <span class="muted">· {{ s.active_track_name ?? (s.active_track != null ? `track ${s.active_track}` : '–') }}</span></h2>

    <div class="gauge">
      <svg viewBox="0 0 200 175">
        <g transform="rotate(150 100 100)">
          <circle cx="100" cy="100" :r="R" class="track" :stroke-dasharray="`${ARC} ${C}`" />
          <circle v-if="fill > 0.5" cx="100" cy="100" :r="R" class="value" :stroke="dirColor"
                  :stroke-dasharray="`${fill} ${C}`" />
        </g>
        <g :transform="`rotate(${targetAngle} 100 100)`">
          <line x1="100" y1="8" x2="100" y2="26" class="target" />
        </g>
      </svg>
      <div class="readout">
        <div class="pct">{{ Math.round(actual * 100) }}<small>%</small></div>
        <div class="dir" :style="{ color: moving ? dirColor : 'var(--muted)' }">
          {{ moving ? (s.direction < 0 ? '◀ Reverse' : 'Forward ▶') : 'Stopped' }}
        </div>
        <div v-if="Math.abs(throttle.speed - actual) > 0.005" class="muted target-lbl">
          target {{ Math.round(throttle.speed * 100) }}%
        </div>
      </div>
    </div>

    <div class="seg">
      <button :class="{ on: throttle.direction < 0 }" class="rev" @click="setDirection(-1)">◀ Reverse</button>
      <button :class="{ on: throttle.direction > 0 }" class="fwd" @click="setDirection(1)">Forward ▶</button>
    </div>

    <input type="range" min="0" max="100" step="5" v-model.number="sliderPct"
           :style="{ '--fill': sliderPct + '%', '--c': throttle.direction < 0 ? 'var(--rev)' : 'var(--fwd)' }"
           @pointerdown="throttle.dragging = true" @change="commitSlider" aria-label="Speed" />

    <div class="quick">
      <button v-for="q in quick" :key="q" class="small" :class="{ on: Math.abs(throttle.speed - q) < 0.005 }"
              @click="setSpeed(q)">{{ q * 100 }}</button>
    </div>

    <div class="row">
      <button class="stop" @click="stop">■ Stop</button>
      <label class="switch" title="Change speed immediately instead of ramping up or down">
        <input type="checkbox" v-model="throttle.instant" /><span></span> Instant
      </label>
    </div>
  </section>
</template>

<style scoped>
.throttle { display: flex; flex-direction: column; gap: 1rem; }
.gauge { position: relative; width: min(100%, 290px); margin: 0 auto -1.5rem; }
.gauge svg { width: 100%; display: block; }
.gauge circle { fill: none; stroke-width: 14; stroke-linecap: round; }
.gauge .track { stroke: var(--panel-2); }
.gauge .value { transition: stroke-dasharray .35s ease, stroke .3s; filter: drop-shadow(0 0 6px currentColor); }
.gauge .target { stroke: var(--text); stroke-width: 3; stroke-linecap: round; opacity: .7; transition: transform .3s; }
.readout { position: absolute; inset: 0 0 1.5rem; display: flex; flex-direction: column; align-items: center; justify-content: center; }
.pct { font-size: 3.4rem; font-weight: 700; font-variant-numeric: tabular-nums; line-height: 1; }
.pct small { font-size: 1.2rem; color: var(--muted); margin-left: .1rem; }
.dir { font-weight: 600; margin-top: .3rem; }
.target-lbl { font-size: .8rem; margin-top: .2rem; }
.seg { display: grid; grid-template-columns: 1fr 1fr; gap: .5rem; }
.seg button { padding: .75rem; font-weight: 600; }
.seg .rev.on { background: rgba(232, 163, 61, .15); border-color: var(--rev); color: var(--rev); }
.seg .fwd.on { background: rgba(63, 182, 139, .15); border-color: var(--fwd); color: var(--fwd); }
input[type=range] {
  -webkit-appearance: none; appearance: none; width: 100%; height: 12px; border-radius: 999px; margin: .4rem 0;
  background: linear-gradient(to right, var(--c) var(--fill), var(--panel-2) var(--fill));
}
input[type=range]::-webkit-slider-thumb {
  -webkit-appearance: none; width: 30px; height: 30px; border-radius: 50%; background: #fff; border: 4px solid var(--c);
  box-shadow: 0 2px 8px rgba(0, 0, 0, .5); cursor: grab;
}
input[type=range]::-moz-range-thumb {
  width: 22px; height: 22px; border-radius: 50%; background: #fff; border: 4px solid var(--c); cursor: grab;
}
.quick { display: grid; grid-template-columns: repeat(5, 1fr); gap: .4rem; }
.quick button { font-variant-numeric: tabular-nums; }
.quick button.on { border-color: var(--text); background: #2b3846; }
.row { display: flex; align-items: center; gap: 1rem; }
.stop { flex: 1; padding: .8rem; font-weight: 700; font-size: 1rem; }
.switch { display: inline-flex; align-items: center; gap: .5rem; cursor: pointer; user-select: none; color: var(--muted); }
.switch input { display: none; }
.switch span { width: 38px; height: 22px; border-radius: 999px; background: var(--panel-2); border: 1px solid var(--border); position: relative; transition: background .2s; }
.switch span::after { content: ''; position: absolute; top: 2px; left: 2px; width: 16px; height: 16px; border-radius: 50%; background: var(--muted); transition: transform .2s, background .2s; }
.switch input:checked + span { background: rgba(76, 154, 255, .25); border-color: var(--info); }
.switch input:checked + span::after { transform: translateX(16px); background: var(--info); }
</style>
