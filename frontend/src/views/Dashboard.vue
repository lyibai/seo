<template>
  <div>
    <!-- header -->
    <div class="page-head">
      <div>
        <div class="page-title">
          {{ currentSite ? currentSite.name : '总览' }}
          <span v-if="currentSite" class="tag mono">{{ currentSite.domain }}</span>
        </div>
        <div class="page-sub">
          {{ currentSite ? '单站点流量分析' : '全部站点汇总流量分析' }} · 数据只统计真人访问（机器人单独标记，不计入默认指标）
        </div>
      </div>
      <div class="head-actions dash-actions">
        <div class="dash-quick">
          <span v-if="stats" class="live-pill" title="最近 5 分钟内的活跃访客">
            <span class="live-dot"></span> 在线 <b>{{ stats.realtime.active_5m }}</b>
          </span>
          <button class="icon-btn" title="刷新数据" @click="load(false)">
            <Icon name="refresh" :size="16" />
          </button>
        </div>
        <div class="dash-filters">
          <div style="width: 148px">
            <MSelect :model-value="siteId" :options="siteOptions" @update:model-value="onSiteSelect" fluid />
          </div>
          <div style="width: 108px">
            <MSelect :model-value="preset" :options="presetOptions" @update:model-value="onPreset" fluid />
          </div>
          <template v-if="preset === 'custom'">
            <input v-model="customFrom" type="date" class="date-input" :max="customTo || undefined" />
            <span class="muted filter-sep">至</span>
            <input v-model="customTo" type="date" class="date-input" :min="customFrom || undefined" :max="todayStr" />
          </template>
        </div>
      </div>
    </div>

    <!-- no sites yet -->
    <div v-if="state.sitesLoaded && !state.sites.length" class="card hero-empty">
      <span class="brand-mark" style="width: 46px; height: 46px; border-radius: 14px"><Icon name="sites" :size="24" /></span>
      <h2>还没有接入任何站点</h2>
      <p>添加你的第一个网站，复制一行脚本到页面里，通常 30 秒内就能看到实时访问数据。</p>
      <div class="flex gap-8 mt-8">
        <MButton type="primary" label="添加站点" @click="siteModalOpen = true" />
        <MButton label="查看接入指南" @click="$router.push('/onboarding')" />
      </div>
    </div>

    <template v-else>
      <!-- filter chips -->
      <div v-if="activeFilters.length" class="chips">
        <span class="text-sm muted">当前筛选：</span>
        <span v-for="f in activeFilters" :key="f.key" class="chip-filter">
          {{ FILTER_LABELS[f.key] }}：{{ f.display }}
          <button title="移除筛选" @click="filters[f.key] = ''">×</button>
        </span>
        <button class="icon-btn" title="清空筛选" style="width: 26px; height: 26px" @click="clearFilters">
          <Icon name="trash" :size="13" />
        </button>
      </div>

      <div v-if="error" class="card" style="padding: 14px 16px; color: var(--up); margin-bottom: 14px">{{ error }}</div>

      <div v-if="showGeoHint" class="card geo-hint">
        <Icon name="alert" :size="17" />
        <div class="geo-hint-text">
          <b>有 {{ fmtNum(stats.geo_coverage.unknown) }} 条访问还没有归属地</b>
          <span class="text-sm muted">
            识别率 {{ stats.geo_coverage.rate }}%。可能是旧数据（升级前未记录归属地）或 IP 离线库尚未下载完成；
            补全会用离线库识别，查不到的再交给在线接口在后台处理。
          </span>
        </div>
        <MButton size="small" type="primary" :loading="backfilling" label="立即补全" @click="runBackfill" />
      </div>

      <!-- today strip -->
      <div v-if="stats" class="today-strip">
        <div v-for="item in todayCards" :key="item.label" class="today-item">
          <div>
            <div class="today-label">{{ item.label }}</div>
            <div class="today-value">{{ item.value }}</div>
          </div>
          <div class="today-side">
            <span class="delta" :class="deltaClass(item.delta)">{{ item.delta > 0 ? '↑' : item.delta < 0 ? '↓' : '·' }} {{ deltaText(item.delta) }}</span>
            <span>昨日 {{ item.yesterday }}</span>
          </div>
        </div>
      </div>

      <!-- KPI -->
      <div v-if="stats" class="kpi-grid">
        <KpiCard label="浏览量 PV" :value="fmtNum(stats.totals.pv)" :delta="stats.change.pv" :hint="`${compareLabel} ${fmtNum(stats.prev.pv)}`" />
        <KpiCard label="访客 UV" :value="fmtNum(stats.totals.uv)" :delta="stats.change.uv" :hint="`${compareLabel} ${fmtNum(stats.prev.uv)}`" />
        <KpiCard label="会话数" :value="fmtNum(stats.totals.sessions)" :delta="stats.change.sessions" :hint="`人均 ${stats.totals.views_per_session} 页`" />
        <KpiCard label="平均停留" :value="fmtDuration(stats.totals.avg_duration)" :delta="stats.change.avg_duration" :hint="`跳失率 ${fmtPct(stats.totals.bounce_rate)}`" />
        <KpiCard label="独立 IP" :value="fmtNum(stats.totals.unique_ips)" :delta="stats.change.unique_ips" :hint="`新访客 ${fmtNum(stats.totals.new_visitors)}`" />
        <KpiCard label="自定义事件" :value="fmtNum(stats.totals.events)" :delta="stats.change.events" hint="track() 上报次数" />
      </div>
      <div v-else class="kpi-grid">
        <div v-for="i in 6" :key="i" class="kpi"><div class="skeleton" style="height: 12px; width: 50%"></div><div class="skeleton" style="height: 26px; width: 70%; margin-top: 12px"></div></div>
      </div>

      <!-- trend + realtime -->
      <div v-if="stats" class="grid grid-12 section">
        <div class="col-8">
          <DataCard title="访问趋势" :subtitle="`${stats.range.granularity === 'hour' ? '按小时' : '按天'}统计 · ${stats.range.tz}`">
            <template #actions>
              <div class="trend-actions">
              <div class="seg" title="与哪个时间段对比（虚线）">
                <button :class="{ on: compareMode === 'prev' }" @click="compareMode = 'prev'">对比上期</button>
                <button :class="{ on: compareMode === 'yoy' }" @click="compareMode = 'yoy'">同比去年</button>
                <button :class="{ on: compareMode === 'none' }" @click="compareMode = 'none'">不对比</button>
              </div>
              <div class="seg">
                <button :class="{ on: metric === 'both' }" @click="metric = 'both'">PV / UV</button>
                <button :class="{ on: metric === 'pv' }" @click="metric = 'pv'">PV</button>
                <button :class="{ on: metric === 'uv' }" @click="metric = 'uv'">UV</button>
              </div>
              </div>
            </template>
            <TrendChart
              :data="stats.timeseries"
              :granularity="stats.range.granularity"
              :metric="metric"
              :compare="compareMode !== 'none' && stats.compare ? stats.compare.timeseries : []"
              :compare-label="compareLabel"
            />
          </DataCard>
        </div>
        <div class="col-4">
          <DataCard title="实时动态" subtitle="最近 30 分钟">
            <div class="live-stats">
              <div class="live-stat"><b>{{ stats.realtime.active_5m }}</b><span>5 分钟在线</span></div>
              <div class="live-stat"><b>{{ stats.realtime.views_30m }}</b><span>30 分钟浏览量</span></div>
              <div class="live-stat"><b>{{ stats.realtime.uv_30m }}</b><span>30 分钟访客</span></div>
            </div>
            <div v-if="stats.realtime.recent.length" class="live-list">
              <div v-for="(r, i) in stats.realtime.recent.slice(0, 7)" :key="i" class="live-item">
                <span class="live-dot" style="width: 6px; height: 6px"></span>
                <span class="live-path" :title="r.path">{{ r.path }}</span>
                <span class="live-meta">{{ siteName(r.site_id) }} · {{ geoLabel(r) }} · {{ relativeTime(r.ts) }}</span>
              </div>
            </div>
            <div v-else class="empty-block" style="padding: 18px 0">
              <div class="empty-desc">最近 30 分钟没有新的访问</div>
            </div>
          </DataCard>
        </div>
      </div>

      <!-- hourly + channels + source types -->
      <div v-if="stats" class="grid grid-12 section">
        <div class="col-5">
          <DataCard title="24 小时访问分布" subtitle="按站点本地时间聚合所选时间范围">
            <HourlyChart :data="stats.hourly" />
          </DataCard>
        </div>
        <div class="col-4">
          <DataCard title="流量渠道" subtitle="按 UTM 与来源自动归类">
            <DonutChart :items="channelItems" />
          </DataCard>
        </div>
        <div class="col-3">
          <DataCard title="来源类型">
            <BarList :items="sourceTypeItems" clickable empty-text="暂无来源数据" @select="(it) => applyFilter('source_type', it.key)" />
          </DataCard>
        </div>
      </div>

      <!-- pages + referrers + countries -->
      <div v-if="stats" class="grid grid-12 section">
        <div class="col-6">
          <DataCard title="热门页面" subtitle="点击页面路径可下钻筛选" flush>
            <div class="table-wrap">
              <table v-if="stats.pages.length" class="data table-cards">
                <thead>
                  <tr>
                    <th>页面</th>
                    <th v-if="!currentSite">站点</th>
                    <th class="num">浏览量</th>
                    <th class="num">访客</th>
                    <th class="num">平均停留</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="p in stats.pages.slice(0, 10)" :key="(p.site_id || '') + p.path">
                    <td class="cell-main" data-label="页面">
                      <div class="path-cell">
                        <span class="path-main" :title="p.path">{{ p.path }}</span>
                        <div class="bar-track" style="width: 120px"><div class="bar-fill" :style="{ width: Math.max(2, p.share) + '%' }"></div></div>
                      </div>
                    </td>
                    <td v-if="!currentSite" class="text-sm muted" data-label="站点">{{ p.site_name }}</td>
                    <td class="num" data-label="浏览量">{{ fmtNum(p.pv) }}</td>
                    <td class="num" data-label="访客">{{ fmtNum(p.uv) }}</td>
                    <td class="num" data-label="平均停留">{{ fmtDuration(p.avg_duration) }}</td>
                  </tr>
                </tbody>
              </table>
              <div v-else class="empty-block">
                <div class="empty-desc">暂无页面数据</div>
              </div>
            </div>
          </DataCard>
        </div>
        <div class="col-3">
          <DataCard title="来源网站" subtitle="外部引荐来源">
            <BarList :items="referrerItems" clickable empty-text="没有外部引荐流量" @select="(it) => applyFilter('ref_host', it.key)" />
          </DataCard>
        </div>
        <div class="col-3">
          <DataCard title="国家 / 地区" :subtitle="coverageText">
            <BarList :items="countryItems" clickable empty-text="暂无地区数据" @select="(it) => applyFilter('country', it.key)" />
          </DataCard>
        </div>
      </div>

      <!-- visitor map + provinces -->
      <div v-if="stats" class="grid grid-12 section">
        <div class="col-8">
          <DataCard title="访客地图" :subtitle="coverageText">
            <GeoMap
              :regions="stats.regions"
              :countries="stats.countries"
              :selected="filters.region ? shortRegion(filters.region) : ''"
              @region="(r) => applyFilter('region', r)"
              @country="(c) => applyFilter('country', c)"
            />
          </DataCard>
        </div>
        <div class="col-4">
          <DataCard title="省份 / 州" subtitle="按访问量排序，点击可筛选">
            <BarList :items="regionItems" clickable empty-text="暂无省份数据" @select="(it) => applyFilter('region', it.key)" />
          </DataCard>
        </div>
      </div>

      <!-- city / isp -->
      <div v-if="stats" class="grid grid-12 section">
        <div class="col-6">
          <DataCard title="城市" subtitle="IP 归属地城市">
            <BarList :items="cityItems" clickable empty-text="暂无城市数据" @select="(it) => applyFilter('city', it.key)" />
          </DataCard>
        </div>
        <div class="col-6">
          <DataCard title="运营商 / 网络" subtitle="电信、联通、移动、云厂商等">
            <BarList :items="ispItems" clickable empty-text="暂无运营商数据" @select="(it) => applyFilter('isp', it.key)" />
          </DataCard>
        </div>
      </div>

      <!-- entry / exit pages -->
      <div v-if="stats" class="grid grid-12 section">
        <div class="col-6">
          <DataCard title="入口页" subtitle="会话的第一个页面（着陆页）">
            <BarList :items="entryItems" clickable empty-text="暂无会话数据" @select="(it) => applyFilter('path', it.key)" />
          </DataCard>
        </div>
        <div class="col-6">
          <DataCard title="退出页" subtitle="会话的最后一个页面">
            <BarList :items="exitItems" clickable empty-text="暂无会话数据" @select="(it) => applyFilter('path', it.key)" />
          </DataCard>
        </div>
      </div>

      <!-- devices + events + top ips -->
      <div v-if="stats" class="grid grid-12 section">
        <div class="col-3">
          <DataCard title="设备">
            <BarList :items="deviceItems" clickable empty-text="暂无设备数据" @select="(it) => applyFilter('device', it.key)" />
          </DataCard>
        </div>
        <div class="col-3">
          <DataCard title="浏览器">
            <BarList :items="browserItems" clickable empty-text="暂无浏览器数据" @select="(it) => applyFilter('browser', it.key)" />
          </DataCard>
        </div>
        <div class="col-3">
          <DataCard title="操作系统">
            <BarList :items="osItems" empty-text="暂无系统数据" />
          </DataCard>
        </div>
        <div class="col-3">
          <DataCard title="自定义事件">
            <div v-if="stats.events.length" class="bar-list">
              <div v-for="e in stats.events.slice(0, 6)" :key="e.name" class="bar-top">
                <span class="bar-label"><span class="tag blue mono">{{ e.name }}</span></span>
                <span class="bar-value"><b>{{ fmtNum(e.count) }}</b> 次 · {{ fmtNum(e.uv) }} 人</span>
              </div>
            </div>
            <div v-else class="empty-block" style="padding: 18px 0">
              <div class="empty-desc">暂无事件。使用 window.lybAnalytics.track() 上报</div>
            </div>
          </DataCard>
        </div>
      </div>

      <!-- visitor types + language + screen -->
      <div v-if="stats" class="grid grid-12 section">
        <div class="col-4">
          <DataCard title="新老访客" subtitle="所选时间范围内首次出现 vs 回访">
            <BarList :items="visitorTypeItems" empty-text="暂无访客数据" />
          </DataCard>
        </div>
        <div class="col-4">
          <DataCard title="浏览器语言">
            <BarList :items="langItems" clickable empty-text="暂无语言数据" @select="(it) => applyFilter('lang', it.key)" />
          </DataCard>
        </div>
        <div class="col-4">
          <DataCard title="屏幕分辨率">
            <BarList :items="screenItems" empty-text="暂无屏幕数据" />
          </DataCard>
        </div>
      </div>

      <!-- top ips + utm -->
      <div v-if="stats" class="grid grid-12 section">
        <div class="col-6">
          <DataCard title="Top IP" subtitle="管理员可见完整 IP，默认脱敏显示" flush>
            <template #actions>
              <button class="icon-btn" :title="showFullIp ? '隐藏完整 IP' : '显示完整 IP'" @click="showFullIp = !showFullIp">
                <Icon :name="showFullIp ? 'eyeoff' : 'eye'" :size="16" />
              </button>
            </template>
            <div class="table-wrap">
              <table v-if="stats.top_ips.length" class="data table-cards">
                <thead>
                  <tr><th>IP 地址</th><th>归属地</th><th class="num">浏览量</th><th class="num">访客</th><th class="num">最近访问</th></tr>
                </thead>
                <tbody>
                  <tr v-for="ip in stats.top_ips" :key="ip.ip">
                    <td class="mono cell-main" data-label="IP 地址">{{ showFullIp ? ip.ip : ip.ip_masked }}</td>
                    <td data-label="归属地">
                      <span>{{ geoLabel(ip) }}</span>
                      <span v-if="ip.isp" class="muted text-sm"> · {{ ip.isp }}</span>
                    </td>
                    <td class="num" data-label="浏览量">{{ fmtNum(ip.pv) }}</td>
                    <td class="num" data-label="访客">{{ fmtNum(ip.uv) }}</td>
                    <td class="num text-sm muted" data-label="最近访问">{{ relativeTime(ip.last_ts) }}</td>
                  </tr>
                </tbody>
              </table>
              <div v-else class="empty-block"><div class="empty-desc">暂无 IP 数据</div></div>
            </div>
          </DataCard>
        </div>
        <div class="col-6">
          <DataCard title="UTM 来源 / 活动" subtitle="utm_source / utm_medium / utm_campaign" flush>
            <div class="table-wrap">
              <table v-if="stats.campaigns.length || stats.sources.length" class="data table-cards">
                <thead>
                  <tr><th>来源</th><th>媒介</th><th>活动</th><th class="num">浏览量</th><th class="num">访客</th></tr>
                </thead>
                <tbody>
                  <tr v-for="(c, i) in stats.campaigns.slice(0, 8)" :key="'c' + i">
                    <td class="cell-main" data-label="来源">{{ c.source }}</td>
                    <td data-label="媒介"><span class="tag">{{ c.medium }}</span></td>
                    <td data-label="活动">{{ c.campaign }}</td>
                    <td class="num" data-label="浏览量">{{ fmtNum(c.pv) }}</td>
                    <td class="num" data-label="访客">{{ fmtNum(c.uv) }}</td>
                  </tr>
                  <tr v-for="(s, i) in (stats.campaigns.length ? [] : stats.sources.slice(0, 8))" :key="'s' + i">
                    <td class="cell-main" data-label="来源">{{ s.source }}</td>
                    <td data-label="媒介"><span class="tag">{{ s.medium }}</span></td>
                    <td class="muted" data-label="活动">—</td>
                    <td class="num" data-label="浏览量">{{ fmtNum(s.pv) }}</td>
                    <td class="num" data-label="访客">{{ fmtNum(s.uv) }}</td>
                  </tr>
                </tbody>
              </table>
              <div v-else class="empty-block"><div class="empty-desc">暂无 UTM 参数数据，带 utm_* 参数的访问会显示在这里</div></div>
            </div>
          </DataCard>
        </div>
      </div>

      <!-- no data hint for current site -->
      <div v-if="stats && stats.totals.pv === 0 && currentSite" class="card mt-16" style="padding: 16px 18px">
        <div class="flex gap-8 wrap">
          <Icon name="alert" :size="17" />
          <span>这个时间范围内还没有收到该站点的访问数据。</span>
          <span class="spacer"></span>
          <MButton size="small" type="primary" label="复制嵌入代码" @click="snippetOpen = true" />
          <MButton size="small" label="查看接入指南" @click="$router.push('/onboarding')" />
        </div>
      </div>
    </template>

    <SiteModal v-model:open="siteModalOpen" @saved="onSiteCreated" />
    <SnippetModal v-model:open="snippetOpen" :site="currentSite" />
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { MSelect } from 'morya-ui/select'
import { MButton } from 'morya-ui/button'
import { message } from 'morya-ui/message'
import Icon from '../components/Icon.vue'
import DataCard from '../components/DataCard.vue'
import KpiCard from '../components/KpiCard.vue'
import TrendChart from '../components/TrendChart.vue'
import HourlyChart from '../components/HourlyChart.vue'
import DonutChart from '../components/DonutChart.vue'
import BarList from '../components/BarList.vue'
import SiteModal from '../components/SiteModal.vue'
import SnippetModal from '../components/SnippetModal.vue'
import GeoMap from '../components/GeoMap.vue'
import { api } from '../api'
import { loadSites, state } from '../store'
import {
  browserTimezone, channelLabel, countryName, dateInputValue, deltaClass, deltaText, deviceLabel,
  flagEmoji, fmtDuration, fmtNum, fmtPct, geoLabel, langLabel, rangeParams, relativeTime, shortRegion, SOURCE_TYPE_LABELS,
} from '../utils'

const route = useRoute()
const router = useRouter()

const siteId = computed(() => route.params.id || 'all')
const currentSite = computed(() => state.sites.find((s) => s.id === siteId.value) || null)
const siteOptions = computed(() => [
  { label: '全部站点', value: 'all' },
  ...state.sites.map((s) => ({ label: s.name, value: s.id })),
])
const presetOptions = [
  { label: '今日', value: '1' },
  { label: '最近 7 天', value: '7' },
  { label: '最近 30 天', value: '30' },
  { label: '最近 90 天', value: '90' },
  { label: '自定义', value: 'custom' },
]
const FILTER_LABELS = {
  path: '页面', country: '国家/地区', region: '省份', city: '城市', isp: '运营商', lang: '语言',
  device: '设备', browser: '浏览器', channel: '渠道', source_type: '来源类型', ref_host: '来源网站',
}

const preset = ref('7')
const customFrom = ref('')
const customTo = ref('')
const todayStr = dateInputValue()
const metric = ref('both')
const compareMode = ref(localStorage.getItem('lyb_compare_mode') || 'prev')
const compareLabel = computed(() => (compareMode.value === 'yoy' ? '去年同期' : '上一周期'))
const stats = ref(null)
const loading = ref(false)
const error = ref('')
const showFullIp = ref(false)
const siteModalOpen = ref(false)
const snippetOpen = ref(false)
const filters = reactive({
  path: '', country: '', region: '', city: '', isp: '', lang: '',
  device: '', browser: '', channel: '', source_type: '', ref_host: '',
})
const backfilling = ref(false)
let timer = null

function initCustomDates() {
  const end = new Date()
  const start = new Date(end.getTime() - 6 * 86400000)
  customFrom.value = dateInputValue(start)
  customTo.value = dateInputValue(end)
}

function onPreset(v) {
  preset.value = v
  if (v === 'custom' && !customFrom.value) initCustomDates()
}

function onSiteSelect(v) {
  if (v === 'all') router.push('/')
  else router.push(`/sites/${v}`)
}

function onSiteCreated(site) {
  router.push(`/sites/${site.id}`)
}

function siteName(id) {
  const s = state.sites.find((x) => x.id === id)
  return s ? s.name : id
}

function applyFilter(key, value) {
  if (!value) return
  filters[key] = filters[key] === value ? '' : value
}

function clearFilters() {
  Object.keys(filters).forEach((k) => (filters[k] = ''))
}

const activeFilters = computed(() => {
  const out = []
  Object.entries(filters).forEach(([key, val]) => {
    if (!val) return
    let display = val
    if (key === 'country') display = `${flagEmoji(val)} ${countryName(val)}`.trim()
    if (key === 'device') display = deviceLabel(val)
    if (key === 'channel') display = channelLabel(val)
    if (key === 'source_type') display = SOURCE_TYPE_LABELS[val] || val
    if (key === 'lang') display = langLabel(val)
    out.push({ key, display })
  })
  return out
})

const todayCards = computed(() => {
  const t = stats.value?.today
  if (!t) return []
  const cur = t.today
  const y = t.yesterday
  return [
    { label: '今日浏览量', value: fmtNum(cur.pv), delta: t.change.pv, yesterday: fmtNum(y.pv) },
    { label: '今日访客', value: fmtNum(cur.uv), delta: t.change.uv, yesterday: fmtNum(y.uv) },
    { label: '今日新访客', value: fmtNum(cur.new_visitors), delta: t.change.new_visitors, yesterday: fmtNum(y.new_visitors) },
    { label: '今日独立 IP', value: fmtNum(cur.unique_ips), delta: t.change.unique_ips, yesterday: fmtNum(y.unique_ips) },
  ]
})

function toShareItems(list, keyName, valueKey = 'pv', mapLabel = (x) => x) {
  const total = list.reduce((a, b) => a + (b[valueKey] || 0), 0) || 1
  return list.map((x) => ({
    label: mapLabel(x[keyName]),
    key: x[keyName],
    value: x[valueKey],
    share: Math.round(((x[valueKey] || 0) / total) * 1000) / 10,
  }))
}

const channelItems = computed(() => toShareItems(stats.value?.channels || [], 'channel', 'pv', channelLabel))
const sourceTypeItems = computed(() => toShareItems(stats.value?.source_types || [], 'source_type', 'pv', (v) => SOURCE_TYPE_LABELS[v] || v))
const referrerItems = computed(() => toShareItems(stats.value?.referrers || [], 'ref_host'))
const countryItems = computed(() =>
  toShareItems(stats.value?.countries || [], 'country', 'pv', (code) => `${flagEmoji(code)} ${countryName(code)}`.trim()).map((it) => ({ ...it, flag: '' })).slice(0, 12),
)
const regionItems = computed(() =>
  toShareItems(stats.value?.regions || [], 'region', 'pv', (v) => v).map((it, i) => {
    const row = stats.value.regions[i]
    return { ...it, label: row.country && row.country !== 'CN' ? `${it.label}（${countryName(row.country)}）` : it.label }
  }).slice(0, 10),
)
const cityItems = computed(() =>
  toShareItems(stats.value?.cities || [], 'city', 'pv', (v) => v).map((it, i) => {
    const row = stats.value.cities[i]
    const parent = row.region && row.region !== row.city ? row.region : (row.country ? countryName(row.country) : '')
    return { ...it, label: parent ? `${it.label} · ${parent}` : it.label }
  }).slice(0, 10),
)
const ispItems = computed(() => toShareItems(stats.value?.isps || [], 'isp', 'pv').slice(0, 10))
const entryItems = computed(() => toShareItems(stats.value?.entry_pages || [], 'path', 'sessions').slice(0, 10))
const exitItems = computed(() => toShareItems(stats.value?.exit_pages || [], 'path', 'sessions').slice(0, 10))
const langItems = computed(() => toShareItems(stats.value?.languages || [], 'lang', 'pv', langLabel).slice(0, 8))
const screenItems = computed(() => toShareItems(stats.value?.screens || [], 'screen', 'pv').slice(0, 8))
const visitorTypeItems = computed(() => {
  const vt = stats.value?.visitor_types
  if (!vt || !(vt.new + vt.returning)) return []
  return toShareItems([
    { k: '新访客', v: vt.new },
    { k: '回访访客', v: vt.returning },
  ], 'k', 'v')
})
const coverageText = computed(() => {
  const c = stats.value?.geo_coverage
  if (!c || !c.total) return 'IP 离线库识别，查不到时在线补全'
  return `IP 归属地识别率 ${c.rate}%（${fmtNum(c.located)} / ${fmtNum(c.total)}）`
})
const showGeoHint = computed(() => {
  const c = stats.value?.geo_coverage
  return !!(c && c.total && c.unknown > c.no_ip && c.rate !== null && c.rate < 90)
})

async function runBackfill() {
  backfilling.value = true
  try {
    const d = await api.post('/api/geo/backfill', {})
    if (d.fixed_rows) message.success(`已补全 ${fmtNum(d.fixed_rows)} 条访问的归属地`)
    else if (d.queued_online) message.info(`离线库未识别的 ${fmtNum(d.queued_online)} 个 IP 已交给在线接口，稍后刷新查看`)
    else message.info('没有可补全的记录（可能是离线库仍在下载，请稍后再试）')
    await load(true)
  } catch (e) {
    message.error(e.message || '补全失败')
  } finally {
    backfilling.value = false
  }
}

const deviceItems = computed(() => toShareItems(stats.value?.devices || [], 'device', 'pv', deviceLabel))
const browserItems = computed(() => toShareItems(stats.value?.browsers || [], 'browser', 'pv').slice(0, 8))
const osItems = computed(() => toShareItems(stats.value?.os || [], 'os', 'pv').slice(0, 8))

async function load(quiet = false) {
  if (preset.value === 'custom' && (!customFrom.value || !customTo.value)) return
  if (!quiet) loading.value = true
  error.value = ''
  try {
    if (!state.sitesLoaded) await loadSites(true)
    const params = {
      site: siteId.value,
      ...rangeParams(preset.value, customFrom.value, customTo.value),
      compare: compareMode.value === 'none' ? 'prev' : compareMode.value,
      ...Object.fromEntries(Object.entries(filters).filter(([, v]) => v)),
    }
    const data = await api.get('/api/stats', params)
    stats.value = data
  } catch (e) {
    if (e.status === 404) {
      router.replace('/')
      return
    }
    error.value = e.message || '加载失败'
  } finally {
    loading.value = false
  }
}

watch(() => route.params.id, () => {
  clearFilters()
  load(false)
})
watch([preset, customFrom, customTo], () => {
  if (preset.value === 'custom' && (!customFrom.value || !customTo.value)) return
  load(false)
})
watch(filters, () => load(false), { deep: true })
watch(compareMode, (v, old) => {
  localStorage.setItem('lyb_compare_mode', v)
  // "none" only hides the dashed line; prev <-> yoy needs new numbers
  if (v !== 'none' && (old === 'none' ? (stats.value?.compare?.mode !== v) : true)) load(true)
})

onMounted(async () => {
  await ensureSites()
  load(false)
  timer = setInterval(() => {
    if (document.visibilityState === 'visible' && !loading.value) load(true)
  }, 60000)
})

async function ensureSites() {
  try {
    await loadSites(true)
  } catch (e) {
    // ignore
  }
}

onBeforeUnmount(() => {
  if (timer) clearInterval(timer)
})
</script>
