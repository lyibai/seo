# Lyb Analytics — 自托管多站点流量分析

一个轻量、可自托管的网站分析系统：**一套后台，管理你自己部署的所有网站**。纯 Python 3 标准库后端 + Vue 3 (Morya UI) 前端，单文件 SQLite 存储，零第三方依赖，一条命令部署到自己的服务器。

- 线上地址：`https://seo.lyb-world.com`
- 实现依据：[网站分析实现标准](./docs/STANDARD.md)
- 演示账号（仅本地演示库）：`admin / demo12345`

![总览（亮色）](./docs/screenshots/02-overview-light.png)

## 特性

| 能力 | 说明 |
|---|---|
| 多站点 | 一个控制台汇总全部站点，也可按站点单独查看；每个站点独立 site key 与访问数据 |
| 轻量脚本 | 约 4KB 的 `/t.js`，异步加载，自动 pageview、停留时长、SPA 路由切换、出站点击 |
| 隐私优先 | 不使用第三方 Cookie；访客标识存本地 `localStorage`，匿名化处理；IP 可脱敏展示 |
| 完整指标 | 浏览量 PV、访客 UV、独立 IP、新访客、会话、跳出率、平均停留、PV/会话、今日/昨日快照、24 小时分布 |
| 流量归因 | 渠道分类（直接 / 搜索 / 社交 / 外部 / 付费 / 邮件）、UTM 解析、来源类型（直接 / 搜索 / 社交 / 外部） |
| 设备与地域 | 设备、浏览器、操作系统、语言、屏幕；IP 归属地（国家 / 省份 / 城市 / 运营商）：CDN 头 → 本地缓存 → ip2region 离线库（自动下载、每 14 天更新）→ 在线接口兜底，历史无归属地数据后台自动补全 |
| 访客分析 | 新访客 vs 回访、入口页 / 退出页、单访客访问路径（时间线）、归属地覆盖率提示 |
| 转化分析 | 目标（页面 / 事件，精确、前缀、包含匹配）的转化会话、转化率与环比；多步漏斗（同一会话内按顺序）显示每步转化、流失与中位用时 |
| 性能与错误 | 真实访客 Web Vitals（LCP / INP / CLS / FCP / TTFB 75 分位、评级分布、最慢页面、按设备）；JS / Promise / 资源报错按指纹聚合；404 页面与服务端 5xx（日志接入） |
| 告警与报告 | 流量骤降 / 激增、长时间无数据、错误激增、LCP 变慢告警（冷却 + 恢复通知）；日报 / 周报 / 月报自动发送，可附 AI 解读；渠道支持企业微信、钉钉、飞书、Slack、通用 Webhook、SMTP 邮件 |
| 地图与对比 | 访客地图（中国省级方块图 + 世界点阵图，点击筛选）；趋势图叠加上一周期或去年同期虚线 |
| 访问明细 | 逐条记录、搜索、分页、机器人过滤、单站点 CSV 导出 |
| 机器人识别 | 常见爬虫 UA 自动标记 `is_bot`，默认排除在统计之外，可在明细中单独查看 |
| 数据治理 | 按站点保留天数（1–1095 天）、单站点行数上限、后台定时清理、危险操作需输入 `DELETE` 确认 |
| 接入友好 | 控制台生成嵌入代码；支持 HTML 嵌入、Nginx `sub_filter` 自动注入、SPA 单页、CDN/反代；提供批量接入脚本 |
| 服务端日志接入 | 无 JS 的 API 服务（如 ip-service）可用 Nginx JSON 访问日志 + `scripts/log_shipper.py` 批量上报，覆盖全部接口请求 |
| AI 助手 | 对话列表（本地保存）、停止生成、重试、复制、语音输入、Agent 开关；内置数据分析助手：可配 DeepSeek / 小米 MiMo / 通义千问 / Kimi / Claude / OpenAI 等 OpenAI 或 Anthropic 兼容接口；支持「对话 / Agent」双模式、自动调用统计工具、文件上传分析（txt/csv/json/xlsx/docx/pdf 等），Agent 模式下可提议创建站点、修改设置、清空数据等操作，统一生成待确认操作卡并经动态码或通行密钥确认后执行 |
| 账号安全 | PBKDF2-SHA256 密码哈希、密码强度策略、TOTP 两步验证（二维码扫码绑定）与恢复码、通行密钥 Passkey（无密码登录 / 替代动态码）、连续失败锁定、HttpOnly 会话 Cookie、写操作 Origin 校验、CSP |
| 运维简单 | systemd + Nginx + certbot 一键安装；SQLite 在线备份；`update.sh` 一键更新；也提供 Docker |

## 界面预览

| 站点分析（单站点） | 站点管理 |
|---|---|
| ![站点分析](./docs/screenshots/09-site-detail.png) | ![站点管理](./docs/screenshots/04-sites.png) |

| 深色模式 | 访问明细 |
|---|---|
| ![深色模式](./docs/screenshots/03-overview-dark.png) | ![访问明细](./docs/screenshots/05-visits.png) |

| 接入指南 | 移动端 |
|---|---|
| ![接入指南](./docs/screenshots/06-onboarding.png) | <img src="./docs/screenshots/08-mobile.png" width="280" /> |

| AI 助手 | 设置（两步验证 / 通行密钥 / AI 配置） |
|---|---|
| ![AI 助手](./docs/screenshots/13-assistant.png) | ![设置](./docs/screenshots/12-settings.png) |

## 快速开始（本地）

要求：Python 3.9+（服务器无需 Node.js，仓库已包含构建好的前端静态文件）。

```bash
git clone https://github.com/lyibai/seo.git && cd seo

# 1. 启动（首次启动自动初始化数据库）
SEO_DB=./data/analytics.db python3 backend/app.py serve --host 127.0.0.1 --port 8787

# 2. 创建 / 重置管理员（另一个终端）
python3 backend/app.py --db ./data/analytics.db reset-password --username admin

# 3. 打开 http://127.0.0.1:8787
```

想先看看有数据的样子：

```bash
python3 scripts/seed_demo.py --db /tmp/lyb-demo.db --password demo12345
SEO_DB=/tmp/lyb-demo.db python3 backend/app.py serve --port 8787
```

### 不用命令行，直接添加站点

```bash
python3 backend/app.py --db ./data/analytics.db add-site --name "我的博客" --domain blog.example.com
python3 backend/app.py --db ./data/analytics.db list-sites
```

## 部署到首尔服务器（seo.lyb-world.com）

在服务器上（Ubuntu 22.04+，root 或有 sudo）：

```bash
curl -fsSL https://raw.githubusercontent.com/lyibai/seo/main/deploy/install.sh -o install.sh
sudo bash install.sh --domain seo.lyb-world.com --email you@example.com
```

安装脚本会完成：安装依赖 → 拉取代码到 `/opt/seo-analytics` → 创建 `seoanalytics` 用户与数据目录 `/var/lib/seo-analytics` → 写入 systemd 服务（`127.0.0.1:8787`）→ 配置 Nginx 反向代理 → certbot 申请 HTTPS 证书 → 生成初始管理员密码（`/etc/seo-analytics/initial-admin.txt`）。

日常运维：

```bash
sudo bash /opt/seo-analytics/deploy/update.sh      # 在线备份 + 拉取最新代码 + 重启
sudo bash /opt/seo-analytics/deploy/backup.sh      # SQLite 在线备份
systemctl status seo-analytics
```

更多参数与离线安装见 [docs/DEPLOY.md](./docs/DEPLOY.md)。也支持 Docker：

```bash
cp .env.example .env   # 修改 SEO_SECRET / SEO_ADMIN_PASSWORD
docker compose up -d
```

## 把其他网站纳入分析系统

标准接入只需要一步：**在目标网站页面 `</head>` 前加一行脚本**。

```html
<script defer src="https://seo.lyb-world.com/t.js" data-site="wa_xxxxxxxxxxxxxxxxxxxxxxxx"></script>
```

获取方式：控制台「站点管理 → 添加站点」，或在「接入指南」页选择站点并复制嵌入代码。

- **单个网站**：添加站点（填主域名，可加附加域名/别名，如 `example.com, www.example.com`）→ 复制脚本 → 放到页面 `<head>` → 访问一次网站 → 点「检测数据」。
- **Nginx 自动注入**（不想改站点代码时）：

  ```nginx
  location / {
      proxy_pass http://127.0.0.1:8080;
      sub_filter '</head>' '<script defer src="https://seo.lyb-world.com/t.js" data-site="wa_xxx"></script></head>';
      sub_filter_once on;
      proxy_set_header Accept-Encoding "";
  }
  ```

- **批量接入**：把站点清单写进 `sites.txt`（每行 `名称, 主域名[, 别名1;别名2]`），一条命令创建站点并输出所有嵌入代码：

  ```bash
  python3 scripts/onboard_sites.py --api https://seo.lyb-world.com \
      --username admin --password '***' --file sites.txt --write-snippets snippets.json
  ```

  追加 `--html-dir /var/www/blog` 可直接把脚本注入静态 HTML 的 `</head>` 前。

- **SPA / 自定义事件**：

  ```js
  window.lybAnalytics.track('signup', { plan: 'pro' })   // 业务事件
  window.lybAnalytics.pageview()                        // 手动上报页面浏览
  ```

各平台详细做法（Hexo、Next.js、Vue、Cloudflare 等）见 [docs/ONBOARDING.md](./docs/ONBOARDING.md)，接口说明见 [docs/API.md](./docs/API.md)。

## 架构

```
浏览器 /t.js  ──POST /api/collect──▶  Python 标准库 HTTP 服务 (ThreadingHTTPServer)
                                          │
                     Origin/Referer 白名单 · 限流 · 去重 · 机器人识别 · 渠道归因
                                          ▼
                                    SQLite (WAL)
                                          ▲
              Vue 3 + Morya UI (打包在 backend/static) ── /api/stats 等 JSON 接口
```

- **零第三方依赖**：后端只用 Python 标准库（`http.server`、`sqlite3`、`hashlib`、`urllib` 等），部署不折腾。
- **前后端同源**：前端由 Vite 构建为静态资源放进 `backend/static`，后端直接托管 SPA 与 `/t.js`，Nginx 只做反代。
- **数据表**：`sites`、`pageviews`、`events`、`users`、`sessions`、`audit_log`、`meta`；带幂等迁移（`SCHEMA_VERSION`）。
- **采集口径**：`source_type`（direct/search/social/external）、UTM 渠道、`is_new` 新访客、`is_bot` 机器人、会话时长与跳出判定与标准一致。

## 目录结构

```
backend/            Python 后端（app.py 路由与静态托管、collector.py 采集、stats.py 统计、
                    db.py 数据库、auth.py 认证、ua.py UA 解析、tracker.js、tests/、static/ 构建产物）
frontend/           Vue 3 + Vite 6 + Morya UI + ECharts 源码
deploy/             install.sh / update.sh / backup.sh
scripts/            onboard_sites.py 批量接入、snippets.py 生成代码、seed_demo.py 演示数据
docs/               STANDARD.md 标准对照、DEPLOY.md、ONBOARDING.md、API.md、screenshots/
Dockerfile / docker-compose.yml
```

前端开发：

```bash
cd frontend && pnpm install
pnpm dev          # 开发服务器，/api 与 /t.js 代理到 127.0.0.1:8787
pnpm build        # 构建到 backend/static
```

## 测试

```bash
python3 -m unittest discover -s backend/tests -v
```

覆盖：渠道/来源分类、UA 与机器人识别、schema 迁移保数据、保留期清理、采集→统计→导出→清空全流程接口、SPA 静态托管。

## 文档

- [接入指南 ONBOARDING.md](./docs/ONBOARDING.md)
- [部署指南 DEPLOY.md](./docs/DEPLOY.md)
- [接口文档 API.md](./docs/API.md)
- [标准对照 STANDARD.md](./docs/STANDARD.md)
