<template>
  <div>
    <div class="page-head">
      <div>
        <div class="page-title">站点管理</div>
        <div class="page-sub">统一管理所有纳入分析的网站；每个站点拥有独立 site key 与访问数据</div>
      </div>
      <div class="head-actions">
        <button class="icon-btn" title="刷新" @click="refresh"><Icon name="refresh" :size="16" /></button>
        <MButton type="primary" label="添加站点" @click="openCreate" />
      </div>
    </div>

    <div v-if="!state.sites.length" class="card hero-empty">
      <span class="brand-mark" style="width: 46px; height: 46px; border-radius: 14px"><Icon name="sites" :size="24" /></span>
      <h2>还没有站点</h2>
      <p>点击下方按钮添加你的第一个网站，系统会生成专属的嵌入代码和访问统计看板。</p>
      <MButton type="primary" label="添加站点" @click="openCreate" />
    </div>

    <div v-else class="site-grid">
      <div v-for="s in state.sites" :key="s.id" class="card site-card">
        <div class="site-top">
          <div class="flex gap-12" style="min-width: 0">
            <span class="site-avatar">{{ (s.name || '站').slice(0, 1).toUpperCase() }}</span>
            <div style="min-width: 0">
              <div class="site-name">{{ s.name }}</div>
              <div class="site-domain">{{ s.domain }}<span v-if="s.aliases && s.aliases.length"> · +{{ s.aliases.length }} 别名</span></div>
            </div>
          </div>
          <span class="tag" :class="statusTag(s).cls"><span class="live-dot" v-if="statusTag(s).cls === 'green'" style="width: 6px; height: 6px; background: currentColor; box-shadow: none"></span>{{ statusTag(s).label }}</span>
        </div>

        <div class="site-stats">
          <div class="site-stat"><b>{{ fmtNum(s.stats_7d?.pv || 0) }}</b><span>7 天浏览量</span></div>
          <div class="site-stat"><b>{{ fmtNum(s.stats_7d?.uv || 0) }}</b><span>7 天访客</span></div>
          <div class="site-stat"><b>{{ s.last_hit ? relativeTime(s.last_hit) : '—' }}</b><span>最近访问</span></div>
        </div>

        <div class="site-actions">
          <MButton size="small" type="primary" label="查看数据" @click="$router.push(`/sites/${s.id}`)" />
          <MButton size="small" label="嵌入代码" @click="openSnippet(s)" />
          <MButton size="small" label="编辑" @click="openEdit(s)" />
          <MButton size="small" color="danger" variant="text" label="删除" @click="askDelete(s)" />
        </div>
      </div>
    </div>

    <SiteModal v-model:open="modalOpen" :site="editing" @saved="refresh" />
    <SnippetModal v-model:open="snippetOpen" :site="snippetSite" />

    <MDialog v-model="deleteOpen" title="删除站点" :width="440">
      <div v-if="deleting">
        <p>确定要删除站点 <b>{{ deleting.name }}</b>（{{ deleting.domain }}）吗？</p>
        <p class="text-sm muted mt-8">该操作会永久删除此站点的所有访问记录与事件数据，且无法恢复。</p>
      </div>
      <template #footer>
        <div class="flex gap-8" style="justify-content: flex-end; width: 100%">
          <MButton label="取消" @click="deleteOpen = false" />
          <MButton color="danger" type="primary" :loading="deletingBusy" label="确认删除" @click="confirmDelete" />
        </div>
      </template>
    </MDialog>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { MDialog } from 'morya-ui/dialog'
import { MButton } from 'morya-ui/button'
import { message } from 'morya-ui/message'
import Icon from '../components/Icon.vue'
import SiteModal from '../components/SiteModal.vue'
import SnippetModal from '../components/SnippetModal.vue'
import { api } from '../api'
import { loadSites, removeSite, state } from '../store'
import { fmtNum, relativeTime } from '../utils'

const modalOpen = ref(false)
const editing = ref(null)
const snippetOpen = ref(false)
const snippetSite = ref(null)
const deleteOpen = ref(false)
const deleting = ref(null)
const deletingBusy = ref(false)

function statusTag(s) {
  if (s.settings && s.settings.enabled === false) return { label: '已暂停', cls: 'amber' }
  if (s.active) return { label: '活跃', cls: 'green' }
  if (!s.last_hit) return { label: '等待数据', cls: '' }
  return { label: '暂无新数据', cls: '' }
}

function openCreate() {
  editing.value = null
  modalOpen.value = true
}
function openEdit(s) {
  editing.value = s
  modalOpen.value = true
}
function openSnippet(s) {
  snippetSite.value = s
  snippetOpen.value = true
}
function askDelete(s) {
  deleting.value = s
  deleteOpen.value = true
}

async function refresh() {
  try {
    await loadSites(true)
  } catch (e) {
    message.error(e.message || '刷新失败')
  }
}

async function confirmDelete() {
  if (!deleting.value) return
  deletingBusy.value = true
  try {
    await api.del(`/api/sites/${deleting.value.id}`)
    removeSite(deleting.value.id)
    message.success('站点已删除')
    deleteOpen.value = false
  } catch (e) {
    message.error(e.message || '删除失败')
  } finally {
    deletingBusy.value = false
  }
}

onMounted(refresh)
</script>
