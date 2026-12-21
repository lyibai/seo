import { createRouter, createWebHistory } from 'vue-router'
import { ensureUser } from './store'

const routes = [
  { path: '/login', name: 'login', component: () => import('./views/Login.vue'), meta: { public: true, title: '登录' } },
  { path: '/', name: 'overview', component: () => import('./views/Dashboard.vue'), meta: { title: '总览' } },
  { path: '/sites', name: 'sites', component: () => import('./views/Sites.vue'), meta: { title: '站点管理' } },
  { path: '/sites/:id', name: 'site-detail', component: () => import('./views/Dashboard.vue'), meta: { title: '站点分析' } },
  { path: '/visits', name: 'visits', component: () => import('./views/Visits.vue'), meta: { title: '访问明细' } },
  { path: '/goals', name: 'goals', component: () => import('./views/Goals.vue'), meta: { title: '转化分析' } },
  { path: '/performance', name: 'performance', component: () => import('./views/Performance.vue'), meta: { title: '性能与错误' } },
  { path: '/alerts', name: 'alerts', component: () => import('./views/Alerts.vue'), meta: { title: '告警与报告' } },
  { path: '/assistant', name: 'assistant', component: () => import('./views/Assistant.vue'), meta: { title: 'AI 助手' } },
  { path: '/onboarding', name: 'onboarding', component: () => import('./views/Onboarding.vue'), meta: { title: '接入指南' } },
  { path: '/settings', name: 'settings', component: () => import('./views/Settings.vue'), meta: { title: '设置' } },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior() {
    return { top: 0 }
  },
})

router.beforeEach(async (to) => {
  if (to.meta.public) return true
  const user = await ensureUser()
  if (!user) {
    return { name: 'login', query: { next: to.fullPath } }
  }
  return true
})

router.afterEach((to) => {
  document.title = `${to.meta.title || '分析'} · Lyb Analytics`
})

export default router
