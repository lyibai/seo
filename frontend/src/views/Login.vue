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
      <div class="login-mobile-brand">
        <span class="brand-mark" style="width: 38px; height: 38px; border-radius: 11px">
          <Icon name="logo" :size="22" :stroke="2.2" />
        </span>
        <div>
          <b>Lyb Analytics</b>
          <span>多站点流量分析 · seo.lyb-world.com</span>
        </div>
      </div>
      <form class="login-form" @submit.prevent="submit">
        <h2>登录控制台</h2>
        <div class="sub">{{ step === 'mfa' ? '请输入身份验证器中的 6 位动态码' : '使用管理员账号查看站点流量分析' }}</div>
        <div v-if="error" class="login-error">{{ error }}</div>
        <div v-if="step === 'credentials'" class="form-grid">
          <MInput v-model="username" label="用户名" placeholder="admin" autocomplete="username" fluid />
          <MInput v-model="password" label="密码" type="password" placeholder="请输入密码" autocomplete="current-password" fluid />
          <MButton type="primary" html-type="submit" block size="large" :loading="loading" label="登录" />
          <template v-if="passkeyAvailable">
            <div class="login-divider"><span>或</span></div>
            <MButton block size="large" :loading="pkLoading" label="使用通行密钥登录" @click="loginWithPasskey" />
          </template>
        </div>
        <div v-else class="form-grid">
          <MInput v-model="code" label="动态验证码" placeholder="6 位数字或恢复码" autocomplete="one-time-code" fluid />
          <MButton type="primary" html-type="submit" block size="large" :loading="loading" label="验证并进入" />
          <template v-if="passkeyAvailable">
            <div class="login-divider"><span>或</span></div>
            <MButton block size="large" :loading="pkLoading" label="使用通行密钥验证" @click="verifyWithPasskey" />
          </template>
          <button type="button" class="link-btn" @click="backToCredentials">返回重新登录</button>
        </div>
      </form>
    </section>
    <CookieNotice />
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { MInput } from 'morya-ui/input'
import { MButton } from 'morya-ui/button'
import Icon from '../components/Icon.vue'
import CookieNotice from '../components/CookieNotice.vue'
import { api } from '../api'
import { ensureUser, loadSites, state } from '../store'
import { passkeyLogin, passkeyMfaVerify, passkeySupported } from '../webauthn'

const username = ref('')
const password = ref('')
const code = ref('')
const step = ref('credentials')
const loading = ref(false)
const pkLoading = ref(false)
const error = ref('')
const passkeyAvailable = passkeySupported()
const route = useRoute()
const router = useRouter()

onMounted(async () => {
  const u = await ensureUser()
  if (u) {
    router.replace('/')
    return
  }
  if (state.mfaRequired) step.value = 'mfa'
})

function backToCredentials() {
  step.value = 'credentials'
  code.value = ''
  error.value = ''
}

async function finishLogin(d) {
  state.user = d.user
  state.mfaRequired = false
  state.booted = true
  state.sitesLoaded = false
  await loadSites(true).catch(() => {})
  const next = typeof route.query.next === 'string' && route.query.next.startsWith('/') ? route.query.next : '/'
  router.replace(next)
}

async function loginWithPasskey() {
  error.value = ''
  pkLoading.value = true
  try {
    const d = await passkeyLogin()
    await finishLogin(d)
  } catch (e) {
    error.value = e.message || '通行密钥登录失败'
  } finally {
    pkLoading.value = false
  }
}

async function verifyWithPasskey() {
  error.value = ''
  pkLoading.value = true
  try {
    const d = await passkeyMfaVerify()
    await finishLogin(d)
  } catch (e) {
    error.value = e.message || '通行密钥验证失败'
    if (e.code === 'too_many_attempts' || e.code === 'unauthorized') {
      step.value = 'credentials'
      code.value = ''
    }
  } finally {
    pkLoading.value = false
  }
}

async function submit() {
  error.value = ''
  if (step.value === 'mfa') {
    if (!code.value.trim()) {
      error.value = '请输入动态验证码'
      return
    }
    loading.value = true
    try {
      const d = await api.post('/api/auth/mfa/verify', { code: code.value.trim() })
      await finishLogin(d)
    } catch (e) {
      error.value = e.message || '验证失败'
      // pending session expired or locked after too many wrong codes: start over
      if (e.code === 'too_many_attempts' || e.code === 'unauthorized') {
        step.value = 'credentials'
        code.value = ''
      }
    } finally {
      loading.value = false
    }
    return
  }
  if (!username.value || !password.value) {
    error.value = '请输入用户名和密码'
    return
  }
  loading.value = true
  try {
    const d = await api.post('/api/auth/login', { username: username.value.trim(), password: password.value })
    if (d.mfa_required) {
      step.value = 'mfa'
      code.value = ''
      password.value = ''
      return
    }
    await finishLogin(d)
  } catch (e) {
    error.value = e.message || '登录失败'
  } finally {
    loading.value = false
  }
}
</script>
