<template>
  <div v-if="!state.booted" class="page-loading">正在加载 Lyb Analytics…</div>
  <router-view v-else-if="route.meta.public" />
  <div v-else class="shell" :class="{ 'nav-open': navOpen }">
    <header class="mobile-topbar">
      <button class="icon-btn" aria-label="打开导航菜单" @click="navOpen = true">
        <Icon name="menu" :size="20" />
      </button>
      <router-link to="/" class="mobile-brand">
        <span class="brand-mark"><Icon name="logo" :size="17" :stroke="2.2" /></span>
        <span>Lyb Analytics</span>
      </router-link>
      <span class="spacer"></span>
      <button class="icon-btn" :aria-label="isDark ? '切换到浅色' : '切换到深色'" @click="toggle">
        <Icon :name="isDark ? 'sun' : 'moon'" :size="18" />
      </button>
    </header>

    <div v-if="navOpen" class="nav-overlay" @click="navOpen = false"></div>
    <aside class="sidebar" :class="{ open: navOpen }">
      <div class="drawer-head">
        <span class="drawer-title">导航</span>
        <button class="icon-btn" aria-label="关闭导航菜单" @click="navOpen = false">
          <Icon name="x" :size="18" />
        </button>
      </div>
      <router-link to="/" class="brand">
        <span class="brand-mark"><Icon name="logo" :size="20" :stroke="2.2" /></span>
        <span class="brand-text">
          <span class="brand-name">Lyb Analytics</span>
          <span class="brand-sub">站点流量分析</span>
        </span>
      </router-link>

      <div class="nav-label">分析</div>
      <router-link to="/" class="nav-item" :class="{ 'router-link-active': route.path === '/' || route.name === 'site-detail' }">
        <Icon name="overview" /> 总览
      </router-link>
      <router-link to="/sites" class="nav-item">
        <Icon name="sites" /> 站点管理
        <span class="nav-count">{{ state.sites.length }}</span>
      </router-link>
      <router-link to="/visits" class="nav-item">
        <Icon name="visits" /> 访问明细
      </router-link>
      <router-link to="/assistant" class="nav-item">
        <Icon name="sparkle" /> AI 助手
      </router-link>

      <div class="nav-label">配置</div>
      <router-link to="/onboarding" class="nav-item">
        <Icon name="guide" /> 接入指南
      </router-link>
      <router-link to="/settings" class="nav-item">
        <Icon name="settings" /> 设置
      </router-link>

      <div class="sidebar-foot">
        <div class="user-row">
          <span class="avatar">{{ initials }}</span>
          <div>
            <div class="user-name">{{ state.user?.username || 'admin' }}</div>
            <div class="user-role">管理员</div>
          </div>
        </div>
        <div class="side-actions">
          <button class="icon-btn" :title="isDark ? '切换到浅色' : '切换到深色'" @click="toggle">
            <Icon :name="isDark ? 'sun' : 'moon'" :size="16" />
          </button>
          <button class="icon-btn" title="退出登录" @click="doLogout">
            <Icon name="logout" :size="16" />
          </button>
        </div>
      </div>
    </aside>

    <main class="main">
      <div class="container">
        <router-view />
      </div>
    </main>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useTheme } from './theme'
import Icon from './components/Icon.vue'
import { ensureUser, loadSites, logout, logoutLocal, state } from './store'

const route = useRoute()
const router = useRouter()
const { theme, setTheme, toggleTheme, isDark } = useTheme()

const initials = computed(() => (state.user?.username || 'A').slice(0, 1).toUpperCase())
const navOpen = ref(false)

watch(() => route.fullPath, () => { navOpen.value = false })

function toggle() {
  toggleTheme()
}

function onExpired() {
  logoutLocal()
  router.replace({ name: 'login' })
}

async function doLogout() {
  await logout()
  router.replace({ name: 'login' })
}

onMounted(async () => {
  window.addEventListener('auth:expired', onExpired)
  await ensureUser()
  if (state.user) {
    try {
      await loadSites()
    } catch (e) {
      // ignore; views retry
    }
  }
})

onBeforeUnmount(() => window.removeEventListener('auth:expired', onExpired))

</script>
