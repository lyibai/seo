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

## 健康检查

`GET /api/health` → `{"ok":true,"version":"1.0.0","time":...,"name":"Lyb Analytics"}`
