/*! Lyb Analytics tracker v2 — cookieless, first-party friendly: pageviews, events, Web Vitals, errors */
(function () {
  "use strict";
  var script = document.currentScript;
  if (!script) {
    var all = document.getElementsByTagName("script");
    script = all[all.length - 1];
  }
  if (!script) return;
  var SITE = script.getAttribute("data-site");
  if (!SITE) return;
  var origin = "";
  try {
    origin = new URL(script.src, location.href).origin;
  } catch (e) {
    var mm = (script.src || "").match(/^([a-z]+:)?\/\/[^/]+/i);
    origin = mm ? mm[0] : "";
  }
  var cfg = {
    host: (script.getAttribute("data-host") || origin || "").replace(/\/+$/, ""),
    auto: script.getAttribute("data-auto") !== "false",
    dnt: script.getAttribute("data-dnt") !== "false",
    outbound: script.getAttribute("data-outbound") !== "false",
    spa: script.getAttribute("data-spa") !== "false",
    perf: script.getAttribute("data-perf") !== "false",
    errors: script.getAttribute("data-errors") !== "false",
    nf: script.getAttribute("data-404") !== "false"
  };
  if (cfg.dnt && (navigator.doNotTrack === "1" || window.doNotTrack === "1" || navigator.msDoNotTrack === "1")) return;
  if (document.visibilityState === "prerender") return;

  var ENDPOINT = cfg.host + "/api/collect";
  var SID_KEY = "__lyb_sid";
  var VID_KEY = "__lyb_vid";
  var SID_TTL = 30 * 60 * 1000;
  var VID_TTL = 365 * 24 * 60 * 60 * 1000;
  var state = { pid: "", path: "", start: 0, engaged: false, lastPing: 0, timer: null };
  var mem = {};

  function rand(n) {
    var s = "", chars = "abcdefghijklmnopqrstuvwxyz0123456789", i;
    try {
      var arr = new Uint8Array(n);
      (window.crypto || window.msCrypto).getRandomValues(arr);
      for (i = 0; i < n; i++) s += chars[arr[i] % chars.length];
    } catch (e) {
      for (i = 0; i < n; i++) s += chars[Math.floor(Math.random() * chars.length)];
    }
    return s;
  }

  function readSession() {
    var now = Date.now(), rec;
    try { rec = JSON.parse(window.sessionStorage.getItem(SID_KEY) || "null"); } catch (e) { rec = mem[SID_KEY] || null; }
    if (!rec || !rec.id || now - rec.t > SID_TTL) {
      rec = { id: rand(16), t: now };
      writeSession(rec);
    } else {
      rec.t = now;
      writeSession(rec);
    }
    return rec.id;
  }

  function writeSession(rec) {
    try { window.sessionStorage.setItem(SID_KEY, JSON.stringify(rec)); } catch (e) { mem[SID_KEY] = rec; }
  }

  function readVisitor() {
    var now = Date.now(), rec;
    try { rec = JSON.parse(window.localStorage.getItem(VID_KEY) || "null"); } catch (e) { rec = mem[VID_KEY] || null; }
    if (!rec || !rec.id || now - rec.t > VID_TTL) {
      rec = { id: rand(32), t: now };
      try { window.localStorage.setItem(VID_KEY, JSON.stringify(rec)); } catch (e) { mem[VID_KEY] = rec; }
    }
    return rec.id;
  }

  function basePayload(type) {
    return {
      s: SITE,
      t: type,
      sid: readSession(),
      vid: readVisitor(),
      pid: state.pid,
      u: (location.origin + location.pathname + location.search).slice(0, 1024),
      r: (document.referrer || "").slice(0, 800),
      ti: (document.title || "").slice(0, 180),
      sc: (window.screen ? screen.width + "x" + screen.height : ""),
      lg: navigator.language || ""
    };
  }

  function send(type, extra) {
    var body = basePayload(type), k;
    if (extra) for (k in extra) if (Object.prototype.hasOwnProperty.call(extra, k)) body[k] = extra[k];
    var json;
    try { json = JSON.stringify(body); } catch (e) { return; }
    try {
      if (navigator.sendBeacon) {
        var blob = new Blob([json], { type: "text/plain;charset=UTF-8" });
        if (navigator.sendBeacon(ENDPOINT, blob)) return;
      }
    } catch (e) {}
    try {
      if (window.fetch) {
        fetch(ENDPOINT, { method: "POST", body: json, keepalive: true, mode: "cors", headers: { "Content-Type": "text/plain;charset=UTF-8" } }).catch(function () {});
      } else {
        var x = new XMLHttpRequest();
        x.open("POST", ENDPOINT, true);
        x.setRequestHeader("Content-Type", "text/plain;charset=UTF-8");
        x.send(json);
      }
    } catch (e) {}
  }

  function ping(force) {
    if (!state.pid || !state.start) return;
    var now = Date.now();
    if (!force && now - state.lastPing < 15000) return;
    state.lastPing = now;
    send("ping", { d: Math.max(0, Math.round(now - state.start)), e: state.engaged ? 1 : 0 });
  }

  function clearTimer() {
    if (state.timer) { clearInterval(state.timer); state.timer = null; }
  }

  function pageview(path) {
    ping(true);
    clearTimer();
    state.pid = rand(20);
    state.path = (path || (location.pathname + location.search)).slice(0, 512);
    state.start = Date.now();
    state.lastPing = state.start;
    state.engaged = false;
    send("pageview");
    state.timer = setInterval(function () { ping(false); }, 20000);
  }

  function track(name, props) {
    if (!name) return;
    send("event", { n: String(name).slice(0, 64), pr: props || {} });
  }

  function markEngaged() { state.engaged = true; }

  // ---- front-end errors (max 10 per page view, same message once) ----
  var errSent = 0, errSeen = {};
  function reportError(kind, msg, src, ln, cn) {
    if (!cfg.errors || errSent >= 10) return;
    msg = String(msg || "").slice(0, 300);
    src = String(src || "").split("?")[0].slice(0, 300);
    if (kind !== "resource" && (!msg || (/^Script error\.?$/i.test(msg) && !src))) return;
    var key = kind + "|" + msg + "|" + src + "|" + ln;
    if (errSeen[key]) return;
    errSeen[key] = 1;
    errSent++;
    send("error", { k: kind, m: msg, src: src, ln: ln || 0, cn: cn || 0 });
  }

  function notFound() {
    if (!cfg.nf) return;
    send("error", { k: "404", m: (document.title || "").slice(0, 180) });
  }

  function looksLike404() {
    var meta = document.querySelector('meta[name="lyb-analytics"]');
    if (meta && /404|not-?found/i.test(meta.getAttribute("content") || "")) return true;
    if (script.getAttribute("data-notfound") === "true") return true;
    var t = document.title || "";
    return /^\s*404\b|\b404\s*$|page not found|页面不存在|页面未找到|找不到(该)?页面/i.test(t);
  }

  // ---- Web Vitals (first hard load only) ----
  var vit = { sent: false, pid: "", lcp: null, cls: 0, inp: null, fcp: null, sw: 0, swFirst: 0, swLast: 0, ia: {} };
  function observe(type, cb, opts) {
    try {
      if (!window.PerformanceObserver || (PerformanceObserver.supportedEntryTypes || []).indexOf(type) < 0) return;
      var po = new PerformanceObserver(function (list) { list.getEntries().forEach(cb); });
      var o = { type: type, buffered: true };
      if (opts) for (var k in opts) o[k] = opts[k];
      po.observe(o);
    } catch (e) {}
  }
  function startVitals() {
    if (!cfg.perf) return;
    vit.pid = state.pid;
    observe("largest-contentful-paint", function (e) { vit.lcp = e.renderTime || e.startTime; });
    observe("paint", function (e) { if (e.name === "first-contentful-paint") vit.fcp = e.startTime; });
    observe("layout-shift", function (e) {
      if (e.hadRecentInput) return;
      // session windows: gap < 1s and window < 5s; CLS = largest window
      if (vit.sw && e.startTime - vit.swLast < 1000 && e.startTime - vit.swFirst < 5000) {
        vit.sw += e.value;
      } else {
        vit.sw = e.value;
        vit.swFirst = e.startTime;
      }
      vit.swLast = e.startTime;
      if (vit.sw > vit.cls) vit.cls = vit.sw;
    });
    observe("event", function (e) {
      if (!e.interactionId) return;
      var d = vit.ia[e.interactionId] || 0;
      if (e.duration > d) vit.ia[e.interactionId] = e.duration;
    }, { durationThreshold: 40 });
  }
  function sendVitals() {
    if (!cfg.perf || vit.sent || !vit.pid) return;
    vit.sent = true;
    var nav = null;
    try { nav = performance.getEntriesByType("navigation")[0]; } catch (e) {}
    var act = (nav && nav.activationStart) || 0;
    var ia = [], k;
    for (k in vit.ia) if (Object.prototype.hasOwnProperty.call(vit.ia, k)) ia.push(vit.ia[k]);
    ia.sort(function (a, b) { return b - a; });
    var inp = ia.length ? ia[Math.min(ia.length - 1, Math.floor(ia.length / 50))] : null;
    var r = function (v) { return v == null ? null : Math.max(0, Math.round(v - act)); };
    send("perf", {
      pid: vit.pid,
      ttfb: nav ? r(nav.responseStart) : null,
      fcp: r(vit.fcp),
      lcp: r(vit.lcp),
      inp: inp == null ? null : Math.round(inp),
      cls: Math.round(vit.cls * 10000) / 10000,
      load: nav && nav.loadEventEnd > 0 ? r(nav.loadEventEnd) : null
    });
  }

  if (cfg.errors) {
    window.addEventListener("error", function (e) {
      var t = e && e.target;
      if (t && t !== window && (t.src || t.href) && t.tagName) {
        reportError("resource", t.tagName.toLowerCase() + " 加载失败", t.src || t.href, 0, 0);
      } else if (e) {
        reportError("js", e.message, e.filename, e.lineno, e.colno);
      }
    }, true);
    window.addEventListener("unhandledrejection", function (e) {
      var r = e && e.reason;
      var msg = r && (r.message || (typeof r === "string" ? r : "")) || "Unhandled promise rejection";
      reportError("promise", msg, r && r.fileName || "", r && r.lineNumber || 0, 0);
    });
  }

  if (cfg.auto) {
    pageview();
    startVitals();
    if (looksLike404()) notFound();
    document.addEventListener("click", function (e) {
      markEngaged();
      if (!cfg.outbound) return;
      var el = e.target;
      while (el && el.tagName !== "A") el = el.parentNode;
      if (!el || !el.href) return;
      try {
        var url = new URL(el.href, location.href);
        if (/^https?:$/.test(url.protocol) && url.hostname !== location.hostname) {
          track("outbound_click", { url: url.href.slice(0, 300), host: url.hostname });
          ping(false);
        }
      } catch (err) {}
    }, true);
    document.addEventListener("keydown", markEngaged, { passive: true });
    document.addEventListener("scroll", markEngaged, { passive: true, once: true });

    if (cfg.spa) {
      var lastUrl = location.href;
      var onUrlChange = function () {
        if (location.href === lastUrl) return;
        lastUrl = location.href;
        pageview();
      };
      ["pushState", "replaceState"].forEach(function (fn) {
        var orig = history[fn];
        if (!orig) return;
        history[fn] = function () {
          var r = orig.apply(this, arguments);
          setTimeout(onUrlChange, 0);
          return r;
        };
      });
      window.addEventListener("popstate", onUrlChange);
    }

    var flush = function () { if (document.visibilityState === "hidden") { ping(true); sendVitals(); } };
    document.addEventListener("visibilitychange", flush);
    window.addEventListener("pagehide", function () { ping(true); sendVitals(); });
    window.addEventListener("beforeunload", function () { ping(true); });
  }

  window.lybAnalytics = {
    track: track,
    pageview: pageview,
    notFound: notFound,
    error: function (msg, extra) { reportError("js", msg, extra && extra.source, extra && extra.line, 0); }
  };
})();
