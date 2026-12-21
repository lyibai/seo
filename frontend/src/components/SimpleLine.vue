<template>
  <div ref="el" class="chart" :style="{ height: height + 'px' }"></div>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import echarts, { palette } from '../chart'
import { useTheme } from '../theme'

const props = defineProps({
  labels: { type: Array, default: () => [] },
  series: { type: Array, default: () => [] }, // [{ name, data, color?, type? }]
  height: { type: Number, default: 220 },
  format: { type: Function, default: (v) => (v === null || v === undefined ? '—' : String(v)) },
  marks: { type: Array, default: () => [] }, // [{ value, label, color }]
})
const el = ref(null)
const { theme } = useTheme()
let chart = null
let ro = null

function render() {
  if (!el.value) return
  if (!chart) chart = echarts.init(el.value)
  const c = palette()
  chart.setOption(
    {
      color: c.series,
      grid: { left: 8, right: 14, top: 26, bottom: 4, containLabel: true },
      legend: { top: 0, right: 0, textStyle: { color: c.muted, fontSize: 11 }, itemWidth: 12, itemHeight: 8 },
      tooltip: {
        trigger: 'axis',
        backgroundColor: c.panel,
        borderColor: c.border,
        textStyle: { color: c.text, fontSize: 12 },
        valueFormatter: (v) => props.format(v),
      },
      xAxis: { type: 'category', data: props.labels, axisLine: { lineStyle: { color: c.border } }, axisTick: { show: false }, axisLabel: { color: c.muted, fontSize: 11, hideOverlap: true } },
      yAxis: { type: 'value', splitLine: { lineStyle: { color: c.border, type: 'dashed' } }, axisLabel: { color: c.muted, fontSize: 11, formatter: (v) => props.format(v) } },
      series: props.series.map((s, i) => ({
        name: s.name,
        type: s.type || 'line',
        data: s.data,
        smooth: 0.3,
        showSymbol: props.labels.length < 20,
        symbolSize: 5,
        connectNulls: true,
        barMaxWidth: 18,
        itemStyle: s.color ? { color: s.color } : undefined,
        lineStyle: { width: 2 },
        markLine: i === 0 && props.marks.length
          ? { silent: true, symbol: 'none', data: props.marks.map((m) => ({ yAxis: m.value, label: { formatter: m.label, color: m.color, fontSize: 10, position: 'insideEndTop' }, lineStyle: { color: m.color, type: 'dotted' } })) }
          : undefined,
      })),
    },
    true,
  )
  chart.resize()
}

onMounted(() => {
  render()
  if (el.value && window.ResizeObserver) {
    ro = new ResizeObserver(() => chart && chart.resize())
    ro.observe(el.value)
  }
})
watch(() => [props.labels, props.series], () => requestAnimationFrame(render), { deep: true })
watch(theme, () => {
  if (chart) chart.dispose()
  chart = null
  requestAnimationFrame(render)
})
onBeforeUnmount(() => {
  if (ro) ro.disconnect()
  if (chart) chart.dispose()
  chart = null
})
</script>
