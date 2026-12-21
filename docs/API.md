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
| GET | `/api/auth/passkeys` | 当前账号的通行密钥列表 `{passkeys:[{id,name,alg,transports,created_at,last_used_at}]}` |
| POST | `/api/auth/passkeys/register/options` | 生成 WebAuthn 注册参数（challenge、rp、user、excludeCredentials） |
| POST | `/api/auth/passkeys/register` | `{"credential","name"}`，校验并保存 ES256/RS256 通行密钥 |
| DELETE | `/api/auth/passkeys/{id}` | 移除通行密钥 |
| POST | `/api/auth/passkeys/login/options` | 生成无密码登录参数（空 allowCredentials，使用可发现凭据） |
| POST | `/api/auth/passkeys/login` | `{"credential"}`，验证断言后直接建立已通过两步验证的会话 |
| POST | `/api/auth/passkeys/mfa/options` | 已通过密码、等待两步验证的会话获取验证参数（限定本人通行密钥） |
| POST | `/api/auth/passkeys/mfa/verify` | `{"credential"}`，用通行密钥替代 TOTP 动态码完成两步验证 |

密码哈希为 PBKDF2-SHA256（210000 轮），连续 5 次失败锁定 15 分钟；会话 Cookie `seo_session` 为 HttpOnly + SameSite=Lax + Secure(HTTPS)。

通行密钥（Passkey / WebAuthn）基于纯标准库实现（`backend/webauthn.py`）：CBOR 解析、COSE 公钥解析、ES256（P-256 ECDSA）与 RS256 验签、一次性 challenge（5 分钟过期）。注册/登录均校验 `clientDataJSON` 的类型、challenge、origin 与 `rpIdHash`，断言校验签名并检查签名计数器；仅支持 `webauthn.create` / `webauthn.get`，不信任证明链（attestation 仅用于自证）。RP ID 默认取请求 Host（可用 `SEO_RP_ID`、`SEO_ORIGIN` 覆盖）。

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

## 服务端日志批量采集

`POST /api/collect/batch`（无需登录，同 `site token` 校验）：

```json
{"hits":[{"s":"wa_...","h":"ip.lyb-world.com","p":"/","ts":1797390000,"ip":"203.0.113.9","ua":"curl/8.4.0","r":"","pid":"<24位幂等ID>"}]}
```

单次最多 500 条；`pid` 相同自动去重；`h` 必须属于该站点域名/别名。适用于 ip-service 等无浏览器脚本的 API 站点（见 `scripts/log_shipper.py`）。

## 健康检查

`GET /api/health` → `{"ok":true,"version":"1.0.0","time":...,"name":"Lyb Analytics"}`
