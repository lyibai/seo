<template>
  <div class="geo-map">
    <div class="geo-map-head">
      <div class="seg">
        <button :class="{ on: mode === 'cn' }" @click="mode = 'cn'">中国</button>
        <button :class="{ on: mode === 'world' }" @click="mode = 'world'">世界</button>
      </div>
      <div class="geo-legend">
        <span class="muted text-sm">访客</span>
        <span class="geo-legend-bar"></span>
        <span class="muted text-sm">{{ fmtNum(maxValue) }}</span>
      </div>
    </div>

    <!-- China: tile grid (one square per province-level region; no borders drawn) -->
    <div v-if="mode === 'cn'" class="cn-grid-wrap">
      <div v-if="!cnTotal" class="empty-block" style="min-height: 220px">
        <Icon name="map" :size="28" />
        <div class="empty-title">暂无中国境内访客</div>
        <div class="empty-desc">有了带归属地的访问后，这里会按省份显示访客分布。</div>
      </div>
      <div v-else class="cn-grid" role="list">
        <button
          v-for="t in tiles"
          :key="t.name"
          class="cn-tile"
          role="listitem"
          :style="{ gridColumn: t.c + 1, gridRow: t.r + 1, '--a': t.alpha }"
          :class="{ zero: !t.uv, strong: t.alpha > 0.6, active: selected === t.name }"
          :title="`${t.full || t.name}：${fmtNum(t.uv)} 访客 · ${fmtNum(t.pv)} 浏览`"
          @click="emitRegion(t)"
        >
          <span class="cn-name">{{ t.name }}</span>
          <span class="cn-val">{{ t.uv ? fmtCompact(t.uv) : '' }}</span>
        </button>
      </div>
      <div v-if="cnTotal" class="text-sm muted geo-map-foot">
        按省级行政区统计，共 {{ fmtNum(cnTotal) }} 位访客；方块示意相对位置，非地理边界。点击方块可按该省份筛选。
      </div>
    </div>

    <!-- World: land dot grid + bubbles at country centroids -->
    <div v-show="mode === 'world'">
      <div v-if="!worldTotal" class="empty-block" style="min-height: 220px">
        <Icon name="map" :size="28" />
        <div class="empty-title">暂无国家/地区数据</div>
      </div>
      <div v-show="worldTotal" ref="el" class="chart" style="height: 300px"></div>
      <div v-if="worldTotal" class="text-sm muted geo-map-foot">
        圆点大小表示访客数，位置为国家/地区中心点。点击圆点可按该国家/地区筛选。
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import echarts, { palette } from '../chart'
import Icon from './Icon.vue'
import { countryName, fmtCompact, fmtNum, shortRegion } from '../utils'
import { useTheme } from '../theme'

const props = defineProps({
  regions: { type: Array, default: () => [] },
  countries: { type: Array, default: () => [] },
  selected: { type: String, default: '' },
})
const emit = defineEmits(['region', 'country'])

const mode = ref('cn')
const el = ref(null)
const { theme } = useTheme()
let chart = null
let ro = null
let world = null

// [short name, column, row]
const LAYOUT = [
  ['黑龙江', 8, 0],
  ['内蒙古', 5, 1], ['吉林', 8, 1],
  ['新疆', 1, 2], ['甘肃', 2, 2], ['宁夏', 3, 2], ['山西', 4, 2], ['北京', 5, 2], ['天津', 6, 2], ['辽宁', 7, 2],
  ['西藏', 1, 3], ['青海', 2, 3], ['陕西', 3, 3], ['河南', 4, 3], ['河北', 5, 3], ['山东', 6, 3],
  ['四川', 2, 4], ['重庆', 3, 4], ['湖北', 4, 4], ['安徽', 5, 4], ['江苏', 6, 4], ['上海', 7, 4],
  ['云南', 2, 5], ['贵州', 3, 5], ['湖南', 4, 5], ['江西', 5, 5], ['浙江', 6, 5],
  ['广西', 3, 6], ['广东', 4, 6], ['福建', 5, 6], ['台湾', 6, 6],
  ['海南', 3, 7], ['澳门', 4, 7], ['香港', 5, 7],
]

const cnMap = computed(() => {
  const m = {}
  for (const r of props.regions) {
    if (r.country && r.country !== 'CN') continue
    const k = shortRegion(r.region)
    if (!k) continue
    const cur = m[k] || { uv: 0, pv: 0, full: r.region }
    cur.uv += r.uv || 0
    cur.pv += r.pv || 0
    m[k] = cur
  }
  return m
})
const cnTotal = computed(() => Object.values(cnMap.value).reduce((a, b) => a + b.uv, 0))
const worldTotal = computed(() => props.countries.reduce((a, b) => a + (b.uv || 0), 0))
const maxValue = computed(() => {
  if (mode.value === 'cn') return Math.max(0, ...Object.values(cnMap.value).map((v) => v.uv))
  return Math.max(0, ...props.countries.map((c) => c.uv || 0))
})

const tiles = computed(() => {
  const max = Math.max(1, ...Object.values(cnMap.value).map((v) => v.uv))
  return LAYOUT.map(([name, c, r]) => {
    const v = cnMap.value[name] || { uv: 0, pv: 0 }
    // sqrt scale keeps small provinces visible next to a dominant one
    const alpha = v.uv ? (0.18 + 0.82 * Math.sqrt(v.uv / max)).toFixed(3) : 0
    return { name, c, r, uv: v.uv, pv: v.pv, full: v.full, alpha }
  })
})

function emitRegion(t) {
  if (!t.uv || !t.full) return
  emit('region', t.full)
}

async function renderWorld() {
  if (mode.value !== 'world' || !el.value || !worldTotal.value) return
  if (!world) world = (await import('../assets/world-dots.json')).default
  if (!chart) {
    chart = echarts.init(el.value)
    chart.on('click', (p) => {
      if (p.seriesIndex === 1 && p.data && p.data.code) emit('country', p.data.code)
    })
  }
  const c = palette()
  const max = Math.max(1, ...props.countries.map((x) => x.uv || 0))
  const bubbles = props.countries
    .filter((x) => x.country && world.centroids[x.country])
    .map((x) => ({
      code: x.country,
      name: countryName(x.country),
      value: [...world.centroids[x.country], x.uv || 0, x.pv || 0],
      symbolSize: 6 + 30 * Math.sqrt((x.uv || 0) / max),
    }))
  chart.setOption(
    {
      animationDuration: 400,
      grid: { left: 0, right: 0, top: 4, bottom: 0 },
      xAxis: { type: 'value', min: -170, max: 190, show: false },
      yAxis: { type: 'value', min: -58, max: 84, show: false },
      tooltip: {
        trigger: 'item',
        backgroundColor: c.panel,
        borderColor: c.border,
        textStyle: { color: c.text, fontSize: 12 },
        formatter: (p) => (p.seriesIndex === 1
          ? `<b>${p.data.name}</b><br/>访客 ${fmtNum(p.data.value[2])} · 浏览 ${fmtNum(p.data.value[3])}`
          : ''),
      },
      series: [
        {
          type: 'scatter',
          silent: true,
          symbolSize: 3.2,
          itemStyle: { color: c.border },
          data: world.dots,
          z: 1,
        },
        {
          type: 'scatter',
          data: bubbles,
          itemStyle: { color: c.primary + 'b3', borderColor: c.primary, borderWidth: 1 },
          emphasis: { scale: 1.15, itemStyle: { color: c.primary } },
          z: 2,
        },
      ],
    },
    true,
  )
  chart.resize()
}

watch(mode, async (m) => {
  if (m === 'world') {
    await nextTick()
    renderWorld()
    if (el.value && window.ResizeObserver && !ro) {
      ro = new ResizeObserver(() => chart && chart.resize())
      ro.observe(el.value)
    }
  }
})
watch(() => props.countries, () => requestAnimationFrame(renderWorld))
watch(theme, () => {
  if (chart) {
    chart.dispose()
    chart = null
  }
  requestAnimationFrame(renderWorld)
})

onBeforeUnmount(() => {
  if (ro) ro.disconnect()
  if (chart) chart.dispose()
  chart = null
})
</script>
