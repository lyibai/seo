<template>
  <div class="kpi">
    <div class="kpi-label">{{ label }}</div>
    <div class="kpi-value">{{ value }}</div>
    <div class="kpi-foot">
      <span v-if="delta !== undefined && delta !== null" class="delta" :class="deltaClass(delta)">
        {{ delta > 0 ? '↑' : delta < 0 ? '↓' : '·' }} {{ deltaText(delta) }}
      </span>
      <span v-else-if="delta === null" class="delta flat">—</span>
      <span>{{ hint }}</span>
    </div>
  </div>
</template>

<script setup>
import { deltaClass, deltaText } from '../utils'

defineProps({
  label: { type: String, default: '' },
  value: { type: [String, Number], default: '—' },
  delta: { type: [Number, null], default: undefined },
  hint: { type: String, default: '较上一周期' },
})
</script>
