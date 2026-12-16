<template>
  <MDialog
    :model-value="open"
    :title="isEdit ? '编辑站点' : '添加站点'"
    :width="520"
    @update:model-value="$emit('update:open', $event)"
  >
    <div class="form-grid">
      <MInput v-model="form.name" label="站点名称" placeholder="例如：个人博客 / 官网" />
      <MInput
        v-model="form.domain"
        label="主域名"
        placeholder="example.com"
        help-text="追踪脚本只能在该域名及其子域名上上报数据（不含协议和路径）"
      />
      <MInput
        v-model="form.aliases"
        label="附加域名（可选）"
        placeholder="www.example.com, blog.example.com"
        help-text="多个域名用英文逗号分隔；主域名的 www 子域自动放行，无需重复填写"
      />
      <div class="form-row">
        <MSelect v-model="form.timezone" label="站点时区" :options="timezones" />
        <MInput
          v-model="form.retention"
          label="数据保留天数（可选）"
          placeholder="默认 365"
          inputmode="numeric"
          help-text="1–1095 天，留空使用全局默认"
        />
      </div>
      <div class="flex gap-12 wrap">
        <div class="flex gap-8">
          <MSwitch v-model="form.enabled" />
          <span class="text-sm">启用采集</span>
        </div>
      </div>
      <div v-if="error" class="login-error" style="margin: 0">{{ error }}</div>
    </div>
    <template #footer>
      <div class="flex gap-8" style="justify-content: flex-end; width: 100%">
        <MButton label="取消" @click="$emit('update:open', false)" />
        <MButton type="primary" :loading="saving" :label="isEdit ? '保存修改' : '创建站点'" @click="submit" />
      </div>
    </template>
  </MDialog>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { MDialog } from 'morya-ui/dialog'
import { MInput } from 'morya-ui/input'
import { MSelect } from 'morya-ui/select'
import { MSwitch } from 'morya-ui/switch'
import { MButton } from 'morya-ui/button'
import { message } from 'morya-ui/message'
import { api } from '../api'
import { upsertSite } from '../store'

const props = defineProps({
  open: Boolean,
  site: { type: Object, default: null },
})
const emit = defineEmits(['update:open', 'saved'])

const timezones = [
  { label: 'Asia/Shanghai (UTC+8)', value: 'Asia/Shanghai' },
  { label: 'Asia/Seoul (UTC+9)', value: 'Asia/Seoul' },
  { label: 'Asia/Tokyo (UTC+9)', value: 'Asia/Tokyo' },
  { label: 'Asia/Singapore (UTC+8)', value: 'Asia/Singapore' },
  { label: 'UTC', value: 'UTC' },
  { label: 'Europe/London', value: 'Europe/London' },
  { label: 'Europe/Berlin', value: 'Europe/Berlin' },
  { label: 'America/New_York', value: 'America/New_York' },
  { label: 'America/Los_Angeles', value: 'America/Los_Angeles' },
  { label: 'Australia/Sydney', value: 'Australia/Sydney' },
]

const form = reactive({ name: '', domain: '', aliases: '', timezone: 'Asia/Shanghai', retention: '', enabled: true })
const saving = ref(false)
const error = ref('')
const isEdit = computed(() => !!props.site)

watch(
  () => props.open,
  (v) => {
    if (!v) return
    error.value = ''
    if (props.site) {
      const s = props.site
      form.name = s.name || ''
      form.domain = s.domain || ''
      form.aliases = (s.aliases || []).join(', ')
      form.timezone = s.timezone || 'Asia/Shanghai'
      form.retention = s.settings && s.settings.retention_days ? String(s.settings.retention_days) : ''
      form.enabled = !(s.settings && s.settings.enabled === false)
    } else {
      form.name = ''
      form.domain = ''
      form.aliases = ''
      form.timezone = 'Asia/Shanghai'
      form.retention = ''
      form.enabled = true
    }
  },
)

async function submit() {
  error.value = ''
  if (!form.name.trim()) {
    error.value = '请填写站点名称'
    return
  }
  if (!form.domain.trim()) {
    error.value = '请填写主域名'
    return
  }
  const settings = { enabled: form.enabled }
  if (form.retention.trim()) {
    const n = Number(form.retention.trim())
    if (!Number.isFinite(n) || n < 1 || n > 1095) {
      error.value = '数据保留天数需为 1–1095 的整数'
      return
    }
    settings.retention_days = Math.round(n)
  }
  if (props.site && props.site.settings) {
    // preserve other existing settings keys
    Object.keys(props.site.settings).forEach((k) => {
      if (!(k in settings) && k !== 'retention_days') settings[k] = props.site.settings[k]
    })
  }
  const payload = {
    name: form.name.trim(),
    domain: form.domain.trim(),
    aliases: form.aliases,
    timezone: form.timezone,
    settings,
  }
  saving.value = true
  try {
    const res = props.site
      ? await api.patch(`/api/sites/${props.site.id}`, payload)
      : await api.post('/api/sites', payload)
    upsertSite({ ...res.site, stats_7d: props.site?.stats_7d || { pv: 0, uv: 0 }, last_hit: props.site?.last_hit || null, active: props.site?.active || false })
    message.success(props.site ? '站点已更新' : '站点已创建，接下来复制嵌入代码')
    emit('update:open', false)
    emit('saved', res.site)
  } catch (e) {
    error.value = e.message || '保存失败'
  } finally {
    saving.value = false
  }
}
</script>
