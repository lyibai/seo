<template>
  <div>
    <div class="page-head">
      <div>
        <div class="page-title">接入指南</div>
        <div class="page-sub">把任意自部署网站纳入分析系统：添加站点 → 嵌入一行脚本 → 验证数据，全程约 1 分钟</div>
      </div>
      <div class="head-actions">
        <MButton type="primary" label="添加新站点" @click="modalOpen = true" />
      </div>
    </div>

    <div class="step-grid">
      <div class="card step-card">
        <div class="step-num">1</div>
        <div class="step-title">添加站点</div>
        <div class="step-desc">在「站点管理」创建站点，填写名称与主域名；系统生成唯一的 <span class="mono">data-site</span> 密钥。</div>
      </div>
      <div class="card step-card">
        <div class="step-num">2</div>
        <div class="step-title">嵌入追踪脚本</div>
        <div class="step-desc">把一行 <span class="mono">&lt;script&gt;</span> 放到页面 <span class="mono">&lt;/head&gt;</span> 前；Nginx 站点可用 sub_filter 自动注入。</div>
      </div>
      <div class="card step-card">
        <div class="step-num">3</div>
        <div class="step-title">访问一次网站</div>
        <div class="step-desc">用浏览器打开站点任意页面，脚本会异步上报页面浏览，不阻塞页面加载。</div>
      </div>
      <div class="card step-card">
        <div class="step-num">4</div>
        <div class="step-title">验证并查看数据</div>
        <div class="step-desc">点击「检测数据」，或进入站点看板查看实时访问、来源、设备、地区与页面排行。</div>
      </div>
    </div>

    <div v-if="state.sites.length" class="grid grid-12">
      <div class="col-7">
        <DataCard title="你的嵌入代码" subtitle="每个站点独立，不要混用；域名不匹配的上报会被拒绝">
          <div class="form-grid">
            <MSelect v-model="selectedId" :options="siteOptions" label="选择站点" />
            <div v-if="selectedSite">
              <div class="code-block wrap has-copy">
                <span>{{ code }}</span>
                <div class="code-actions"><MButton size="small" label="复制代码" @click="copyCode" /></div>
              </div>
              <div class="flex gap-8 wrap mt-12">
                <span class="tag mono">site id: {{ selectedSite.id }}</span>
                <span class="tag mono">{{ selectedSite.domain }}</span>
                <span v-if="verify.active" class="tag green">追踪正常</span>
                <span v-else-if="verify.verified" class="tag">已收到历史数据</span>
                <span v-else class="tag amber">等待首次上报</span>
              </div>
              <div class="flex gap-8 wrap mt-12">
                <MButton size="small" :loading="checking" label="检测数据" @click="check" />
                <MButton size="small" label="查看看板" @click="$router.push(`/sites/${selectedSite.id}`)" />
              </div>
              <div class="text-sm muted mt-12">{{ verifyText }}</div>
            </div>
          </div>
        </DataCard>
      </div>
      <div class="col-5">
        <DataCard title="接入方式" subtitle="按站点技术栈选择">
          <div class="seg" style="margin-bottom: 12px">
            <button v-for="t in tabs" :key="t.key" :class="{ on: tab === t.key }" @click="tab = t.key">{{ t.label }}</button>
          </div>
          <div class="code-block light" style="font-size: 12px">{{ currentGuide }}</div>
        </DataCard>
      </div>
    </div>

    <div v-else class="card hero-empty">
      <span class="brand-mark" style="width: 46px; height: 46px; border-radius: 14px"><Icon name="guide" :size="24" /></span>
      <h2>先添加一个站点</h2>
      <p>添加站点后，这里会自动生成对应的嵌入代码和各平台接入示例。</p>
      <MButton type="primary" label="添加站点" @click="modalOpen = true" />
    </div>

    <div class="grid grid-12 section">
      <div class="col-6">
        <DataCard title="自定义事件与单页应用">
          <div class="text-sm muted" style="margin-bottom: 8px">
            单页应用（Vue / React / Next.js 等）的路由切换会被自动识别；业务事件用 <span class="mono">track()</span> 上报：
          </div>
          <div class="code-block light">// 上报自定义事件（名称 ≤ 64 字符，属性 ≤ 2KB）
window.lybAnalytics.track('signup', { plan: 'pro', source: 'pricing' })

// 手动补报页面浏览（hash 路由或弹窗场景）
window.lybAnalytics.pageview()

// 可选脚本属性
// data-spa="false"       关闭 SPA 自动监听
// data-outbound="false"  关闭出站链接 outbound_click 事件
// data-dnt="false"       不遵循 Do Not Track
// data-perf="false"      不采集页面性能（Web Vitals）
// data-errors="false"    不采集前端报错
// data-404="false"       不自动识别 404 页面
lybAnalytics.notFound()   // 在自定义 404 页里手动标记</div>
        </DataCard>
      </div>
      <div class="col-6">
        <DataCard title="隐私、过滤与数据保留">
          <ul class="guide-list">
            <li>访客标识使用浏览器本地匿名随机 ID（<span class="mono">localStorage</span>），不使用第三方 Cookie，不采集表单项与密码。</li>
            <li>IP 仅由管理员在「访问明细 / Top IP」查看，界面默认脱敏为 <span class="mono">x.x.x.***</span>。</li>
            <li>已知爬虫 UA 会标记为机器人，默认不计入 PV/UV/会话等统计，可在访问明细中单独筛选。</li>
            <li>可在站点的 <span class="mono">settings</span> 中关闭采集（<span class="mono">enabled</span>）、排除路径（<span class="mono">exclude_paths</span>）、设置保留天数（默认 365 天，硬上限 1095 天）。</li>
            <li>超过保留期或超过单站点行数上限的数据由后台任务自动清理。</li>
          </ul>
        </DataCard>
      </div>
    </div>

    <SiteModal v-model:open="modalOpen" @saved="onCreated" />
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { MButton } from 'morya-ui/button'
import { MSelect } from 'morya-ui/select'
import { message } from 'morya-ui/message'
import Icon from '../components/Icon.vue'
import DataCard from '../components/DataCard.vue'
import SiteModal from '../components/SiteModal.vue'
import { api } from '../api'
import { loadSites, state } from '../store'
import { copyText, relativeTime, snippetFor } from '../utils'

const modalOpen = ref(false)
const selectedId = ref('')
const verify = reactive({ verified: false, active: false, hits_24h: 0, last_hit: null })
const checking = ref(false)
const tab = ref('html')

const tabs = [
  { key: 'html', label: 'HTML 网站' },
  { key: 'nginx', label: 'Nginx 自动注入' },
  { key: 'spa', label: 'SPA 应用' },
  { key: 'cloudflare', label: 'CDN / 反向代理' },
  { key: 'bulk', label: '批量接入' },
]

const siteOptions = computed(() => state.sites.map((s) => ({ label: `${s.name} · ${s.domain}`, value: s.id })))
const selectedSite = computed(() => state.sites.find((s) => s.id === selectedId.value) || null)
const code = computed(() => (selectedSite.value ? snippetFor(selectedSite.value) : ''))

const currentGuide = computed(() => {
  const c = code.value || '<script defer src="https://seo.lyb-world.com/t.js" data-site="YOUR_SITE_KEY"><\/script>'
  switch (tab.value) {
    case 'nginx':
      return `# 在站点 server 块中加入（需要已安装 ngx_http_sub_module，Ubuntu 默认自带）
proxy_set_header Accept-Encoding "";

sub_filter '</head>' '${c.replace(/^<script/i, '<script')}</head>';
sub_filter_once on;

# 修改后执行：nginx -t && systemctl reload nginx`
    case 'spa':
      return `<!-- index.html 的 <head> 中 -->
${c}

<!-- 业务代码中上报事件 -->
window.lybAnalytics.track('signup', { plan: 'pro' })`
    case 'cloudflare':
      return `1. 站点在 Cloudflare 等 CDN/反向代理之后无需额外配置，脚本直接上报到分析站；
2. 系统会读取 CF-IPCountry 等请求头补全国家/地区（也可配置 GeoIP 库）；
3. 若使用 WAF，请放行路径 /api/collect（POST）与 /t.js（GET）。`
    case 'bulk':
      return `# 方式一：在服务器本地用 CLI 添加并输出代码
python3 backend/app.py add-site --name "博客" --domain blog.example.com

# 方式二：用管理员账号调用 API 批量导入（见 scripts/onboard_sites.py）
python3 scripts/onboard_sites.py --api https://seo.lyb-world.com \\
  --username admin --password '***' --file sites.txt

# sites.txt 每行一个站点：名称,域名[,附加域名...]`
    default:
      return `<!-- 放到每个页面 </head> 之前 -->
${c}`
  }
})

const verifyText = computed(() => {
  if (!verify.verified) return '还没有收到该站点的访问数据。嵌入代码后打开页面访问一次，再点击「检测数据」。'
  return `最近一次访问：${relativeTime(verify.last_hit)}，24 小时内 ${verify.hits_24h} 次浏览。`
})

async function copyCode() {
  const ok = await copyText(code.value)
  ok ? message.success('已复制嵌入代码') : message.error('复制失败，请手动选择复制')
}

async function check() {
  if (!selectedSite.value) return
  checking.value = true
  try {
    const d = await api.get(`/api/sites/${selectedSite.value.id}/verify`)
    Object.assign(verify, d)
  } catch (e) {
    message.error(e.message || '检测失败')
  } finally {
    checking.value = false
  }
}

function onCreated(site) {
  selectedId.value = site.id
  check()
}

watch(selectedId, () => {
  Object.assign(verify, { verified: false, active: false, hits_24h: 0, last_hit: null })
  check()
})

onMounted(async () => {
  try {
    await loadSites(true)
  } catch (e) {
    // ignore
  }
  if (state.sites.length && !selectedId.value) {
    selectedId.value = state.sites[state.sites.length - 1].id
  }
})
</script>

<style scoped>
.guide-list { margin: 0; padding-left: 18px; display: flex; flex-direction: column; gap: 8px; font-size: 12.5px; color: var(--muted); line-height: 1.65; }
.guide-list li::marker { color: var(--primary); }
</style>
