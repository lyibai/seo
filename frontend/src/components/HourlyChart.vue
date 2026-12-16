<template>
  <div>
    <div v-if="isEmpty" class="empty-block chart-sm">
      <Icon name="clock" :size="26" />
      <div class="empty-desc">暂无小时分布数据</div>
    </div>
    <div v-show="!isEmpty" ref="el" class="chart chart-sm"></div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import echarts, { palette } from '../chart'
import Icon from './Icon.vue'
import { useTheme } from '../theme'

const props = defineProps({
  data: { type: Array, default: () => [] },
})
const el = ref(null)
const { theme } = useTheme()
let chart = null
let ro = null
const isEmpty = computed(() => !props.data.length || props.data.every((v) => !v))

function render() {
  if (!el.value || isEmpty.value) return
  if (!chart) chart = echarts.init(el.value)
  const c = palette()
  const maxVal = Math.max(...props.data)
  chart.setOption({
    grid: { left: 4, right: 8, top: 14, bottom: 2, containLabel: true },
    tooltip: {
      trigger: 'axis',
      backgroundColor: c.panel,
      borderColor: c.border,
      padding: [7, 11],
      textStyle: { color: c.text, fontSize: 12 },
      axisPointer: { type: 'shadow', shadowStyle: { color: c.primary + '12' } },
      formatter: (p) => `${p[0].axisValue} · 浏览量 <b>${Number(p[0].value).toLocaleString('zh-CN')}</b>`,
    },
    xAxis: {
      type: 'category',
      data: props.data.map((_, i) => String(i)),
      axisLine: { lineStyle: { color: c.border } },
      axisTick: { show: false },
      axisLabel: { color: c.muted, fontSize: 11, interval: 1, formatter: (v) => (Number(v) % 2 === 0 ? v + '时' : '') },
    },
    yAxis: {
      type: 'value',
      minInterval: 1,
      splitLine: { lineStyle: { color: c.border, type: 'dashed' } },
      axisLabel: { color: c.muted, fontSize: 11 },
    },
    series: [
      {
        type: 'bar',
        data: props.data.map((v) => ({
          value: v,
          itemStyle: { color: v === maxVal && maxVal > 0 ? c.accent : c.primary + '99', borderRadius: [4, 4, 0, 0] },
        })),
        barMaxWidth: 14,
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
watch(() => props.data, () => requestAnimationFrame(render))
watch(theme, () => {
  if (chart) { chart.dispose(); chart = null }
  requestAnimationFrame(render)
})
onBeforeUnmount(() => {
  if (ro) ro.disconnect()
  if (chart) chart.dispose()
})
</script>
