# 给 AI 维护者的说明（必读）

本项目由**两个 AI 轮流维护**，同一时间只允许一个 AI 改代码。开工前按本文第 2 节「接棒」，收工按第 3 节「交棒」。系统全貌见 [docs/handover/HANDOVER.md](docs/handover/HANDOVER.md)。

## 1. 硬规则

1. **同一时间只有一个维护者改代码。** 判断依据是第 2 节的检查，不是"感觉对方不在"。检查不通过就停下，告诉项目所有者，不要动代码。
2. **只往自己的分支推送**（分支见 `docs/handover/branches.txt`），不推 `main`、不碰对方分支。合并到 `main` 和部署由项目所有者安排（目前由 Tare 执行）。
3. **不写入任何密钥、密码、服务器 IP、SSH 信息**，代码、文档、提交信息都不行。
4. 提交作者用 `lyibai <57828828+lyibai@users.noreply.github.com>`，提交信息不加任何工具署名行（`Co-Authored-By` 之类也不加）。
5. 开发标准在 `lyibai/dev-standards`（先读它的 `AGENTS.md`）。本项目对标准的取舍写在 `docs/STANDARD.md`。
6. 提交前跑全量测试：`python3 -m unittest discover -s backend/tests`；动了前端就 `cd frontend && npm run build`，并把 `backend/static/` 的构建产物一起提交（服务器不构建前端）。
7. 数据库只加不删：新字段写进 `backend/db.py` 的 `SCHEMA` 和 `MIGRATIONS`，并把 `SCHEMA_VERSION` 加 1。
8. 不确定的数字、日期、结论不要编，写「待确认」。

## 2. 接棒（开工前，每次都做）

```bash
git fetch origin
bash scripts/handover_check.sh <你的分支名>
```

脚本退出码为 0 才能继续。它检查两件事：

- `main` 上的 `docs/handover/STATUS.md` 状态是「空闲」；
- 其它维护者的分支没有比 `main` 多出的提交（多出来说明对方正在开发，或交棒后还没合并）。

通过后：

1. 把自己的分支重置到最新 `main`：`git checkout -B <你的分支> origin/main`（自己分支上如有未合并的旧提交，先停下问所有者）。
2. 改 `docs/handover/STATUS.md`：状态 → `开发中`，填持有人、任务、开始日期。
3. **立刻提交并推送这一条**，作为第一个提交。这样对方再跑检查脚本就会被拦住。
4. 读 `docs/handover/LOG.md` 最上面一条，了解上一位留下的未完成事项。

## 3. 交棒（收工时）

1. 全量测试通过；前端改过的话构建产物已提交。
2. 更新 `docs/handover/HANDOVER.md` 中受影响的部分（模块、数据库版本、环境变量、已知问题）。
3. 在 `docs/handover/LOG.md` **最上面**按模板加一条交接记录：做了什么、怎么验证的、没做完的、部署要注意什么、给下一位的建议。
4. 改 `docs/handover/STATUS.md`：状态 → `空闲`，持有人清空，写「下一位」和「交接分支」。
5. 提交、推送，然后告诉所有者一句话部署指令：「把 `<你的分支>` 合并到 `main`，然后在服务器上运行 `sudo bash /opt/seo-analytics/deploy/update.sh`」。

合并前，你的分支比 `main` 多出提交，对方的检查会一直不通过。这是有意的：**合并（必要时部署）之后，下一位才能开工。**

## 4. 例外

- **只读审查随时可以做**：不持棒也可以读代码、给出意见，但不能提交。审查意见交给所有者，或者等拿到棒后再改。
- **强制交接**：只有项目所有者能决定（例如对方会话中断）。新持有人在 `LOG.md` 里写明「强制交接」和原因，不改动对方分支上未合并的提交，需要的话请所有者先合并或放弃那个分支。
- **对方没有 GitHub 推送权限**：由所有者把它的改动提交到它的分支，流程不变。
