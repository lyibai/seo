async function request(method, path, { body, params, raw, signal } = {}) {
  let url = path
  if (params) {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') qs.set(k, v)
    })
    const s = qs.toString()
    if (s) url += (url.includes('?') ? '&' : '?') + s
  }
  const opts = {
    method,
    credentials: 'same-origin',
    headers: {},
  }
  if (signal) opts.signal = signal
  if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json'
    opts.body = JSON.stringify(body)
  }
  let resp
  try {
    resp = await fetch(url, opts)
  } catch (e) {
    if (e && e.name === 'AbortError') {
      const err = new Error('已停止')
      err.aborted = true
      throw err
    }
    throw new Error('网络连接失败，请稍后重试')
  }
  if (resp.status === 204) return null
  if (raw) {
    if (!resp.ok) throw new Error('导出失败')
    return resp
  }
  let data = null
  try {
    data = await resp.json()
  } catch (e) {
    data = null
  }
  if (!resp.ok) {
    const msg = (data && data.error) || `请求失败（${resp.status}）`
    const err = new Error(msg)
    err.status = resp.status
    err.code = data && data.code
    if (resp.status === 401 && !path.startsWith('/api/auth/')) {
      window.dispatchEvent(new CustomEvent('auth:expired'))
    }
    throw err
  }
  return data
}

export const api = {
  get: (path, params) => request('GET', path, { params }),
  post: (path, body, opts = {}) => request('POST', path, { body: body || {}, signal: opts.signal }),
  patch: (path, body) => request('PATCH', path, { body: body || {} }),
  put: (path, body) => request('PUT', path, { body: body || {} }),
  del: (path) => request('DELETE', path),
  rawUrl: (path, params) => {
    const qs = new URLSearchParams()
    Object.entries(params || {}).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') qs.set(k, v)
    })
    const s = qs.toString()
    return path + (s ? '?' + s : '')
  },
  collect: (payload) => {
    // used by the onboarding self-test button
    return fetch('/api/collect', {
      method: 'POST',
      body: JSON.stringify(payload),
      headers: { 'Content-Type': 'text/plain;charset=UTF-8' },
    })
  },
}
