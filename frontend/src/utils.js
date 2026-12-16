export function fmtNum(n) {
  if (n === null || n === undefined || Number.isNaN(Number(n))) return '—'
  return Number(n).toLocaleString('zh-CN')
}

export function fmtCompact(n) {
  if (n === null || n === undefined) return '—'
  const v = Number(n)
  if (Math.abs(v) >= 100000000) return (v / 100000000).toFixed(1) + '亿'
  if (Math.abs(v) >= 10000) return (v / 10000).toFixed(1) + 'w'
  return v.toLocaleString('zh-CN')
}

export function fmtDuration(sec) {
  if (sec === null || sec === undefined) return '—'
  const s = Math.max(0, Math.round(Number(sec)))
  if (s < 60) return `${s}s`
  const m = Math.floor(s / 60)
  const r = s % 60
  if (m < 60) return `${m}m ${r.toString().padStart(2, '0')}s`
  const h = Math.floor(m / 60)
  return `${h}h ${(m % 60).toString().padStart(2, '0')}m`
}

export function fmtPct(n, digits = 1) {
  if (n === null || n === undefined) return '—'
  return Number(n).toFixed(digits) + '%'
}

export function fmtDateTime(ts, withSeconds = false) {
  if (!ts) return '—'
  const d = new Date(ts * 1000)
  const pad = (x) => String(x).padStart(2, '0')
  const base = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
  return withSeconds ? `${base}:${pad(d.getSeconds())}` : base
}

export function fmtShortDate(ts) {
  const d = new Date(ts * 1000)
  const pad = (x) => String(x).padStart(2, '0')
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

export function relativeTime(ts) {
  if (!ts) return '从未'
  const diff = Math.max(0, Math.floor(Date.now() / 1000 - ts))
  if (diff < 60) return '刚刚'
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`
  if (diff < 86400 * 30) return `${Math.floor(diff / 86400)} 天前`
  return fmtDateTime(ts).slice(0, 10)
}

export function dateInputValue(date = new Date()) {
  const pad = (x) => String(x).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
}

export function browserTimezone() {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'Asia/Shanghai'
  } catch (e) {
    return 'Asia/Shanghai'
  }
}

/** Build API range params from preset (1/7/30/90/custom). */
export function rangeParams(preset, from = '', to = '') {
  const tz = browserTimezone()
  if (preset === 'custom' && from && to) return { from, to, tz }
  return { days: String(preset || 7), tz }
}

const COUNTRY_NAMES = {
  CN: '中国', US: '美国', GB: '英国', JP: '日本', KR: '韩国', DE: '德国', FR: '法国', CA: '加拿大',
  AU: '澳大利亚', SG: '新加坡', HK: '中国香港', TW: '中国台湾', MO: '中国澳门', IN: '印度',
  RU: '俄罗斯', BR: '巴西', NL: '荷兰', IT: '意大利', ES: '西班牙', SE: '瑞典', CH: '瑞士',
  ID: '印度尼西亚', MY: '马来西亚', TH: '泰国', VN: '越南', PH: '菲律宾', NZ: '新西兰',
  IE: '爱尔兰', BE: '比利时', AT: '奥地利', PL: '波兰', TR: '土耳其', SA: '沙特阿拉伯',
  AE: '阿联酋', IL: '以色列', MX: '墨西哥', AR: '阿根廷', ZA: '南非', UA: '乌克兰', CZ: '捷克',
  PT: '葡萄牙', NO: '挪威', DK: '丹麦', FI: '芬兰', RO: '罗马尼亚', GR: '希腊', HU: '匈牙利',
}

export function countryName(code) {
  if (!code) return '未知'
  return COUNTRY_NAMES[code] || code
}

export function flagEmoji(code) {
  if (!code || code.length !== 2) return ''
  try {
    return String.fromCodePoint(...[...code.toUpperCase()].map((c) => 127397 + c.charCodeAt(0)))
  } catch (e) {
    return ''
  }
}

export const CHANNEL_LABELS = {
  Direct: '直接访问',
  'Organic Search': '自然搜索',
  'Paid Search': '付费搜索',
  'Organic Social': '社交媒体',
  'Paid Social': '付费社交',
  Referral: '外部引荐',
  Email: '邮件营销',
  Display: '展示广告',
  Other: '其他',
}

export function channelLabel(c) {
  return CHANNEL_LABELS[c] || c || '未知'
}

export const SOURCE_TYPE_LABELS = {
  direct: '直接访问',
  search: '搜索引擎',
  social: '社交媒体',
  external: '外部链接',
}

export const DEVICE_LABELS = { desktop: '桌面设备', mobile: '手机', tablet: '平板', other: '其他' }

export function deviceLabel(d) {
  return DEVICE_LABELS[d] || d || '未知'
}

export async function copyText(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch (e) {
    // fallback below
  }
  try {
    const ta = document.createElement('textarea')
    ta.value = text
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(ta)
    return ok
  } catch (e) {
    return false
  }
}

export function deltaClass(v) {
  if (v === null || v === undefined) return 'flat'
  if (v > 0) return 'up'
  if (v < 0) return 'down'
  return 'flat'
}

export function deltaText(v) {
  if (v === null || v === undefined) return '—'
  const sign = v > 0 ? '+' : ''
  return `${sign}${Number(v).toFixed(1)}%`
}

export function snippetFor(site) {
  const origin = typeof window !== 'undefined' ? window.location.origin : 'https://seo.lyb-world.com'
  return `<script defer src="${origin}/t.js" data-site="${site.token}"></script>`
}
