/*! Lyb Analytics tracker v1 — cookieless, first-party friendly, ~3KB */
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
    spa: script.getAttribute("data-spa") !== "false"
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

  if (cfg.auto) {
    pageview();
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

    var flush = function () { if (document.visibilityState === "hidden") ping(true); };
    document.addEventListener("visibilitychange", flush);
    window.addEventListener("pagehide", function () { ping(true); });
    window.addEventListener("beforeunload", function () { ping(true); });
  }

  window.lybAnalytics = { track: track, pageview: pageview };
})();
