import { computed, ref } from 'vue'

export const theme = ref('light')

function apply(v) {
  theme.value = v
  if (typeof document !== 'undefined') {
    document.documentElement.setAttribute('data-theme', v)
    document.documentElement.style.colorScheme = v
  }
}

export function initTheme() {
  let saved = ''
  try {
    saved = localStorage.getItem('seo_theme') || ''
  } catch (e) {
    saved = ''
  }
  if (saved !== 'dark' && saved !== 'light') {
    try {
      saved = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
    } catch (e) {
      saved = 'light'
    }
  }
  apply(saved)
}

export function setTheme(v) {
  apply(v === 'dark' ? 'dark' : 'light')
  try {
    localStorage.setItem('seo_theme', theme.value)
  } catch (e) {
    // ignore
  }
}

export function toggleTheme() {
  setTheme(theme.value === 'dark' ? 'light' : 'dark')
}

export function useTheme() {
  return {
    theme,
    isDark: computed(() => theme.value === 'dark'),
    setTheme,
    toggleTheme,
  }
}
