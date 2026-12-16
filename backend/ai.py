"""AI assistant for Lyb Analytics (stdlib only).

The assistant is a read-only analyst over the analytics database: the model may
call a fixed set of query tools (overview, trends, breakdowns, pages, visits,
cross-site comparison) and then explain the numbers. It never gets raw SQL and
never modifies data.

Provider access mirrors the reference implementation (lyibai/Ip-service,
``app/ai_providers.py``): every provider speaks either the OpenAI-compatible
``/chat/completions`` protocol or the Anthropic ``/messages`` protocol, and the
administrator can override base URL, model and auth style for any preset.
"""
import json
import re
import time
import urllib.error
import urllib.request

from db import get_site_by_id, row_to_site
from stats import build_stats, visits_page

MAX_TOOL_OUT = 4500
MAX_ROUNDS = 6
REQUEST_TIMEOUT = 90

DEFAULTS = {
    "enabled": "0",
    "provider": "deepseek",
    "base_url": "https://api.deepseek.com/v1",
    "api_key": "",
    "model": "deepseek-chat",
    "temperature": "0.3",
    "max_tokens": "",
    "system_prompt": "",
}

PROVIDERS = {
    "openai": {"label": "OpenAI", "group": "intl", "protocol": "openai",
               "base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini",
               "models": ["gpt-4o-mini", "gpt-4o", "gpt-4.1", "gpt-4.1-mini"], "needs_key": True},
    "deepseek": {"label": "DeepSeek 深度求索", "group": "cn", "protocol": "openai",
                 "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat",
                 "models": ["deepseek-chat", "deepseek-reasoner"], "needs_key": True},
    "xiaomi": {"label": "小米 MiMo", "group": "cn", "protocol": "openai",
               "base_url": "https://api.xiaomimimo.com/v1", "model": "mimo-v2-flash",
               "models": ["mimo-v2-flash"], "needs_key": True},
    "glm": {"label": "智谱 GLM（BigModel）", "group": "cn", "protocol": "openai",
            "base_url": "https://open.bigmodel.cn/api/paas/v4", "model": "glm-4-flash",
            "models": ["glm-4-flash", "glm-4-plus", "glm-4.5", "glm-4.6"], "needs_key": True},
    "qwen": {"label": "通义千问（阿里云百炼）", "group": "cn", "protocol": "openai",
             "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-plus",
             "models": ["qwen-plus", "qwen-max", "qwen-turbo"], "needs_key": True},
    "moonshot": {"label": "Kimi（月之暗面）", "group": "cn", "protocol": "openai",
                 "base_url": "https://api.moonshot.cn/v1", "model": "moonshot-v1-8k",
                 "models": ["moonshot-v1-8k", "moonshot-v1-32k"], "needs_key": True},
    "doubao": {"label": "豆包（火山方舟）", "group": "cn", "protocol": "openai",
               "base_url": "https://ark.cn-beijing.volces.com/api/v3", "model": "",
               "models": [], "needs_key": True},
    "hunyuan": {"label": "腾讯混元", "group": "cn", "protocol": "openai",
                "base_url": "https://api.hunyuan.cloud.tencent.com/v1", "model": "hunyuan-turbos-latest",
                "models": ["hunyuan-turbos-latest", "hunyuan-lite"], "needs_key": True},
    "siliconflow": {"label": "硅基流动 SiliconFlow", "group": "cn", "protocol": "openai",
                    "base_url": "https://api.siliconflow.cn/v1", "model": "deepseek-ai/DeepSeek-V3",
                    "models": ["deepseek-ai/DeepSeek-V3"], "needs_key": True},
    "anthropic": {"label": "Anthropic Claude", "group": "intl", "protocol": "anthropic",
                  "base_url": "https://api.anthropic.com/v1", "model": "claude-sonnet-4-5",
                  "models": ["claude-sonnet-4-5", "claude-haiku-4-5"], "needs_key": True},
    "gemini": {"label": "Google Gemini", "group": "intl", "protocol": "openai",
               "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "model": "gemini-2.5-flash",
               "models": ["gemini-2.5-flash", "gemini-2.5-pro"], "needs_key": True},
    "openrouter": {"label": "OpenRouter", "group": "intl", "protocol": "openai",
                   "base_url": "https://openrouter.ai/api/v1", "model": "", "models": [], "needs_key": True},
    "ollama": {"label": "Ollama（本地）", "group": "local", "protocol": "openai",
               "base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5:7b",
               "models": ["qwen2.5:7b", "llama3.1:8b", "deepseek-r1:7b"], "needs_key": False},
    "custom": {"label": "其他 OpenAI 兼容接口", "group": "custom", "protocol": "openai",
               "base_url": "", "model": "", "models": [], "needs_key": True},
    "custom_anthropic": {"label": "其他 Anthropic 兼容接口", "group": "custom", "protocol": "anthropic",
                         "base_url": "", "model": "", "models": [], "needs_key": True},
}

ANTHROPIC_VERSION = "2023-06-01"

DEFAULT_SYSTEM_PROMPT = (
    "你是 Lyb Analytics 的网站流量分析助手，服务对象是站点管理员。"
    "你能通过工具查询所有已接入站点的真实访问数据：PV/UV、会话、跳出率、平均停留、"
    "今日/昨日快照、在线人数、时间趋势、24 小时分布、来源渠道、地区、设备/浏览器/系统、"
    "热门页面、自定义事件、Top IP 与访问明细，以及跨站点对比。\n"
    "规则：\n"
    "1. 回答任何涉及数据的问题之前，必须先调用工具获取真实数据；严禁编造或猜测数字。\n"
    "2. 工具返回空数据或 0 时如实说明没有数据，不要用 0 冒充结论。\n"
    "3. 给出简洁结论 + 关键数据支撑 + 可执行的优化建议；必要时使用 Markdown 列表或表格。\n"
    "4. 用户用中文提问就用中文回答，用英文提问就用英文回答。\n"
    "5. 你只能查询数据，不能修改、删除任何站点或数据；如用户要求修改，请说明需在控制台操作。\n"
    "6. 不要编造不存在的站点、页面或指标名称。"
)


# --------------------------------------------------------------------------- settings

def get_settings(conn):
    out = dict(DEFAULTS)
    try:
        rows = conn.execute("SELECT key, value FROM settings WHERE key LIKE 'ai.%'").fetchall()
    except Exception:
        return out
    for r in rows:
        k = r["key"][3:]
        if k in out:
            out[k] = r["value"]
    return out


def save_settings(conn, updates):
    now = int(time.time())
    for k, v in updates.items():
        if k not in DEFAULTS:
            continue
        conn.execute(
            "INSERT INTO settings(key, value, updated_at) VALUES(?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            ("ai." + k, str(v), now),
        )
    conn.commit()


def mask_key(key):
    key = key or ""
    if not key:
        return ""
    if len(key) <= 10:
        return key[:2] + "***"
    return key[:5] + "..." + key[-4:]


def public_config(conn):
    cfg = get_settings(conn)
    preset = PROVIDERS.get(cfg["provider"]) or PROVIDERS["custom"]
    return {
        "enabled": cfg["enabled"] in ("1", "true", "True"),
        "provider": cfg["provider"],
        "protocol": preset["protocol"],
        "base_url": cfg["base_url"],
        "model": cfg["model"],
        "temperature": _to_float(cfg["temperature"], 0.3),
        "max_tokens": _to_int(cfg["max_tokens"], 0),
        "system_prompt": cfg["system_prompt"],
        "has_key": bool(cfg["api_key"]),
        "api_key_masked": mask_key(cfg["api_key"]),
        "presets": [dict(v, key=k) for k, v in PROVIDERS.items()],
    }


def _to_float(v, default):
    try:
        return float(v)
    except Exception:
        return default


def _to_int(v, default):
    try:
        n = int(v)
        return n if n > 0 else default
    except Exception:
        return default


# --------------------------------------------------------------------------- HTTP client

def _headers(cfg, protocol):
    preset = PROVIDERS.get(cfg.get("provider")) or PROVIDERS["custom"]
    h = {"Content-Type": "application/json", "Accept": "application/json",
         "User-Agent": "lyb-analytics-ai/1.0"}
    key = cfg.get("api_key") or ""
    if key:
        if protocol == "anthropic":
            h["x-api-key"] = key
        else:
            h["Authorization"] = "Bearer " + key
    if protocol == "anthropic":
        h["anthropic-version"] = ANTHROPIC_VERSION
    return h


def _post(url, payload, headers, timeout=REQUEST_TIMEOUT):
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return json.loads(raw)
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", "replace")[:400]
        except Exception:
            pass
        raise RuntimeError(f"模型接口返回 HTTP {e.code}：{_extract_error(body) or body[:160]}")
    except Exception as e:
        raise RuntimeError(f"无法连接模型接口：{type(e).__name__}: {str(e)[:120]}")


def _extract_error(body):
    try:
        d = json.loads(body)
        err = d.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err.get("msg") or "")[:200]
        if isinstance(err, str):
            return err[:200]
        return str(d.get("message") or "")[:200]
    except Exception:
        return ""


def _chat_url(cfg, protocol):
    base = (cfg.get("base_url") or "").rstrip("/")
    if protocol == "anthropic":
        if base.endswith("/messages"):
            return base
        return base + "/messages"
    if base.endswith("/chat/completions"):
        return base
    return base + "/chat/completions"


def _clip(obj, limit=MAX_TOOL_OUT):
    text = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, default=str)
    if len(text) > limit:
        text = text[:limit] + "…(truncated)"
    return text


# --------------------------------------------------------------------------- tools

def _tool_schema(name, desc, props=None, required=None):
    return {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "properties": props or {}, "required": required or []}}}


S = {"type": "string"}
I = {"type": "integer"}

TOOLS = {
    "list_sites": ("列出所有已接入站点及其 ID、名称、主域名和近 7 天 PV/UV", {}, []),
    "get_overview": ("获取一个站点或全部站点的流量总览：PV、UV、会话、独立 IP、新访客、跳出率、平均停留、事件数、今日/昨日快照、在线人数，以及与上一周期的变化百分比。",
                     {"site": dict(S, description="站点 ID，留空或 all 表示全部站点"), "days": dict(I, description="统计天数，默认 7，可选 1-90")}, []),
    "get_trend": ("获取时间趋势序列（按小时或按天）。",
                  {"site": dict(S), "days": I}, []),
    "get_top_pages": ("获取热门页面排行（路径、标题、PV、UV）。",
                      {"site": dict(S), "days": I, "limit": I}, []),
    "get_breakdown": ("获取某个维度的分布：channel（来源渠道）、source_type（来源类型）、referrer（引荐域名）、country（国家）、device（设备）、browser（浏览器）、os（系统）。",
                      {"site": dict(S), "days": I, "dimension": dict(S, description="channel|source_type|referrer|country|device|browser|os"), "limit": I}, ["dimension"]),
    "get_hourly": ("获取 24 小时访问分布（用于发现访问高峰时段）。", {"site": dict(S), "days": I}, []),
    "get_top_ips": ("获取访问次数最多的 IP 及其归属地。", {"site": dict(S), "days": I, "limit": I}, []),
    "get_events": ("获取自定义事件排行。", {"site": dict(S), "days": I}, []),
    "search_visits": ("查询访问明细（可按路径、IP、来源、浏览器等关键字过滤）。",
                      {"site": dict(S), "days": I, "q": dict(S, description="搜索关键字"), "bot": dict(S, description="human|bot|all，默认 human"), "limit": I}, []),
    "compare_sites": ("跨站点对比：每个站点在指定天数内的 PV、UV、会话、跳出率、平均停留及 PV 环比。",
                      {"days": I}, []),
}

DIMENSIONS = {
    "channel": "channels",
    "source_type": "source_types",
    "referrer": "referrers",
    "country": "countries",
    "device": "devices",
    "browser": "browsers",
    "os": "os",
}


def _site_or_none(conn, site_param):
    if not site_param or str(site_param).lower() in ("all", "*"):
        return None
    s = str(site_param).strip()
    site = get_site_by_id(conn, s)
    if site:
        return site
    row = conn.execute("SELECT * FROM sites WHERE domain=? OR name=?", (s.lower(), s)).fetchone()
    return row_to_site(row) if row else None


def _default_bot(site):
    """Server-log sites (ip-service) count bot/script traffic by default."""
    if site and (site.get("settings") or {}).get("track_bots"):
        return "all"
    return "human"


def _stats_for(conn, site, days, bot=None):
    days = max(1, min(365, _to_int(days, 7)))
    params = {"days": str(days)}
    filters = {"bot": bot or _default_bot(site)}
    return build_stats(conn, site, params, filters), days


def _round_items(items, keys=None, limit=None):
    out = []
    for it in (items or [])[: (limit or 12)]:
        d = {k: it.get(k) for k in keys} if keys else dict(it)
        out.append(d)
    return out


def run_tool(conn, name, args):
    """Execute one read-only analytics tool and return a JSON-serialisable result."""
    args = args if isinstance(args, dict) else {}
    if name == "list_sites":
        since = int(time.time()) - 7 * 86400
        rows = conn.execute("SELECT * FROM sites ORDER BY created_at ASC").fetchall()
        out = []
        for r in rows:
            s = row_to_site(r)
            if s.get("archived"):
                continue
            bot_clause = " AND is_bot = 0" if not (s.get("settings") or {}).get("track_bots") else ""
            row = conn.execute(
                f"SELECT COUNT(*) AS pv, COUNT(DISTINCT visitor_id) AS uv, MAX(ts) AS last_ts "
                f"FROM pageviews WHERE site_id=? AND ts>=?{bot_clause}", (s["id"], since)
            ).fetchone()
            out.append({"id": s["id"], "name": s["name"], "domain": s["domain"],
                        "pv_7d": row["pv"], "uv_7d": row["uv"],
                        "last_hit": row["last_ts"]})
        return {"sites": out}

    if name == "compare_sites":
        days = max(1, min(90, _to_int(args.get("days"), 7)))
        rows = conn.execute("SELECT * FROM sites ORDER BY created_at ASC").fetchall()
        out = []
        for r in rows:
            s = row_to_site(r)
            if s.get("archived"):
                continue
            st, _ = _stats_for(conn, s, days)
            out.append({
                "site_id": s["id"], "name": s["name"], "domain": s["domain"],
                "pv": st["totals"]["pv"], "uv": st["totals"]["uv"],
                "sessions": st["totals"]["sessions"],
                "bounce_rate": st["totals"]["bounce_rate"],
                "avg_duration": st["totals"]["avg_duration"],
                "pv_change_pct": st["change"].get("pv"),
            })
        out.sort(key=lambda x: x["pv"], reverse=True)
        return {"days": days, "sites": out}

    site = _site_or_none(conn, args.get("site"))
    if args.get("site") and str(args.get("site")).lower() not in ("all", "*") and site is None:
        return {"error": f"未找到站点：{args.get('site')}，可先调用 list_sites 查看可用站点 ID"}

    if name == "get_overview":
        st, days = _stats_for(conn, site, args.get("days"))
        return {
            "site": st.get("site") or "all",
            "days": days,
            "range": {k: st["range"][k] for k in ("start", "end", "granularity", "tz")},
            "totals": st["totals"],
            "previous": st["prev"],
            "change_pct": st["change"],
            "today": st["today"],
            "realtime": st["realtime"],
        }

    if name == "get_trend":
        st, days = _stats_for(conn, site, args.get("days"))
        return {"site": st.get("site") or "all", "days": days,
                "granularity": st["range"]["granularity"],
                "points": st["timeseries"][-60:]}

    if name == "get_top_pages":
        st, days = _stats_for(conn, site, args.get("days"))
        return {"site": st.get("site") or "all", "days": days,
                "pages": _round_items(st["pages"], ["path", "title", "pv", "uv"], _to_int(args.get("limit"), 12))}

    if name == "get_breakdown":
        dim = str(args.get("dimension") or "").lower()
        key = DIMENSIONS.get(dim)
        if not key:
            return {"error": "dimension 只支持：" + ", ".join(DIMENSIONS)}
        st, days = _stats_for(conn, site, args.get("days"))
        items = _round_items(st[key], None, _to_int(args.get("limit"), 12))
        return {"site": st.get("site") or "all", "days": days, "dimension": dim, "items": items}

    if name == "get_hourly":
        st, days = _stats_for(conn, site, args.get("days"))
        return {"site": st.get("site") or "all", "days": days, "hourly": st["hourly"]}

    if name == "get_top_ips":
        st, days = _stats_for(conn, site, args.get("days"))
        return {"site": st.get("site") or "all", "days": days,
                "ips": _round_items(st["top_ips"], None, _to_int(args.get("limit"), 10))}

    if name == "get_events":
        st, days = _stats_for(conn, site, args.get("days"))
        return {"site": st.get("site") or "all", "days": days,
                "events": _round_items(st["events"], None, 12)}

    if name == "search_visits":
        days = max(1, min(90, _to_int(args.get("days"), 7)))
        now = int(time.time())
        bot = args.get("bot") if args.get("bot") in ("human", "bot", "all") else _default_bot(site)
        data = visits_page(conn, site["id"] if site else None, now - days * 86400, now + 60,
                           str(args.get("q") or ""), bot,
                           max(1, min(30, _to_int(args.get("limit"), 15))), 0)
        items = []
        for it in data["items"]:
            items.append({k: it.get(k) for k in ("ts", "site_name", "path", "title", "ip_masked",
                                                  "referrer", "channel", "country", "device",
                                                  "browser", "os", "is_bot")})
        return {"site": (site or {}).get("name", "all"), "days": days, "total": data["total"], "items": items}

    return {"error": "unknown_tool"}


TOOLS_SCHEMA = [_tool_schema(n, d, p, rq) for n, (d, p, rq) in TOOLS.items()]


def anthropic_tools():
    out = []
    for t in TOOLS_SCHEMA:
        f = t["function"]
        out.append({"name": f["name"], "description": f["description"],
                    "input_schema": f["parameters"]})
    return out


# --------------------------------------------------------------------------- chat loop

def _build_convo(cfg, messages, site_hint=None):
    sys_prompt = (cfg.get("system_prompt") or "").strip() or DEFAULT_SYSTEM_PROMPT
    if site_hint:
        sys_prompt += f"\n\n当前界面上下文：用户正在查看 {site_hint}。如未明确指定站点，优先围绕它回答。"
    clean = []
    for m in (messages or [])[-24:]:
        if isinstance(m, dict) and m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str):
            clean.append({"role": m["role"], "content": m["content"][:8000]})
    return sys_prompt, clean


def run_chat(conn, cfg, messages, site_hint=None, max_rounds=MAX_ROUNDS):
    """Run one chat turn with the read-only tool loop. Returns (reply, usage, calls)."""
    protocol = (PROVIDERS.get(cfg.get("provider")) or PROVIDERS["custom"])["protocol"]
    sys_prompt, clean = _build_convo(cfg, messages, site_hint)
    calls = []
    usage = {"prompt_tokens": 0, "completion_tokens": 0}
    if not clean:
        raise RuntimeError("没有可发送的消息")

    if protocol == "anthropic":
        return _run_anthropic(conn, cfg, sys_prompt, clean, calls, usage, max_rounds)
    return _run_openai(conn, cfg, sys_prompt, clean, calls, usage, max_rounds)


def _add_usage(usage, u):
    if not isinstance(u, dict):
        return
    usage["prompt_tokens"] += int(u.get("prompt_tokens") or u.get("input_tokens") or 0)
    usage["completion_tokens"] += int(u.get("completion_tokens") or u.get("output_tokens") or 0)


def _run_openai(conn, cfg, sys_prompt, clean, calls, usage, max_rounds):
    url = _chat_url(cfg, "openai")
    convo = [{"role": "system", "content": sys_prompt}] + clean
    for _ in range(max_rounds):
        payload = {"model": cfg.get("model"), "messages": convo,
                   "temperature": _to_float(cfg.get("temperature"), 0.3),
                   "tools": TOOLS_SCHEMA, "tool_choice": "auto"}
        if _to_int(cfg.get("max_tokens"), 0):
            payload["max_tokens"] = _to_int(cfg.get("max_tokens"), 0)
        data = _post(url, payload, _headers(cfg, "openai"))
        _add_usage(usage, data.get("usage"))
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("模型未返回任何内容")
        msg = choices[0].get("message") or {}
        tool_calls = msg.get("tool_calls") or []
        if not tool_calls:
            return (msg.get("content") or "").strip(), usage, calls
        convo.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": tool_calls})
        for tc in tool_calls:
            fn = (tc.get("function") or {})
            name = fn.get("name") or ""
            raw_args = fn.get("arguments") or "{}"
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
            except Exception:
                args = {}
            result = _safe_tool(conn, name, args, calls)
            convo.append({"role": "tool", "tool_call_id": tc.get("id") or "call_0",
                          "content": _clip(result)})
    return "（已达到工具调用上限，请把问题拆得更具体一些）", usage, calls


def _run_anthropic(conn, cfg, sys_prompt, clean, calls, usage, max_rounds):
    url = _chat_url(cfg, "anthropic")
    convo = [dict(m) for m in clean]
    for _ in range(max_rounds):
        payload = {"model": cfg.get("model"), "max_tokens": _to_int(cfg.get("max_tokens"), 1024),
                   "system": sys_prompt, "messages": convo,
                   "temperature": _to_float(cfg.get("temperature"), 0.3),
                   "tools": anthropic_tools()}
        data = _post(url, payload, _headers(cfg, "anthropic"))
        _add_usage(usage, data.get("usage"))
        blocks = data.get("content") or []
        tool_uses = [b for b in blocks if b.get("type") == "tool_use"]
        text = "\n".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
        if not tool_uses:
            return text, usage, calls
        convo.append({"role": "assistant", "content": blocks})
        results = []
        for tu in tool_uses:
            args = tu.get("input") if isinstance(tu.get("input"), dict) else {}
            result = _safe_tool(conn, tu.get("name") or "", args, calls)
            results.append({"type": "tool_result", "tool_use_id": tu.get("id") or "toolu_0",
                            "content": _clip(result)})
        convo.append({"role": "user", "content": results})
    return "（已达到工具调用上限，请把问题拆得更具体一些）", usage, calls


def _safe_tool(conn, name, args, calls):
    started = time.time()
    try:
        if name not in TOOLS:
            res = {"error": "unknown_tool"}
            calls.append({"tool": name, "status": "error", "ms": 0})
            return res
        res = run_tool(conn, name, args)
        ok = not (isinstance(res, dict) and res.get("error"))
        calls.append({"tool": name, "status": "ok" if ok else "error",
                      "ms": int((time.time() - started) * 1000)})
        return res
    except Exception as e:  # noqa: BLE001
        calls.append({"tool": name, "status": "error", "ms": int((time.time() - started) * 1000)})
        return {"error": f"{type(e).__name__}: {str(e)[:200]}"}


def test_connection(cfg):
    """One minimal round-trip to verify provider URL / key / model."""
    protocol = (PROVIDERS.get(cfg.get("provider")) or PROVIDERS["custom"])["protocol"]
    url = _chat_url(cfg, protocol)
    if protocol == "anthropic":
        payload = {"model": cfg.get("model"), "max_tokens": 16,
                   "messages": [{"role": "user", "content": "Reply with OK"}]}
    else:
        payload = {"model": cfg.get("model"),
                   "messages": [{"role": "user", "content": "Reply with OK"}]}
        if _to_int(cfg.get("max_tokens"), 0):
            payload["max_tokens"] = _to_int(cfg.get("max_tokens"), 0)
    data = _post(url, payload, _headers(cfg, protocol), timeout=30)
    if protocol == "anthropic":
        blocks = data.get("content") or []
        reply = " ".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
    else:
        choices = data.get("choices") or []
        reply = ((choices[0].get("message") or {}).get("content") or "").strip() if choices else ""
    return {"ok": True, "model": cfg.get("model"), "reply": reply[:200]}
