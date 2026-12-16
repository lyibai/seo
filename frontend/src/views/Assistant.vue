<template>
  <div>
    <div class="page-head">
      <div>
        <div class="page-title">AI 助手</div>
        <div class="page-sub">用自然语言查询各站点流量数据，自动调用统计数据并给出分析与建议</div>
      </div>
      <div class="head-actions">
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
      <div ref="bodyEl" class="chat-body">
        <div v-if="!messages.length" class="chat-empty">
          <span class="mark"><Icon name="sparkle" :size="22" /></span>
          <h3>想了解什么？</h3>
          <div class="text-sm">我会查询真实统计数据后回答，不会编造数字。</div>
          <div class="chat-suggest">
            <button v-for="q in suggestions" :key="q" class="suggest-chip" @click="send(q)">{{ q }}</button>
          </div>
        </div>

        <template v-for="(m, idx) in messages" :key="idx">
          <div class="msg" :class="m.role">
            <div class="msg-avatar">{{ m.role === 'user' ? '我' : 'AI' }}</div>
            <div class="msg-content">
              <div v-if="m.role === 'assistant' && m.calls && m.calls.length" class="msg-calls">
                <span v-for="(c, ci) in m.calls" :key="ci" class="tag" :class="c.status === 'ok' ? 'blue' : 'red'">
                  {{ toolLabel(c.tool) }}
                </span>
              </div>
              <div class="msg-bubble" v-if="m.role === 'assistant'" v-html="renderMarkdown(m.content)"></div>
              <div class="msg-bubble" v-else>{{ m.content }}</div>
            </div>
          </div>
        </template>

        <div v-if="loading" class="msg assistant">
          <div class="msg-avatar">AI</div>
          <div class="msg-content">
            <div class="msg-bubble">
              <span class="typing"><i></i><i></i><i></i></span>
              <span class="text-sm muted" style="margin-left: 6px">正在查询数据并分析…</span>
            </div>
          </div>
        </div>
      </div>

      <div class="chat-input-wrap">
        <div v-if="error" class="login-error" style="margin: 0">{{ error }}</div>
        <div class="chat-input-row">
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
          <MButton type="primary" :loading="loading" :disabled="!draft.trim() || loading" label="发送" @click="send()" />
        </div>
        <div class="text-sm muted">Enter 发送，Shift + Enter 换行。AI 只读取统计数据，不会修改任何内容。</div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { MButton } from 'morya-ui/button'
import { MSelect } from 'morya-ui/select'
import Icon from '../components/Icon.vue'
import { api } from '../api'
import { loadSites, state } from '../store'
import { renderMarkdown } from '../utils'

const router = useRouter()
const site = ref('all')
const draft = ref('')
const loading = ref(false)
const error = ref('')
const config = ref(null)
const messages = ref([])
const bodyEl = ref(null)
const inputEl = ref(null)

const TOOL_LABELS = {
  list_sites: '站点列表', get_overview: '流量总览', get_trend: '趋势',
  get_top_pages: '热门页面', get_breakdown: '维度分布', get_hourly: '24 小时分布',
  get_top_ips: 'Top IP', get_events: '事件', search_visits: '访问明细', compare_sites: '跨站对比',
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
  if (site.value !== 'all') {
    base.unshift('分析这个站点最近 7 天的流量表现，并给出 3 条可执行的优化建议')
  }
  return base.slice(0, 4)
})

const placeholder = computed(() =>
  site.value === 'all'
    ? '例如：最近 7 天哪个站点流量最高？有没有异常访问？'
    : '例如：这个站点本周热门页面是什么？跳出率如何？',
)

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
  saveHistory()
}

function saveHistory() {
  try {
    sessionStorage.setItem('lyb_ai_chat', JSON.stringify({ site: site.value, messages: messages.value.slice(-20) }))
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
  } catch (e) {
    // ignore
  }
}

async function send(preset) {
  const text = (typeof preset === 'string' ? preset : draft.value).trim()
  if (!text || loading.value) return
  error.value = ''
  if (typeof preset !== 'string') draft.value = ''
  nextTick(autoGrow)
  messages.value.push({ role: 'user', content: text })
  scrollToBottom()
  loading.value = true
  try {
    const history = messages.value.filter((m) => m.role === 'user' || m.role === 'assistant')
      .slice(-12)
      .map((m) => ({ role: m.role, content: m.content }))
    const d = await api.post('/api/ai/chat', { messages: history, site: site.value })
    messages.value.push({ role: 'assistant', content: d.reply || '（没有返回内容）', calls: d.calls || [] })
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
