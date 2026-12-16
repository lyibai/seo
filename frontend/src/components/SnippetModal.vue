<template>
  <MDialog :model-value="open" title="嵌入追踪代码" :width="560" @update:model-value="$emit('update:open', $event)">
    <div v-if="site" class="form-grid">
      <div class="flex gap-8 wrap">
        <span class="tag blue">{{ site.name }}</span>
        <span class="tag mono">{{ site.domain }}</span>
      </div>
      <div>
        <div class="text-sm muted" style="margin-bottom: 6px">
          把下面这行代码放到网站所有页面的 <span class="mono">&lt;/head&gt;</span> 之前即可：
        </div>
        <div class="code-block" style="padding-right: 48px">
          <span>{{ codeHtml }}</span>
          <div class="code-actions">
            <MButton size="small" label="复制" @click="copy" />
          </div>
        </div>
      </div>
      <div class="card" style="background: var(--panel-soft); box-shadow: none">
        <div class="card-body" style="padding: 13px 15px">
          <div class="flex gap-8" style="justify-content: space-between">
            <div class="flex gap-8">
              <span class="live-dot" :style="{ background: status.verified ? 'var(--down)' : 'var(--muted)' }"></span>
              <div>
                <div style="font-weight: 600; font-size: 13px">{{ statusTitle }}</div>
                <div class="text-sm muted">{{ statusDesc }}</div>
              </div>
            </div>
            <MButton size="small" :loading="checking" label="检测数据" @click="check" />
          </div>
        </div>
      </div>
      <div class="text-sm muted">
        支持自动单页应用（SPA）路由切换与出站链接统计；自定义事件：<span class="mono">window.lybAnalytics.track('signup', { plan: 'pro' })</span>
      </div>
    </div>
  </MDialog>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { MDialog } from 'morya-ui/dialog'
import { MButton } from 'morya-ui/button'
import { message } from 'morya-ui/message'
import { api } from '../api'
import { copyText, snippetFor, relativeTime } from '../utils'

const props = defineProps({
  open: Boolean,
  site: { type: Object, default: null },
})
defineEmits(['update:open'])

const checking = ref(false)
const status = reactive({ verified: false, active: false, hits_24h: 0, last_hit: null })

const codeHtml = computed(() => (props.site ? snippetFor(props.site) : ''))
const statusTitle = computed(() => {
  if (!status.verified) return '尚未收到访问数据'
  return status.active ? '追踪正常，正在接收数据' : '已收到历史数据'
})
const statusDesc = computed(() => {
  if (!status.verified) return '接入代码后打开一次网站页面，再点击「检测数据」'
  return `最近一次访问：${relativeTime(status.last_hit)} · 24 小时 ${status.hits_24h} 次浏览`
})

async function check() {
  if (!props.site) return
  checking.value = true
  try {
    const d = await api.get(`/api/sites/${props.site.id}/verify`)
    Object.assign(status, d)
  } catch (e) {
    message.error(e.message || '检测失败')
  } finally {
    checking.value = false
  }
}

async function copy() {
  const ok = await copyText(codeHtml.value)
  ok ? message.success('已复制嵌入代码') : message.error('复制失败，请手动选择复制')
}

watch(
  () => props.open,
  (v) => {
    if (v && props.site) {
      Object.assign(status, { verified: false, active: false, hits_24h: 0, last_hit: null })
      check()
    }
  },
)
</script>
