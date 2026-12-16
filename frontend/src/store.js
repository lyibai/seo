import { reactive } from 'vue'
import { api } from './api'

export const state = reactive({
  user: null,
  mfaRequired: false,
  booted: false,
  sites: [],
  sitesLoaded: false,
})

let bootPromise = null

export async function ensureUser() {
  if (state.booted) return state.user
  if (!bootPromise) {
    bootPromise = api
      .get('/api/auth/me')
      .then((d) => {
        state.user = d.user
        state.mfaRequired = !!d.mfa_required
      })
      .catch(() => {
        state.user = null
      })
      .finally(() => {
        state.booted = true
        bootPromise = null
      })
  }
  await bootPromise
  return state.user
}

export async function loadSites(force = false) {
  if (state.sitesLoaded && !force) return state.sites
  const data = await api.get('/api/sites')
  state.sites = data.sites || []
  state.sitesLoaded = true
  return state.sites
}

export function setSites(sites) {
  state.sites = sites
  state.sitesLoaded = true
}

export function upsertSite(site) {
  const idx = state.sites.findIndex((s) => s.id === site.id)
  if (idx >= 0) state.sites[idx] = { ...state.sites[idx], ...site }
  else state.sites.push(site)
}

export function removeSite(id) {
  state.sites = state.sites.filter((s) => s.id !== id)
}

export function logoutLocal() {
  state.user = null
  state.mfaRequired = false
  state.booted = true
}

export async function logout() {
  try {
    await api.post('/api/auth/logout')
  } catch (e) {
    // ignore
  }
  logoutLocal()
}
