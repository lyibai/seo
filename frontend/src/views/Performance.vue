<template>
  <div>
    <div class="page-head">
      <div>
        <div class="page-title">性能与错误</div>
        <div class="page-sub">真实访客的页面加载速度（Web Vitals，取 75 分位）、前端报错和 404 页面。数据由追踪脚本自动采集，不需要改网站代码。</div>
      </div>
      <div class="head-actions dash-filters">
        <div style="width: 150px">
          <MSelect :model-value="siteId" :options="siteOptions" fluid @update:model-value="(v) => (siteId = v)" />
        </div>
        <div style="width: 118px">
          <MSelect v-model="preset" :options="presetOptions" fluid />
        </div>
        <div style="width: 110px">
          <MSelect v-model="device" :options="deviceOptions" fluid />
        </div>
      </div>
    </div>

    <div v-if="error" class="card" style="padding: 14px 16px; color: var(--up); margin-bottom: 14px">{{ error }}</div>

    <!-- vitals -->
    <div v-if="perf && !perf.samples" class="card geo-hint">
      <Icon name="gauge" :size="17" />
      <div class="geo-hint-text">
        <b>这个时间范围内还没有性能数据</b>
        <span class="text-sm muted">
          新版追踪脚本（t.js v2）会在访客离开页面时上报加载性能。已接入的网站无需修改，浏览器缓存过期后会自动使用新脚本；
          如果不想采集，可在嵌入代码里加 <code>data-perf="false"</code>。
        </span>
      </div>
    </div>
    <div class="vital-grid">
      <div v-for="m in VITAL_ORDER" :key="m" class="kpi vital" :class="perf ? 'r-' + (perf.metrics[m].rating || 'none') : ''">
        <div class="kpi-label" :title="VITAL_LABELS[m].desc">
          <b>{{ VITAL_LABELS[m].name }}</b> {{ VITAL_LABELS[m].title }}
        </div>
        <template v-if="perf">
          <div class="kpi-value">{{ fmtVital(m, perf.metrics[m].p75) }}</div>
          <div class="kpi-foot">
            <span v-if="perf.metrics[m].rating" class="vital-badge">{{ RATING_LABELS[perf.metrics[m].rating] }}</span>
            <span>{{ fmtNum(perf.metrics[m].samples) }} 个样本</span>
          </div>
          <div class="vital-dist" :title="`良好 ${perf.metrics[m].dist.good}% · 待改进 ${perf.metrics[m].dist.needs}% · 较差 ${perf.metrics[m].dist.poor}%`">
            <span class="g" :style="{ width: perf.metrics[m].dist.good + '%' }"></span>
            <span class="n" :style="{ width: perf.metrics[m].dist.needs + '%' }"></span>
            <span class="p" :style="{ width: perf.metrics[m].dist.poor + '%' }"></span>
          </div>
          <div class="text-sm muted vital-th">良好 ≤ {{ fmtVital(m, perf.thresholds[m][0]) }}</div>
        </template>
        <div v-else class="skeleton" style="height: 26px; width: 70%; margin-top: 12px"></div>
      </div>
    </div>

    <div v-if="perf && perf.samples" class="grid grid-12 section">
      <div class="col-8">
        <DataCard title="加载速度趋势" subtitle="每天的 LCP / FCP 75 分位">
          <SimpleLine
            :labels="perf.trend.map((t) => t.day.slice(5))"
            :series="[
              { name: 'LCP', data: perf.trend.map((t) => t.lcp) },
              { name: 'FCP', data: perf.trend.map((t) => t.fcp) },
            ]"
            :format="(v) => fmtMs(v)"
            :marks="[{ value: 2500, label: 'LCP 良好线', color: '#12a150' }]"
          />
        </DataCard>
      </div>
      <div class="col-4">
        <DataCard title="按设备" subtitle="LCP 75 分位">
          <div v-if="perf.by_device.length" class="device-perf">
            <div v-for="d in perf.by_device" :key="d.device" class="device-perf-row">
              <span>{{ deviceLabel(d.device) }}</span>
              <b :class="'t-' + rateVital(d.lcp_p75)">{{ fmtMs(d.lcp_p75) }}</b>
              <span class="muted text-sm">{{ fmtNum(d.samples) }} 样本</span>
            </div>
          </div>
          <div v-else class="empty-block"><div class="empty-desc">暂无数据</div></div>
        </DataCard>
      </div>
    </div>

    <div v-if="perf && perf.samples" class="section">
      <DataCard title="加载最慢的页面" subtitle="按 LCP 75 分位排序（至少 3 个样本）" flush>
        <div class="table-wrap">
          <table v-if="perf.slow_pages.length" class="data table-cards">
            <thead><tr><th>页面</th><th class="num">LCP p75</th><th class="num">评级</th><th class="num">样本</th></tr></thead>
            <tbody>
              <tr v-for="p in perf.slow_pages" :key="p.path">
                <td class="cell-main mono" data-label="页面">{{ p.path }}</td>
                <td class="num" data-label="LCP p75"><b :class="'t-' + p.rating">{{ fmtMs(p.lcp_p75) }}</b></td>
                <td class="num" data-label="评级"><span class="vital-badge" :class="'b-' + p.rating">{{ RATING_LABELS[p.rating] }}</span></td>
                <td class="num" data-label="样本">{{ fmtNum(p.samples) }}</td>
              </tr>
            </tbody>
          </table>
          <div v-else class="empty-block"><div class="empty-desc">样本不足，暂时无法排序</div></div>
        </div>
      </DataCard>
    </div>

    <!-- errors -->
    <div class="section">
      <DataCard title="错误监控" :subtitle="errSubtitle" flush>
        <template #actions>
          <div class="seg">
            <button v-for="k in ERR_TABS" :key="k.value" :class="{ on: errKind === k.value }" @click="errKind = k.value">{{ k.label }}</button>
          </div>
        </template>
        <div v-if="errors && errors.trend.length > 1" style="padding: 0 14px">
          <SimpleLine :labels="errors.trend.map((t) => t.day.slice(5))" :series="[{ name: '次数', type: 'bar', data: errors.trend.map((t) => t.count) }]" :height="150" />
        </div>
        <div class="table-wrap">
          <table v-if="errors && errors.groups.length" class="data table-cards">
            <thead>
              <tr>
                <th>{{ errKind === '404' ? '不存在的页面' : '错误' }}</th>
                <th class="num">次数</th>
                <th class="num">访客</th>
                <th v-if="errKind !== '404'" class="num">页面</th>
                <th class="num">最近</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="g in errors.groups" :key="g.fp" class="clickable-row" @click="openSamples(g)">
                <td class="cell-main" data-label="错误">
                  <template v-if="errKind === '404'">
                    <div class="mono">{{ g.sample_path }}</div>
                    <div v-if="g.referrers && g.referrers.length" class="text-sm muted">来自 {{ g.referrers.map((r) => r.name).join('、') }}</div>
                  </template>
                  <template v-else>
                    <div class="err-msg"><span class="tag">{{ KIND_LABELS[g.kind] || g.kind }}</span> {{ g.message || '(无消息)' }}</div>
                    <div class="text-sm muted mono err-src">{{ g.source }}{{ g.line ? ':' + g.line : '' }}{{ g.col ? ':' + g.col : '' }}</div>
                    <div class="text-sm muted">{{ g.browsers.map((b) => `${b.name} ${b.count}`).join(' · ') }}</div>
                  </template>
                </td>
                <td class="num" data-label="次数"><b>{{ fmtNum(g.count) }}</b></td>
                <td class="num" data-label="访客">{{ fmtNum(g.visitors) }}</td>
                <td v-if="errKind !== '404'" class="num" data-label="页面">{{ fmtNum(g.pages) }}</td>
                <td class="num text-sm muted" data-label="最近">{{ relativeTime(g.last_seen) }}</td>
              </tr>
            </tbody>
          </table>
          <div v-else-if="errors" class="empty-block">
            <Icon name="check" :size="26" />
            <div class="empty-title">{{ errKind === '404' ? '没有记录到 404 页面' : '没有记录到错误' }}</div>
            <div class="empty-desc">
              <template v-if="errKind === '404'">404 页面的标题含「404 / Not Found / 页面不存在」时自动识别，也可在页面里调用 <code>lybAnalytics.notFound()</code>。服务端日志接入的站点会自动记录 404。</template>
              <template v-else-if="errKind === '5xx'">服务端错误来自 Nginx 日志接入（log_shipper），HTTP 5xx 会记录在这里。</template>
              <template v-else>只记录与本站同源脚本的报错；第三方脚本的「Script error.」会被忽略。</template>
            </div>
          </div>
        </div>
      </DataCard>
    </div>

    <MDialog v-model="samplesOpen" title="最近发生记录" :width="760">
      <div class="table-wrap">
        <table class="data">
          <thead><tr><th>时间</th><th>页面</th><th>浏览器</th><th>来源</th></tr></thead>
          <tbody>
            <tr v-for="(s, i) in samples" :key="i">
              <td class="text-sm">{{ fmtDateTime(s.ts) }}</td>
              <td class="mono text-sm">{{ s.path }}</td>
              <td class="text-sm">{{ s.browser }} / {{ s.os }} / {{ deviceLabel(s.device) }}</td>
              <td class="text-sm muted mono">{{ s.referrer || '—' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </MDialog>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { MSelect } from 'morya-ui/select'
import { MDialog } from 'morya-ui/dialog'
import DataCard from '../components/DataCard.vue'
import Icon from '../components/Icon.vue'
import SimpleLine from '../components/SimpleLine.vue'
import { api } from '../api'
import { loadSites, state } from '../store'
import {
  deviceLabel, fmtDateTime, fmtMs, fmtNum, fmtVital, rangeParams, RATING_LABELS, relativeTime, VITAL_LABELS,
} from '../utils'

const VITAL_ORDER = ['lcp', 'inp', 'cls', 'fcp', 'ttfb']
const ERR_TABS = [
  { label: 'JS 错误', value: '' },
  { label: '404', value: '404' },
  { label: '服务端 5xx', value: '5xx' },
]
const KIND_LABELS = { js: 'JS', promise: 'Promise', resource: '资源', '5xx': 'HTTP' }
const presetOptions = [
  { label: '今日', value: '1' },
  { label: '最近 7 天', value: '7' },
  { label: '最近 30 天', value: '30' },
  { label: '最近 90 天', value: '90' },
]
const deviceOptions = [
  { label: '全部设备', value: '' },
  { label: '桌面', value: 'desktop' },
  { label: '手机', value: 'mobile' },
  { label: '平板', value: 'tablet' },
]

const siteId = ref(localStorage.getItem('lyb_perf_site') || 'all')
const preset = ref('7')
const device = ref('')
const errKind = ref('')
const perf = ref(null)
const errors = ref(null)
const error = ref('')
const samples = ref([])
const samplesOpen = ref(false)

const siteOptions = computed(() => [{ label: '全部站点', value: 'all' }, ...state.sites.map((s) => ({ label: s.name, value: s.id }))])
const errSubtitle = computed(() => {
  if (!errors.value) return ''
  const per = errors.value.per_1k_pv
  return `共 ${fmtNum(errors.value.total)} 次，影响 ${fmtNum(errors.value.visitors)} 位访客${per !== null && per !== undefined ? `，每千次浏览 ${per} 次` : ''}；点击一行查看明细`
})

function rateVital(v) {
  if (v === null || v === undefined) return ''
  return v <= 2500 ? 'good' : v > 4000 ? 'poor' : 'needs'
}

async function loadPerf() {
  try {
    perf.value = await api.get('/api/perf', { site: siteId.value, device: device.value, ...rangeParams(preset.value) })
  } catch (e) {
    error.value = e.message || '加载失败'
  }
}
async function loadErrors() {
  try {
    errors.value = await api.get('/api/errors', { site: siteId.value, kind: errKind.value, ...rangeParams(preset.value) })
  } catch (e) {
    error.value = e.message || '加载失败'
  }
}
async function openSamples(g) {
  try {
    const d = await api.get('/api/errors/samples', { site: siteId.value, fp: g.fp })
    samples.value = d.samples
    samplesOpen.value = true
  } catch (e) {
    error.value = e.message
  }
}

watch([siteId, preset, device], () => {
  localStorage.setItem('lyb_perf_site', siteId.value)
  error.value = ''
  perf.value = null
  loadPerf()
})
watch([siteId, preset, errKind], () => {
  errors.value = null
  loadErrors()
})

onMounted(async () => {
  if (!state.sitesLoaded) await loadSites(true)
  if (siteId.value !== 'all' && !state.sites.find((s) => s.id === siteId.value)) siteId.value = 'all'
  loadPerf()
  loadErrors()
})
</script>
