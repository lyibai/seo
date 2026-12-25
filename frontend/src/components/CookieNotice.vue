<template>
  <Transition name="cookie-notice">
    <div v-if="visible" class="cookie-notice" role="dialog" aria-live="polite" aria-label="Cookie 使用说明">
      <div class="cookie-notice-icon" aria-hidden="true">🍪</div>
      <div class="cookie-notice-body">
        <b>Cookie 使用说明</b>
        <p>{{ text }}</p>
      </div>
      <button type="button" class="cookie-notice-btn" @click="accept">同意并继续</button>
    </div>
  </Transition>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { api } from '../api'

// Remembered per browser: localStorage, with a first-party cookie as fallback
// (private windows / storage disabled). The stored value is the notice
// version, so changing the wording in Settings asks everyone again.
const STORE_KEY = 'lyb_cookie_notice'
const COOKIE_NAME = 'lyb_cookie_notice'

const visible = ref(false)
const text = ref('')
let version = ''

function readAccepted() {
  let v = ''
  try {
    v = localStorage.getItem(STORE_KEY) || ''
  } catch (e) {
    v = ''
  }
  if (!v) {
    const m = document.cookie.match(new RegExp('(?:^|; )' + COOKIE_NAME + '=([^;]*)'))
    v = m ? decodeURIComponent(m[1]) : ''
  }
  return v
}

function accept() {
  try {
    localStorage.setItem(STORE_KEY, version)
  } catch (e) {
    // storage unavailable: the cookie below still remembers the choice
  }
  const secure = location.protocol === 'https:' ? '; Secure' : ''
  document.cookie = `${COOKIE_NAME}=${encodeURIComponent(version)}; Max-Age=31536000; Path=/; SameSite=Lax${secure}`
  visible.value = false
}

onMounted(async () => {
  try {
    const d = await api.get('/api/public/cookie-notice')
    if (!d || !d.enabled) return
    version = String(d.version || 1)
    text.value = d.text || ''
    if (readAccepted() !== version) visible.value = true
  } catch (e) {
    // notice is non-critical; never block the login page
  }
})
</script>
