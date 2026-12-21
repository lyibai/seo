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

let regionNames = null
try {
  regionNames = new Intl.DisplayNames(['zh-CN'], { type: 'region' })
} catch (e) {
  regionNames = null
}

export function countryName(code) {
  if (!code) return '未知'
  if (COUNTRY_NAMES[code]) return COUNTRY_NAMES[code]
  try {
    const n = regionNames && regionNames.of(code)
    if (n && n !== code) return n
  } catch (e) {
    // not an ISO code
  }
  return code
}

/** "🇨🇳 中国 · 广东省 · 深圳市" — skips empty / repeated parts; '未知' when nothing is known. */
export function geoLabel(r, { flag = true, withCountry = true } = {}) {
  if (!r) return '未知'
  const parts = []
  if (withCountry && r.country) parts.push(`${flag ? flagEmoji(r.country) + ' ' : ''}${countryName(r.country)}`.trim())
  if (r.region) parts.push(r.region)
  if (r.city && r.city !== r.region) parts.push(r.city)
  return parts.length ? parts.join(' · ') : '未知'
}

export const LANG_NAMES = {
  'zh-cn': '简体中文', 'zh-tw': '繁体中文（台湾）', 'zh-hk': '繁体中文（香港）', zh: '中文', en: '英语',
  'en-us': '英语（美国）', 'en-gb': '英语（英国）', 'en-au': '英语（澳大利亚）', ja: '日语', ko: '韩语',
  de: '德语', fr: '法语', es: '西班牙语', ru: '俄语', pt: '葡萄牙语', it: '意大利语',
}

export function langLabel(code) {
  if (!code) return '未知'
  const k = String(code).toLowerCase()
  return LANG_NAMES[k] || LANG_NAMES[k.split('-')[0]] || code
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

/* Minimal, safe Markdown renderer for assistant replies (escapes all HTML first). */
export function renderMarkdown(src) {
  const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')
  let text = esc(src || '').replace(/\r\n/g, '\n')
  const codeBlocks = []
  text = text.replace(/```([\w-]*)\n([\s\S]*?)```/g, (_, lang, body) => {
    codeBlocks.push('<div class="code-wrap"><button type="button" class="code-copy" data-copy-code>复制</button><pre><code>' + body.replace(/\n$/, '') + '</code></pre></div>')
    return `\u0000CODE${codeBlocks.length - 1}\u0000`
  })
  const lines = text.split('\n')
  const out = []
  let i = 0
  let listType = null
  const inline = (s) =>
    s
      .replace(/`([^`]+)`/g, '<code>$1</code>')
      .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
      .replace(/(^|[^*])\*([^*\n]+)\*/g, '$1<em>$2</em>')
      .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>')
  const closeList = () => {
    if (listType) {
      out.push(listType === 'ul' ? '</ul>' : '</ol>')
      listType = null
    }
  }
  const isTableSep = (s) => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$/.test(s)
  const splitRow = (s) => s.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim())
  while (i < lines.length) {
    const line = lines[i]
    const trimmed = line.trim()
    if (!trimmed) {
      closeList()
      i++
      continue
    }
    const cb = trimmed.match(/^\u0000CODE(\d+)\u0000$/)
    if (cb) {
      closeList()
      out.push(codeBlocks[Number(cb[1])])
      i++
      continue
    }
    if (/^#{1,6}\s+/.test(trimmed)) {
      closeList()
      const level = Math.min(4, trimmed.match(/^#+/)[0].length + 1)
      out.push(`<h${level}>${inline(trimmed.replace(/^#{1,6}\s+/, ''))}</h${level}>`)
      i++
      continue
    }
    if (/^(-{3,}|\*{3,})$/.test(trimmed)) {
      closeList()
      out.push('<hr>')
      i++
      continue
    }
    // table
    if (trimmed.includes('|') && i + 1 < lines.length && isTableSep(lines[i + 1])) {
      closeList()
      const head = splitRow(trimmed)
      i += 2
      const rows = []
      while (i < lines.length && lines[i].trim().includes('|') && lines[i].trim()) {
        rows.push(splitRow(lines[i]))
        i++
      }
      let html = '<table><thead><tr>' + head.map((c) => `<th>${inline(c)}</th>`).join('') + '</tr></thead><tbody>'
      html += rows.map((r) => '<tr>' + r.map((c) => `<td>${inline(c)}</td>`).join('') + '</tr>').join('')
      html += '</tbody></table>'
      html = '<div class="md-table">' + html + '</div>'
      out.push(html)
      continue
    }
    // lists
    const ul = trimmed.match(/^[-*•]\s+(.*)$/)
    const ol = trimmed.match(/^\d+[.、)]\s+(.*)$/)
    if (ul || ol) {
      const want = ul ? 'ul' : 'ol'
      if (listType !== want) {
        closeList()
        out.push(want === 'ul' ? '<ul>' : '<ol>')
        listType = want
      }
      out.push(`<li>${inline((ul || ol)[1])}</li>`)
      i++
      continue
    }
    closeList()
    const para = []
    while (i < lines.length && lines[i].trim() && !/^#{1,6}\s+/.test(lines[i].trim()) &&
           !/^([-*•]|\d+[.、)])\s+/.test(lines[i].trim()) && !/^\u0000CODE\d+\u0000$/.test(lines[i].trim()) &&
           !(lines[i].trim().includes('|') && i + 1 < lines.length && isTableSep(lines[i + 1]))) {
      para.push(lines[i].trim())
      i++
    }
    out.push('<p>' + para.map(inline).join('<br>') + '</p>')
  }
  closeList()
  return out.join('')
}

export function shortRegion(name) {
  return String(name || '')
    .replace(/(特别行政区|维吾尔自治区|壮族自治区|回族自治区|自治区|省|市)$/u, '')
    .trim()
}

export function fmtMs(ms) {
  if (ms === null || ms === undefined) return '—'
  if (ms >= 1000) return (ms / 1000).toFixed(2) + ' 秒'
  return Math.round(ms) + ' 毫秒'
}

export const VITAL_LABELS = {
  lcp: { name: 'LCP', title: '最大内容绘制', desc: '主要内容显示出来的时间' },
  inp: { name: 'INP', title: '交互响应', desc: '点击、输入后页面响应的延迟' },
  cls: { name: 'CLS', title: '布局偏移', desc: '页面元素意外跳动的程度' },
  fcp: { name: 'FCP', title: '首次内容绘制', desc: '第一个文字或图片出现的时间' },
  ttfb: { name: 'TTFB', title: '首字节时间', desc: '服务器开始返回内容的时间' },
}

export function fmtVital(metric, v) {
  if (v === null || v === undefined) return '—'
  if (metric === 'cls') return (v / 1000).toFixed(3)
  return fmtMs(v)
}

export const RATING_LABELS = { good: '良好', needs: '待改进', poor: '较差' }
