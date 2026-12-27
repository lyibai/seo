# 接入指南：把网站纳入分析系统

每个网站的接入流程一致：**添加站点 → 放入一行脚本 → 验证数据**。下面同时给出单个接入、批量接入与各平台做法。

## 1. 添加站点

控制台「站点管理 → 添加站点」，或「接入指南」页直接添加：

- **主域名**：如 `blog.example.com`（不带协议和路径）。脚本只接受来自该域名及其子域名的上报。
- **附加域名**：多个用逗号分隔（如 `example.com, www.example.com`）；主域名的 `www.` 自动放行。
- **时区**：用于按天聚合、今日/昨日口径（默认 `Asia/Shanghai`）。
- **保留天数**：留空使用全局默认（365 天）。

创建后系统生成唯一 site key（`wa_` 开头）与嵌入代码：

```html
<script defer src="https://seo.lyb-world.com/t.js" data-site="wa_xxxxxxxxxxxxxxxxxxxxxxxx"></script>
```

也可以在服务器本地用 CLI 创建（适合脚本化）：

```bash
python3 /opt/seo-analytics/backend/app.py --db /var/lib/seo-analytics/analytics.db \
  add-site --name "博客" --domain blog.example.com
```

## 2. 放到网站上

### 方式 A：静态 HTML / 模板

把上面那行代码放到所有页面 `</head>` 之前。

批量注入一个静态站点目录（会跳过已有 `t.js` 的页面）：

```bash
python3 scripts/onboard_sites.py --api https://seo.lyb-world.com \
  --username admin --password '***' --file sites.txt \
  --html-dir /var/www/blog --write-snippets snippets.json
```

其中 `sites.txt` 每行一个站点（`名称,主域名,附加域名...`）：

```text
# 站点清单
个人博客, blog.example.com
官网, example.com, www.example.com; docs.example.com
```

### 方式 B：Nginx 自动注入（无需改源码）

站点由 Nginx 提供 HTML 时，可在对应 `server` 块里用 `sub_filter` 自动插入：

```nginx
proxy_set_header Accept-Encoding "";

sub_filter '</head>' '<script defer src="https://seo.lyb-world.com/t.js" data-site="wa_xxxxxxxxxxxxxxxxxxxxxxxx"></script></head>';
sub_filter_once on;
```

```bash
nginx -t && systemctl reload nginx
```

说明：`sub_filter` 需要 `ngx_http_sub_module`（Ubuntu 的 nginx 默认自带）；如果上游返回 gzip，必须先清空 `Accept-Encoding`；若站点走 CDN 且开启压缩，可改在 CDN 的「HTML 注入 / 边缘函数」里插入同样一行代码。

### 方式 C：单页应用（Vue / React / Next.js 等）

把脚本放到 `index.html` 的 `<head>` 中即可。脚本会自动监听 `history.pushState` / `replaceState` / `popstate`，路由切换会产生新的页面浏览，并自动结束上一页的停留计时。

### 方式 D：WordPress 等 CMS

主题的 `header.php` 中 `</head>` 前插入脚本，或使用「插入页眉页脚」类插件把代码粘贴到页眉。

### 方式 E：已有 CDN / 反向代理

无需额外配置。系统会从 `CF-IPCountry` 等请求头读取国家/地区；如使用 Cloudflare，请确保脚本请求不被 WAF/人机验证拦截（放行 `GET /t.js` 与 `POST /api/collect`）。

## 3. 验证

- 打开站点任意页面，在控制台「接入指南 → 检测数据」或「站点管理 → 嵌入代码」中点击检测；
- 正常时显示「追踪正常」、最近一次访问时间与 24 小时浏览数；
- 站点数据一般 1–2 秒内出现在「总览 / 站点看板」的实时动态中。

收不到数据时排查：

1. 浏览器 Network 中是否有 `t.js` 200，`DELETE/POST /api/collect` 是否 204；
2. 403：站点域名与当前页面 host 不匹配 → 在站点编辑里补充主域名/附加域名；
3. 404：site key 错误或站点被删除；
4. 页面是否设置了 Do Not Track（脚本默认遵循 DNT，可在 script 标签加 `data-dnt="false"` 关闭遵循）；
5. 站点是否被暂停（编辑站点中的「启用采集」开关）。

## 4. 自定义事件

```js
// 事件名 ≤ 64 字符，属性 JSON ≤ 2KB
window.lybAnalytics.track('signup', { plan: 'pro', source: 'pricing' });

// 手动补报页面浏览（如使用 hash 路由或弹窗切换内容）
window.lybAnalytics.pageview();
```

出站链接点击会自动以 `outbound_click` 事件上报（属性 `url`、`host`），可通过 `data-outbound="false"` 关闭。

脚本标签可选属性：

| 属性 | 默认 | 说明 |
|---|---|---|
| `data-site` | 必填 | 站点 site key |
| `data-host` | 脚本所在域名 | 分析站地址（自建反代时使用） |
| `data-spa` | `true` | 自动监听 SPA 路由 |
| `data-outbound` | `true` | 自动统计出站点击 |
| `data-dnt` | `true` | 遵循 Do Not Track |
| `data-perf` | `true` | 采集页面性能（Web Vitals：LCP / INP / CLS / FCP / TTFB），每个页面加载最多上报一次 |
| `data-errors` | `true` | 采集本站脚本的 JS 报错、未处理的 Promise 异常和资源加载失败（每个页面最多 10 条） |
| `data-404` | `true` | 页面标题含「404 / Not Found / 页面不存在」时记为 404；也可在 404 页调用 `lybAnalytics.notFound()`，或加 `<meta name="lyb-analytics" content="404">` |

服务端日志接入（`scripts/log_shipper.py`）会把 HTTP 404 和 5xx 记录到「性能与错误」页，不计入浏览量。
| `data-auto` | `true` | 自动上报首次页面浏览 |

## 5. 批量接入全部站点

```bash
# sites.txt 中列出所有站点，一次创建并输出嵌入代码
python3 scripts/onboard_sites.py \
  --api https://seo.lyb-world.com \
  --username admin --password '***' \
  --file sites.txt --write-snippets snippets.json
```

`snippets.json` 会包含每个站点的 `id / token / snippet`，可交给各站点部署脚本（Ansible、CI、模板变量）批量写入。对静态站点目录可直接加 `--html-dir`；Nginx 站点使用上面的 `sub_filter` 片段；CDN 站点在边缘注入。

> 提示：`onboard_sites.py` 对已存在的域名会自动复用站点，不会重复创建，可安全重复执行。

## 6. 高级设置（API）

站点设置保存在 `settings` JSON 中，可通过 `PATCH /api/sites/{id}` 更新（会整体替换 `settings`，请提交完整对象）：

```bash
curl -b cookies.txt -X PATCH https://seo.lyb-world.com/api/sites/<site_id> \
  -H 'Content-Type: application/json' \
  -d '{"settings":{"enabled":true,"exclude_paths":["/admin","/api"],"retention_days":180}}'
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `enabled` | bool | 是否采集（关闭后不再接收/统计，但保留历史数据） |
| `exclude_paths` | string[] | 路径前缀排除（如 `/admin`） |
| `retention_days` | int | 该站点保留天数 1–1095 |
| `spa` | bool | 预留 |
| `track_bots` | bool | 设为 `false` 时机器人访问不落库（默认落库并标记） |

## 8. 服务端日志接入（无 JS 的 API 站点）

API 服务（如 ip-service 的各 `ip.*` 域名）无法运行浏览器脚本，可在 Nginx 层记录 JSON 访问日志，再由 `scripts/log_shipper.py` 批量上报到 `POST /api/collect/batch`：

1）在 Nginx `http` 上下文（`/etc/nginx/conf.d/00-seo-log-format.conf`）定义日志格式：

```nginx
log_format seo_json escape=json '{"ts":"$time_iso8601","host":"$host","method":"$request_method","uri":"$uri","status":$status,"ip":"$remote_addr","xff":"$http_x_forwarded_for","ref":"$http_referer","ua":"$http_user_agent"}';
```

2）在该站点的 443 `server` 块内加：

```nginx
access_log /var/log/nginx/seo-ip-access.log seo_json;
```

3）在控制台创建站点（建议打开 `track_bots`，以纳入脚本/API 客户端流量），拿到 site token，写入映射文件 `/etc/seo-log-shipper/sites.json`：

```json
{"sites": {"ip.lyb-world.com": "wa_...", "v4.lyb-world.com": "wa_...", "v6.lyb-world.com": "wa_..."}}
```

4）运行采集守护进程（systemd 示例见 `deploy/log-shipper.service`）：

```bash
python3 scripts/log_shipper.py --log /var/log/nginx/seo-ip-access.log \
  --map /etc/seo-log-shipper/sites.json --state /var/lib/seo-log-shipper/state.json \
  --endpoint https://seo.lyb-world.com/api/collect/batch --interval 2
```

脚本按 inode + 字节偏移断点续读，支持日志轮转；每条命中带幂等 `pid`，重复上报不会重复计数。

- **批量上限**：默认每批 200 条，同时按 60 KB 自动切分；收到 413 会减半重发，不会卡在同一批。每成功一批就保存一次进度，中途断线只重发没成功的部分。
- **旧版本升级**：旧版脚本积压较多时会一直收到 413、进度不动。换上新的 `log_shipper.py` 并重启服务，当前日志文件里的积压会自动补传。
- **已经轮转走的日志**：不会自动补传。需要时先解压，再单独跑一次，状态文件另用一个，避免影响正在运行的服务：

```bash
python3 scripts/log_shipper.py --log /var/log/nginx/seo-ip-access.log.1 \
  --map /etc/seo-log-shipper/sites.json --state /tmp/seo-backfill.json \
  --endpoint https://<统计平台域名>/api/collect/batch --once
```

## 7. 安全与隐私说明

- 访客标识为浏览器本地随机 ID，不跨站点共享，不使用第三方 Cookie；不使用 site key 以外任何敏感信息。
- 已知爬虫单独标记，不计入默认统计。
- IP 明文仅管理员可见，界面默认脱敏显示。
- 页面上的「访问明细」支持按 IP/路径/来源搜索、真人/机器人筛选、分页、CSV 导出与清空（需输入 `DELETE` 二次确认）。
