<template>
  <div>
    <div v-if="!items.length" class="empty-block" style="padding: 22px 8px">
      <div class="empty-desc">{{ emptyText }}</div>
    </div>
    <div v-else class="bar-list">
      <div
        v-for="it in items"
        :key="it.label"
        class="bar-row"
        :class="{ clickable: clickable }"
        @click="clickable && $emit('select', it)"
      >
        <div class="bar-top">
          <span class="bar-label">
            <span v-if="it.flag" class="flag">{{ it.flag }}</span>
            <span :title="it.label">{{ it.label }}</span>
          </span>
          <span class="bar-value"><b>{{ fmtNum(it.value) }}</b> · {{ it.share }}%</span>
        </div>
        <div class="bar-track">
          <div class="bar-fill" :style="{ width: Math.max(2, it.share) + '%' }"></div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { fmtNum } from '../utils'

defineProps({
  items: { type: Array, default: () => [] },
  clickable: { type: Boolean, default: false },
  emptyText: { type: String, default: '暂无数据' },
})
defineEmits(['select'])
</script>
