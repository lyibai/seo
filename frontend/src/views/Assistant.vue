<template>
  <div>
    <div class="page-head">
      <div>
        <div class="page-title">AI 助手</div>
        <div class="page-sub">
          {{ mode === 'agent'
            ? 'Agent 模式：自动调用统计工具，修改类操作会先生成确认卡，由你确认后执行'
            : '对话模式：只聊天不调用工具，适合解释指标口径、梳理分析思路' }}
        </div>
      </div>
      <div class="head-actions">
        <div class="seg mode-seg">
          <button :class="{ on: mode === 'chat' }" @click="mode = 'chat'">对话</button>
          <button :class="{ on: mode === 'agent' }" @click="mode = 'agent'">Agent</button>
        </div>
        <div style="min-width: 190px">
          <MSelect v-model="site" :options="siteOptions" @update:model-value="onSiteChange" />
        </div>
        <MButton v-if="messages.length" label="清空对话" @click="resetChat" />
      </div>
    </div>

    <div v-if="config && (!config.enabled || !config.has_key)" class="card" style="padding: 18px 20px; margin-bottom: 16px">
      <div class="flex gap-12 wrap">
        <div style="flex: 1; min-width: 220px">
          <div class="card-title">AI 助手尚未就绪</div>
          <div class="card-sub">
            {{ !config.enabled ? 'AI 助手当前未启用。' : '尚未填写模型 API Key。' }}
            请前往「设置 → AI 助手」选择模型服务商并填写接口地址、模型与 API Key。
          </div>
        </div>
        <MButton type="primary" label="前往设置" @click="router.push('/settings')" />
      </div>
    </div>

    <div class="card chat-card">
      <div ref="bodyEl" class="chat-body" @dragover.prevent="dragging = true" @dragleave.prevent="dragging = false" @drop.prevent="onDrop">
        <div v-if="!messages.length" class="chat-empty">
          <span class="mark"><Icon name="sparkle" :size="22" /></span>
          <h3>想了解什么？</h3>
          <div class="text-sm">
            {{ mode === 'agent'
              ? '我会查询真实统计数据后回答，也可以帮你创建新站点或修改站点设置（修改前会先请你确认）。'
              : '当前是对话模式，不调用任何工具。切换到 Agent 可以查询真实数据或执行站点管理操作。' }}
          </div>
          <div class="chat-suggest">
            <button v-for="q in suggestions" :key="q" class="suggest-chip" @click="send(q)">{{ q }}</button>
          </div>
        </div>

        <template v-for="(m, idx) in messages" :key="idx">
          <div class="msg" :class="m.role">
            <div class="msg-avatar">{{ m.role === 'user' ? '我' : 'AI' }}</div>
            <div class="msg-content">
              <div v-if="m.role === 'assistant' && m.calls && m.calls.length" class="msg-calls">
                <span v-for="(c, ci) in m.calls" :key="ci" class="tag"
                      :class="c.status === 'ok' ? 'blue' : c.status === 'pending' ? 'amber' : 'red'">
                  {{ toolLabel(c.tool) }}{{ c.status === 'pending' ? ' · 待确认' : '' }}
                </span>
              </div>
              <div class="msg-bubble" v-if="m.role === 'assistant'" v-html="renderMarkdown(m.content)"></div>
              <div class="msg-bubble" v-else>
                <div v-if="m.attachments && m.attachments.length" class="msg-attachments">
                  <span v-for="(f, fi) in m.attachments" :key="fi" class="attach-chip static">
                    <Icon name="file" :size="13" /> {{ f.name }}
                    <span class="muted">{{ f.chars }} 字</span>
                  </span>
                </div>
                <div v-if="m.content" style="white-space: pre-wrap">{{ m.content }}</div>
              </div>

              <!-- pending agent action card -->
              <div v-if="m.role === 'assistant' && m.pending" class="action-card">
                <div class="action-head">
                  <Icon name="shield" :size="15" />
                  <span>待确认操作（{{ m.pending.actions.length }} 项）</span>
                </div>
                <div class="action-list">
                  <div v-for="(a, ai) in m.pending.actions" :key="ai" class="action-item">
                    <b>{{ a.label }}</b>
                    <span>{{ a.summary }}</span>
                  </div>
                </div>

                <template v-if="m.pending.status === 'pending'">
                  <div v-if="m.pending.error" class="login-error" style="margin: 0">{{ m.pending.error }}</div>
                  <div v-if="needsStepUp(m)" class="action-stepup">
                    <div v-if="m.pending.options.totp" class="action-code-row">
                      <MInput v-model="m.pending.code" label="身份验证" placeholder="输入 6 位动态码或恢复码" autocomplete="one-time-code" fluid />
                    </div>
                    <div class="text-sm muted" v-if="m.pending.options.totp && m.pending.options.passkey">
                      可使用动态验证码或通行密钥任一种方式确认。
                    </div>
                  </div>
                  <div class="flex gap-8 wrap">
                    <MButton
                      type="primary"
                      size="small"
                      :loading="m.pending.busy"
                      :label="confirmLabel(m)"
                      @click="confirmPending(m)"
                    />
                    <MButton
                      v-if="m.pending.options.passkey && passkeyAvailable"
                      size="small"
                      :loading="m.pending.busy"
                      label="使用通行密钥确认"
                      @click="confirmPendingWithPasskey(m)"
                    />
                    <MButton size="small" :disabled="m.pending.busy" label="取消" @click="cancelPending(m)" />
                  </div>
                  <div v-if="!needsStepUp(m)" class="text-sm muted">当前账号未开启两步验证或通行密钥，确认后将直接执行。</div>
                </template>
                <template v-else-if="m.pending.status === 'done'">
                  <div v-for="(r, ri) in m.pending.results" :key="ri" class="action-result" :class="r.ok ? 'ok' : 'fail'">
                    {{ r.ok ? '✓' : '✗' }} {{ r.label }}{{ r.ok ? '：已执行' : '：' + r.error }}
                  </div>
                </template>
                <div v-else class="text-sm muted">已取消，不会执行任何修改。</div>
              </div>
            </div>
          </div>
        </template>

        <div v-if="loading" class="msg assistant">
          <div class="msg-avatar">AI</div>
          <div class="msg-content">
            <div class="msg-bubble">
              <span class="typing"><i></i><i></i><i></i></span>
              <span class="text-sm muted" style="margin-left: 6px">
                {{ mode === 'agent' ? '正在思考并调用工具…' : '正在思考…' }}
              </span>
            </div>
          </div>
        </div>
      </div>

      <div class="chat-input-wrap" :class="{ dragging }">
        <div v-if="files.length" class="attach-row">
          <span v-for="(f, i) in files" :key="i" class="attach-chip">
            <Icon name="file" :size="13" />
            {{ f.name }}
            <span class="muted">{{ f.chars }} 字</span>
            <button type="button" class="chip-x" aria-label="移除附件" @click="files.splice(i, 1)">
              <Icon name="x" :size="11" />
            </button>
          </span>
        </div>
        <div v-if="uploadError" class="login-error" style="margin: 0">{{ uploadError }}</div>
        <div v-if="error" class="login-error" style="margin: 0">{{ error }}</div>
        <div class="chat-input-row">
          <input ref="fileInput" type="file" class="hidden-file" :accept="acceptTypes" @change="onPickFile" />
          <button
            type="button"
            class="attach-btn"
            :disabled="loading || uploading || !uploadAllowed"
            :title="uploadAllowed ? '上传文件（txt / csv / json / xlsx / docx / pdf 等）' : '文件上传已在设置中关闭'"
            @click="fileInput && fileInput.click()"
          >
            <Icon name="paperclip" :size="17" />
            <span v-if="uploading" class="text-sm">解析中…</span>
          </button>
          <textarea
            ref="inputEl"
            v-model="draft"
            class="chat-input"
            rows="1"
            :placeholder="placeholder"
            :disabled="loading"
            @keydown.enter.exact.prevent="send()"
            @input="autoGrow"
          ></textarea>
          <MButton type="primary" :loading="loading" :disabled="(!draft.trim() && !files.length) || loading" label="发送" @click="send()" />
        </div>
        <div class="text-sm muted">
          Enter 发送，Shift + Enter 换行；支持拖拽文件上传。
          {{ mode === 'agent' ? 'Agent 可查询数据并提议站点操作，修改类操作必须经你确认后才会执行。' : '对话模式不会调用任何工具。' }}
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { MButton } from 'morya-ui/button'
import { MInput } from 'morya-ui/input'
import { MSelect } from 'morya-ui/select'
import { message } from 'morya-ui/message'
import Icon from '../components/Icon.vue'
import { api } from '../api'
import { loadSites, state } from '../store'
import { renderMarkdown } from '../utils'
import { confirmWithPasskey, passkeySupported } from '../webauthn'

const router = useRouter()
const site = ref('all')
const mode = ref('agent')
const draft = ref('')
const loading = ref(false)
const error = ref('')
const config = ref(null)
const messages = ref([])
const bodyEl = ref(null)
const inputEl = ref(null)
const fileInput = ref(null)
const files = ref([])
const uploading = ref(false)
const uploadError = ref('')
const dragging = ref(false)
const passkeyAvailable = passkeySupported()

const ACCEPT_EXTS = ['.txt', '.md', '.markdown', '.csv', '.tsv', '.json', '.log', '.xml', '.yaml', '.yml',
  '.html', '.htm', '.js', '.css', '.py', '.sql', '.ini', '.conf', '.toml', '.xlsx', '.docx', '.pdf']
const acceptTypes = ACCEPT_EXTS.join(',')

const uploadAllowed = computed(() => !!config.value && config.value.allow_upload !== false)
const maxUploadMb = computed(() => (config.value && config.value.max_upload_mb) || 5)

const TOOL_LABELS = {
  list_sites: '站点列表', get_overview: '流量总览', get_trend: '趋势',
  get_top_pages: '热门页面', get_breakdown: '维度分布', get_hourly: '24 小时分布',
  get_top_ips: 'Top IP', get_events: '事件', search_visits: '访问明细', compare_sites: '跨站对比',
  create_site: '创建站点', update_site: '修改站点设置', clear_site_data: '清空站点数据',
}
function toolLabel(name) {
  return TOOL_LABELS[name] || name
}

const siteOptions = computed(() => [
  { label: '全部站点', value: 'all' },
  ...state.sites.map((s) => ({ label: s.name, value: s.id })),
])

const suggestions = computed(() => {
  const base = [
    '总结最近 7 天的整体流量情况，并指出变化最大的指标',
    '哪个站点最近 7 天增长最快？哪些站点需要关注？',
    '最近 7 天主要的流量来源渠道和地区分布是什么？',
    '分析热门页面与访问时段，给出内容和发布时间的优化建议',
  ]
  if (mode.value === 'agent') {
    base.push('帮我把所有还没有统计脚本流量的站点设置为统计脚本流量')
  }
  if (site.value !== 'all') {
    base.unshift('分析这个站点最近 7 天的流量表现，并给出 3 条可执行的优化建议')
  }
  return base.slice(0, 4)
})

const placeholder = computed(() => {
  if (mode.value === 'chat') return '例如：解释一下跳出率和会话平均停留时长的区别'
  return site.value === 'all'
    ? '例如：最近 7 天哪个站点流量最高？也可以上传 CSV/Excel 让 AI 分析'
    : '例如：这个站点本周热门页面是什么？帮我新建一个站点 example.com'
})

function onSiteChange() {
  // keep the conversation; the selected site is passed as context for new questions
}

function scrollToBottom() {
  nextTick(() => {
    if (bodyEl.value) bodyEl.value.scrollTop = bodyEl.value.scrollHeight
  })
}

function autoGrow() {
  const el = inputEl.value
  if (!el) return
  el.style.height = 'auto'
  el.style.height = Math.min(140, el.scrollHeight) + 'px'
}

function resetChat() {
  messages.value = []
  error.value = ''
  files.value = []
  saveHistory()
}

function saveHistory() {
  try {
    sessionStorage.setItem('lyb_ai_chat', JSON.stringify({
      site: site.value, mode: mode.value, messages: messages.value.slice(-20),
    }))
  } catch (e) {
    // ignore
  }
}

function restoreHistory() {
  try {
    const raw = sessionStorage.getItem('lyb_ai_chat')
    if (!raw) return
    const d = JSON.parse(raw)
    if (Array.isArray(d.messages)) messages.value = d.messages
    if (d.site) site.value = d.site
    if (d.mode === 'chat' || d.mode === 'agent') mode.value = d.mode
  } catch (e) {
    // ignore
  }
}

/* ---------- upload ---------- */

function readAsBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result || ''))
    reader.onerror = () => reject(new Error('读取文件失败'))
    reader.readAsDataURL(file)
  })
}

async function handleFile(file) {
  uploadError.value = ''
  if (!file) return
  if (!uploadAllowed.value) {
    uploadError.value = '文件上传已在「设置 → AI 助手」中关闭'
    return
  }
  const name = file.name || 'attachment.txt'
  const dot = name.lastIndexOf('.')
  const ext = dot >= 0 ? name.slice(dot).toLowerCase() : ''
  if (!ACCEPT_EXTS.includes(ext)) {
    uploadError.value = '不支持的文件类型，请上传 txt / md / csv / tsv / json / log / xlsx / docx / pdf 文件'
    return
  }
  if (file.size > maxUploadMb.value * 1024 * 1024) {
    uploadError.value = `文件超过大小上限（${maxUploadMb.value} MB）`
    return
  }
  uploading.value = true
  try {
    const dataUrl = await readAsBase64(file)
    const d = await api.post('/api/ai/upload', { name, mime: file.type || '', data: dataUrl })
    files.value.push({ name: d.filename || name, chars: d.chars || 0, content: d.content || '' })
    message.success(`已添加附件：${d.filename || name}`)
  } catch (e) {
    uploadError.value = e.message || '文件解析失败'
  } finally {
    uploading.value = false
  }
}

function onPickFile(e) {
  const f = e.target.files && e.target.files[0]
  handleFile(f)
  if (fileInput.value) fileInput.value.value = ''
}

function onDrop(e) {
  dragging.value = false
  const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0]
  if (f) handleFile(f)
}

/* ---------- agent pending actions ---------- */

function needsStepUp(m) {
  const o = m.pending && m.pending.options
  return !!(o && (o.totp || o.passkey))
}

function confirmLabel(m) {
  return `确认执行（${m.pending.actions.length} 项）`
}

async function loadPendingOptions(pending) {
  try {
    const d = await api.post('/api/ai/confirm/options', { token: pending.token })
    pending.options = d.methods || {}
  } catch (e) {
    pending.options = {}
    pending.error = e.message || '确认信息已失效，请重新让 AI 生成操作'
  }
}

function applyConfirmResult(pending, d) {
  pending.status = 'done'
  pending.results = d.results || []
  pending.error = ''
  const ok = pending.results.filter((r) => r.ok).length
  const fail = pending.results.length - ok
  if (fail) message.error(`操作完成：成功 ${ok} 项，失败 ${fail} 项`)
  else message.success(`已执行 ${ok} 项操作`)
  if (pending.actions.some((a) => ['create_site', 'update_site', 'clear_site_data'].includes(a.tool))) {
    loadSites(true).catch(() => {})
  }
  saveHistory()
}

async function confirmPending(m) {
  const pending = m.pending
  pending.error = ''
  if (pending.options && pending.options.totp && !String(pending.code || '').trim()) {
    pending.error = '请输入动态验证码或恢复码'
    return
  }
  pending.busy = true
  try {
    const payload = { token: pending.token }
    if (pending.code) payload.code = String(pending.code).trim()
    const d = await api.post('/api/ai/confirm', payload)
    applyConfirmResult(pending, d)
  } catch (e) {
    pending.error = e.message || '执行失败'
    if (e.code === 'stepup_required') pending.options = { ...(pending.options || {}), totp: true }
  } finally {
    pending.busy = false
  }
}

async function confirmPendingWithPasskey(m) {
  const pending = m.pending
  pending.error = ''
  pending.busy = true
  try {
    const d = await confirmWithPasskey(pending.token)
    applyConfirmResult(pending, d)
  } catch (e) {
    pending.error = e.message || '通行密钥确认失败'
  } finally {
    pending.busy = false
  }
}

async function cancelPending(m) {
  const pending = m.pending
  pending.busy = true
  try {
    await api.post('/api/ai/cancel', { token: pending.token })
  } catch (e) {
    // even if expired, mark cancelled locally
  } finally {
    pending.status = 'cancelled'
    pending.busy = false
    saveHistory()
  }
}

/* ---------- send ---------- */

function buildHistory() {
  const recent = messages.value.filter((m) => m.role === 'user' || m.role === 'assistant').slice(-12)
  let lastUserIdx = -1
  recent.forEach((m, i) => { if (m.role === 'user') lastUserIdx = i })
  return recent.map((m, i) => {
    if (m.role === 'user') {
      let content = m.content || ''
      if (m.attachments && m.attachments.length) {
        if (i === lastUserIdx) {
          content += '\n\n' + m.attachments.map((f) =>
            `附件《${f.name}》（约 ${f.chars} 字）：\n\`\`\`\n${f.content}\n\`\`\``).join('\n\n')
        } else {
          content += `\n（本条曾上传附件：${m.attachments.map((f) => f.name).join('、')}）`
        }
      }
      return { role: 'user', content }
    }
    return { role: 'assistant', content: m.content || '' }
  })
}

async function send(preset) {
  const text = (typeof preset === 'string' ? preset : draft.value).trim()
  const attach = typeof preset === 'string' ? [] : files.value.slice()
  if ((!text && !attach.length) || loading.value) return
  error.value = ''
  uploadError.value = ''
  if (typeof preset !== 'string') {
    draft.value = ''
    files.value = []
  }
  nextTick(autoGrow)
  const display = text || (attach.length ? `请分析附件：${attach.map((f) => f.name).join('、')}` : '')
  messages.value.push({
    role: 'user',
    content: display,
    attachments: attach.map((f) => ({ name: f.name, chars: f.chars, content: f.content })),
  })
  scrollToBottom()
  loading.value = true
  try {
    const d = await api.post('/api/ai/chat', { messages: buildHistory(), site: site.value, mode: mode.value })
    const assistant = { role: 'assistant', content: d.reply || '（没有返回内容）', calls: d.calls || [] }
    if (d.pending && d.pending.token) {
      assistant.pending = {
        token: d.pending.token,
        actions: d.pending.actions || [],
        options: {},
        code: '',
        status: 'pending',
        busy: false,
        error: '',
        results: [],
      }
    }
    messages.value.push(assistant)
    if (assistant.pending) {
      await loadPendingOptions(assistant.pending)
      scrollToBottom()
    }
  } catch (e) {
    error.value = e.message || '请求失败'
  } finally {
    loading.value = false
    saveHistory()
    scrollToBottom()
  }
}

onMounted(async () => {
  restoreHistory()
  try {
    config.value = await api.get('/api/ai/config')
  } catch (e) {
    config.value = null
  }
  if (!state.sitesLoaded) loadSites().catch(() => {})
  scrollToBottom()
})
</script>
