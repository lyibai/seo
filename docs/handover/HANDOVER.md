# Lyb Analytics 系统交接文档

> 维护方式：两个 AI 轮流维护，规则见根目录 [AGENTS.md](../../AGENTS.md)，接力棒见 [STATUS.md](STATUS.md)，交接记录见 [LOG.md](LOG.md)。
> 本文描述**系统现状**，每次交棒时更新受影响的章节。最后更新：31/12/2026（维护者 A）。

## 0. 一句话

自托管的多站点网站流量分析系统：被统计站点嵌入一个小脚本（`/t.js`），访问数据进入本系统，管理员在后台查看 PV/UV、来源、地区、设备、转化、性能、告警，并可用 AI 助手查询和（经身份验证后）修改配置。

## 1. 当前状态

| 项目 | 现状 |
|---|---|
| 线上版本 | `main` = `e9de3c2`（通行密钥修复），已部署并从外部验证 |
| 线上地址 | `https://seo.lyb-world.com`（单管理员账号） |
| 部署方式 | 所有者让 Tare 合并分支到 `main`，再在服务器运行 `sudo bash /opt/seo-analytics/deploy/update.sh`（自动备份数据库、拉取 `main`、重启服务） |
| 数据库版本 | `SCHEMA_VERSION = 8`（SQLite，WAL） |
| 自动测试 | `backend/tests/test_api.py`，44 个，全部通过 |
| 运行依赖 | 后端只用 Python 3 标准库；前端 Vue 3 + Vite + Morya UI + ECharts，构建产物提交在 `backend/static/` |

> 注意：`94aeb70`（日志批量上传 16 KB 限制修复）不是维护者 A 写的，来自所有者的另一个会话。A 只读过，没有逐行审查。

## 2. 架构与目录

```
被统计站点 ──<script src="/t.js">──► POST /api/collect（sendBeacon）
无 JS 的 API 站点 ──nginx 访问日志──► scripts/log_shipper.py ──► POST /api/collect/batch
                                         │
                       backend/app.py（ThreadingHTTPServer，单进程）
                                         │
                       SQLite /var/lib/seo-analytics/analytics.db
                                         │
                       Vue 前端（backend/static，同一服务托管）
```

| 路径 | 职责 |
|---|---|
| `backend/app.py`（约 2,800 行） | HTTP 服务、路由（`@route(方法, 正则, auth_required)`，76 个接口）、CSRF/Origin 检查、静态文件与 CSP、所有业务接口 |
| `backend/auth.py` | 密码哈希（PBKDF2-SHA256 21 万轮）、会话、TOTP、恢复码、账号锁定、登录限流 |
| `backend/webauthn.py` | 通行密钥：纯 Python 实现 CBOR、COSE、ES256（P-256）/RS256 验签、一次性 challenge、AAGUID→提供方名称 |
| `backend/collector.py` | 采集入库、可信代理下的真实 IP（`client_ip`）、来源分类、Bot 识别、域名白名单 |
| `backend/geo.py` | IP 归属地：离线 ip2region（自动每 14 天更新）+ 可选在线接口补全、ISP、历史回填 |
| `backend/stats.py` | 总览、趋势、排行、对比等统计查询 |
| `backend/insights.py` | 转化目标、漏斗、Web Vitals、前端错误/404 |
| `backend/notify.py` | 告警规则、定期报告、通知渠道（Webhook/邮件，出站地址做了内网拦截） |
| `backend/ai.py` | AI 助手：OpenAI 兼容接口、工具调用、修改类操作合并成确认卡 + 二次身份验证、附件解析 |
| `backend/ua.py` | UA 解析 |
| `backend/tracker.js` | 被统计站点加载的脚本（`/t.js`） |
| `frontend/src/views/` | 页面：总览、站点、访问明细、转化、性能、AI 助手、告警与报告、接入指南、设置、登录 |
| `frontend/src/webauthn.js` | 浏览器端通行密钥（含 WebAuthn Signal API 同步） |
| `scripts/` | `log_shipper.py`（日志上传）、`onboard_sites.py`（批量接入）、`seed_demo.py`（演示数据）、`icons/`（图标源文件与生成脚本）、`handover_check.sh`（接棒检查） |
| `deploy/` | `install.sh`（首次安装：systemd + nginx）、`update.sh`（升级）、`backup.sh`、`log-shipper.service` |
| `docs/` | `API.md`（接口）、`DEPLOY.md`（部署与环境变量）、`ONBOARDING.md`（接入站点）、`STANDARD.md`（对标准的取舍） |

## 3. 数据

- 表：`meta users sessions recovery_codes ai_pending passkeys settings sites pageviews events geo_cache goals funnels perf errors alerts alert_events reports audit_log`。
- 迁移机制：`db.init_db()` 启动时执行 `SCHEMA`（`CREATE TABLE IF NOT EXISTS`），再按 `MIGRATIONS` 给旧表补列。**只加列，不删不改**；加列后 `SCHEMA_VERSION` + 1。
- 系统设置都在 `settings` 表（键前缀：`ai.`、`cookie_notice.`、通知相关等）。
- 敏感数据：TOTP 密钥明文存放、恢复码为无盐 SHA-256，数据库文件和 `/var/backups/seo-analytics/` 里的备份都要按机密对待。

## 4. 关键流程与安全设计

- **采集**：站点 key + 域名白名单（Origin/Referer）+ 限流；UV 按浏览器匿名 ID，不按 IP。
- **真实 IP**：只有直连来源是本机/内网反向代理时才采信 `X-Real-IP` / `X-Forwarded-For`（最后一跳）；CDN 头需 `SEO_TRUST_CDN_HEADERS=1`。依赖 nginx 用 `$remote_addr` 覆盖 `X-Real-IP`（`deploy/install.sh` 已这样配置）。
- **登录**：密码 →（开启时）TOTP/恢复码/通行密钥第二因素。半登录会话 10 分钟；第二因素 15 分钟错 5 次作废会话；TOTP 防重放；通过后轮换会话 Token；改密码注销全部会话；开关两步验证、删通行密钥注销其它设备；锁定与不存在的用户返回相同响应；`/api/auth/*` 写操作校验 Origin。详见 `docs/API.md`「登录安全加固」。
- **通行密钥**：免密码登录要求设备做用户验证（UV）；作为第二因素只需在场。设置页每次加载列表后用 `signalAllAcceptedCredentials` 同步设备，服务器不认识的凭据用 `signalUnknownCredential` 通知设备删除（只有 Chrome/Edge 等支持，其它浏览器自动跳过）。
- **AI 助手**：查询类工具直接执行；修改类只登记成确认卡，用户用 TOTP/恢复码/通行密钥验证后才执行（10 分钟错 5 次锁定）。工具结果和附件按数据处理，不当作指令。
- **登录页 Cookie 声明**：可在设置里开关、改文字；改文字或点「重新确认」会让所有人再看一次（按版本号）。
- **图标**：`scripts/icons/` 是 SVG 源文件，`node scripts/icons/gen-icons.cjs` 生成全部尺寸到 `frontend/public/`。

## 5. 配置（环境变量，服务器上在 `/etc/seo-analytics/env`）

`SEO_SECRET`（必填，签名用）· `SEO_DB` / `SEO_DATA_DIR` · `SEO_ADMIN_USER` / `SEO_ADMIN_PASSWORD`（仅首次建管理员）· `SEO_PUBLIC_URL` · `SEO_RETENTION_DAYS` / `SEO_MAX_ROWS_PER_SITE`（数据保留）· `SEO_GEO_API` / `SEO_GEO_DIR` / `SEO_GEO_AUTO_DOWNLOAD`（归属地）· `SEO_RP_ID` / `SEO_ORIGIN`（通行密钥，默认取请求 Host）· `SEO_TRUST_CDN_HEADERS`（经 CDN 回源时设 1）· `SEO_ALLOW_ANY_ORIGIN`（仅测试）· `SEO_MONITOR` · `SEO_QUIET` / `SEO_ACCESS_LOG`（日志）。含义详见 `docs/DEPLOY.md`。

## 6. 开发、测试、构建

```bash
# 后端测试（全量，约 10 秒）
python3 -m unittest discover -s backend/tests
# 本地运行
SEO_ADMIN_PASSWORD=<本地密码> python3 backend/app.py --db /tmp/dev.db serve --host 127.0.0.1 --port 8787
python3 scripts/seed_demo.py --db /tmp/dev.db      # 可选：演示数据
# 前端
cd frontend && npm install && npm run build         # 产物写入 backend/static，必须提交
```

建议改完界面后用 Playwright 在桌面（1440 宽）和 iPhone 13 各看一次：无报错、无横向滚动。通行密钥可用 Chromium 的 CDP 虚拟验证器（`WebAuthn.addVirtualAuthenticator`）做端到端测试。

## 7. 约定

- 开发标准：`lyibai/dev-standards`（AI 助手、认证安全、移动端、网站分析、开发实践）。
- 提交信息用英文、`type(scope): 说明` 格式；作者 `lyibai`，不加工具署名。
- 界面文字简体中文；日期显示 DD/MM/YYYY 或 `zh-CN` 本地格式。
- 改接口要同步 `docs/API.md`；改部署或环境变量要同步 `docs/DEPLOY.md`。

## 8. 已知问题与待办（按优先级）

| # | 问题 | 说明 / 建议 |
|---|---|---|
| 1 | **dev-standards 第 5 条未执行** | 标准要求 UI 开发先用 miora.design 出桌面 + 移动两套设计稿。迄今的界面改动都没有走这一步，是合规缺口，需所有者决定是否补做 |
| 2 | 账号锁定可被滥用 | 任何人连续输错 5 次密码即可把管理员锁 15 分钟（通行密钥登录不受影响）。可考虑改为按 IP + 账号组合计数，或锁定期间仍允许通行密钥 |
| 3 | 会话没有闲置超时 | 固定 7 天有效。可加滑动过期（如 24 小时无操作失效） |
| 4 | HSTS 未在应用层设置 | 需确认 nginx 是否已加 `Strict-Transport-Security` |
| 5 | 限流器、WebAuthn challenge 存在内存 | 重启即清空；**只能单进程运行**，不要多实例或多 worker |
| 6 | 恢复码无盐哈希、TOTP 密钥明文 | 数据库泄露时可被利用；保护好数据库和备份即可，改造需迁移 |
| 7 | `app.py` 过大（约 2,800 行） | 可按领域拆分路由文件，测试先行 |
| 8 | 测试集中在一个文件 | `test_api.py` 约 1,750 行；没有前端自动化测试，浏览器检查是临时脚本 |
| 9 | ECharts 打包约 544 KB | 可按需引入图表模块减小体积 |
| 10 | AAGUID 提供方表是手工维护 | 新的密码管理器显示为设备名，不影响功能 |
| 11 | README「部署到首尔服务器」标题 | 与实际服务器所在地是否一致：待确认 |

## 9. 给接手方（B）的首次审查清单

请先只读审查，列出问题和建议，所有者确认后再拿棒修改。建议重点（按风险排序）：

1. **`backend/webauthn.py`**：手写的密码学（P-256 点运算、ECDSA 验签、DER 解析、CBOR 解析）。对照 WebAuthn L2/L3 与 FIDO 规范检查：边界值、畸形输入、签名计数器、UV/UP 标志、`rpIdHash`、challenge 一次性。
2. **登录与会话**：`backend/auth.py` 和 `app.py` 里 `/api/auth/*`（第 4 节所列加固是否有遗漏或绕过，比如并发请求下的限流和 TOTP 防重放）。
3. **采集入口**：`/api/collect`、`/api/collect/batch` 的输入校验、体积限制、限流、`client_ip`；`scripts/log_shipper.py`（`94aeb70` 新改，尚未有第二人审查）。
4. **AI 助手**：`backend/ai.py` 的工具权限、确认卡与二次验证、提示词注入防护、附件解析的资源限制。
5. **出站请求**：`backend/notify.py` 的 Webhook/邮件 SSRF 防护是否完整（DNS 重绑定、重定向跳转）。
6. **前端 XSS**：`v-html` 用在 `Assistant.vue`、`Alerts.vue`（`renderMarkdown`）、`Settings.vue`（二维码 SVG）、`Icon.vue`；确认 `renderMarkdown` 的转义。
7. **SQL 与性能**：拼接 SQL 的地方是否都只拼白名单字段；大表（`pageviews`、`events`）的统计查询和索引。
8. **移动端**：各页面在手机上的显示（标准见 dev-standards `mobile-ui`）。

审查输出建议按「严重 / 一般 / 建议」分级，每条写文件与行号、复现方式、修改建议。
