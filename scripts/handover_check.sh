#!/usr/bin/env bash
# 接棒前检查：能不能开始改代码。用法：
#   bash scripts/handover_check.sh <你的分支名> [--resume]
# 退出码：0 可以开工；1 有人在开发或交棒未合并；2 你自己的分支有未合并提交（继续自己的工作时加 --resume）
set -uo pipefail

ME="${1:-}"
RESUME="${2:-}"
if [[ -z "$ME" || "$ME" == -* ]]; then
  echo "用法：bash scripts/handover_check.sh <你的分支名> [--resume]" >&2
  exit 1
fi

git fetch --quiet origin || { echo "✗ 无法 fetch origin，先解决网络/权限问题" >&2; exit 1; }

if ! STATUS="$(git show origin/main:docs/handover/STATUS.md 2>/dev/null)"; then
  echo "✗ main 上还没有 docs/handover/STATUS.md：交接文档尚未合并到 main，请所有者先合并。"
  exit 1
fi
STATE="$(printf '%s\n' "$STATUS" | sed -n 's/^| 状态 | *\([^|]*\) *|.*/\1/p' | head -1 | xargs)"
HOLDER="$(printf '%s\n' "$STATUS" | sed -n 's/^| 持有人 | *\([^|]*\) *|.*/\1/p' | head -1 | xargs)"
NEXT="$(printf '%s\n' "$STATUS" | sed -n 's/^| 下一位 | *\([^|]*\) *|.*/\1/p' | head -1 | xargs)"
echo "main: $(git log -1 --format='%h %s' origin/main)"
echo "状态：${STATE:-未知}　持有人：${HOLDER:-—}　下一位：${NEXT:-—}"

fail=0
if [[ "$STATE" != "空闲" ]]; then
  echo "✗ 状态不是「空闲」，当前持有人：${HOLDER:-未知}。不要改代码。"
  fail=1
fi

BRANCHES="$(git show origin/main:docs/handover/branches.txt 2>/dev/null || cat docs/handover/branches.txt)"
while read -r who branch; do
  [[ -z "${who:-}" || "$who" == \#* || -z "${branch:-}" ]] && continue
  git rev-parse --verify --quiet "origin/$branch" >/dev/null || continue
  ahead="$(git rev-list --count "origin/main..origin/$branch")"
  [[ "$ahead" -eq 0 ]] && continue
  if [[ "$branch" == "$ME" ]]; then
    if [[ "$RESUME" != "--resume" ]]; then
      echo "! 你自己的分支 $branch 比 main 多 $ahead 个提交（未合并）。"
      echo "  若是上一轮交棒还没合并：请所有者先合并。若是你自己没做完的工作：确认后加 --resume 继续。"
      [[ "$fail" -eq 0 ]] && fail=2
    fi
  else
    echo "✗ 维护者 $who 的分支 $branch 比 main 多 $ahead 个提交：对方正在开发，或交棒后尚未合并。"
    git log --format='    %h %ad %s' --date=format:'%d/%m/%Y' -5 "origin/main..origin/$branch"
    fail=1
  fi
done <<< "$BRANCHES"

if [[ "$fail" -eq 0 ]]; then
  echo "✓ 可以接棒：先把 STATUS.md 改成「开发中」并推送，再开始改代码。"
fi
exit "$fail"
