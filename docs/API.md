# API 参考

所有接口返回 JSON（导出接口返回 CSV）。除 `/api/health`、`/api/auth/login`、`/api/collect` 外均需登录会话 Cookie。

## 采集

### `POST /api/collect`

请求体为 JSON（`Content-Type: text/plain` 或 `application/json` 均可），成功返回 `204`。

页面浏览：

```json
{
  "s": "wa_sitekey",
  "t": "pageview",
  "sid": "会话ID(8-32位字母数字)",
  "vid": "匿名访客ID(12-40位)",
  "pid": "页面浏览ID(8-40位，幂等主键)",
  "u": "https://example.com/blog?utm_source=google&utm_medium=cpc",
  "r": "https://www.google.com/",
  "ti": "页面标题",
  "sc": "1920x1080",
  "lg": "zh-CN"
}
```

停留心跳：`{"s":"...","t":"ping","pid":"...","d":45000,"e":1}`

自定义事件：`{"s":"...","t":"event","n":"signup","pr":{"plan":"pro"},"u":"..."}`

错误码：`403 origin_not_allowed`（域名不在站点白名单）、`404 unknown_site`、`413 too_large`、`204`（限流/机器人事件静默丢弃）。

## 认证

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/auth/login` | `{username, password}`，成功设置 `seo_session` Cookie（HttpOnly、SameSite=Lax、7 天） |
| POST | `/api/auth/logout` | 退出登录 |
| GET | `/api/auth/me` | `{user}` 或 `{user:null}` |
| POST | `/api/auth/password` | `{current_password, new_password}`；成功后所有会话失效 |

## 站点

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/sites` | 列表，含 `stats_7d{pv,uv}`、`last_hit`、`active`、`settings` |
| POST | `/api/sites` | `{name, domain, aliases, timezone, settings}`；域名重复返回 409 |
| GET | `/api/sites/{id}` | 单站点 |
| PATCH | `/api/sites/{id}` | 部分更新；`settings` 整体替换 |
| DELETE | `/api/sites/{id}` | 删除站点及其全部数据 |
| GET | `/api/sites/{id}/verify` | `{verified, active, hits_24h, last_hit}` |
| GET | `/api/sites/{id}/export?type=pageviews\|events&days=30\|from=&to=` | 导出 CSV（含 device/os/browser/source_type/is_bot/ip 等列，最多 10 万行） |
| POST | `/api/sites/{id}/clear` | 清空站点数据，请求体 `{"confirm":"DELETE"}` |

## 统计

### `GET /api/stats?site=all|{id}&days=7` 或 `from=YYYY-MM-DD&to=YYYY-MM-DD`

可选参数：`tz`（IANA 时区，默认站点时区）、`granularity=hour|day`、`bot=human|bot|all`、`path/country/device/browser/os/channel/source_type/ref_host/utm_source/utm_campaign`。

响应结构：

```json
{
  "site": {"id": "...", "name": "...", "domain": "..."},
  "range": {"start": 0, "end": 0, "prev_start": 0, "prev_end": 0, "granularity": "day", "tz": "Asia/Shanghai"},
  "totals": {"pv": 0, "uv": 0, "unique_ips": 0, "new_visitors": 0, "sessions": 0, "bounce_rate": 0, "avg_duration": 0, "views_per_session": 0, "events": 0},
  "prev": {"...": "上一周期同结构"},
  "change": {"pv": 12.3, "uv": null},
  "today": {"today": {}, "yesterday": {}, "change": {}},
  "hourly": [0, 0, 0],
  "timeseries": [{"t": 0, "pv": 0, "uv": 0, "sessions": 0}],
  "pages": [{"path": "/", "pv": 0, "uv": 0, "sessions": 0, "avg_duration": 0, "share": 100}],
  "referrers": [], "channels": [], "source_types": [],
  "countries": [], "cities": [], "devices": [], "browsers": [], "os": [],
  "events": [{"name": "signup", "count": 0, "uv": 0, "last_ts": 0}],
  "top_ips": [{"ip": "", "ip_masked": "", "pv": 0, "uv": 0, "last_ts": 0, "country": "", "city": ""}],
  "sources": [], "campaigns": [],
  "realtime": {"active_5m": 0, "views_30m": 0, "uv_30m": 0, "sessions_30m": 0, "pages": [], "recent": []}
}
```

### `GET /api/visits?site=all|{id}&bot=human|bot|all&q=&limit=50&offset=0&days=7`

返回 `{total, limit, offset, items:[{ts, site_id, site_name, ip, ip_masked, path, title, referrer, ref_host, channel, source_type, country, city, device, os, browser, ua, is_bot, is_new, duration_ms, visitor_id, session_id}]}`；`limit` 最大 200。

## 账号认证与两步验证

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/auth/login` | `{"username","password"}`；开启 TOTP 时返回 `{"mfa_required": true}` |
| POST | `/api/auth/mfa/verify` | `{"code": "123456" 或恢复码}`，验证后会话才可访问其他接口 |
| GET | `/api/auth/me` | 已登录返回 `{user}`；待二次验证返回 `{user:null, mfa_required:true}` |
| GET | `/api/auth/security` | `{totp_enabled, recovery_codes_left, passkeys}` |
| POST | `/api/auth/mfa/setup` | 生成 TOTP 密钥与 `otpauth://` 链接（尚未启用），前端据此渲染二维码 |
| POST | `/api/auth/mfa/enable` | `{"secret","code"}`，启用并返回 10 个一次性恢复码 |
| POST | `/api/auth/mfa/disable` | `{"code"}`，关闭 TOTP（需当前动态码或恢复码） |
| POST | `/api/auth/mfa/recovery` | `{"code"}`，重新生成恢复码 |
| POST | `/api/auth/password` | `{"current_password","new_password"}`；至少 8 位且不能纯数字/纯字母 |
| GET | `/api/auth/passkeys` | 当前账号的通行密钥列表 `{passkeys:[{id,credential_id,name,provider,aaguid,alg,transports,created_at,last_used_at}], rp_id, user_handle}`；`provider` 由 AAGUID 识别（iCloud 钥匙串、Google 密码管理器、Windows Hello、1Password 等），`rp_id`/`user_handle` 供浏览器用 WebAuthn Signal API 同步设备上的通行密钥 |
| POST | `/api/auth/passkeys/register/options` | 生成 WebAuthn 注册参数（challenge、rp、user、excludeCredentials） |
| POST | `/api/auth/passkeys/register` | `{"credential","name"}`，校验并保存 ES256/RS256 通行密钥 |
| DELETE | `/api/auth/passkeys/{id}` | 移除通行密钥 |
| POST | `/api/auth/passkeys/login/options` | 生成无密码登录参数（空 allowCredentials，使用可发现凭据） |
| POST | `/api/auth/passkeys/login` | `{"credential"}`，验证断言后直接建立已通过两步验证的会话 |
| POST | `/api/auth/passkeys/mfa/options` | 已通过密码、等待两步验证的会话获取验证参数（限定本人通行密钥） |
| POST | `/api/auth/passkeys/mfa/verify` | `{"credential"}`，用通行密钥替代 TOTP 动态码完成两步验证 |

密码哈希为 PBKDF2-SHA256（210000 轮），连续 5 次失败锁定 15 分钟；会话 Cookie `seo_session` 为 HttpOnly + SameSite=Lax + Secure(HTTPS)。

登录安全加固：

- **两步验证防爆破**：等待两步验证的半登录会话只保留 10 分钟；同一账号 15 分钟内输错 5 次动态码/通行密钥即作废该会话（`429 too_many_attempts`），需重新输入密码。
- **动态码防重放**：同一 TOTP 时间片只能用一次（`users.totp_last_counter`），登录、关闭两步验证、重新生成恢复码和 AI 确认均适用。
- **会话轮换**：通过两步验证后作废原会话、签发新 Token；改密码会注销全部会话；开启/关闭两步验证、删除通行密钥会注销其它设备。
- **防账号探测**：不存在的用户名同样执行一次 PBKDF2；账号被锁定与按频率限流返回相同的 `429 rate_limited`。
- **会话内二次校验限次**：改密码的当前密码、关闭两步验证/重新生成恢复码的动态码，15 分钟内错 5 次即 `429`。
- **已开启两步验证时**，`mfa/enable` 拒绝覆盖（`mfa_already_enabled`），必须先用当前动态码关闭。
- **无密码通行密钥登录**要求设备完成用户验证（指纹/面容/PIN，UV 标志）；作为第二因素时只需在场确认。
- **`/api/auth/*` 写操作**也校验 `Origin`，防登录 CSRF。
- **客户端 IP**：只有直连来源是本机/内网反向代理时才采信 `X-Real-IP` / `X-Forwarded-For`（取最后一跳）；`CF-Connecting-IP` / `True-Client-IP` 仅在设置 `SEO_TRUST_CDN_HEADERS=1`（站点经 Cloudflare 等 CDN 回源）时采信，防止伪造请求头绕过按 IP 限流、污染审计和访客 IP。

通行密钥（Passkey / WebAuthn）基于纯标准库实现（`backend/webauthn.py`）：CBOR 解析、COSE 公钥解析、ES256（P-256 ECDSA）与 RS256 验签、一次性 challenge（5 分钟过期）。注册/登录均校验 `clientDataJSON` 的类型、challenge、origin 与 `rpIdHash`，断言校验签名并检查签名计数器；仅支持 `webauthn.create` / `webauthn.get`，不信任证明链（attestation 仅用于自证）。RP ID 默认取请求 Host（可用 `SEO_RP_ID`、`SEO_ORIGIN` 覆盖）。

设备与服务器保持一致：设置页每次加载通行密钥列表后调用 `PublicKeyCredential.signalAllAcceptedCredentials`，登录时服务器返回 `unknown_passkey` 或注册在服务器端失败时调用 `signalUnknownCredential`，让 iCloud 钥匙串 / Google 密码管理器等删除已不在系统中的"孤儿"通行密钥（浏览器不支持时自动跳过）。

## 登录页 Cookie 声明

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/public/cookie-notice` | 无需登录。开启时返回 `{enabled:true, text, version}`，关闭时返回 `{enabled:false}` |
| GET | `/api/settings/cookie-notice` | `{enabled, text, default_text, version}`；`text` 为空表示使用默认文字 |
| PUT | `/api/settings/cookie-notice` | `{"enabled","text","reprompt"}`；文字最多 500 字。修改文字或 `reprompt:true` 时 `version+1`，所有访客会重新看到一次 |

登录页底部悬浮显示声明；访客点击「同意并继续」后，把当前 `version` 记在浏览器 `localStorage`（键 `lyb_cookie_notice`），并写一份同名的一方 Cookie 作为备用（1 年，SameSite=Lax）。版本一致就不再显示。默认开启，可在「设置 → 登录页 Cookie 声明」关闭。

## AI 助手（仅管理员）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/ai/config` | 读取配置（API Key 脱敏为 `sk-xx...abcd`，附服务商预设、`allow_upload`、`max_upload_mb`） |
| PUT | `/api/ai/config` | 更新 `enabled/provider/base_url/model/api_key/temperature/max_tokens/system_prompt/allow_upload/max_upload_mb`；`clear_key:true` 清除 Key |
| POST | `/api/ai/test` | 验证连通性；可带未保存的 `provider/base_url/model/api_key` 覆盖值 |
| POST | `/api/ai/models` | 拉取服务商模型列表（同样可带未保存的覆盖值） |
| POST | `/api/ai/stop` | `{"request_id"}` 中止进行中的对话请求（同时断开上游连接），被中止的请求返回 409 `ai_cancelled` |
| POST | `/api/ai/chat` | `{"messages":[{role,content}],"site":"all|{id}","mode":"chat|agent","request_id"?}` → `{reply, calls, usage, model, mode, pending, request_id}` |
| POST | `/api/ai/upload` | `{"name","data"(base64 或 data URL)}` → `{filename, kind, chars, truncated, content}`；解析 txt/md/csv/tsv/json/log/xml/yaml/html + xlsx + docx + pdf（纯标准库），单文件上限由 `max_upload_mb`（1–20，默认 5）控制 |
| POST | `/api/ai/confirm/options` | `{"token","passkey":true?}` → `{methods:{totp,passkey}, passkey?}`：确认卡可用的一次性身份校验方式 |
| POST | `/api/ai/confirm` | `{"token","code"? 或 "credential"?}`：校验通过后执行整张操作卡，返回 `{results:[{tool,label,summary,ok,result\|error}], verified_by}` |
| POST | `/api/ai/cancel` | `{"token"}` 取消待确认操作卡（同样单次使用） |

- **对话模式（`mode=chat`）**：不向模型提供任何工具，仅基于上下文对话。
- **Agent 模式（`mode=agent`）**：只读查询工具自动执行：`list_sites / get_overview / get_trend / get_top_pages / get_breakdown / get_hourly / get_top_ips / get_events / search_visits / compare_sites`；管理类写工具（`create_site / update_site / clear_site_data`）**不会在模型循环内执行**，而是汇总成一张待确认操作卡（`pending.token` + actions，最多 10 项，15 分钟有效，存 `ai_pending` 表，token 只存哈希、单次使用）。
- **确认身份校验（强制）**：确认时必须提供 6 位动态码 / 恢复码或通行密钥；账号两者都未配置时返回 403 `stepup_setup_required`；10 分钟内失败 5 次返回 429 `too_many_attempts`。每项执行结果单独写审计。执行结果通过控制台同一套校验逻辑写库并记录 `audit_log`（`ai_actions_confirmed`）。
- 模型永远拿不到 SQL，也不能绕过确认卡直接修改数据。

## IP 归属地（仅管理员）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/geo/status` | 离线库状态（版本文件、大小、更新时间）、在线兜底接口、缓存条数、已定位 / 未定位行数 |
| GET | `/api/geo/lookup?ip=` | 查询单个 IP（不写入访问数据） |
| POST | `/api/geo/backfill` | 后台补全历史无归属地的访问记录 |
| POST | `/api/geo/update-db` | 立即重新下载 ip2region 离线库 |
| GET | `/api/visitor?id=&site=` | 单个访客的访问路径（时间线、首末次访问、归属地） |

统计接口新增：`regions / cities / isps / languages / screens / entry_pages / exit_pages / visitor_types / geo_coverage`；筛选参数新增 `region / city / isp / lang / source_type`。

## 转化目标与漏斗（仅管理员）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/sites/{id}/goals?days=` | 目标转化（`sessions / visitors / rate / change / rate_change`）+ 漏斗定义列表 |
| POST / PUT / DELETE | `/api/sites/{id}/goals[/{gid}]` | `{name, kind: page或event, match: exact/prefix/contains, value}`，每站点最多 50 个 |
| POST / PUT / DELETE | `/api/sites/{id}/funnels[/{fid}]` | `{name, steps:[{kind, match, value, label}]}`，2–8 步，每站点最多 30 个 |
| GET | `/api/sites/{id}/funnels/{fid}/report?days=` | 每步 `sessions / visitors / of_first / of_prev / drop / median_seconds` 与整体 `conversion` |
| POST | `/api/sites/{id}/funnels/preview?days=` | 不保存，按传入步骤计算 |

## 性能与错误（仅管理员）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/perf?site=&days=&device=` | Web Vitals 75 分位、评级分布、最慢页面、每日趋势、按设备 |
| GET | `/api/errors?site=&days=&kind=` | `kind` 为空 = JS / Promise / 资源 / 5xx；`404` = 页面不存在；按指纹分组 |
| GET | `/api/errors/samples?site=&fp=` | 某组错误最近 20 条明细 |

采集：`POST /api/collect` 新增 `t:"perf"`（`pid, ttfb, fcp, lcp, inp, cls, load`）与 `t:"error"`（`k: js/promise/resource/404, m, src, ln, cn`）。机器人不记录；同一访客同一错误 1 分钟内只记一次；每站点每小时最多 5000 条；性能与错误数据最多保留 90 天。`/api/collect/batch` 的 hit 可带 `st`（HTTP 状态码），404 / 5xx 记为诊断数据而不计入浏览。

`GET /api/stats` 新增 `compare=prev|yoy`，返回 `compare.timeseries`（与当前序列逐点对齐）；`yoy` 时 `prev / change` 改为去年同期。

## 告警与报告（仅管理员）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/notify` | 通知渠道（地址/密钥脱敏）、SMTP（不含密码）、告警规则、报告设置 |
| POST / PUT / DELETE | `/api/notify/channels[/{ch_id}]` | `{type: wecom/dingtalk/feishu/slack/webhook/email, name, url, secret, to, enabled}`；Webhook 必须是 https 公网地址 |
| POST | `/api/notify/channels/{ch_id}/test` | 发送测试消息 |
| PUT | `/api/notify/smtp` | `{host, port, security: ssl/starttls/none, user, password, from}` |
| POST / PUT / DELETE | `/api/alerts[/{id}]` | `{kind: traffic_drop/traffic_spike/no_data/error_spike/slow_lcp, site_id, threshold, window_h, min_base, cooldown_h, channels, enabled}` |
| POST | `/api/alerts/{id}/check` | 立即计算，不发送 |
| GET | `/api/alerts/history` | 告警与恢复记录（含投递结果） |
| PUT | `/api/reports/config` | `{enabled, period: daily/weekly/monthly, weekday, hour, tz, site, channels, ai_summary}` |
| GET | `/api/reports`、`/api/reports/{id}` | 报告列表 / 内容 |
| POST | `/api/reports/generate` | `{period, site, send, ai_summary}` 立即生成（`send:true` 时发送） |

AI 助手新增只读工具：`get_goals / get_funnel / get_performance / get_errors`。

## 服务端日志批量采集

`POST /api/collect/batch`（无需登录，同 `site token` 校验）：

```json
{"hits":[{"s":"wa_...","h":"ip.lyb-world.com","p":"/","ts":1797390000,"ip":"203.0.113.9","ua":"curl/8.4.0","r":"","pid":"<24位幂等ID>"}]}
```

单次最多 500 条、请求体不超过 64 KB（超过返回 413，应减半重发，不要原样重试）；`pid` 相同自动去重；`h` 必须属于该站点域名/别名。适用于 ip-service 等无浏览器脚本的 API 站点（见 `scripts/log_shipper.py`）。

## 健康检查

`GET /api/health` → `{"ok":true,"version":"1.0.0","time":...,"name":"Lyb Analytics"}`
