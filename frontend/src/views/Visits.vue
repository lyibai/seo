<template>
  <div>
    <div class="page-head">
      <div>
        <div class="page-title">访问明细</div>
        <div class="page-sub">逐条查看页面浏览记录，支持按站点、真人/机器人、关键词筛选与导出 CSV</div>
      </div>
      <div class="head-actions">
        <MButton :disabled="siteId === 'all'" label="导出 CSV" @click="exportCsv" />
        <MButton v-if="siteId !== 'all'" color="danger" variant="outlined" label="清空本站数据" @click="openClear" />
      </div>
    </div>

    <div class="card filter-card">
      <div class="filter-bar visit-filters">
        <div style="width: 160px"><MSelect :model-value="siteId" :options="siteOptions" @update:model-value="onSite" fluid /></div>
        <div style="width: 112px"><MSelect v-model="preset" :options="presetOptions" fluid /></div>
        <template v-if="preset === 'custom'">
          <input v-model="customFrom" type="date" class="date-input" />
          <span class="muted filter-sep">至</span>
          <input v-model="customTo" type="date" class="date-input" :max="todayStr" />
        </template>
        <div style="width: 118px">
          <MSelect v-model="bot" :options="botOptions" fluid />
        </div>
        <div class="filter-search" style="flex: 1; min-width: 180px">
          <MInput v-model="q" placeholder="搜索路径 / IP / 地区 / 运营商 / 来源…" clearable fluid @keyup.enter="search" />
        </div>
        <MButton class="filter-query" type="primary" label="查询" @click="search" />
      </div>
    </div>

    <div class="card">
      <div class="table-wrap">
        <table v-if="items.length" class="data table-cards">
          <thead>
            <tr>
              <th>时间</th>
              <th v-if="siteId === 'all'">站点</th>
              <th>访客 IP</th>
              <th>页面路径</th>
              <th>来源</th>
              <th>IP 归属地</th>
              <th>设备 / 系统 / 浏览器</th>
              <th>标记</th>
              <th class="num">停留</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(r, i) in items" :key="i">
              <td class="text-sm mono" style="white-space: nowrap" data-label="时间">{{ fmtDateTime(r.ts, true) }}</td>
              <td v-if="siteId === 'all'" class="text-sm" data-label="站点">{{ r.site_name }}</td>
              <td class="mono" style="white-space: nowrap" data-label="访客 IP">
                {{ showFullIp ? r.ip : r.ip_masked }}
              </td>
              <td class="cell-main" data-label="页面">
                <div class="path-cell" style="max-width: 300px">
                  <span class="path-main" :title="r.path">{{ r.path }}</span>
                  <span v-if="r.title" class="path-sub" :title="r.title">{{ r.title }}</span>
                </div>
              </td>
              <td class="text-sm" data-label="来源">
                <span class="tag">{{ channelLabel(r.channel) }}</span>
                <span v-if="r.ref_host" class="muted" style="font-size: 11px; margin-top: 2px">{{ r.ref_host }}</span>
              </td>
              <td class="text-sm" data-label="IP 归属地">
                <div class="geo-cell">
                  <span :class="{ muted: !r.country }">{{ r.country ? geoLabel(r) : '未知' }}</span>
                  <span v-if="r.isp" class="muted geo-isp">{{ r.isp }}</span>
                </div>
              </td>
              <td class="text-sm" data-label="设备">{{ deviceLabel(r.device) }} · {{ r.os }} · {{ r.browser }}</td>
              <td data-label="标记" :class="{ 'cell-empty': !r.is_new && !r.is_bot && !r.utm_source }">
                <div class="flex gap-8 wrap">
                  <span v-if="r.is_new" class="tag green">新访客</span>
                  <span v-if="r.is_bot" class="tag red">机器人</span>
                  <span v-if="r.utm_source" class="tag blue">{{ r.utm_source }}</span>
                </div>
              </td>
              <td class="num text-sm" data-label="停留">{{ r.duration_ms ? fmtDuration(r.duration_ms / 1000) : '—' }}</td>
              <td data-label="访客路径">
                <button class="link-btn" type="button" @click="openJourney(r)">访客路径</button>
              </td>
            </tr>
          </tbody>
        </table>
        <div v-else-if="!loading" class="empty-block" style="padding: 50px 16px">
          <Icon name="visits" :size="30" />
          <div class="empty-title">没有符合条件的访问记录</div>
          <div class="empty-desc">尝试扩大时间范围、切换为「全部」访问或清空搜索关键词。</div>
        </div>
        <div v-else class="loading-block">正在加载…</div>
      </div>
      <div v-if="total > 0" class="flex" style="padding: 12px 16px; justify-content: space-between; border-top: 1px solid var(--border); flex-wrap: wrap; gap: 10px">
        <div class="flex gap-8 text-sm muted">
          <span>共 {{ fmtNum(total) }} 条</span>
          <button class="icon-btn" :title="showFullIp ? '隐藏完整 IP' : '显示完整 IP'" @click="showFullIp = !showFullIp" style="width: 26px; height: 26px">
            <Icon :name="showFullIp ? 'eyeoff' : 'eye'" :size="14" />
          </button>
          <span>{{ showFullIp ? '完整 IP 已显示' : 'IP 默认脱敏' }}</span>
        </div>
        <MPagination v-model="page" :total-records="total" :rows="rows" @update:model-value="load" />
      </div>
    </div>

    <MDialog v-model="journeyOpen" title="访客路径" :width="640">
      <div v-if="journeyLoading" class="loading-block">正在加载…</div>
      <div v-else-if="journey && journey.summary" class="journey">
        <div class="journey-summary">
          <div><span class="muted">归属地</span><b>{{ geoLabel(journey.summary) }}</b><span v-if="journey.summary.isp" class="muted"> · {{ journey.summary.isp }}</span></div>
          <div><span class="muted">设备</span><b>{{ deviceLabel(journey.summary.device) }} · {{ journey.summary.os }} · {{ journey.summary.browser }}</b></div>
          <div><span class="muted">访问</span><b>{{ journey.summary.sessions }} 次会话 · {{ journey.summary.pageviews }} 次浏览</b></div>
          <div><span class="muted">首次 / 最近</span><b>{{ fmtDateTime(journey.summary.first_seen) }} → {{ fmtDateTime(journey.summary.last_seen) }}</b></div>
          <div v-if="journey.summary.lang || journey.summary.screen"><span class="muted">语言 / 屏幕</span><b>{{ langLabel(journey.summary.lang) }} · {{ journey.summary.screen || '—' }}</b></div>
        </div>
        <div v-for="sess in journey.sessions" :key="sess.session_id" class="journey-session">
          <div class="journey-head">
            <b>{{ fmtDateTime(sess.start) }}</b>
            <span class="muted text-sm">{{ sess.pageviews }} 页 · {{ sess.duration_ms ? fmtDuration(sess.duration_ms / 1000) : '停留未知' }} · 来源 {{ channelLabel(sess.source) }}</span>
          </div>
          <ol class="journey-steps">
            <li v-for="(pg, pi) in sess.pages" :key="pi">
              <span class="mono text-sm muted">{{ fmtDateTime(pg.ts, true).slice(-8) }}</span>
              <span class="journey-path" :title="pg.title || pg.path">{{ pg.path }}</span>
              <span v-if="pg.title" class="muted text-sm journey-title">{{ pg.title }}</span>
            </li>
            <li v-for="(ev, ei) in sess.events" :key="'e' + ei" class="journey-event">
              <span class="mono text-sm muted">{{ fmtDateTime(ev.ts, true).slice(-8) }}</span>
              <span class="tag blue mono">{{ ev.name }}</span>
              <span class="muted text-sm">{{ ev.path }}</span>
            </li>
          </ol>
        </div>
        <div class="text-sm muted">访客标识为匿名随机 ID，不含个人信息；最多显示最近 200 次浏览。</div>
      </div>
      <div v-else class="empty-block"><div class="empty-desc">{{ journeyError || '没有找到该访客的记录' }}</div></div>
    </MDialog>

    <MDialog v-model="clearOpen" title="清空站点数据" :width="440">
      <div v-if="currentSite">
        <p>即将清空 <b>{{ currentSite.name }}</b>（{{ currentSite.domain }}）的全部访问记录与事件，操作不可恢复。</p>
        <p class="text-sm muted mt-8">请输入 <span class="mono">DELETE</span> 以确认：</p>
        <div class="mt-12"><MInput v-model="confirmText" placeholder="DELETE" fluid /></div>
      </div>
      <template #footer>
        <div class="flex gap-8" style="justify-content: flex-end; width: 100%">
          <MButton label="取消" @click="clearOpen = false" />
          <MButton color="danger" type="primary" :disabled="confirmText !== 'DELETE'" :loading="clearing" label="确认清空" @click="doClear" />
        </div>
      </template>
    </MDialog>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { MDialog } from 'morya-ui/dialog'
import { MInput } from 'morya-ui/input'
import { MSelect } from 'morya-ui/select'
import { MPagination } from 'morya-ui/pagination'
import { MButton } from 'morya-ui/button'
import { message } from 'morya-ui/message'
import Icon from '../components/Icon.vue'
import { api } from '../api'
import { loadSites, state } from '../store'
import {
  channelLabel, dateInputValue, deviceLabel, fmtDateTime, fmtDuration, fmtNum, geoLabel, langLabel, rangeParams,
} from '../utils'

const route = useRoute()
const router = useRouter()
const todayStr = dateInputValue()

const siteId = computed(() => route.query.site || 'all')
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
const botOptions = [
  { label: '真人访问', value: 'human' },
  { label: '仅机器人', value: 'bot' },
  { label: '全部记录', value: 'all' },
]

const preset = ref('7')
const customFrom = ref('')
const customTo = ref('')
const bot = ref('human')
const q = ref('')
const page = ref(1)
const rows = 25
const total = ref(0)
const items = ref([])
const loading = ref(false)
const showFullIp = ref(false)
const clearOpen = ref(false)
const clearing = ref(false)
const confirmText = ref('')
const journeyOpen = ref(false)
const journeyLoading = ref(false)
const journey = ref(null)
const journeyError = ref('')

async function openJourney(r) {
  journeyOpen.value = true
  journeyLoading.value = true
  journey.value = null
  journeyError.value = ''
  try {
    journey.value = await api.get('/api/visitor', { id: r.visitor_id, site: r.site_id })
  } catch (e) {
    journeyError.value = e.message || '加载失败'
  } finally {
    journeyLoading.value = false
  }
}

function initCustom() {
  const end = new Date()
  const start = new Date(end.getTime() - 6 * 86400000)
  customFrom.value = dateInputValue(start)
  customTo.value = dateInputValue(end)
}

function onSite(v) {
  router.replace({ query: { ...route.query, site: v === 'all' ? undefined : v } })
}

function search() {
  page.value = 1
  load()
}

async function load() {
  if (preset.value === 'custom' && (!customFrom.value || !customTo.value)) return
  loading.value = true
  try {
    const params = {
      site: siteId.value,
      ...rangeParams(preset.value, customFrom.value, customTo.value),
      bot: bot.value,
      q: q.value.trim(),
      limit: rows,
      offset: (page.value - 1) * rows,
    }
    const d = await api.get('/api/visits', params)
    items.value = d.items || []
    total.value = d.total || 0
  } catch (e) {
    message.error(e.message || '加载失败')
  } finally {
    loading.value = false
  }
}

function exportCsv() {
  if (siteId.value === 'all') return
  const params = { type: 'pageviews', ...rangeParams(preset.value, customFrom.value, customTo.value) }
  window.open(api.rawUrl(`/api/sites/${siteId.value}/export`, params), '_blank')
}

function openClear() {
  confirmText.value = ''
  clearOpen.value = true
}

async function doClear() {
  if (confirmText.value !== 'DELETE' || !currentSite.value) return
  clearing.value = true
  try {
    const d = await api.post(`/api/sites/${currentSite.value.id}/clear`, { confirm: 'DELETE' })
    message.success(`已清空 ${fmtNum(d.deleted_pageviews)} 条浏览记录`)
    clearOpen.value = false
    page.value = 1
    load()
  } catch (e) {
    message.error(e.message || '清空失败')
  } finally {
    clearing.value = false
  }
}

watch([preset, customFrom, customTo, bot], () => {
  if (preset.value === 'custom' && !customFrom.value) initCustom()
  page.value = 1
  load()
})
watch(siteId, () => {
  page.value = 1
  load()
})

onMounted(async () => {
  try {
    await loadSites(true)
  } catch (e) {
    // ignore
  }
  load()
})
</script>
