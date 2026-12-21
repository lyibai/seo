<template>
  <div class="trend-wrap">
    <div v-if="isEmpty" class="empty-block chart-md">
      <Icon name="activity" :size="30" />
      <div class="empty-title">暂无访问数据</div>
      <div class="empty-desc">所选时间范围内还没有访问记录，接入追踪代码后数据会实时出现在这里。</div>
    </div>
    <div v-show="!isEmpty" ref="el" class="chart chart-md" :style="{ height: height + 'px' }"></div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import echarts, { palette } from '../chart'
import Icon from './Icon.vue'
import { useTheme } from '../theme'

const props = defineProps({
  data: { type: Array, default: () => [] },
  granularity: { type: String, default: 'day' },
  metric: { type: String, default: 'both' },
  height: { type: Number, default: 290 },
  compare: { type: Array, default: () => [] },
  compareLabel: { type: String, default: '上一周期' },
})

const el = ref(null)
const { theme } = useTheme()
let chart = null
let ro = null

const isEmpty = computed(() => !props.data.length || props.data.every((d) => !d.pv && !d.uv))

function labelFor(ts) {
  const d = new Date(ts * 1000)
  const pad = (x) => String(x).padStart(2, '0')
  if (props.granularity === 'hour') return `${pad(d.getHours())}:00`
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

function render() {
  if (!el.value || isEmpty.value) return
  if (!chart) chart = echarts.init(el.value)
  const c = palette()
  const x = props.data.map((d) => labelFor(d.t))
  const showPv = props.metric !== 'uv'
  const showUv = props.metric !== 'pv'
  const series = []
  if (showPv) {
    series.push({
      name: '浏览量 PV',
      type: 'line',
      data: props.data.map((d) => d.pv),
      smooth: 0.35,
      symbol: 'circle',
      symbolSize: 6,
      showSymbol: false,
      lineStyle: { width: 2.5, color: c.primary },
      itemStyle: { color: c.primary },
      areaStyle: {
        color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
          { offset: 0, color: c.primary + '33' },
          { offset: 1, color: c.primary + '03' },
        ]),
      },
    })
  }
  if (showUv) {
    series.push({
      name: '访客 UV',
      type: 'line',
      data: props.data.map((d) => d.uv),
      smooth: 0.35,
      symbol: 'circle',
      symbolSize: 6,
      showSymbol: false,
      lineStyle: { width: 2.2, color: c.accent, type: showPv ? 'solid' : 'solid' },
      itemStyle: { color: c.accent },
      areaStyle: showPv
        ? undefined
        : {
            color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
              { offset: 0, color: c.accent + '33' },
              { offset: 1, color: c.accent + '03' },
            ]),
          },
    })
  }
  const cmpKey = props.metric === 'uv' ? 'uv' : 'pv'
  const hasCompare = props.compare && props.compare.length
  if (hasCompare) {
    series.push({
      name: `${props.compareLabel} ${cmpKey === 'uv' ? 'UV' : 'PV'}`,
      type: 'line',
      data: props.data.map((_, i) => (props.compare[i] ? props.compare[i][cmpKey] : null)),
      smooth: 0.35,
      symbol: 'none',
      lineStyle: { width: 1.6, color: c.muted, type: 'dashed', opacity: 0.8 },
      itemStyle: { color: c.muted },
      z: 1,
    })
  }
  chart.setOption(
    {
      color: c.series,
      animationDuration: 450,
      grid: { left: 8, right: 16, top: 18, bottom: 6, containLabel: true },
      tooltip: {
        trigger: 'axis',
        backgroundColor: c.panel,
        borderColor: c.border,
        borderWidth: 1,
        padding: [8, 12],
        textStyle: { color: c.text, fontSize: 12 },
        axisPointer: { type: 'line', lineStyle: { color: c.border } },
        formatter: (params) => {
          if (!params || !params.length) return ''
          const full = new Date(props.data[params[0].dataIndex].t * 1000)
          const pad = (v) => String(v).padStart(2, '0')
          const title = props.granularity === 'hour'
            ? `${full.getFullYear()}-${pad(full.getMonth() + 1)}-${pad(full.getDate())} ${pad(full.getHours())}:00`
            : `${full.getFullYear()}-${pad(full.getMonth() + 1)}-${pad(full.getDate())}`
          const cmp = hasCompare ? props.compare[params[0].dataIndex] : null
          const rows = params
            .map((p) => {
              let label = p.seriesName
              if (cmp && p.seriesIndex === series.length - 1) {
                const d = new Date(cmp.t * 1000)
                label += `（${props.granularity === 'hour' ? `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:00` : `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`}）`
              }
              const v = p.value === null || p.value === undefined ? '—' : Number(p.value).toLocaleString('zh-CN')
              return `<div style="display:flex;justify-content:space-between;gap:18px;margin-top:4px"><span>${p.marker}${label}</span><b>${v}</b></div>`
            })
            .join('')
          return `<div style="font-weight:600">${title}</div>${rows}`
        },
      },
      xAxis: {
        type: 'category',
        boundaryGap: false,
        data: x,
        axisLine: { lineStyle: { color: c.border } },
        axisTick: { show: false },
        axisLabel: { color: c.muted, fontSize: 11, hideOverlap: true, margin: 12 },
      },
      yAxis: {
        type: 'value',
        minInterval: 1,
        splitLine: { lineStyle: { color: c.border, type: 'dashed' } },
        axisLabel: { color: c.muted, fontSize: 11 },
      },
      series,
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

watch(() => [props.data, props.metric, props.granularity, props.compare], () => {
  if (isEmpty.value) return
  requestAnimationFrame(render)
})

watch(theme, () => {
  if (chart) {
    chart.dispose()
    chart = null
  }
  requestAnimationFrame(render)
})

onBeforeUnmount(() => {
  if (ro) ro.disconnect()
  if (chart) chart.dispose()
  chart = null
})
</script>

<style scoped>
.trend-wrap { width: 100%; }
</style>
