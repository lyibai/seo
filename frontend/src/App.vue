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

      <template v-for="group in navGroups" :key="group.label">
        <div class="nav-label" :data-mobile-dup="group.items.every((it) => it.tab) ? '' : undefined">{{ group.label }}</div>
        <router-link
          v-for="it in group.items"
          :key="it.to"
          :to="it.to"
          class="nav-item"
          :class="{ 'router-link-active': isActive(it) }"
          :data-mobile-dup="it.tab ? '' : undefined"
        >
          <Icon :name="it.icon" /> {{ it.label }}
          <span v-if="it.count" class="nav-count">{{ state.sites.length }}</span>
        </router-link>
      </template>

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

    <!-- phone / tablet bottom app bar (≤1023.98px); same nav model as the sidebar -->
    <nav class="tabbar" :class="{ 'tabbar--hidden': tabbarHidden }" aria-label="主导航">
      <router-link
        v-for="it in tabItems"
        :key="it.to"
        :to="it.to"
        class="tabbar__item"
        :aria-current="isActive(it) ? 'page' : undefined"
        :aria-label="it.label"
      >
        <Icon :name="it.icon" :size="20" class="tabbar__icon" />
        <span>{{ it.short || it.label }}</span>
      </router-link>
    </nav>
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

/* Single source of truth for sidebar + bottom tab bar (mobile-ui standard §6). */
const NAV = [
  { group: '分析', to: '/', label: '总览', icon: 'overview', tab: true, match: ['overview', 'site-detail'] },
  { group: '分析', to: '/sites', label: '站点管理', short: '站点', icon: 'sites', tab: true, count: true, match: ['sites'] },
  { group: '分析', to: '/visits', label: '访问明细', short: '明细', icon: 'visits', tab: true, match: ['visits'] },
  { group: '分析', to: '/goals', label: '转化分析', icon: 'target', tab: false, match: ['goals'] },
  { group: '分析', to: '/performance', label: '性能与错误', icon: 'gauge', tab: false, match: ['performance'] },
  { group: '分析', to: '/assistant', label: 'AI 助手', short: 'AI 助手', icon: 'sparkle', tab: true, match: ['assistant'] },
  { group: '配置', to: '/alerts', label: '告警与报告', icon: 'bell', tab: false, match: ['alerts'] },
  { group: '配置', to: '/onboarding', label: '接入指南', icon: 'guide', tab: false, match: ['onboarding'] },
  { group: '配置', to: '/settings', label: '设置', icon: 'settings', tab: true, match: ['settings'] },
]
const navGroups = computed(() => {
  const out = []
  NAV.forEach((it) => {
    let g = out.find((x) => x.label === it.group)
    if (!g) out.push((g = { label: it.group, items: [] }))
    g.items.push(it)
  })
  return out
})
const tabItems = NAV.filter((it) => it.tab)
function isActive(it) {
  return it.match.includes(route.name)
}

/* Auto-hide bar on scroll down, show on scroll up / top / input focus (§4.5). */
const tabbarHidden = ref(false)
let lastY = 0
let ticking = false
const mq = typeof window !== 'undefined' ? window.matchMedia('(max-width: 1023.98px)') : null
function setHidden(v) {
  if (tabbarHidden.value === v) return
  tabbarHidden.value = v
  document.body.classList.toggle('tabbar-hidden', v)
}
function decide(target) {
  ticking = false
  if (!mq || !mq.matches) { setHidden(false); return }
  const el = target && target.nodeType === 1 ? target : null
  const y = el ? el.scrollTop : (window.scrollY || document.documentElement.scrollTop)
  const d = y - lastY
  lastY = y
  if (y <= 4) { setHidden(false); return }
  if (d > 14 && y > 48) setHidden(true)
  else if (d < -8) setHidden(false)
}
function onScroll(e) {
  if (ticking) return
  ticking = true
  const t = e.target
  requestAnimationFrame(() => decide(t))
}
function onFocusIn(e) {
  if (e.target && /^(INPUT|TEXTAREA)$/.test(e.target.tagName)) setHidden(false)
}

watch(() => route.fullPath, () => {
  navOpen.value = false
  lastY = 0
  setHidden(false)
})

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
  document.addEventListener('scroll', onScroll, true)
  document.addEventListener('focusin', onFocusIn)
  await ensureUser()
  if (state.user) {
    try {
      await loadSites()
    } catch (e) {
      // ignore; views retry
    }
  }
})

onBeforeUnmount(() => {
  window.removeEventListener('auth:expired', onExpired)
  document.removeEventListener('scroll', onScroll, true)
  document.removeEventListener('focusin', onFocusIn)
  document.body.classList.remove('tabbar-hidden')
})

</script>
