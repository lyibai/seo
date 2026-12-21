/**
 * Browser speech-to-text for the AI assistant (AI standard §10.6).
 * Uses the Web Speech API (SpeechRecognition / webkitSpeechRecognition).
 * Nothing is sent to our server: only the recognised text ends up in the input box.
 */

export function speechSupported() {
  if (typeof window === 'undefined') return false
  return !!(window.SpeechRecognition || window.webkitSpeechRecognition)
}

const ERRORS = {
  'not-allowed': '麦克风权限被拒绝，请在浏览器地址栏的权限设置中允许使用麦克风',
  'service-not-allowed': '浏览器不允许使用语音识别服务，请检查浏览器设置',
  'no-speech': '没有听到声音，请靠近麦克风再试一次',
  'audio-capture': '没有检测到可用的麦克风',
  network: '语音识别服务网络错误，请检查网络后重试',
  'language-not-supported': '当前浏览器不支持中文语音识别',
  'bad-grammar': '语音识别出错，请重试',
}

export function voiceErrorText(code) {
  return ERRORS[code] || '语音识别出错，请重试'
}

/**
 * Start one recognition session (one instruction per press).
 * Returns a controller { stop(), abort() }.
 */
export function startRecognition({ lang = 'zh-CN', onInterim, onFinal, onError, onEnd } = {}) {
  const Ctor = window.SpeechRecognition || window.webkitSpeechRecognition
  if (!Ctor) throw new Error('unsupported')
  const rec = new Ctor()
  rec.lang = lang
  rec.interimResults = true
  rec.continuous = false
  rec.maxAlternatives = 1
  let finalText = ''
  let failed = false
  rec.onresult = (ev) => {
    let interim = ''
    for (let i = ev.resultIndex; i < ev.results.length; i++) {
      const r = ev.results[i]
      if (r.isFinal) finalText += r[0].transcript
      else interim += r[0].transcript
    }
    if (interim && onInterim) onInterim(finalText + interim)
    if (!interim && finalText && onInterim) onInterim(finalText)
  }
  rec.onerror = (ev) => {
    failed = true
    if (ev.error === 'aborted') return
    if (onError) onError(ev.error, voiceErrorText(ev.error))
  }
  rec.onend = () => {
    if (!failed && finalText && onFinal) onFinal(finalText.trim())
    if (onEnd) onEnd(failed ? '' : finalText.trim())
  }
  rec.start()
  return {
    stop: () => {
      try { rec.stop() } catch (e) { /* already stopped */ }
    },
    abort: () => {
      failed = true
      try { rec.abort() } catch (e) { /* already stopped */ }
    },
  }
}
