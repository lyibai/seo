<template>
  <div>
    <div class="page-head">
      <div>
        <div class="page-title">告警与报告</div>
        <div class="page-sub">流量异常、站点断流、前端报错激增、页面变慢时自动通知；按日 / 周 / 月自动发送流量报告。后台每 5 分钟检查一次。</div>
      </div>
    </div>

    <div v-if="error" class="card" style="padding: 14px 16px; color: var(--up); margin-bottom: 14px">{{ error }}</div>

    <!-- channels -->
    <DataCard title="通知渠道" subtitle="支持企业微信 / 钉钉 / 飞书 / Slack 机器人、通用 Webhook 和邮件。地址和密钥保存后只显示部分内容。" flush>
      <template #actions>
        <MButton size="small" type="primary" label="添加渠道" @click="openChannel()" />
      </template>
      <div class="table-wrap">
        <table v-if="cfg && cfg.channels.length" class="data table-cards">
          <thead><tr><th>名称</th><th>类型</th><th>目标</th><th class="num">操作</th></tr></thead>
          <tbody>
            <tr v-for="c in cfg.channels" :key="c.id">
              <td class="cell-main" data-label="名称"><b>{{ c.name }}</b> <span v-if="!c.enabled" class="tag">已停用</span></td>
              <td data-label="类型">{{ c.type_label }}</td>
              <td class="text-sm muted mono" data-label="目标">{{ c.type === 'email' ? c.to.join(', ') : c.url }}<span v-if="c.has_secret"> · 已设签名密钥</span></td>
              <td class="num" data-label="操作">
                <div class="row-actions">
                  <MButton size="small" label="发测试" :loading="testing === c.id" @click="testChannel(c)" />
                  <button class="icon-btn" title="编辑" @click="openChannel(c)"><Icon name="edit" :size="15" /></button>
                  <button class="icon-btn" title="删除" @click="removeChannel(c)"><Icon name="trash" :size="15" /></button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
        <div v-else-if="cfg" class="empty-block">
          <Icon name="send" :size="26" />
          <div class="empty-title">还没有通知渠道</div>
          <div class="empty-desc">先添加一个机器人或邮箱，告警和报告才能发出去。</div>
        </div>
      </div>
      <details v-if="cfg" class="smtp-box" :open="needsSmtp && !cfg.smtp.host">
        <summary>邮件发信设置（SMTP）{{ cfg.smtp.host ? `· ${cfg.smtp.host}` : '· 未配置' }}</summary>
        <div class="form-grid" style="padding-top: 12px">
          <div class="form-row">
            <MInput v-model="smtp.host" label="SMTP 服务器" placeholder="smtp.exmail.qq.com" />
            <MInput v-model="smtp.port" label="端口" inputmode="numeric" placeholder="465" />
          </div>
          <div class="form-row">
            <MSelect v-model="smtp.security" label="加密方式" :options="SECURITY_OPTIONS" />
            <MInput v-model="smtp.from" label="发件人" placeholder="Lyb Analytics <noreply@example.com>" />
          </div>
          <div class="form-row">
            <MInput v-model="smtp.user" label="用户名" autocomplete="off" />
            <MInput v-model="smtp.password" label="密码 / 授权码" type="password" autocomplete="new-password" :placeholder="cfg.smtp.has_password ? '已保存，留空不修改' : ''" />
          </div>
          <div><MButton type="primary" size="small" :loading="savingSmtp" label="保存发信设置" @click="saveSmtp" /></div>
        </div>
      </details>
    </DataCard>

    <!-- alert rules -->
    <div class="section">
      <DataCard title="告警规则" subtitle="同一规则对同一站点在冷却时间内只通知一次；指标恢复正常时会再发一条「已恢复」" flush>
        <template #actions>
          <MButton size="small" type="primary" label="新建规则" @click="openAlert()" />
        </template>
        <div class="table-wrap">
          <table v-if="cfg && cfg.alerts.length" class="data table-cards">
            <thead><tr><th>规则</th><th>条件</th><th>通知到</th><th>状态</th><th class="num">操作</th></tr></thead>
            <tbody>
              <tr v-for="a in cfg.alerts" :key="a.id">
                <td class="cell-main" data-label="规则">
                  <b>{{ a.name }}</b>
                  <div class="text-sm muted">{{ a.site_id ? siteName(a.site_id) : '全部站点' }}</div>
                </td>
                <td class="text-sm" data-label="条件">{{ conditionText(a) }}</td>
                <td class="text-sm" data-label="通知到">{{ a.channels.map(channelName).join('、') || '—（只记录）' }}</td>
                <td data-label="状态">
                  <div class="flex gap-8"><MSwitch :model-value="a.enabled" @update:model-value="(v) => toggleAlert(a, v)" /></div>
                  <div v-if="activeSites(a).length" class="text-sm" style="color: var(--up)">告警中：{{ activeSites(a).map(siteName).join('、') }}</div>
                  <div v-else-if="a.last_fired" class="text-sm muted">上次 {{ relativeTime(a.last_fired) }}</div>
                </td>
                <td class="num" data-label="操作">
                  <div class="row-actions">
                    <MButton size="small" label="立即检查" :loading="checking === a.id" @click="checkAlert(a)" />
                    <button class="icon-btn" title="编辑" @click="openAlert(a)"><Icon name="edit" :size="15" /></button>
                    <button class="icon-btn" title="删除" @click="removeAlert(a)"><Icon name="trash" :size="15" /></button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
          <div v-else-if="cfg" class="empty-block">
            <Icon name="bell" :size="26" />
            <div class="empty-title">还没有告警规则</div>
            <div class="empty-desc">建议至少建一条「长时间无数据」，追踪代码被误删或网站宕机时能第一时间知道。</div>
          </div>
        </div>
      </DataCard>
    </div>

    <!-- reports -->
    <div class="grid grid-12 section">
      <div class="col-6">
        <DataCard title="定期报告" subtitle="统计上一个完整的日 / 周 / 月，与再上一期对比">
          <div v-if="cfg" class="form-grid">
            <div class="flex gap-8"><MSwitch v-model="report.enabled" /> <span>自动发送</span></div>
            <div class="form-row">
              <MSelect v-model="report.period" label="周期" :options="PERIOD_OPTIONS" />
              <MSelect v-model="report.site" label="范围" :options="reportSiteOptions" />
            </div>
            <div class="form-row">
              <MSelect v-if="report.period === 'weekly'" v-model="report.weekday" label="每周几发送" :options="WEEKDAY_OPTIONS" />
              <MSelect v-model="report.hour" label="发送时间" :options="HOUR_OPTIONS" />
            </div>
            <MInput v-model="report.tz" label="时区" placeholder="Asia/Shanghai" help-text="决定「昨天 / 上周」按哪个时区划分" />
            <div>
              <div class="text-sm muted" style="margin-bottom: 6px">发送到</div>
              <div class="check-list">
                <label v-for="c in cfg.channels" :key="c.id"><input v-model="report.channels" type="checkbox" :value="c.id" /> {{ c.name }}</label>
                <span v-if="!cfg.channels.length" class="text-sm muted">请先在上方添加通知渠道</span>
              </div>
            </div>
            <div class="flex gap-8"><MSwitch v-model="report.ai_summary" /> <span>附加 AI 解读</span></div>
            <div v-if="report.ai_summary" class="text-sm muted">AI 解读会把报告数据发送给你在「设置 → AI 助手」配置的模型服务商；AI 未启用时自动跳过。</div>
            <div class="flex gap-8 wrap">
              <MButton type="primary" :loading="savingReport" label="保存" @click="saveReport" />
              <MButton :loading="generating === 'preview'" label="生成预览" @click="generate(false)" />
              <MButton :loading="generating === 'send'" label="立即发送一次" :disabled="!report.channels.length" @click="generate(true)" />
            </div>
          </div>
        </DataCard>
      </div>
      <div class="col-6">
        <DataCard title="报告记录" subtitle="最近生成的报告" flush>
          <div class="table-wrap">
            <table v-if="reports.length" class="data">
              <tbody>
                <tr v-for="r in reports" :key="r.id" class="clickable-row" @click="viewReport(r.id)">
                  <td>
                    <div>{{ r.title }}</div>
                    <div class="text-sm muted">{{ fmtDateTime(r.ts) }} · {{ deliveryText(r.delivery) }}</div>
                  </td>
                </tr>
              </tbody>
            </table>
            <div v-else class="empty-block"><div class="empty-desc">还没有生成过报告</div></div>
          </div>
        </DataCard>
      </div>
    </div>

    <!-- history -->
    <div class="section">
      <DataCard title="告警记录" subtitle="最近 100 条" flush>
        <div class="table-wrap">
          <table v-if="history.length" class="data table-cards">
            <thead><tr><th>时间</th><th>内容</th><th>投递</th></tr></thead>
            <tbody>
              <tr v-for="h in history" :key="h.id">
                <td class="text-sm" data-label="时间">{{ fmtDateTime(h.ts) }}</td>
                <td class="cell-main" data-label="内容">
                  <b :style="{ color: h.title.startsWith('已恢复') ? 'var(--down)' : 'var(--up)' }">{{ h.title }}</b>
                  <div class="text-sm muted pre-line">{{ h.detail }}</div>
                </td>
                <td class="text-sm" data-label="投递">{{ deliveryText(h.delivery) }}</td>
              </tr>
            </tbody>
          </table>
          <div v-else class="empty-block"><div class="empty-desc">暂无告警</div></div>
        </div>
      </DataCard>
    </div>

    <!-- channel dialog -->
    <MDialog v-model="channelOpen" :title="chForm.id ? '编辑通知渠道' : '添加通知渠道'" :width="540">
      <div class="form-grid">
        <div class="form-row">
          <MSelect v-model="chForm.type" label="类型" :options="channelTypeOptions" :disabled="!!chForm.id" />
          <MInput v-model="chForm.name" label="名称" placeholder="例如：运维群" />
        </div>
        <template v-if="chForm.type === 'email'">
          <MInput v-model="chForm.to" label="收件人" placeholder="a@example.com, b@example.com" help-text="多个邮箱用逗号分隔；还需要在下方「邮件发信设置」里配置 SMTP" />
        </template>
        <template v-else>
          <MInput v-model="chForm.url" label="Webhook 地址" :placeholder="chForm.id ? '已保存，留空不修改' : 'https://…'" :help-text="URL_HELP[chForm.type]" />
          <MInput
            v-if="chForm.type === 'dingtalk' || chForm.type === 'feishu'"
            v-model="chForm.secret"
            label="加签密钥（可选）"
            type="password"
            autocomplete="new-password"
            :placeholder="chForm.has_secret ? '已保存，留空不修改' : '机器人安全设置里的「加签」密钥'"
          />
        </template>
        <div class="flex gap-8"><MSwitch v-model="chForm.enabled" /> <span>启用</span></div>
        <div v-if="formError" class="login-error" style="margin: 0">{{ formError }}</div>
      </div>
      <template #footer>
        <div class="flex gap-8" style="justify-content: flex-end; width: 100%">
          <MButton label="取消" @click="channelOpen = false" />
          <MButton type="primary" :loading="saving" label="保存" @click="saveChannel" />
        </div>
      </template>
    </MDialog>

    <!-- alert dialog -->
    <MDialog v-model="alertOpen" :title="alForm.id ? '编辑告警规则' : '新建告警规则'" :width="560">
      <div class="form-grid">
        <div class="form-row">
          <MSelect v-model="alForm.kind" label="告警类型" :options="alertKindOptions" />
          <MSelect v-model="alForm.site_id" label="站点" :options="reportSiteOptions" />
        </div>
        <div class="text-sm muted">{{ KIND_HELP[alForm.kind] }}</div>
        <MInput v-model="alForm.name" label="规则名称（可选）" :placeholder="cfg ? cfg.alert_kinds[alForm.kind] : ''" />
        <div class="form-row">
          <MInput v-if="alForm.kind !== 'no_data'" v-model="alForm.threshold" :label="THRESHOLD_LABEL[alForm.kind]" inputmode="decimal" />
          <MInput v-model="alForm.window_h" label="统计窗口（小时）" inputmode="numeric" help-text="1–168" />
        </div>
        <div class="form-row">
          <MInput v-if="alForm.kind !== 'error_spike'" v-model="alForm.min_base" :label="MINBASE_LABEL[alForm.kind]" inputmode="numeric" :help-text="MINBASE_HELP[alForm.kind]" />
          <MInput v-model="alForm.cooldown_h" label="冷却时间（小时）" inputmode="numeric" help-text="告警持续时最多每隔多久再提醒一次" />
        </div>
        <div>
          <div class="text-sm muted" style="margin-bottom: 6px">通知到</div>
          <div class="check-list">
            <label v-for="c in (cfg ? cfg.channels : [])" :key="c.id"><input v-model="alForm.channels" type="checkbox" :value="c.id" /> {{ c.name }}</label>
            <span v-if="cfg && !cfg.channels.length" class="text-sm muted">还没有通知渠道，告警只会记录在下方「告警记录」</span>
          </div>
        </div>
        <div class="flex gap-8"><MSwitch v-model="alForm.enabled" /> <span>启用</span></div>
        <div v-if="formError" class="login-error" style="margin: 0">{{ formError }}</div>
      </div>
      <template #footer>
        <div class="flex gap-8" style="justify-content: flex-end; width: 100%">
          <MButton label="取消" @click="alertOpen = false" />
          <MButton type="primary" :loading="saving" label="保存" @click="saveAlert" />
        </div>
      </template>
    </MDialog>

    <!-- check result / report viewer -->
    <MDialog v-model="viewOpen" :title="viewTitle" :width="720">
      <div v-if="checkResults" class="check-results">
        <div v-for="r in checkResults" :key="r.site_id" class="check-row">
          <span class="vital-badge" :class="r.firing ? 'b-poor' : 'b-good'">{{ r.firing ? '会触发' : '正常' }}</span>
          <div class="pre-line text-sm">{{ r.detail || r.title }}</div>
        </div>
        <div v-if="!checkResults.length" class="muted">没有适用的站点（站点可能已停用或归档）。</div>
        <div class="text-sm muted" style="margin-top: 10px">「立即检查」只计算当前结果，不会发送通知。</div>
      </div>
      <div v-else-if="viewReportData">
        <div class="md" v-html="renderMarkdown(viewReportData.content + (viewReportData.ai_summary ? '\n\n**AI 解读**\n' + viewReportData.ai_summary : ''))"></div>
        <div v-if="viewReportData.delivery && viewReportData.delivery.length" class="text-sm muted" style="margin-top: 10px">投递：{{ deliveryText(viewReportData.delivery) }}</div>
      </div>
    </MDialog>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { MSelect } from 'morya-ui/select'
import { MButton } from 'morya-ui/button'
import { MDialog } from 'morya-ui/dialog'
import { MInput } from 'morya-ui/input'
import { MSwitch } from 'morya-ui/switch'
import { message } from 'morya-ui/message'
import DataCard from '../components/DataCard.vue'
import Icon from '../components/Icon.vue'
import { api } from '../api'
import { loadSites, state } from '../store'
import { fmtDateTime, relativeTime, renderMarkdown } from '../utils'

const SECURITY_OPTIONS = [{ label: 'SSL（常用 465）', value: 'ssl' }, { label: 'STARTTLS（常用 587）', value: 'starttls' }, { label: '不加密', value: 'none' }]
const PERIOD_OPTIONS = [{ label: '日报（昨天）', value: 'daily' }, { label: '周报（上周一至周日）', value: 'weekly' }, { label: '月报（上个月）', value: 'monthly' }]
const WEEKDAY_OPTIONS = ['一', '二', '三', '四', '五', '六', '日'].map((d, i) => ({ label: '周' + d, value: i + 1 }))
const HOUR_OPTIONS = Array.from({ length: 24 }, (_, h) => ({ label: `${String(h).padStart(2, '0')}:00 之后`, value: h }))
const URL_HELP = {
  wecom: '群聊 → 添加群机器人 → 复制 Webhook 地址（qyapi.weixin.qq.com）',
  dingtalk: '群设置 → 机器人 → 自定义机器人；安全设置建议选「加签」并填写下方密钥',
  feishu: '群设置 → 群机器人 → 自定义机器人；如开启签名校验请填写密钥',
  slack: 'Slack App 的 Incoming Webhook 地址',
  webhook: '会以 JSON POST {title, text, markdown, source} 到该地址，必须是 https',
}
const KIND_HELP = {
  traffic_drop: '最近 N 小时的浏览量，与过去 4 周同一时段的平均值相比，下降超过阈值百分比时告警（适合发现故障、被墙、追踪代码丢失）。',
  traffic_spike: '最近 N 小时的浏览量比过去 4 周同时段平均值高出阈值百分比时告警（适合发现爆文、刷量或攻击）。',
  no_data: '最近 N 小时一次访问都没有收到，而之前 7 天有数据时告警。',
  error_spike: '最近 N 小时前端 JS / 资源 / 服务端错误次数达到阈值时告警。',
  slow_lcp: '最近 N 小时页面 LCP（最大内容绘制）75 分位超过阈值毫秒时告警。',
}
const THRESHOLD_LABEL = { traffic_drop: '下降超过（%）', traffic_spike: '上升超过（%）', error_spike: '错误次数达到', slow_lcp: 'LCP 超过（毫秒）' }
const MINBASE_LABEL = { traffic_drop: '最低基线浏览量', traffic_spike: '最低当前浏览量', no_data: '之前 7 天至少有多少浏览', slow_lcp: '最少样本数' }
const MINBASE_HELP = {
  traffic_drop: '平时访问太少的站点波动大，基线低于此值不告警',
  traffic_spike: '当前浏览量低于此值不告警',
  no_data: '避免新站点或很少访问的站点误报',
  slow_lcp: '样本太少时不判断',
}
const DEFAULTS = {
  traffic_drop: { threshold: 50, window_h: 3, min_base: 30, cooldown_h: 6 },
  traffic_spike: { threshold: 200, window_h: 1, min_base: 100, cooldown_h: 6 },
  no_data: { threshold: 1, window_h: 6, min_base: 20, cooldown_h: 12 },
  error_spike: { threshold: 50, window_h: 1, min_base: 0, cooldown_h: 6 },
  slow_lcp: { threshold: 4000, window_h: 6, min_base: 20, cooldown_h: 24 },
}

const cfg = ref(null)
const error = ref('')
const history = ref([])
const reports = ref([])
const smtp = reactive({ host: '', port: '465', security: 'ssl', user: '', password: '', from: '' })
const report = reactive({ enabled: false, period: 'weekly', weekday: 1, hour: 9, tz: 'Asia/Shanghai', site: '', channels: [], ai_summary: false })
const chForm = reactive({ id: null, type: 'wecom', name: '', url: '', secret: '', to: '', enabled: true, has_secret: false })
const alForm = reactive({ id: null, kind: 'traffic_drop', site_id: '', name: '', threshold: 50, window_h: 3, min_base: 30, cooldown_h: 6, channels: [], enabled: true })
const channelOpen = ref(false)
const alertOpen = ref(false)
const viewOpen = ref(false)
const viewTitle = ref('')
const checkResults = ref(null)
const viewReportData = ref(null)
const formError = ref('')
const saving = ref(false)
const savingSmtp = ref(false)
const savingReport = ref(false)
const testing = ref('')
const checking = ref(0)
const generating = ref('')

const channelTypeOptions = computed(() => Object.entries(cfg.value?.channel_types || {}).map(([value, label]) => ({ value, label })))
const alertKindOptions = computed(() => Object.entries(cfg.value?.alert_kinds || {}).map(([value, label]) => ({ value, label })))
const reportSiteOptions = computed(() => [{ label: '全部站点', value: '' }, ...state.sites.map((s) => ({ label: s.name, value: s.id }))])
const needsSmtp = computed(() => (cfg.value?.channels || []).some((c) => c.type === 'email'))

function siteName(id) {
  return state.sites.find((s) => s.id === id)?.name || id
}
function channelName(id) {
  return cfg.value?.channels.find((c) => c.id === id)?.name || '（已删除）'
}
function activeSites(a) {
  return Object.entries(a.state || {}).filter(([, v]) => v && v.active).map(([k]) => k)
}
function conditionText(a) {
  const w = `最近 ${a.window_h} 小时`
  if (a.kind === 'traffic_drop') return `${w}浏览量比过去 4 周同时段下降 > ${a.threshold}%`
  if (a.kind === 'traffic_spike') return `${w}浏览量比过去 4 周同时段上升 > ${a.threshold}%`
  if (a.kind === 'no_data') return `${w}没有任何访问`
  if (a.kind === 'error_spike') return `${w}错误 ≥ ${a.threshold} 次`
  if (a.kind === 'slow_lcp') return `${w} LCP p75 > ${(a.threshold / 1000).toFixed(1)} 秒`
  return a.kind
}
function deliveryText(list) {
  if (!list || !list.length) return '未发送'
  return list.map((d) => `${d.name || d.id} ${d.ok ? '成功' : '失败' + (d.error ? '（' + d.error + '）' : '')}`).join('；')
}

async function load() {
  try {
    const [c, h, r] = await Promise.all([api.get('/api/notify'), api.get('/api/alerts/history'), api.get('/api/reports')])
    cfg.value = c
    history.value = h.events
    reports.value = r.reports
    Object.assign(smtp, { host: c.smtp.host, port: String(c.smtp.port || 465), security: c.smtp.security || 'ssl', user: c.smtp.user, from: c.smtp.from, password: '' })
    Object.assign(report, { ...c.report, channels: [...(c.report.channels || [])] })
  } catch (e) {
    error.value = e.message || '加载失败'
  }
}

function openChannel(c) {
  formError.value = ''
  if (c) Object.assign(chForm, { id: c.id, type: c.type, name: c.name, url: '', secret: '', to: (c.to || []).join(', '), enabled: c.enabled, has_secret: c.has_secret })
  else Object.assign(chForm, { id: null, type: 'wecom', name: '', url: '', secret: '', to: '', enabled: true, has_secret: false })
  channelOpen.value = true
}
async function saveChannel() {
  saving.value = true
  formError.value = ''
  try {
    const body = { type: chForm.type, name: chForm.name, url: chForm.url, secret: chForm.secret, to: chForm.to, enabled: chForm.enabled }
    if (chForm.id) await api.put(`/api/notify/channels/${chForm.id}`, body)
    else await api.post('/api/notify/channels', body)
    channelOpen.value = false
    message.success('已保存，可以点「发测试」确认能收到')
    load()
  } catch (e) {
    formError.value = e.message
  } finally {
    saving.value = false
  }
}
async function removeChannel(c) {
  if (!window.confirm(`删除通知渠道「${c.name}」？使用它的告警规则和报告将不再发送到这里。`)) return
  try {
    await api.del(`/api/notify/channels/${c.id}`)
    load()
  } catch (e) {
    message.error(e.message)
  }
}
async function testChannel(c) {
  testing.value = c.id
  try {
    await api.post(`/api/notify/channels/${c.id}/test`)
    message.success('测试消息已发送')
  } catch (e) {
    message.error(e.message)
  } finally {
    testing.value = ''
  }
}
async function saveSmtp() {
  savingSmtp.value = true
  try {
    await api.put('/api/notify/smtp', { ...smtp, port: Number(smtp.port) || 465 })
    message.success('发信设置已保存')
    load()
  } catch (e) {
    message.error(e.message)
  } finally {
    savingSmtp.value = false
  }
}

function openAlert(a) {
  formError.value = ''
  if (a) Object.assign(alForm, { id: a.id, kind: a.kind, site_id: a.site_id, name: a.name, threshold: a.threshold, window_h: a.window_h, min_base: a.min_base, cooldown_h: a.cooldown_h, channels: [...a.channels], enabled: a.enabled })
  else Object.assign(alForm, { id: null, kind: 'traffic_drop', site_id: '', name: '', ...DEFAULTS.traffic_drop, channels: (cfg.value?.channels || []).map((c) => c.id).slice(0, 1), enabled: true })
  alertOpen.value = true
}
let lastKind = 'traffic_drop'
function applyKindDefaults() {
  if (alForm.id || alForm.kind === lastKind) return
  lastKind = alForm.kind
  Object.assign(alForm, DEFAULTS[alForm.kind])
}
async function saveAlert() {
  saving.value = true
  formError.value = ''
  try {
    const body = { ...alForm, threshold: Number(alForm.threshold), window_h: Number(alForm.window_h), min_base: Number(alForm.min_base), cooldown_h: Number(alForm.cooldown_h) }
    if (alForm.id) await api.put(`/api/alerts/${alForm.id}`, body)
    else await api.post('/api/alerts', body)
    alertOpen.value = false
    message.success('告警规则已保存')
    load()
  } catch (e) {
    formError.value = e.message
  } finally {
    saving.value = false
  }
}
async function toggleAlert(a, v) {
  try {
    await api.put(`/api/alerts/${a.id}`, { ...a, enabled: v })
    a.enabled = v
  } catch (e) {
    message.error(e.message)
  }
}
async function removeAlert(a) {
  if (!window.confirm(`删除告警规则「${a.name}」？`)) return
  try {
    await api.del(`/api/alerts/${a.id}`)
    load()
  } catch (e) {
    message.error(e.message)
  }
}
async function checkAlert(a) {
  checking.value = a.id
  try {
    const d = await api.post(`/api/alerts/${a.id}/check`)
    viewReportData.value = null
    checkResults.value = d.results
    viewTitle.value = `检查结果：${a.name}`
    viewOpen.value = true
  } catch (e) {
    message.error(e.message)
  } finally {
    checking.value = 0
  }
}

async function saveReport() {
  savingReport.value = true
  try {
    await api.put('/api/reports/config', { ...report })
    message.success(report.enabled ? '已保存，到时间会自动发送' : '已保存')
    load()
  } catch (e) {
    message.error(e.message)
  } finally {
    savingReport.value = false
  }
}
async function generate(send) {
  generating.value = send ? 'send' : 'preview'
  try {
    const d = await api.post('/api/reports/generate', { period: report.period, site: report.site, send, ai_summary: report.ai_summary })
    checkResults.value = null
    viewReportData.value = d
    viewTitle.value = d.title
    viewOpen.value = true
    if (send) message.success('已发送：' + deliveryText(d.delivery))
    load()
  } catch (e) {
    message.error(e.message)
  } finally {
    generating.value = ''
  }
}
async function viewReport(id) {
  try {
    const d = await api.get(`/api/reports/${id}`)
    checkResults.value = null
    viewReportData.value = d
    viewTitle.value = d.title
    viewOpen.value = true
  } catch (e) {
    message.error(e.message)
  }
}

watch(() => alForm.kind, applyKindDefaults)

onMounted(async () => {
  if (!state.sitesLoaded) await loadSites(true)
  load()
})
</script>
