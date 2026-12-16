<template>
  <div>
    <div class="page-head">
      <div>
        <div class="page-title">设置</div>
        <div class="page-sub">账号安全、外观主题与系统信息</div>
      </div>
    </div>

    <div class="grid grid-12">
      <div class="col-6">
        <DataCard title="修改密码" subtitle="修改后所有会话将失效，需要重新登录">
          <div class="form-grid">
            <MInput v-model="pw.current" type="password" label="当前密码" autocomplete="current-password" fluid />
            <MInput v-model="pw.next" type="password" label="新密码" autocomplete="new-password" help-text="至少 8 位" fluid />
            <MInput v-model="pw.confirm" type="password" label="确认新密码" autocomplete="new-password" fluid />
            <div v-if="pwError" class="login-error" style="margin: 0">{{ pwError }}</div>
            <div class="flex gap-8">
              <MButton type="primary" :loading="pwSaving" label="保存新密码" @click="changePassword" />
            </div>
          </div>
        </DataCard>
      </div>

      <div class="col-6">
        <DataCard title="账号与外观">
          <div class="form-grid">
            <div class="flex" style="justify-content: space-between; padding: 10px 0; border-bottom: 1px solid var(--border)">
              <span class="muted">当前账号</span>
              <b>{{ state.user?.username || 'admin' }}</b>
            </div>
            <div class="flex" style="justify-content: space-between; padding: 10px 0; border-bottom: 1px solid var(--border)">
              <span class="muted">主题外观</span>
              <div class="seg">
                <button :class="{ on: theme === 'light' }" @click="setTheme('light')">浅色</button>
                <button :class="{ on: theme === 'dark' }" @click="setTheme('dark')">深色</button>
              </div>
            </div>
            <div class="flex" style="justify-content: space-between; padding: 10px 0; border-bottom: 1px solid var(--border)">
              <span class="muted">系统版本</span>
              <span class="mono">Lyb Analytics v{{ health.version || '1.0.0' }}</span>
            </div>
            <div class="flex" style="justify-content: space-between; padding: 10px 0">
              <span class="muted">运行时间</span>
              <span class="text-sm">{{ health.time ? fmtDateTime(health.time) : '—' }}</span>
            </div>
          </div>
        </DataCard>
      </div>

      <div class="col-12">
        <DataCard title="数据与隐私说明">
          <div class="grid grid-12" style="gap: 12px">
            <div class="col-4">
              <div class="step-title">独立 SQLite 数据库</div>
              <div class="step-desc">分析数据存储在与业务库分离的 SQLite（WAL 模式）中，便于单独备份与迁移。</div>
            </div>
            <div class="col-4">
              <div class="step-title">自动清理与上限</div>
              <div class="step-desc">后台任务每 30 分钟检查一次保留期（默认 365 天，单站点可在编辑站点时覆盖）与单站点行数上限。</div>
            </div>
            <div class="col-4">
              <div class="step-title">采集开关与过滤</div>
              <div class="step-desc">可在「站点管理 → 编辑」中暂停采集；已知爬虫单独标记，默认不进入统计；支持排除路径与域名白名单校验。</div>
            </div>
          </div>
        </DataCard>
      </div>
    </div>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { MInput } from 'morya-ui/input'
import { MButton } from 'morya-ui/button'
import { message } from 'morya-ui/message'
import { useTheme } from '../theme'
import DataCard from '../components/DataCard.vue'
import { api } from '../api'
import { logoutLocal, state } from '../store'
import { fmtDateTime } from '../utils'

const router = useRouter()
const { theme, setTheme } = useTheme()
const pw = reactive({ current: '', next: '', confirm: '' })
const pwError = ref('')
const pwSaving = ref(false)
const health = reactive({ version: '', time: null })

async function changePassword() {
  pwError.value = ''
  if (!pw.current || !pw.next) {
    pwError.value = '请填写当前密码和新密码'
    return
  }
  if (pw.next.length < 8) {
    pwError.value = '新密码至少 8 位'
    return
  }
  if (pw.next !== pw.confirm) {
    pwError.value = '两次输入的新密码不一致'
    return
  }
  pwSaving.value = true
  try {
    await api.post('/api/auth/password', { current_password: pw.current, new_password: pw.next })
    message.success('密码已修改，请重新登录')
    logoutLocal()
    router.replace('/login')
  } catch (e) {
    pwError.value = e.message || '修改失败'
  } finally {
    pwSaving.value = false
  }
}

onMounted(async () => {
  try {
    Object.assign(health, await api.get('/api/health'))
  } catch (e) {
    // ignore
  }
})
</script>
