<template>
  <div>
    <div class="page-head">
      <div>
        <div class="page-title">转化分析</div>
        <div class="page-sub">把关键页面或事件设为「目标」统计转化率；用「漏斗」查看多步流程中每一步流失了多少人（按会话、按顺序统计）。</div>
      </div>
      <div class="head-actions dash-filters">
        <div style="width: 160px">
          <MSelect :model-value="siteId" :options="siteOptions" placeholder="选择站点" fluid @update:model-value="onSite" />
        </div>
        <div style="width: 118px">
          <MSelect v-model="preset" :options="presetOptions" fluid />
        </div>
      </div>
    </div>

    <div v-if="state.sitesLoaded && !state.sites.length" class="card hero-empty">
      <h2>还没有站点</h2>
      <p>先添加站点并接入追踪代码，再来配置转化目标。</p>
      <MButton type="primary" label="去添加站点" @click="$router.push('/sites')" />
    </div>

    <template v-else-if="siteId">
      <div v-if="error" class="card" style="padding: 14px 16px; color: var(--up); margin-bottom: 14px">{{ error }}</div>

      <!-- goals -->
      <DataCard title="转化目标" :subtitle="data ? `本期共 ${fmtNum(data.total_sessions)} 个会话；转化率 = 完成目标的会话 ÷ 全部会话` : ''" flush>
        <template #actions>
          <MButton size="small" type="primary" label="新建目标" @click="openGoal()" />
        </template>
        <div class="table-wrap">
          <table v-if="data && data.goals.length" class="data table-cards">
            <thead>
              <tr>
                <th>目标</th>
                <th>规则</th>
                <th class="num">转化会话</th>
                <th class="num">转化访客</th>
                <th class="num">转化率</th>
                <th class="num">较上期</th>
                <th class="num">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="g in data.goals" :key="g.id">
                <td class="cell-main" data-label="目标"><b>{{ g.name }}</b></td>
                <td data-label="规则"><span class="tag">{{ g.kind === 'event' ? '事件' : '页面' }}</span> <span class="mono text-sm">{{ MATCH_LABELS[g.match] }} {{ g.value }}</span></td>
                <td class="num" data-label="转化会话">{{ fmtNum(g.sessions) }}</td>
                <td class="num" data-label="转化访客">{{ fmtNum(g.visitors) }}</td>
                <td class="num" data-label="转化率">
                  <div class="rate-cell">
                    <b>{{ g.rate }}%</b>
                    <div class="bar-track" style="width: 70px"><div class="bar-fill" :style="{ width: Math.min(100, g.rate) + '%' }"></div></div>
                  </div>
                </td>
                <td class="num" data-label="较上期">
                  <span class="delta" :class="deltaClass(g.change)">{{ deltaText(g.change) }}</span>
                  <div class="text-sm muted">转化率 {{ g.rate_change > 0 ? '+' : '' }}{{ g.rate_change }} 个百分点</div>
                </td>
                <td class="num" data-label="操作">
                  <div class="row-actions">
                    <button class="icon-btn" title="编辑" @click="openGoal(g)"><Icon name="edit" :size="15" /></button>
                    <button class="icon-btn" title="删除" @click="removeGoal(g)"><Icon name="trash" :size="15" /></button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
          <div v-else-if="data" class="empty-block">
            <Icon name="target" :size="28" />
            <div class="empty-title">还没有转化目标</div>
            <div class="empty-desc">
              例如把「/thank-you」页面或「signup」事件设为目标。事件在网站里用
              <code>lybAnalytics.track('signup')</code> 上报。
            </div>
          </div>
          <div v-else class="empty-block"><div class="skeleton" style="height: 14px; width: 60%"></div></div>
        </div>
      </DataCard>

      <!-- funnels -->
      <div class="section">
        <DataCard title="转化漏斗" subtitle="同一会话内按顺序完成的步骤才计入；中间可以穿插其他页面">
          <template #actions>
            <MButton size="small" type="primary" label="新建漏斗" @click="openFunnel()" />
          </template>
          <div v-if="data && data.funnels.length">
            <div class="funnel-tabs">
              <button
                v-for="f in data.funnels"
                :key="f.id"
                class="chip-filter funnel-tab"
                :class="{ on: activeFunnel === f.id }"
                @click="activeFunnel = f.id"
              >{{ f.name }}</button>
            </div>
            <div v-if="funnel" class="funnel">
              <div class="funnel-summary">
                <div><span class="muted text-sm">整体转化率</span><div class="kpi-value">{{ funnel.conversion }}%</div></div>
                <div><span class="muted text-sm">进入漏斗</span><div class="kpi-value">{{ fmtNum(funnel.steps[0]?.sessions || 0) }}</div></div>
                <div><span class="muted text-sm">完成全部步骤</span><div class="kpi-value">{{ fmtNum(funnel.steps[funnel.steps.length - 1]?.sessions || 0) }}</div></div>
                <div class="funnel-actions">
                  <button class="icon-btn" title="编辑漏斗" @click="openFunnel(currentFunnelDef)"><Icon name="edit" :size="15" /></button>
                  <button class="icon-btn" title="删除漏斗" @click="removeFunnel(currentFunnelDef)"><Icon name="trash" :size="15" /></button>
                </div>
              </div>
              <div v-for="(s, i) in funnel.steps" :key="i" class="funnel-step">
                <div class="funnel-label">
                  <span class="funnel-no">{{ i + 1 }}</span>
                  <div>
                    <div><b>{{ s.label || stepText(s) }}</b></div>
                    <div v-if="s.label" class="text-sm muted mono">{{ stepText(s) }}</div>
                  </div>
                </div>
                <div class="funnel-bar-wrap">
                  <div class="funnel-bar" :style="{ width: Math.max(1.5, s.of_first) + '%' }"></div>
                  <span class="funnel-bar-text">{{ fmtNum(s.sessions) }} 会话 · {{ s.of_first }}%</span>
                </div>
                <div v-if="i > 0" class="funnel-drop text-sm">
                  <span class="muted">上一步转化</span> <b>{{ s.of_prev }}%</b>
                  <span class="muted">· 流失</span> <b class="loss-text">{{ fmtNum(s.drop) }}</b>
                  <span v-if="s.median_seconds !== null" class="muted">· 中位用时 {{ fmtDuration(s.median_seconds) }}</span>
                </div>
              </div>
              <div v-if="funnel.truncated" class="text-sm muted">数据量较大，只统计了时间范围内的前 40 万条匹配记录。</div>
            </div>
            <div v-else class="empty-block"><div class="skeleton" style="height: 14px; width: 60%"></div></div>
          </div>
          <div v-else-if="data" class="empty-block">
            <Icon name="funnel" :size="28" />
            <div class="empty-title">还没有漏斗</div>
            <div class="empty-desc">例如：首页 → 产品页 → 下单页 → 支付成功（事件 paid），看看每一步有多少人离开。</div>
          </div>
        </DataCard>
      </div>
    </template>

    <!-- goal dialog -->
    <MDialog v-model="goalOpen" :title="goalForm.id ? '编辑目标' : '新建目标'" :width="520">
      <div class="form-grid">
        <MInput v-model="goalForm.name" label="目标名称" placeholder="例如：完成注册" />
        <div class="form-row">
          <MSelect v-model="goalForm.kind" label="类型" :options="KIND_OPTIONS" />
          <MSelect v-model="goalForm.match" label="匹配方式" :options="MATCH_OPTIONS" />
        </div>
        <MInput
          v-model="goalForm.value"
          :label="goalForm.kind === 'event' ? '事件名' : '页面路径'"
          :placeholder="goalForm.kind === 'event' ? 'signup' : '/thank-you'"
          :help-text="goalForm.kind === 'event' ? '与网站中 lybAnalytics.track(\'事件名\') 的名称一致' : '不含域名和查询参数，例如 /order/success'"
        />
        <div v-if="formError" class="login-error" style="margin: 0">{{ formError }}</div>
      </div>
      <template #footer>
        <div class="flex gap-8" style="justify-content: flex-end; width: 100%">
          <MButton label="取消" @click="goalOpen = false" />
          <MButton type="primary" :loading="saving" label="保存" @click="saveGoal" />
        </div>
      </template>
    </MDialog>

    <!-- funnel dialog -->
    <MDialog v-model="funnelOpen" :title="funnelForm.id ? '编辑漏斗' : '新建漏斗'" :width="680">
      <div class="form-grid">
        <MInput v-model="funnelForm.name" label="漏斗名称" placeholder="例如：注册流程" />
        <div v-for="(st, i) in funnelForm.steps" :key="i" class="funnel-edit-step">
          <span class="funnel-no">{{ i + 1 }}</span>
          <div class="funnel-edit-fields">
            <MSelect v-model="st.kind" :options="KIND_OPTIONS" size="small" />
            <MSelect v-model="st.match" :options="MATCH_OPTIONS" size="small" />
            <MInput v-model="st.value" size="small" :placeholder="st.kind === 'event' ? '事件名' : '/path'" />
            <MInput v-model="st.label" size="small" placeholder="显示名称（可选）" />
          </div>
          <button class="icon-btn" title="删除步骤" :disabled="funnelForm.steps.length <= 2" @click="funnelForm.steps.splice(i, 1)">
            <Icon name="x" :size="15" />
          </button>
        </div>
        <div class="flex gap-8 wrap">
          <MButton size="small" label="添加步骤" :disabled="funnelForm.steps.length >= 8" @click="funnelForm.steps.push(newStep())" />
          <MButton size="small" label="预览本期数据" :loading="previewing" @click="previewFunnel" />
        </div>
        <div v-if="preview" class="text-sm funnel-preview">
          <span v-for="(s, i) in preview.steps" :key="i">{{ i ? ' → ' : '' }}{{ fmtNum(s.sessions) }}</span>
          <span class="muted">（整体 {{ preview.conversion }}%）</span>
        </div>
        <div v-if="formError" class="login-error" style="margin: 0">{{ formError }}</div>
      </div>
      <template #footer>
        <div class="flex gap-8" style="justify-content: flex-end; width: 100%">
          <MButton label="取消" @click="funnelOpen = false" />
          <MButton type="primary" :loading="saving" label="保存" @click="saveFunnel" />
        </div>
      </template>
    </MDialog>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { MSelect } from 'morya-ui/select'
import { MButton } from 'morya-ui/button'
import { MDialog } from 'morya-ui/dialog'
import { MInput } from 'morya-ui/input'
import { message } from 'morya-ui/message'
import DataCard from '../components/DataCard.vue'
import Icon from '../components/Icon.vue'
import { api } from '../api'
import { loadSites, state } from '../store'
import { deltaClass, deltaText, fmtDuration, fmtNum, rangeParams } from '../utils'

const route = useRoute()
const router = useRouter()
const KIND_OPTIONS = [{ label: '访问页面', value: 'page' }, { label: '触发事件', value: 'event' }]
const MATCH_OPTIONS = [{ label: '完全相同', value: 'exact' }, { label: '以…开头', value: 'prefix' }, { label: '包含', value: 'contains' }]
const MATCH_LABELS = { exact: '=', prefix: '以此开头', contains: '包含' }
const presetOptions = [
  { label: '今日', value: '1' },
  { label: '最近 7 天', value: '7' },
  { label: '最近 30 天', value: '30' },
  { label: '最近 90 天', value: '90' },
]

const siteId = ref(route.query.site || localStorage.getItem('lyb_goals_site') || '')
const preset = ref('30')
const data = ref(null)
const error = ref('')
const activeFunnel = ref(null)
const funnel = ref(null)
const goalOpen = ref(false)
const funnelOpen = ref(false)
const saving = ref(false)
const previewing = ref(false)
const preview = ref(null)
const formError = ref('')
const goalForm = reactive({ id: null, name: '', kind: 'page', match: 'exact', value: '' })
const funnelForm = reactive({ id: null, name: '', steps: [] })

const siteOptions = computed(() => state.sites.map((s) => ({ label: s.name, value: s.id })))
const currentFunnelDef = computed(() => (data.value?.funnels || []).find((f) => f.id === activeFunnel.value))

function newStep(kind = 'page') {
  return { kind, match: 'exact', value: '', label: '' }
}
function stepText(s) {
  return `${s.kind === 'event' ? '事件' : '页面'} ${MATCH_LABELS[s.match]} ${s.value}`
}
function onSite(v) {
  siteId.value = v
  localStorage.setItem('lyb_goals_site', v)
  router.replace({ query: { ...route.query, site: v } })
}

async function load() {
  if (!siteId.value) return
  error.value = ''
  try {
    const d = await api.get(`/api/sites/${siteId.value}/goals`, rangeParams(preset.value))
    data.value = d
    if (!d.funnels.find((f) => f.id === activeFunnel.value)) activeFunnel.value = d.funnels[0]?.id || null
    await loadFunnel()
  } catch (e) {
    error.value = e.message || '加载失败'
  }
}
async function loadFunnel() {
  funnel.value = null
  if (!activeFunnel.value) return
  try {
    funnel.value = await api.get(`/api/sites/${siteId.value}/funnels/${activeFunnel.value}/report`, rangeParams(preset.value))
  } catch (e) {
    error.value = e.message || '漏斗加载失败'
  }
}

function openGoal(g) {
  formError.value = ''
  Object.assign(goalForm, g ? { id: g.id, name: g.name, kind: g.kind, match: g.match, value: g.value } : { id: null, name: '', kind: 'page', match: 'exact', value: '' })
  goalOpen.value = true
}
async function saveGoal() {
  saving.value = true
  formError.value = ''
  try {
    const body = { name: goalForm.name, kind: goalForm.kind, match: goalForm.match, value: goalForm.value }
    if (goalForm.id) await api.put(`/api/sites/${siteId.value}/goals/${goalForm.id}`, body)
    else await api.post(`/api/sites/${siteId.value}/goals`, body)
    goalOpen.value = false
    message.success('目标已保存')
    load()
  } catch (e) {
    formError.value = e.message
  } finally {
    saving.value = false
  }
}
async function removeGoal(g) {
  if (!window.confirm(`删除目标「${g.name}」？历史访问数据不受影响。`)) return
  try {
    await api.del(`/api/sites/${siteId.value}/goals/${g.id}`)
    message.success('已删除')
    load()
  } catch (e) {
    message.error(e.message)
  }
}

function openFunnel(f) {
  formError.value = ''
  preview.value = null
  if (f) {
    funnelForm.id = f.id
    funnelForm.name = f.name
    funnelForm.steps = f.steps.map((s) => ({ ...s }))
  } else {
    funnelForm.id = null
    funnelForm.name = ''
    funnelForm.steps = [newStep(), newStep(), newStep('event')]
  }
  funnelOpen.value = true
}
async function previewFunnel() {
  previewing.value = true
  formError.value = ''
  try {
    preview.value = await api.post(`/api/sites/${siteId.value}/funnels/preview?${new URLSearchParams(rangeParams(preset.value))}`, { steps: funnelForm.steps })
  } catch (e) {
    formError.value = e.message
  } finally {
    previewing.value = false
  }
}
async function saveFunnel() {
  saving.value = true
  formError.value = ''
  try {
    const body = { name: funnelForm.name, steps: funnelForm.steps }
    if (funnelForm.id) await api.put(`/api/sites/${siteId.value}/funnels/${funnelForm.id}`, body)
    else {
      const r = await api.post(`/api/sites/${siteId.value}/funnels`, body)
      activeFunnel.value = r.id
    }
    funnelOpen.value = false
    message.success('漏斗已保存')
    load()
  } catch (e) {
    formError.value = e.message
  } finally {
    saving.value = false
  }
}
async function removeFunnel(f) {
  if (!f || !window.confirm(`删除漏斗「${f.name}」？`)) return
  try {
    await api.del(`/api/sites/${siteId.value}/funnels/${f.id}`)
    message.success('已删除')
    activeFunnel.value = null
    load()
  } catch (e) {
    message.error(e.message)
  }
}

watch([siteId, preset], () => {
  data.value = null
  load()
})
watch(activeFunnel, (v, old) => {
  if (old !== null && v !== old) loadFunnel()
})

onMounted(async () => {
  if (!state.sitesLoaded) await loadSites(true)
  if (!state.sites.find((s) => s.id === siteId.value)) siteId.value = state.sites[0]?.id || ''
  load()
})
</script>
