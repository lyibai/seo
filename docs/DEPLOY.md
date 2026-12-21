# 部署指南（首尔服务器 / Ubuntu）

目标：把 Lyb Analytics 部署到 `https://seo.lyb-world.com`，由 Nginx 反向代理到本机 `127.0.0.1:8787`，systemd 守护，SQLite 数据独立存放。

## 前置条件

- 一台可 SSH 登录的 Ubuntu 22.04+ 服务器（首尔节点，`seo.lyb-world.com` 的 A 记录已指向该服务器公网 IP）。
- 80/443 端口在云安全组 / 防火墙放行。
- 服务器可访问 GitHub（`codeload.github.com`）；若不能，可把仓库打包上传后使用本地目录安装（见下方「离线安装」）。

## 一键安装

```bash
# 在服务器上执行
curl -fsSL https://raw.githubusercontent.com/lyibai/seo/main/deploy/install.sh -o install.sh
sudo bash install.sh --domain seo.lyb-world.com --email you@example.com
```

脚本会：

1. 安装 `python3`、`nginx`、`curl`、`tar`，按需安装 `certbot`；
2. 创建系统用户 `seoanalytics` 与目录 `/opt/seo-analytics`、`/var/lib/seo-analytics`、`/etc/seo-analytics`；
3. 下载 `lyibai/seo` 最新代码（`backend/` 已包含构建好的前端静态文件，无需 Node.js）；
4. 首次安装生成随机管理员密码与分析密钥，写入 `/etc/seo-analytics/env`（600 权限），并把登录信息保存到 `/etc/seo-analytics/initial-admin.txt`；
5. 写入并启动 `seo-analytics.service`（`127.0.0.1:8787`）；
6. 生成 Nginx 站点配置并 `nginx -t && reload`；
7. 用 certbot 申请 Let's Encrypt 证书并启用 HTTPS（如未传 `--email` 或证书申请失败，可先以 HTTP 访问，稍后补证书）。

安装完成后：

```bash
cat /etc/seo-analytics/initial-admin.txt   # 初始账号密码（首次登录后请到「设置」修改）
systemctl status seo-analytics
curl -s http://127.0.0.1:8787/api/health
```

### 可选参数

| 参数 | 说明 |
|---|---|
| `--domain` | 必填，站点域名（如 `seo.lyb-world.com`） |
| `--email` | Let's Encrypt 通知邮箱；不填则跳过 HTTPS 申请 |
| `--repo` / `--branch` | 代码仓库与分支，默认 `https://github.com/lyibai/seo` / `main` |
| `--port` | 本地监听端口，默认 `8787` |
| `--no-certbot` | 只配置 HTTP |
| `--dry-run` | 只打印将执行的步骤 |

### 离线安装

若服务器无法访问 GitHub：在本地把仓库打成 tar.gz 上传并解压，在仓库根目录执行：

```bash
sudo bash deploy/install.sh --domain seo.lyb-world.com --email you@example.com
```

`install.sh` 检测到当前目录有 `backend/` 时会直接使用本地代码。

## HTTPS 与 CDN 注意事项

- 当前 `seo.lyb-world.com` 可通过 HTTP 访问 Nginx 默认页；若域名套了 CDN / 反向代理，请确认回源协议与端口，并把 SSL 模式设为「完全（严格）」以便 `X-Forwarded-Proto: https` 正确传递（用于设置 Secure Cookie）。
- 采集端依赖 `CF-Connecting-IP` / `X-Forwarded-For` / `X-Real-IP` 获取真实访客 IP；Nginx 模板已设置 `X-Real-IP` 和 `X-Forwarded-For`，并保留上游 CDN 传入的 `CF-*` 头用于国家/地区识别。
- 若使用 WAF，请放行 `GET /t.js` 与 `POST /api/collect`。

## 升级

```bash
sudo bash /opt/seo-analytics/deploy/update.sh --repo https://github.com/lyibai/seo --branch main
```

升级前会用 SQLite 在线备份 API 备份数据库到 `/var/backups/seo-analytics/analytics-<时间>.db`（保留最近 14 份），不会覆盖 `/etc/seo-analytics/env` 与数据目录。

## 备份

```bash
# 手动备份
sudo bash /opt/seo-analytics/deploy/backup.sh

# 每天 03:30 自动备份
echo "30 3 * * * root /bin/bash /opt/seo-analytics/deploy/backup.sh >> /var/log/seo-backup.log 2>&1" \
  | sudo tee /etc/cron.d/seo-analytics-backup
```

备份文件位于 `/var/backups/seo-analytics/`。恢复时停止服务，把备份文件覆盖 `/var/lib/seo-analytics/analytics.db`（同时删除同目录下 `-wal`/`-shm`），再启动服务。

## 环境变量（/etc/seo-analytics/env）

| 变量 | 默认 | 说明 |
|---|---|---|
| `SEO_DB` | `/var/lib/seo-analytics/analytics.db` | SQLite 路径 |
| `SEO_SECRET` | 自动生成 | 访客回退哈希密钥（不设置时会持久化到数据库 meta 表） |
| `SEO_ADMIN_USER` / `SEO_ADMIN_PASSWORD` | `admin` / 自动生成 | 仅首次建库时用于创建管理员 |
| `SEO_PUBLIC_URL` | `https://seo.lyb-world.com` | 文档与示例中展示的地址 |
| `SEO_RETENTION_DAYS` | `365` | 数据默认保留天数（上限 1095） |
| `SEO_MAX_ROWS_PER_SITE` | `300000` | 单站点页面浏览行数上限 |
| `SEO_GEO_DIR` | 数据库同目录下 `geo/` | ip2region 离线库存放目录（首次自动下载，每 14 天刷新） |
| `SEO_GEO_API` | `https://ip.lyb-world.com/api/geo?ip={ip}` | 离线库查不到时的在线兜底接口（后台队列、带缓存与退避）；设为空关闭 |
| `SEO_GEO_AUTO_DOWNLOAD` | `1` | 设为 `0` 时不自动下载离线库（离线环境可手动放置 `ip2region_v4.xdb` / `ip2region_v6.xdb`） |
| `IP2REGION_V4_DB` / `IP2REGION_V6_DB` | 空 | 指定已有 xdb 文件路径（可选） |
| `GEOIP_DB` | 空 | 可选 `GeoLite2-City.mmdb` 绝对路径 |
| `SEO_MONITOR` | `1` | 后台告警检查与定期报告（每 5 分钟）；设为 `0` 关闭 |

告警和报告需要服务器能访问通知渠道：企业微信 `qyapi.weixin.qq.com`、钉钉 `oapi.dingtalk.com`、飞书 `open.feishu.cn`，或你的 SMTP 服务器（465 / 587 端口）。Webhook 只允许 https 公网地址。

IP 归属地：`install.sh` / `update.sh` 会在重启前预下载离线库并补全历史数据（失败不影响部署，服务启动后会在后台重试）。也可手动执行：

```bash
sudo -u seoanalytics python3 /opt/seo-analytics/backend/app.py --db /var/lib/seo-analytics/analytics.db backfill-geo --download
```

控制台「设置 → IP 归属地」可查看覆盖率、手动补全、更新离线库与查询单个 IP。

修改后执行 `sudo systemctl restart seo-analytics`。

## Docker 方式（可选）

```bash
cp .env.example .env   # 填写 SEO_SECRET / SEO_ADMIN_PASSWORD
docker compose up -d --build
```

容器监听 `127.0.0.1:8787`，数据挂载在 `./data`；外层 Nginx 配置与 systemd 方式一致。

## 排查

```bash
journalctl -u seo-analytics -n 100 --no-pager     # 应用日志
tail -f /var/log/nginx/seo-analytics.error.log     # Nginx 日志
curl -s https://seo.lyb-world.com/api/health       # 健康检查
# 重置管理员密码（停服务或直接执行后重启）
sudo -u seoanalytics python3 /opt/seo-analytics/backend/app.py --db /var/lib/seo-analytics/analytics.db reset-password
```

常见问题：

- **502 Bad Gateway**：`systemctl status seo-analytics` 查看服务是否启动；确认端口与 Nginx `proxy_pass` 一致。
- **登录后立刻跳回登录页**：检查是否 HTTPS 下 Cookie 未带 `Secure`（确认 Nginx 传递 `X-Forwarded-Proto $scheme`）。
- **收不到数据**：打开本站看板 →「嵌入代码」→「检测数据」；确认站点域名与代码所在域名一致（含 `www` 或别名已配置），浏览器控制台查看 `POST /api/collect` 是否 403。
