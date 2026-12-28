import { api } from './api'

function b64urlToBuf(value) {
  const s = String(value || '').replace(/-/g, '+').replace(/_/g, '/')
  const padded = s + '='.repeat((4 - (s.length % 4)) % 4)
  const bin = atob(padded)
  const out = new Uint8Array(bin.length)
  for (let i = 0; i < bin.length; i += 1) out[i] = bin.charCodeAt(i)
  return out.buffer
}

function bufToB64url(buf) {
  if (!buf) return null
  const bytes = new Uint8Array(buf)
  let bin = ''
  for (let i = 0; i < bytes.length; i += 1) bin += String.fromCharCode(bytes[i])
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

function serializeAssertion(cred) {
  const r = cred.response
  return {
    id: cred.id,
    rawId: bufToB64url(cred.rawId),
    type: cred.type,
    response: {
      clientDataJSON: bufToB64url(r.clientDataJSON),
      authenticatorData: bufToB64url(r.authenticatorData),
      signature: bufToB64url(r.signature),
      userHandle: r.userHandle ? bufToB64url(r.userHandle) : null,
    },
  }
}

function credentialError(e, fallback) {
  const name = e && e.name
  if (name === 'NotAllowedError') return new Error('操作已取消、超时，或当前设备没有可用的通行密钥')
  if (name === 'InvalidStateError') {
    return new Error('这台设备上已有登记过的通行密钥（可能是 iCloud 钥匙串、Google 密码管理器等同步过来的），无需重复添加，可直接用它登录和验证。如需在别的设备添加，请到那台设备上操作。')
  }
  if (name === 'SecurityError') return new Error('当前页面环境不支持通行密钥（需要 HTTPS）')
  if (name === 'NotSupportedError') return new Error('当前浏览器或设备不支持通行密钥')
  if (name === 'AbortError') return new Error('操作已取消')
  return new Error((e && e.message) || fallback)
}

const KNOWN_TRANSPORTS = ['usb', 'nfc', 'ble', 'internal', 'hybrid', 'smart-card']

// WebAuthn expects transports as an array of strings, e.g. ["internal", "hybrid"].
function normalizeTransports(list) {
  const arr = Array.isArray(list) ? list : String(list || '').split(',')
  return arr.map((t) => String(t).trim()).filter((t) => KNOWN_TRANSPORTS.includes(t))
}

function descriptors(list) {
  return (list || []).map((c) => {
    const d = { type: c.type || 'public-key', id: b64urlToBuf(c.id) }
    const t = normalizeTransports(c.transports)
    if (t.length) d.transports = t
    return d
  })
}

// ---- WebAuthn Signal API: keep the device's passkey list in step with the server.
// Supported by recent Chrome / Edge (and rolling out elsewhere); silently skipped otherwise.

/** Tell the device/password manager that a passkey is unknown to the server, so it is removed. */
export async function signalUnknownPasskey(rpId, credentialId) {
  try {
    if (rpId && credentialId && window.PublicKeyCredential && typeof PublicKeyCredential.signalUnknownCredential === 'function') {
      await PublicKeyCredential.signalUnknownCredential({ rpId, credentialId })
      return true
    }
  } catch (e) {
    // best effort only
  }
  return false
}

/** Tell the device which passkeys of this account the server still accepts; others are hidden/removed. */
export async function syncAcceptedPasskeys(rpId, userId, credentialIds) {
  try {
    if (rpId && userId && Array.isArray(credentialIds) && window.PublicKeyCredential &&
        typeof PublicKeyCredential.signalAllAcceptedCredentials === 'function') {
      await PublicKeyCredential.signalAllAcceptedCredentials({ rpId, userId, allAcceptedCredentialIds: credentialIds })
      return true
    }
  } catch (e) {
    // best effort only
  }
  return false
}

export function passkeySupported() {
  return typeof window !== 'undefined' && typeof window.PublicKeyCredential !== 'undefined' && !!(navigator.credentials && navigator.credentials.create)
}

export async function registerPasskey(name) {
  if (!passkeySupported()) throw new Error('当前浏览器不支持通行密钥，请使用支持 WebAuthn 的现代浏览器')
  const opt = await api.post('/api/auth/passkeys/register/options', {})
  const publicKey = {
    challenge: b64urlToBuf(opt.challenge),
    rp: opt.rp,
    user: { id: b64urlToBuf(opt.user.id), name: opt.user.name, displayName: opt.user.displayName },
    pubKeyCredParams: opt.pubKeyCredParams,
    timeout: opt.timeout || 60000,
    attestation: opt.attestation || 'none',
    authenticatorSelection: opt.authenticatorSelection || { residentKey: 'required', userVerification: 'preferred' },
    excludeCredentials: descriptors(opt.excludeCredentials),
  }
  let cred
  try {
    cred = await navigator.credentials.create({ publicKey })
  } catch (e) {
    throw credentialError(e, '通行密钥创建失败')
  }
  if (!cred) throw new Error('未创建通行密钥')
  const r = cred.response
  const credential = {
    id: cred.id,
    rawId: bufToB64url(cred.rawId),
    type: cred.type,
    response: {
      clientDataJSON: bufToB64url(r.clientDataJSON),
      attestationObject: bufToB64url(r.attestationObject),
      transports: typeof r.getTransports === 'function' ? r.getTransports() : [],
    },
  }
  try {
    return await api.post('/api/auth/passkeys/register', { credential, name: name || '通行密钥' })
  } catch (e) {
    // The device already stored the new passkey but the server did not accept it:
    // remove it again so it does not linger as an "already exists" ghost.
    if (e && e.code !== 'passkey_exists') await signalUnknownPasskey(opt.rp && opt.rp.id, cred.id)
    throw e
  }
}

async function getAssertion(optionsPath, verifyPath) {
  if (!passkeySupported()) throw new Error('当前浏览器不支持通行密钥，请使用支持 WebAuthn 的现代浏览器')
  const opt = await api.post(optionsPath, {})
  const publicKey = {
    challenge: b64urlToBuf(opt.challenge),
    rpId: opt.rpId,
    timeout: opt.timeout || 60000,
    userVerification: opt.userVerification || 'preferred',
    allowCredentials: descriptors(opt.allowCredentials),
  }
  let cred
  try {
    cred = await navigator.credentials.get({ publicKey })
  } catch (e) {
    throw credentialError(e, '通行密钥验证失败')
  }
  if (!cred) throw new Error('未获取到通行密钥')
  try {
    return await api.post(verifyPath, { credential: serializeAssertion(cred) })
  } catch (e) {
    if (e && e.code === 'unknown_passkey' && await signalUnknownPasskey(opt.rpId, cred.id)) {
      e.message = '这个通行密钥已不在系统中（可能已被移除），已通知设备删除它。请先用密码登录，再到「设置」重新添加。'
    }
    throw e
  }
}

export function passkeyLogin() {
  return getAssertion('/api/auth/passkeys/login/options', '/api/auth/passkeys/login')
}

export function passkeyMfaVerify() {
  return getAssertion('/api/auth/passkeys/mfa/options', '/api/auth/passkeys/mfa/verify')
}

/** Step-up confirmation for an AI pending action card using a passkey. */
export async function confirmWithPasskey(token) {
  if (!passkeySupported()) throw new Error('当前浏览器不支持通行密钥')
  const opt = await api.post('/api/ai/confirm/options', { token, passkey: true })
  if (!opt.passkey) throw new Error('当前账号尚未添加通行密钥')
  const pk = opt.passkey
  const publicKey = {
    challenge: b64urlToBuf(pk.challenge),
    rpId: pk.rpId,
    timeout: pk.timeout || 60000,
    userVerification: pk.userVerification || 'preferred',
    allowCredentials: descriptors(pk.allowCredentials),
  }
  let cred
  try {
    cred = await navigator.credentials.get({ publicKey })
  } catch (e) {
    throw credentialError(e, '通行密钥确认失败')
  }
  if (!cred) throw new Error('未获取到通行密钥')
  return api.post('/api/ai/confirm', { token, credential: serializeAssertion(cred) })
}
