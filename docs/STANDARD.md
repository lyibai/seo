# Lyb Analytics 实现标准（多站点扩展版）

> 版本 2.0 · 对标《网站分析实现标准》v1.0（`lyibai/dev-standards/web-analytics/STANDARD.md`）
> 本文档说明本项目（`lyibai/seo`，部署域名 `seo.lyb-world.com`）的实现口径，以及因「多站点 + 独立分析站」场景对原始标准所做的扩展与取舍。

## 1. 目标与原则

用最小代价回答四个问题：**多少人来了（PV/UV）、从哪来（来源/地区）、用什么（设备/系统/浏览器）、看了什么（页面排行）**，并且在一套后台里管理自己部署的全部网站。

五条原则（与原始标准一致）：

1. **不影响主流程。** 追踪脚本异步加载（`defer`），上报使用 `sendBeacon` / `keepalive fetch`，采集落在独立分析站的 `/api/collect`，与分析站点自身页面请求完全解耦；失败静默，不影响被统计站点。
2. **只记录真实发生的访问。** 不估算、不补造；上游字段（如 GeoIP、国家）缺失时留空，前端显示「—」。
3. **UV 按访客，不按 IP。** 同一 IP 的不同浏览器/设备视为不同访客。
4. **隐私默认收敛。** 只采集分析必需字段；IP 默认脱敏展示；保留期与行数上限自动清理。
5. **前端复用统一设计系统。** 使用 Morya UI（Vue 3）组件与 `--m-*` 设计令牌，不另造一套视觉语言；图表使用 ECharts。

## 2. 架构

```
被统计站点页面
  └─ <script defer src="https://seo.lyb-world.com/t.js" data-site="wa_xxx">
        │ 页面浏览 / SPA 路由 / 停留时长 / 自定义事件 / 出站点击
        ▼  POST /api/collect（text/plain，sendBeacon）
分析站后端（Python 3 标准库，无第三方依赖）
  ├─ 校验：site key、域名白名单（Origin/Referer）、限流、Bot 标记、启用开关、排除路径
  ├─ 分类：UA → 设备/系统/浏览器；Referer + UTM → 渠道/来源类型；IP → 国家/地区
  ├─ 访客：浏览器本地匿名 ID（localStorage vv_id，1 年）→ 缺失时回退 salted IP+UA 哈希
  ▼
SQLite（WAL，独立文件 analytics.db）
  ├─ pageviews / events / sites / users / sessions / audit_log
  └─ 后台留存线程：保留期 + 单站点行数上限
  ▼
管理端（Cookie 会话鉴权）→ /api/stats /api/visits /api/sites /api/export /api/clear
  ▼
Vue 3 + Morya UI + ECharts 控制台
```

与原始标准的差异：原始标准面向**单站点业务内置中间件**；本项目是**多站点独立分析站**，因此采集端由「服务端中间件 + 同源 Cookie」改为「跨站追踪脚本 + site key + localStorage 匿名标识」，其余口径保持一致。

## 3. 采集

### 3.1 匿名访客标识

- 浏览器本地生成 32 位随机 `vid`，存于 `localStorage.__lyb_vid`，有效期 1 年，随每次上报发送，作为 `visitor_id`。
- 无 `vid`（禁用存储、旧数据、脚本客户端）时回退 `sha256(secret + UTC 日期 + site_id + IP + UA)` 前 16 位；按天轮换，因此跨天 UV 为近似值（隐私优先取舍）。
- **取舍说明**：原始标准使用 `HttpOnly` 的 `vv_id` Cookie。由于追踪脚本运行在其它域名下，分析站设置的 Cookie 属于第三方 Cookie，现代浏览器默认拦截；因此改用站点本地匿名随机 ID，效果等价且不依赖第三方 Cookie。

### 3.2 计入与过滤

- 只接受显式 `POST /api/collect`（追踪脚本触发），天然只统计真实页面浏览；`/api/*`、静态资源、健康检查不会被采集。
- **域名白名单**：每个站点配置主域名及别名；`Origin`（或 `Referer`）不属于该站点的上报返回 403，防止 site key 被其它站盗用。主域名的 `www.` 自动放行。
- **机器人**：已知爬虫/脚本 UA 入库时标记 `is_bot=1`，默认统计（PV/UV/会话/页面/趋势等）全部排除，可在「访问明细」按机器人筛选查看；事件上报直接忽略机器人。
- **限流**：按 IP 令牌桶（约 240 次/分钟，突发 80），超限静默丢弃（204）。
- **开关**：站点 `settings.enabled=false` 时完全停止采集与统计；`settings.exclude_paths` 支持按路径前缀排除（如 `/admin`、`/api`）。
- **去重**：页面浏览使用客户端生成的 `pid` 作为主键，`INSERT` 前检查重复，重试/重复上报不会重复计数。

### 3.3 字段

每条页面浏览记录包含：`ts`、`ip`、`ua`、`country/region/city`、`path/title`、`referrer/ref_host`、`visitor_id/session_id`、`device/os/browser`、`source_type`（direct/search/social/external）、`channel`（Direct/Organic Search/Paid Search/Organic Social/Paid Social/Referral/Email/Display）、`is_bot`、`is_new`（该访客在该站点的首次访问）、`utm_*`、`screen/lang/hostname`、`duration_ms`、`engaged`。

- 设备：desktop / mobile / tablet；系统：Windows/macOS/iOS/Android/Linux/ChromeOS；浏览器：Chrome/Safari/Edge/Firefox/Opera/Samsung Internet 等，均为标准库正则实现，无三方 UA 库依赖。
- 地点：优先读取 CDN 头（`CF-IPCountry`/`CF-IPRegion`/`CF-IPCity`、Vercel 同类头）；可选配置 MaxMind `GeoLite2-City.mmdb`（`GEOIP_DB` 环境变量）；查不到留空不臆造。
- 停留时长：页面加载后每 20 秒、以及隐藏/离开时上报 `ping`，服务端取最大值并标记 `engaged`（停留 ≥3 秒或有滚动/点击/按键/事件）；会话平均停留与跳出率由页面浏览记录聚合得到（扩展指标）。

## 4. 存储与迁移

- SQLite 独立文件（默认 `analytics.db`，WAL 模式），不与业务库混用。
- `db.migrate()` 幂等迁移：逐表读取 `PRAGMA table_info`，缺失列才 `ALTER TABLE ADD COLUMN`，旧库原地升级不丢数据；`meta.schema_version` 记录当前版本（2）。
- 保留期：全局默认 365 天（`SEO_RETENTION_DAYS`），站点 `settings.retention_days` 可覆盖（1–1095，代码硬上限 1095 天）。单站点行数上限默认 300,000（`SEO_MAX_ROWS_PER_SITE`）。后台线程每 30 分钟清理一次。
- 所有写入都在独立采集请求中完成并包裹异常处理，写完即返回；清理任务异常不会影响服务。

## 5. 统计口径

| 指标 | 口径 |
|---|---|
| 今日 PV / UV / 独立 IP / 新访客 | 站点本地时区当天 00:00 起；UV 按 `visitor_id`；独立 IP 按 `ip` 去重；新访客 `is_new=1` 求和 |
| 昨日 PV/UV/… | 同口径，用于今日卡片环比 |
| 在线人数 | 最近 5 分钟内出现的不重复访客数 |
| 在线浏览量 / 访客（30 分钟） | 最近 30 分钟页面浏览与访客 |
| 时间范围 PV/UV/会话/独立 IP/新访客/事件数 | 所选范围聚合；默认排除机器人；附上一周期环比 |
| 跳出率 | 会话仅 1 次浏览且停留 <10 秒且未标记 engaged 的会话占比 |
| 平均停留 | 会话累计停留时长平均值（仅统计有上报时长的会话） |
| 趋势 | 范围 ≤ 2 天按小时，否则按天；按站点时区对齐并补齐零值桶 |
| 24 小时分布 | 所选范围内按站点本地小时聚合的浏览量（24 桶） |
| 地区分布 | 国家/地区码聚合（含中文名与旗帜），城市 Top 30 |
| Top IP | 按 IP 聚合浏览量/访客/最近访问/归属地，Top 15；界面默认脱敏 |
| 页面排行 | 按 `path` 聚合 PV/UV/会话/平均停留/占比；全部站点视图附带站点列 |
| 设备 / 系统 / 浏览器 / 渠道 / 来源类型 / UTM / 事件 | 各自维度 Top N，返回原始数量与占比（占比由查询层计算） |

所有分组默认取前 N（8–60），避免响应过长；所有统计接口需管理员登录。

## 6. 接口

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/api/collect` | 公开采集入口（site key + 域名白名单 + 限流） |
| POST | `/api/auth/login` / `logout` / `password` | 登录、退出、修改密码 |
| GET | `/api/sites`、POST `/api/sites` | 站点列表（含 7 天 PV/UV、最近访问）与创建 |
| GET/PATCH/DELETE | `/api/sites/{id}` | 站点详情、更新、删除（级联删除数据） |
| GET | `/api/sites/{id}/verify` | 是否收到数据、24 小时浏览量、最近一次访问 |
| GET | `/api/sites/{id}/export?type=pageviews\|events` | CSV 导出（最多 10 万行，按当前时间范围） |
| POST | `/api/sites/{id}/clear` | 清空站点数据（需 `confirm=DELETE` 二次确认） |
| GET | `/api/stats?site=all\|{id}&days=\|from=&to=` | 完整聚合统计（今日、环比、趋势、渠道、地区、Top IP、事件等） |
| GET | `/api/visits?site=&bot=human\|bot\|all&q=&limit=&offset=` | 访问明细分页、关键词搜索、真人/机器人筛选 |
| GET | `/api/health` | 健康检查 |

## 7. 前端

- 技术栈：Vue 3 + Vite + Morya UI（按需子路径导入）+ ECharts；样式基于 Morya 设计令牌（`--m-color-*`、`--m-radius-*`），支持亮/暗主题。
- 页面：总览/站点看板、站点管理、访问明细、接入指南、设置、登录。
- 内容：今日指标条、KPI 卡（带环比）、趋势图（PV/UV 切换）、实时动态、24 小时分布、渠道环图、来源类型、热门页面、来源网站、国家地区、设备/浏览器/系统、自定义事件、Top IP（脱敏/显示切换）、UTM 来源活动、访问明细（筛选/分页/导出/清空）。
- 缺失数据展示「—」或空态说明，不画空图；环比语义色遵循中国习惯「涨红跌绿」。
- 响应式：≤900px 侧栏变顶部导航，≤640px 指标卡两列。

## 8. 隐私与权限

- 除 `/api/collect`、`/api/health`、登录接口外，所有接口需要管理员会话（`HttpOnly; SameSite=Lax; Secure(HTTPS)` Cookie）。当前为单管理员模型（`users` 表可扩展多用户）。
- 写操作校验 `Origin` 与 `Host` 一致（CSRF 防护）；登录失败限流（每 IP 15 分钟 8 次）；密码 PBKDF2-SHA256（21 万次迭代）。
- IP 明文仅存于独立分析库，前端「Top IP / 访问明细」默认显示脱敏值（`203.0.113.***`），管理员可点击眼睛图标临时显示完整值。
- 不采集密码、表单内容、Cookie 值；追踪脚本支持 Do Not Track（默认遵循，可 `data-dnt="false"` 关闭）。
- 登录页与接入指南说明数据用途、保留期与清理策略。

## 9. 开关与配置

| 配置 | 位置 | 默认 |
|---|---|---|
| 站点采集开关 | 站点 `settings.enabled` | `true` |
| 排除路径 | 站点 `settings.exclude_paths`（字符串数组） | `[]` |
| 保留天数 | 站点 `settings.retention_days` / `SEO_RETENTION_DAYS` | 365（上限 1095） |
| 单站点行数上限 | `SEO_MAX_ROWS_PER_SITE` | 300000 |
| 关闭机器人入库 | 站点 `settings.track_bots` | 不入库，仅标记 |
| GeoIP 数据库 | `GEOIP_DB`（可选 mmdb 路径） | 空（使用 CDN 头） |
| 公开地址 | `SEO_PUBLIC_URL`（用于文档示例） | `https://seo.lyb-world.com` |

## 10. 测试

- 分类器：UA → 设备/系统/浏览器/机器人；Referer/UTM → 渠道/来源类型；路径清洗；IP 脱敏；域名白名单（`backend/tests/test_api.py`）。
- 迁移：用旧表结构建库写入数据，重复执行 `init_db()` 后自动补列且历史数据保留。
- 统计聚合：多访客/多会话/机器人/事件/停留数据，验证 PV/UV/会话/独立 IP/新访客/跳出率/平均停留/24 小时分布/渠道/页面/Top IP/事件口径。
- 接口：鉴权、站点 CRUD、采集 403/404/204、站点停用、明细分页/搜索/bot 筛选、导出列、清空二次确认。
- 留存：过期数据删除与单站点行数上限裁剪。
- 前端：`pnpm build` 生产构建 + 无头浏览器验证登录、各页面渲染、暗色主题与移动端布局。

## 11. 与原始标准的差异（取舍汇总）

| 主题 | 原始标准 | 本项目 | 原因 |
|---|---|---|---|
| 部署形态 | 单站点业务内置中间件 | 独立多站点分析站 | 任务是统一分析自己部署的所有网站 |
| 采集方式 | 服务端中间件读请求 | 跨站追踪脚本 + `/api/collect` | 不侵入各站点后端；静态站也能接 |
| 访客标识 | HttpOnly `vv_id` Cookie（1 年） | localStorage 匿名 ID，缺失回退 IP+UA 哈希 | 跨站场景第三方 Cookie 被浏览器拦截 |
| 站点隔离 | 不做 `site_id` | 每站点独立 id/token/域名白名单/时区/开关/保留期 | 多站点必需 |
| 爬虫 | 标记后入库，统计可区分 | 同样入库标记 `is_bot`，默认统计排除 | 与标准一致并向前兼容 |
| 停留/跳出/事件/UTM/实时 | 明确不做 | 作为扩展实现 | 站点为独立采集 SDK，天然可埋点 |
| 存储 | SQLite 单表 `visit` | SQLite 多表（pageviews/events/sites/...） | 多站点与事件模型需要规范化 |
| 清理 | 写入或定时清理 | 后台线程每 30 分钟清理+写入主键去重 | 简化采集链路，异常不影响服务 |
| 鉴权 | 现有管理员中间件 | 自带单管理员会话与 PBKDF2 | 独立站点，无宿主鉴权可复用 |
| IP 归属地 | CDN 头 / mmdb | CDN 头 → geo_cache → ip2region 离线库 → 在线接口兜底（后台队列） | 服务器无 CDN 地理头、无 mmdb 时原方案全部为空 |
| AI 会话（ai-assistant 2.0） | 服务端会话管理 | 会话保存在浏览器本地（按用户隔离，最多 30 个），待确认操作卡 token 不落盘 | 不在服务端额外保存对话内容，减少敏感数据留存 |
| AI 执行结果回传 | 方案一 / 方案二 | 方案一：执行结果作为一条消息交回 AI 继续分析 | 实现简单，结果对用户可见 |
| 语音输入 | 浏览器语音识别 | Web Speech API，可选「识别后自动发送」，界面提示语音由浏览器厂商处理 | 隐私告知 |
| attachment_read 工具 | 建议项 | 未实现，附件内容随消息发送 | 非强制项 |
| UI 设计稿（AGENTS 规则 5） | 调用 miora.design | 本次未调用，沿用现有 Morya UI 风格 | 开发环境无法访问该服务 |
