<template>
  <div class="card">
    <div class="card-head">
      <div>
        <div class="card-title">{{ title }}</div>
        <div v-if="subtitle" class="card-sub">{{ subtitle }}</div>
      </div>
      <slot name="actions" />
    </div>
    <div class="card-body" :class="{ flush }">
      <slot />
    </div>
  </div>
</template>

<script setup>
defineProps({
  title: { type: String, default: '' },
  subtitle: { type: String, default: '' },
  flush: { type: Boolean, default: false },
})
</script>
