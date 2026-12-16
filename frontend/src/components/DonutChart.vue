<template>
  <div>
    <div v-if="isEmpty" class="empty-block chart-sm">
      <Icon name="sites" :size="26" />
      <div class="empty-desc">暂无来源数据</div>
    </div>
    <div v-else class="donut-layout">
      <div ref="el" class="donut-chart"></div>
      <div class="donut-legend">
        <div v-for="(it, i) in items" :key="it.label" class="donut-row">
          <span class="donut-swatch" :style="{ background: colors[i % colors.length] }"></span>
          <span class="donut-label">{{ it.label }}</span>
          <span class="donut-value">{{ fmtNum(it.value) }}</span>
          <span class="donut-share">{{ it.share }}%</span>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import echarts, { palette } from '../chart'
import Icon from './Icon.vue'
import { fmtNum } from '../utils'
import { useTheme } from '../theme'

const props = defineProps({
  items: { type: Array, default: () => [] }, // [{label, value, share}]
})
const el = ref(null)
const { theme } = useTheme()
let chart = null
let ro = null

const colors = computed(() => palette().series)
const isEmpty = computed(() => !props.items.length || props.items.every((i) => !i.value))

function render() {
  if (!el.value || isEmpty.value) return
  if (!chart) chart = echarts.init(el.value)
  const c = palette()
  chart.setOption({
    tooltip: {
      trigger: 'item',
      backgroundColor: c.panel,
      borderColor: c.border,
      padding: [7, 11],
      textStyle: { color: c.text, fontSize: 12 },
      formatter: (p) => `${p.marker}${p.name} · <b>${Number(p.value).toLocaleString('zh-CN')}</b> (${p.percent}%)`,
    },
    series: [
      {
        type: 'pie',
        radius: ['66%', '88%'],
        center: ['50%', '50%'],
        avoidLabelOverlap: false,
        label: { show: false },
        labelLine: { show: false },
        itemStyle: { borderColor: c.panel, borderWidth: 2 },
        data: props.items.map((it, i) => ({
          name: it.label,
          value: it.value,
          itemStyle: { color: c.series[i % c.series.length] },
        })),
      },
    ],
  })
  chart.resize()
}

onMounted(() => {
  render()
  if (el.value && window.ResizeObserver) {
    ro = new ResizeObserver(() => chart && chart.resize())
    ro.observe(el.value)
  }
})
watch(() => props.items, () => requestAnimationFrame(render), { deep: true })
watch(theme, () => {
  if (chart) { chart.dispose(); chart = null }
  requestAnimationFrame(render)
})
onBeforeUnmount(() => {
  if (ro) ro.disconnect()
  if (chart) chart.dispose()
})
</script>

<style scoped>
.donut-layout { display: flex; align-items: center; gap: 14px; }
.donut-chart { width: 128px; height: 128px; flex: none; }
.donut-legend { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 8px; }
.donut-row { display: flex; align-items: center; gap: 7px; font-size: 12.5px; }
.donut-swatch { width: 8px; height: 8px; border-radius: 2px; flex: none; }
.donut-label { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.donut-value { font-variant-numeric: tabular-nums; font-weight: 600; }
.donut-share { color: var(--muted); font-size: 11px; width: 40px; text-align: right; }
</style>
