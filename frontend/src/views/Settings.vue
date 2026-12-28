<template>
  <div>
    <div class="page-head">
      <div>
        <div class="page-title">设置</div>
        <div class="page-sub">账号安全、外观主题、IP 归属地、登录页 Cookie 声明、AI 助手与系统信息</div>
      </div>
    </div>

    <div class="grid grid-12">
      <div class="col-6">
        <DataCard title="修改密码" subtitle="修改后所有会话将失效，需要重新登录">
          <div class="form-grid">
            <MInput v-model="pw.current" type="password" label="当前密码" autocomplete="current-password" fluid />
            <MInput v-model="pw.next" type="password" label="新密码" autocomplete="new-password" help-text="至少 8 位，不能是纯数字或纯字母" fluid />
            <MInput v-model="pw.confirm" type="password" label="确认新密码" autocomplete="new-password" fluid />
            <div v-if="pwError" class="login-error" style="margin: 0">{{ pwError }}</div>
            <div class="flex gap-8">
              <MButton type="primary" :loading="pwSaving" label="保存新密码" @click="changePassword" />
            </div>
          </div>
        </DataCard>
      </div>

      <div class="col-6">
        <DataCard title="两步验证（TOTP）" subtitle="登录时在密码之外再验证 6 位动态码，支持恢复码">
          <div v-if="recoveryCodes.length" class="mfa-steps">
            <div class="mfa-step"><b>请立即保存以下恢复码</b>：每个只能使用一次，用于无法获取动态码时登录，关闭后不再显示。</div>
            <div class="secret-box" style="flex-direction: column; align-items: flex-start; gap: 8px">
              <div class="mono" style="line-height: 1.9">{{ recoveryCodes.join('　') }}</div>
              <MButton size="small" label="复制全部恢复码" @click="copyText(recoveryCodes.join('\n'))" />
            </div>
            <MButton label="我已保存" @click="recoveryCodes = []" />
          </div>
          <div v-else-if="!mfa.totp_enabled" class="mfa-steps">
            <div class="mfa-step">开启后，登录时需要输入身份验证器 App（Google Authenticator、Microsoft Authenticator、1Password 等）生成的动态码。</div>
            <div v-if="!mfaSetup">
              <MButton type="primary" :loading="mfaBusy" label="开启两步验证" @click="startMfa" />
            </div>
            <template v-else>
              <div class="mfa-step">
                <b>第 1 步</b>：使用身份验证器 App（Google Authenticator、Microsoft Authenticator、1Password、Apple 密码等）扫描二维码：
              </div>
              <div v-if="qrSvg" class="qr-box" v-html="qrSvg"></div>
              <div class="mfa-step">
                无法扫码时，手动输入以下密钥（基于时间，6 位数字，30 秒）：
              </div>
              <div class="secret-box">
                <span class="mono">{{ mfaSetup.secret }}</span>
                <MButton size="small" label="复制密钥" @click="copyText(mfaSetup.secret)" />
              </div>
              <div class="mfa-step">
                在手机浏览器中也可<a :href="mfaSetup.uri" class="mfa-link">点此直接打开身份验证器</a>添加。
              </div>
              <div class="mfa-step"><b>第 2 步</b>：输入 App 当前显示的 6 位验证码完成绑定：</div>
              <div class="form-grid">
                <MInput v-model="mfaCode" label="动态验证码" placeholder="6 位数字" autocomplete="one-time-code" fluid />
                <div v-if="mfaError" class="login-error" style="margin: 0">{{ mfaError }}</div>
                <div class="flex gap-8">
                  <MButton type="primary" :loading="mfaBusy" label="确认开启" @click="enableMfa" />
                  <MButton label="取消" @click="cancelMfa" />
                </div>
              </div>
            </template>
          </div>
          <div v-else class="mfa-steps">
            <div class="flex" style="justify-content: space-between; padding: 10px 0; border-bottom: 1px solid var(--border)">
              <span class="muted">状态</span>
              <span class="tag green">已开启</span>
            </div>
            <div class="flex" style="justify-content: space-between; padding: 10px 0">
              <span class="muted">剩余恢复码</span>
              <b>{{ mfa.recovery_codes_left }} 个</b>
            </div>
            <MInput v-model="mfaCode" label="动态验证码" placeholder="输入当前 6 位动态码以继续" autocomplete="one-time-code" fluid />
            <div v-if="mfaError" class="login-error" style="margin: 0">{{ mfaError }}</div>
            <div class="flex gap-8 wrap">
              <MButton :loading="mfaBusy" label="重新生成恢复码" @click="regenRecovery" />
              <MButton :loading="mfaBusy" label="关闭两步验证" @click="disableMfa" />
            </div>
          </div>
        </DataCard>
      </div>

      <div class="col-6">
        <DataCard title="通行密钥（Passkey）" subtitle="使用 Touch ID / Windows Hello / 密码管理器 / 安全密钥免密码登录或作为两步验证">
          <div class="mfa-steps">
            <div class="mfa-step">通行密钥保存在你自己的设备中，不会上传到服务器；支持登录页直接无密码登录，也可在开启两步验证后替代 6 位动态码。</div>
            <div v-if="!passkeyAvailable" class="mfa-step">当前浏览器环境不支持通行密钥（需要 HTTPS 与较新的浏览器）。</div>
            <template v-else>
              <div v-if="passkeys.length" class="pk-list">
                <div v-for="pk in passkeys" :key="pk.id" class="pk-item">
                  <div class="pk-info">
                    <div class="pk-name"><Icon name="key" :size="15" /> {{ pk.name }}
                      <span v-if="pk.provider && !pk.name.startsWith(pk.provider)" class="tag">{{ pk.provider }}</span></div>
                    <div class="pk-meta text-sm muted">
                      添加于 {{ fmtDateTime(pk.created_at) }} ·
                      {{ pk.last_used_at ? `最近使用 ${fmtDateTime(pk.last_used_at)}` : '尚未使用' }}
                    </div>
                  </div>
                  <button class="link-btn" @click="removePasskey(pk)">移除</button>
                </div>
              </div>
              <div v-else class="mfa-step">尚未添加通行密钥。</div>
              <div class="text-sm muted">保存在 iCloud 钥匙串、Google 密码管理器等处的通行密钥会自动同步到同一账号的其它设备，那些设备上无需再次添加。</div>
              <div v-if="pkError" class="login-error" style="margin: 0">{{ pkError }}</div>
              <div class="flex gap-8">
                <MButton type="primary" :loading="pkBusy" label="添加通行密钥" @click="addPasskey" />
              </div>
            </template>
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

      <div class="col-6">
        <DataCard title="数据与隐私说明">
          <div class="form-grid">
            <div>
              <div class="step-title">独立 SQLite 数据库</div>
              <div class="step-desc">分析数据存储在与业务库分离的 SQLite（WAL 模式）中，便于单独备份与迁移。</div>
            </div>
            <div>
              <div class="step-title">自动清理与上限</div>
              <div class="step-desc">后台任务每 30 分钟检查一次保留期（默认 365 天，单站点可覆盖）与单站点行数上限。</div>
            </div>
            <div>
              <div class="step-title">采集开关与过滤</div>
              <div class="step-desc">可在「站点管理 → 编辑」中暂停采集；已知爬虫单独标记，默认不进入统计；支持排除路径与域名白名单校验。</div>
            </div>
          </div>
        </DataCard>
      </div>

      <div class="col-12">
        <DataCard title="IP 归属地" subtitle="离线库 ip2region（IPv4 / IPv6，省市与运营商）优先，查不到时在后台调用在线接口补全">
          <div v-if="geo" class="form-grid">
            <div class="geo-status">
              <div class="geo-stat">
                <span class="muted text-sm">IPv4 离线库</span>
                <b :class="geo.ip2region_v4.exists ? 'ok' : 'bad'">{{ geo.ip2region_v4.exists ? `已就绪 · ${fmtMb(geo.ip2region_v4.size)}` : (geo.downloading ? '下载中…' : '未下载') }}</b>
                <span v-if="geo.ip2region_v4.updated_at" class="muted text-sm">更新于 {{ fmtDateTime(geo.ip2region_v4.updated_at) }}</span>
              </div>
              <div class="geo-stat">
                <span class="muted text-sm">IPv6 离线库</span>
                <b :class="geo.ip2region_v6.exists ? 'ok' : 'bad'">{{ geo.ip2region_v6.exists ? `已就绪 · ${fmtMb(geo.ip2region_v6.size)}` : (geo.downloading ? '下载中…' : '未下载') }}</b>
              </div>
              <div class="geo-stat">
                <span class="muted text-sm">在线接口</span>
                <b :class="geo.api_url ? 'ok' : ''">{{ geo.api_url ? '已启用' : '未启用' }}</b>
                <span class="muted text-sm">成功 {{ geo.online_ok }} · 失败 {{ geo.online_fail }} · 排队 {{ geo.queue }}</span>
              </div>
              <div class="geo-stat">
                <span class="muted text-sm">缺少归属地的访问</span>
                <b :class="geo.rows.missing ? 'bad' : 'ok'">{{ geo.rows.missing }} / {{ geo.rows.total }}</b>
                <span v-if="geo.rows.no_ip" class="muted text-sm">另有 {{ geo.rows.no_ip }} 条没有 IP（无法识别）</span>
              </div>
            </div>
            <div class="flex gap-8 wrap">
              <MButton type="primary" :loading="geoBusy === 'backfill'" label="补全历史归属地" @click="geoBackfill" />
              <MButton :loading="geoBusy === 'update'" label="更新离线库" @click="geoUpdate" />
              <MButton :loading="geoBusy === 'status'" label="刷新状态" @click="loadGeo" />
            </div>
            <div class="form-row">
              <div class="field">
                <label class="field-label">查询单个 IP</label>
                <div class="flex gap-8">
                  <input v-model="geoIp" class="field-input" placeholder="例如 120.229.1.1 或 2400:3200::1" @keyup.enter="geoLookup" />
                  <MButton :loading="geoBusy === 'lookup'" label="查询" @click="geoLookup" />
                </div>
              </div>
              <div class="field">
                <label class="field-label">查询结果</label>
                <div class="text-sm geo-result">
                  <template v-if="geoResult">
                    <template v-if="geoResult.found">
                      {{ geoLabel(geoResult.location) }}<span v-if="geoResult.location.isp"> · {{ geoResult.location.isp }}</span>
                      <span class="muted">（{{ geoResult.source === 'online' ? '在线接口' : '离线库' }}）</span>
                    </template>
                    <span v-else class="muted">离线库与在线接口都没有该 IP 的记录</span>
                  </template>
                  <span v-else class="muted">—</span>
                </div>
              </div>
            </div>
            <div class="text-sm muted">
              数据来源：ip2region（Apache-2.0，自动每 14 天更新）。在线接口地址由环境变量 SEO_GEO_API 配置，留空即关闭；只在离线库查不到时才会把该 IP 发给在线接口。
            </div>
          </div>
          <div v-else class="loading-block">正在加载…</div>
        </DataCard>
      </div>

      <div class="col-12">
        <DataCard title="登录页 Cookie 声明" subtitle="打开登录页时在底部悬浮提示；访客点击「同意并继续」后，同一浏览器不再显示">
          <div v-if="cookieNotice.loaded" class="form-grid">
            <div class="flex gap-8" style="align-items: center">
              <MSwitch v-model="cookieNotice.enabled" />
              <span class="text-sm">{{ cookieNotice.enabled ? '已开启：首次访问登录页会看到声明' : '已关闭：登录页不显示声明' }}</span>
            </div>
            <div class="field">
              <label class="field-label">声明文字（可选，留空使用默认文字；修改后所有人会重新看到一次）</label>
              <textarea v-model="cookieNotice.text" class="field-input" rows="3" maxlength="500"
                        :placeholder="cookieNotice.default_text"></textarea>
              <div class="text-sm muted">{{ cookieNotice.text.length }} / 500</div>
            </div>
            <div v-if="cookieNoticeError" class="login-error" style="margin: 0">{{ cookieNoticeError }}</div>
            <div class="flex gap-8 wrap">
              <MButton type="primary" :loading="cookieNoticeSaving" label="保存" @click="saveCookieNotice(false)" />
              <MButton :loading="cookieNoticeSaving" :disabled="!cookieNotice.enabled" label="让所有人重新确认一次"
                       @click="saveCookieNotice(true)" />
            </div>
          </div>
          <div v-else class="loading-block">正在加载…</div>
        </DataCard>
      </div>

      <div class="col-12">
        <DataCard title="AI 助手" subtitle="配置大模型服务商后，可在「AI 助手」页用自然语言查询各站点数据；Agent 模式下的修改必须经你确认并验证身份后才会执行">
          <div class="form-grid">
            <div class="flex gap-12 wrap">
              <div class="flex gap-8">
                <MSwitch v-model="ai.enabled" />
                <span class="text-sm">启用 AI 助手</span>
              </div>
              <div class="flex gap-8">
                <MSwitch v-model="ai.agent_enabled" :disabled="!ai.enabled" />
                <span class="text-sm">允许 Agent 模式（调用工具、提议修改）</span>
              </div>
              <div v-if="ai.enabled && !ai.has_key" class="tag amber">尚未填写 API Key</div>
            </div>
            <div class="form-row">
              <div class="field">
                <label class="field-label">模型服务商</label>
                <MSelect v-model="ai.provider" :options="providerOptions" @update:model-value="onProviderChange" />
              </div>
              <div class="field">
                <label class="field-label">模型名称（可下拉选择、从接口获取或手动输入）</label>
                <div class="flex gap-8">
                  <input v-model="ai.model" class="field-input" list="ai-models" placeholder="例如 deepseek-chat" />
                  <MButton :loading="modelsLoading" label="获取模型" @click="fetchModels" />
                </div>
                <datalist id="ai-models">
                  <option v-for="m in modelChoices" :key="m" :value="m" />
                </datalist>
                <div v-if="fetchedModels.length" class="text-sm muted">已从接口获取 {{ fetchedModels.length }} 个模型，点击输入框可选择</div>
              </div>
            </div>
            <div class="form-row">
              <div class="field">
                <label class="field-label">接口地址（Base URL）</label>
                <input v-model="ai.base_url" class="field-input" placeholder="https://api.deepseek.com/v1" />
              </div>
              <div class="field">
                <label class="field-label">API Key</label>
                <input v-model="ai.api_key" class="field-input" type="password" autocomplete="new-password"
                       :placeholder="ai.has_key ? `已保存（${ai.api_key_masked}），留空不修改` : '粘贴 API Key'" />
              </div>
            </div>
            <div class="form-row">
              <div class="field">
                <label class="field-label">温度（temperature，0–2）</label>
                <input v-model="ai.temperature" class="field-input" inputmode="decimal" placeholder="0.3" />
              </div>
              <div class="field">
                <label class="field-label">最大输出 Token（可选）</label>
                <input v-model="ai.max_tokens" class="field-input" inputmode="numeric" placeholder="留空由模型决定" />
              </div>
            </div>
            <div class="field">
              <label class="field-label">系统提示词（可选，留空使用内置数据分析提示词）</label>
              <textarea v-model="ai.system_prompt" class="field-input" rows="3" placeholder="例如：回答时优先使用简体中文，给出简洁结论与优化建议"></textarea>
            </div>
            <div class="form-row">
              <div class="field">
                <label class="field-label">文件上传</label>
                <div class="flex gap-8" style="align-items: center; padding-top: 4px">
                  <MSwitch v-model="ai.allow_upload" />
                  <span class="text-sm">允许在 AI 对话中上传文档（txt / csv / json / log / xlsx / docx / pdf 等）</span>
                </div>
              </div>
              <div class="field">
                <label class="field-label">单个文件大小上限（MB，1–20）</label>
                <input v-model="ai.max_upload_mb" class="field-input" inputmode="numeric" placeholder="5" />
              </div>
            </div>
            <div v-if="aiError" class="login-error" style="margin: 0">{{ aiError }}</div>
            <div v-if="aiTest" class="text-sm" :style="{ color: aiTest.ok ? 'var(--down)' : 'var(--up)' }">
              {{ aiTest.ok ? `连接成功，模型 ${aiTest.model} 回复：${aiTest.reply}` : `连接失败：${aiTest.error}` }}
            </div>
            <div class="flex gap-8 wrap">
              <MButton type="primary" :loading="aiSaving" label="保存配置" @click="saveAi" />
              <MButton :loading="aiTesting" label="测试连接" @click="testAi" />
              <MButton v-if="ai.has_key" label="清除 API Key" @click="clearAiKey" />
            </div>
          </div>
        </DataCard>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { MInput } from 'morya-ui/input'
import { MButton } from 'morya-ui/button'
import { MSelect } from 'morya-ui/select'
import { MSwitch } from 'morya-ui/switch'
import { message } from 'morya-ui/message'
import { useTheme } from '../theme'
import DataCard from '../components/DataCard.vue'
import Icon from '../components/Icon.vue'
import { api } from '../api'
import { logoutLocal, state } from '../store'
import { fmtDateTime, geoLabel } from '../utils'
import { passkeySupported, registerPasskey, syncAcceptedPasskeys } from '../webauthn'
import qrcode from 'qrcode-generator'

const router = useRouter()
const { theme, setTheme } = useTheme()
const pw = reactive({ current: '', next: '', confirm: '' })
const pwError = ref('')
const pwSaving = ref(false)
const health = reactive({ version: '', time: null })

const mfa = reactive({ totp_enabled: false, recovery_codes_left: 0 })
const mfaSetup = ref(null)
const mfaCode = ref('')
const mfaError = ref('')
const mfaBusy = ref(false)
const recoveryCodes = ref([])

const passkeys = ref([])
const pkBusy = ref(false)
const pkError = ref('')
const passkeyAvailable = passkeySupported()

const qrSvg = computed(() => {
  const uri = mfaSetup.value && mfaSetup.value.uri
  if (!uri) return ''
  try {
    const qr = qrcode(0, 'M')
    qr.addData(uri)
    qr.make()
    const count = qr.getModuleCount()
    const cell = 4
    const margin = 3
    const size = (count + margin * 2) * cell
    let d = ''
    for (let r = 0; r < count; r += 1) {
      for (let c = 0; c < count; c += 1) {
        if (qr.isDark(r, c)) d += `M${(c + margin) * cell} ${(r + margin) * cell}h${cell}v${cell}h-${cell}z`
      }
    }
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${size} ${size}" width="200" height="200" shape-rendering="crispEdges"><rect width="${size}" height="${size}" fill="#ffffff"/><path d="${d}" fill="#000000"/></svg>`
  } catch (e) {
    return ''
  }
})

const ai = reactive({
  enabled: false, provider: 'deepseek', base_url: '', model: '', api_key: '',
  has_key: false, api_key_masked: '', temperature: '', max_tokens: '', system_prompt: '',
  allow_upload: true, agent_enabled: true, max_upload_mb: '5', presets: [],
})
const aiError = ref('')
const aiSaving = ref(false)
const aiTesting = ref(false)
const aiTest = ref(null)

const providerOptions = computed(() =>
  (ai.presets || []).map((p) => ({
    label: `${p.label}${p.group === 'local' ? '（本地）' : ''}`,
    value: p.key,
  })),
)
const currentPreset = computed(() => (ai.presets || []).find((p) => p.key === ai.provider) || { models: [] })

function onProviderChange(val) {
  const p = (ai.presets || []).find((x) => x.key === val)
  if (!p) return
  if (p.base_url) ai.base_url = p.base_url
  if (p.model) ai.model = p.model
  else ai.model = ''
}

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
  if (/^\d+$/.test(pw.next) || /^[A-Za-z]+$/.test(pw.next)) {
    pwError.value = '新密码不能是纯数字或纯字母，请混合字母与数字'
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

async function loadSecurity() {
  try {
    const d = await api.get('/api/auth/security')
    Object.assign(mfa, d)
  } catch (e) {
    // ignore
  }
}

async function startMfa() {
  mfaError.value = ''
  mfaBusy.value = true
  try {
    mfaSetup.value = await api.post('/api/auth/mfa/setup')
    mfaCode.value = ''
  } catch (e) {
    mfaError.value = e.message || '初始化失败'
  } finally {
    mfaBusy.value = false
  }
}

function cancelMfa() {
  mfaSetup.value = null
  mfaCode.value = ''
  mfaError.value = ''
}

async function enableMfa() {
  mfaError.value = ''
  if (!mfaCode.value.trim()) {
    mfaError.value = '请输入动态验证码'
    return
  }
  mfaBusy.value = true
  try {
    const d = await api.post('/api/auth/mfa/enable', { secret: mfaSetup.value.secret, code: mfaCode.value.trim() })
    recoveryCodes.value = d.recovery_codes || []
    mfaSetup.value = null
    mfaCode.value = ''
    message.success('两步验证已开启')
    await loadSecurity()
  } catch (e) {
    mfaError.value = e.message || '验证失败'
  } finally {
    mfaBusy.value = false
  }
}

async function regenRecovery() {
  mfaError.value = ''
  if (!mfaCode.value.trim()) {
    mfaError.value = '请输入动态验证码'
    return
  }
  mfaBusy.value = true
  try {
    const d = await api.post('/api/auth/mfa/recovery', { code: mfaCode.value.trim() })
    recoveryCodes.value = d.recovery_codes || []
    mfaCode.value = ''
    message.success('恢复码已重新生成')
    await loadSecurity()
  } catch (e) {
    mfaError.value = e.message || '操作失败'
  } finally {
    mfaBusy.value = false
  }
}

async function disableMfa() {
  mfaError.value = ''
  if (!mfaCode.value.trim()) {
    mfaError.value = '请输入动态验证码或恢复码'
    return
  }
  mfaBusy.value = true
  try {
    await api.post('/api/auth/mfa/disable', { code: mfaCode.value.trim() })
    mfaCode.value = ''
    message.success('两步验证已关闭')
    await loadSecurity()
  } catch (e) {
    mfaError.value = e.message || '操作失败'
  } finally {
    mfaBusy.value = false
  }
}

async function loadPasskeys() {
  try {
    const d = await api.get('/api/auth/passkeys')
    passkeys.value = d.passkeys || []
    // Only after a successful load: the server list is authoritative, so the
    // device can drop passkeys that were removed here or never got registered.
    syncAcceptedPasskeys(d.rp_id, d.user_handle, passkeys.value.map((p) => p.credential_id))
  } catch (e) {
    // ignore
  }
}

async function addPasskey() {
  pkError.value = ''
  pkBusy.value = true
  try {
    const platform = (navigator.userAgentData && navigator.userAgentData.platform) || navigator.platform || '设备'
    const name = `${platform} · ${new Date().toLocaleDateString('zh-CN')}`
    const d = await registerPasskey(name)
    message.success(d && d.passkey && d.passkey.provider ? `通行密钥已添加（${d.passkey.provider}）` : '通行密钥已添加')
    await loadPasskeys()
    await loadSecurity()
  } catch (e) {
    pkError.value = e.message || '添加失败'
  } finally {
    pkBusy.value = false
  }
}

async function removePasskey(pk) {
  if (!window.confirm(`确认移除通行密钥「${pk.name}」吗？移除后该设备将无法用此密钥登录。`)) return
  pkError.value = ''
  pkBusy.value = true
  try {
    await api.del(`/api/auth/passkeys/${pk.id}`)
    message.success('已移除')
    await loadPasskeys()
    await loadSecurity()
  } catch (e) {
    pkError.value = e.message || '移除失败'
  } finally {
    pkBusy.value = false
  }
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text)
    message.success('已复制')
  } catch (e) {
    message.error('复制失败，请手动选择复制')
  }
}

/* ---------- IP geolocation ---------- */
const geo = ref(null)
const geoBusy = ref('')
const geoIp = ref('')
const geoResult = ref(null)

function fmtMb(bytes) {
  return `${(bytes / 1048576).toFixed(1)} MB`
}

async function loadGeo() {
  geoBusy.value = geoBusy.value || 'status'
  try {
    geo.value = await api.get('/api/geo/status')
  } catch (e) {
    message.error(e.message || '加载 IP 归属地状态失败')
  } finally {
    if (geoBusy.value === 'status') geoBusy.value = ''
  }
}

async function geoBackfill() {
  geoBusy.value = 'backfill'
  try {
    const d = await api.post('/api/geo/backfill', {})
    message.success(`已补全 ${d.fixed_rows} 条；${d.queued_online} 个 IP 交给在线接口；剩余 ${d.remaining_rows} 条`)
  } catch (e) {
    message.error(e.message || '补全失败')
  } finally {
    geoBusy.value = ''
    loadGeo()
  }
}

async function geoUpdate() {
  geoBusy.value = 'update'
  try {
    const d = await api.post('/api/geo/update-db', {})
    message.success(d.message || '已开始更新')
  } catch (e) {
    message.error(e.message || '更新失败')
  } finally {
    geoBusy.value = ''
    setTimeout(loadGeo, 1500)
  }
}

async function geoLookup() {
  const ip = geoIp.value.trim()
  if (!ip) return
  geoBusy.value = 'lookup'
  geoResult.value = null
  try {
    geoResult.value = await api.get('/api/geo/lookup', { ip })
  } catch (e) {
    message.error(e.message || '查询失败')
  } finally {
    geoBusy.value = ''
  }
}

/* ---------- AI models ---------- */
const fetchedModels = ref([])
const modelsLoading = ref(false)
const modelChoices = computed(() => {
  const out = [...(currentPreset.value.models || [])]
  fetchedModels.value.forEach((m) => { if (!out.includes(m)) out.push(m) })
  return out
})

async function fetchModels() {
  aiError.value = ''
  modelsLoading.value = true
  try {
    const d = await api.post('/api/ai/models', aiPayload())
    fetchedModels.value = d.models || []
    if (!fetchedModels.value.length) message.info('接口没有返回模型，请手动输入')
    else message.success(`获取到 ${fetchedModels.value.length} 个模型`)
  } catch (e) {
    aiError.value = e.message || '获取模型失败，请手动输入'
  } finally {
    modelsLoading.value = false
  }
}

async function loadAi() {
  try {
    const d = await api.get('/api/ai/config')
    Object.assign(ai, d)
    ai.api_key = ''
    ai.temperature = String(d.temperature ?? 0.3)
    ai.max_tokens = d.max_tokens ? String(d.max_tokens) : ''
    ai.allow_upload = d.allow_upload !== false
    ai.agent_enabled = d.agent_enabled !== false
    ai.max_upload_mb = String(d.max_upload_mb || 5)
  } catch (e) {
    aiError.value = e.message || '加载配置失败'
  }
}

function aiPayload() {
  const payload = {
    enabled: ai.enabled,
    agent_enabled: !!ai.agent_enabled,
    provider: ai.provider,
    base_url: ai.base_url,
    model: ai.model,
    temperature: ai.temperature === '' ? 0.3 : Number(ai.temperature),
    max_tokens: ai.max_tokens === '' ? 0 : Number(ai.max_tokens),
    system_prompt: ai.system_prompt,
    allow_upload: !!ai.allow_upload,
    max_upload_mb: ai.max_upload_mb === '' ? 5 : Number(ai.max_upload_mb),
  }
  if (ai.api_key.trim()) payload.api_key = ai.api_key.trim()
  return payload
}

async function saveAi() {
  aiError.value = ''
  aiTest.value = null
  aiSaving.value = true
  try {
    const d = await api.put('/api/ai/config', aiPayload())
    Object.assign(ai, d)
    ai.api_key = ''
    ai.temperature = String(d.temperature ?? 0.3)
    ai.max_tokens = d.max_tokens ? String(d.max_tokens) : ''
    message.success('AI 助手配置已保存')
  } catch (e) {
    aiError.value = e.message || '保存失败'
  } finally {
    aiSaving.value = false
  }
}

async function testAi() {
  aiError.value = ''
  aiTest.value = null
  aiTesting.value = true
  try {
    // test the form values as they are, without saving them (AI standard §4.2)
    const d = await api.post('/api/ai/test', aiPayload())
    aiTest.value = { ok: true, ...d }
  } catch (e) {
    aiTest.value = { ok: false, error: e.message || '连接失败' }
  } finally {
    aiTesting.value = false
  }
}

async function clearAiKey() {
  aiSaving.value = true
  try {
    const d = await api.put('/api/ai/config', { clear_key: true })
    Object.assign(ai, d)
    ai.api_key = ''
    message.success('API Key 已清除')
  } catch (e) {
    aiError.value = e.message || '操作失败'
  } finally {
    aiSaving.value = false
  }
}

const cookieNotice = reactive({ loaded: false, enabled: true, text: '', default_text: '', version: 1 })
const cookieNoticeSaving = ref(false)
const cookieNoticeError = ref('')

async function loadCookieNotice() {
  try {
    Object.assign(cookieNotice, await api.get('/api/settings/cookie-notice'), { loaded: true })
  } catch (e) {
    cookieNoticeError.value = e.message || '加载失败'
    cookieNotice.loaded = true
  }
}

async function saveCookieNotice(reprompt) {
  cookieNoticeError.value = ''
  cookieNoticeSaving.value = true
  try {
    const d = await api.put('/api/settings/cookie-notice', {
      enabled: cookieNotice.enabled, text: cookieNotice.text.trim(), reprompt: !!reprompt,
    })
    Object.assign(cookieNotice, d)
    message.success(reprompt ? '已保存，所有访客下次打开登录页会重新看到声明' : '已保存')
  } catch (e) {
    cookieNoticeError.value = e.message || '保存失败'
  } finally {
    cookieNoticeSaving.value = false
  }
}

onMounted(async () => {
  loadSecurity()
  loadCookieNotice()
  loadPasskeys()
  loadAi()
  loadGeo()
  try {
    Object.assign(health, await api.get('/api/health'))
  } catch (e) {
    // ignore
  }
})
</script>
