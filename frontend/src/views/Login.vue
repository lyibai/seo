<template>
  <div class="login-page">
    <section class="login-art">
      <div class="flex gap-12">
        <span class="brand-mark" style="width: 38px; height: 38px; border-radius: 11px">
          <Icon name="logo" :size="22" :stroke="2.2" />
        </span>
        <div>
          <div style="font-weight: 700; font-size: 16px">Lyb Analytics</div>
          <div style="font-size: 11.5px; color: rgba(255,255,255,0.6)">seo.lyb-world.com</div>
        </div>
      </div>
      <div>
        <h1>看清楚每一个站点<br />谁在访问、从哪来、看了什么</h1>
        <p>自托管、多站点、轻量嵌入。所有数据保存在你自己的服务器，不依赖任何第三方统计服务。</p>
      </div>
      <div class="login-feats">
        <div class="login-feat"><b>多站点</b><span>一套后台管理全部网站</span></div>
        <div class="login-feat"><b>&lt; 4KB</b><span>异步加载，不影响页面性能</span></div>
        <div class="login-feat"><b>隐私优先</b><span>匿名访客标识，无第三方 Cookie</span></div>
      </div>
    </section>

    <section class="login-form-wrap">
      <form class="login-form" @submit.prevent="submit">
        <h2>登录控制台</h2>
        <div class="sub">使用管理员账号查看站点流量分析</div>
        <div v-if="error" class="login-error">{{ error }}</div>
        <div class="form-grid">
          <MInput v-model="username" label="用户名" placeholder="admin" autocomplete="username" fluid />
          <MInput v-model="password" label="密码" type="password" placeholder="请输入密码" autocomplete="current-password" fluid />
          <MButton type="primary" html-type="submit" block size="large" :loading="loading" label="登录" />
        </div>
        <div class="text-sm muted" style="margin-top: 20px">
          忘记密码？登录服务器执行 <span class="mono">python3 backend/app.py reset-password</span>
        </div>
      </form>
    </section>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { MInput } from 'morya-ui/input'
import { MButton } from 'morya-ui/button'
import Icon from '../components/Icon.vue'
import { api } from '../api'
import { ensureUser, loadSites, state } from '../store'

const username = ref('')
const password = ref('')
const loading = ref(false)
const error = ref('')
const route = useRoute()
const router = useRouter()

onMounted(async () => {
  const u = await ensureUser()
  if (u) router.replace('/')
})

async function submit() {
  error.value = ''
  if (!username.value || !password.value) {
    error.value = '请输入用户名和密码'
    return
  }
  loading.value = true
  try {
    const d = await api.post('/api/auth/login', { username: username.value.trim(), password: password.value })
    state.user = d.user
    state.booted = true
    await loadSites(true)
    const next = typeof route.query.next === 'string' && route.query.next.startsWith('/') ? route.query.next : '/'
    router.replace(next)
  } catch (e) {
    error.value = e.message || '登录失败'
  } finally {
    loading.value = false
  }
}
</script>
