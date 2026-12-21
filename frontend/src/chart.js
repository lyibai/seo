import * as echarts from 'echarts/core'
import { BarChart, LineChart, PieChart, ScatterChart } from 'echarts/charts'
import { GridComponent, LegendComponent, MarkLineComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'

echarts.use([LineChart, BarChart, PieChart, ScatterChart, GridComponent, TooltipComponent, LegendComponent, MarkLineComponent, CanvasRenderer])

export function cssVar(name, fallback = '') {
  if (typeof window === 'undefined') return fallback
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim()
  return v || fallback
}

export function palette() {
  const primary = cssVar('--m-color-primary', '#1677ff')
  return {
    primary,
    accent: '#14b8a6',
    amber: '#f59e0b',
    red: '#ef4444',
    violet: '#8b5cf6',
    cyan: '#06b6d4',
    pink: '#ec4899',
    lime: '#84cc16',
    text: cssVar('--m-color-text', '#0f172a'),
    muted: cssVar('--m-color-text-muted', '#64748b'),
    border: cssVar('--m-color-border', '#e2e8f0'),
    panel: cssVar('--m-color-surface', '#ffffff'),
    series: [primary, '#14b8a6', '#f59e0b', '#8b5cf6', '#06b6d4', '#ec4899', '#84cc16', '#ef4444'],
  }
}

export default echarts
