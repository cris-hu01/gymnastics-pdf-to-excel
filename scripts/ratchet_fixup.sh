#!/usr/bin/env bash
# Per-PDF fixup ratchet 的 git sandbox 封装.
# 把 cp 快照升级为 ephemeral git repo: /tmp/pdf-fix-{hash}/
#
# 用法:
#   ratchet_fixup.sh --phase prepare  --event-dir DIR --pdf PDF
#   ratchet_fixup.sh --phase commit   --event-dir DIR --pdf PDF --round N
#   ratchet_fixup.sh --phase revert   --event-dir DIR --pdf PDF
#   ratchet_fixup.sh --phase cleanup  --event-dir DIR --pdf PDF
#
# Phase 语义:
#   prepare: 首次进 Step 7 时调用. 创建 /tmp/pdf-fix-{hash}/ 并 git init,
#            cp event_dir/*.json 进去作为 baseline commit + tag.
#   commit:  一轮 fixup keep 时调用. 把 event_dir 当前 JSON 复制到 sandbox,
#            commit 并 tag kept-rN.
#   revert:  一轮 fixup revert 时调用. 从 sandbox baseline 恢复 event_dir 的 JSON,
#            重跑 5b (由主 agent 接手) 让 xlsx 与 JSON 一致.
#   cleanup: Step 9 归档前调用. 把 git log 导出到 logs/pdf-fix-history/ 后 rm -rf sandbox.

set -euo pipefail

PHASE=""
EVENT_DIR=""
PDF=""
ROUND=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --phase) PHASE="$2"; shift 2 ;;
    --event-dir) EVENT_DIR="$2"; shift 2 ;;
    --pdf) PDF="$2"; shift 2 ;;
    --round) ROUND="$2"; shift 2 ;;
    *) echo "unknown arg: $1" >&2; exit 2 ;;
  esac
done

[[ -z "$PHASE" || -z "$EVENT_DIR" || -z "$PDF" ]] && {
  echo "usage: ratchet_fixup.sh --phase prepare|commit|revert|cleanup --event-dir DIR --pdf PDF [--round N]" >&2
  exit 2
}

PDF_HASH=$(shasum -a 256 "$PDF" | head -c 8)
SANDBOX="/tmp/pdf-fix-${PDF_HASH}"
SKILL_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
HISTORY_DIR="${SKILL_ROOT}/logs/pdf-fix-history"

case "$PHASE" in
  prepare)
    if [[ -d "$SANDBOX/.git" ]]; then
      echo "sandbox 已存在: $SANDBOX (复用现有状态)"
      exit 0
    fi
    mkdir -p "$SANDBOX"
    cp "$EVENT_DIR"/*.json "$SANDBOX/" 2>/dev/null || {
      echo "ERROR: $EVENT_DIR 下没有 JSON (Step 5a 未产出?)" >&2
      rm -rf "$SANDBOX"
      exit 1
    }
    cd "$SANDBOX"
    git init -q
    git add -A
    git -c user.email=ratchet@local -c user.name=ratchet commit -q -m "baseline pdf=${PDF_HASH}"
    git tag baseline
    echo "sandbox prepared: $SANDBOX (baseline tagged)"
    ;;

  commit)
    [[ -z "$ROUND" ]] && { echo "ERROR: --round N required for commit phase" >&2; exit 2; }
    [[ ! -d "$SANDBOX/.git" ]] && { echo "ERROR: sandbox missing, run prepare first" >&2; exit 1; }
    cp "$EVENT_DIR"/*.json "$SANDBOX/"
    cd "$SANDBOX"
    git add -A
    git -c user.email=ratchet@local -c user.name=ratchet commit -q -m "kept round ${ROUND}" || {
      echo "no changes to commit (JSON identical to previous state)"
      exit 0
    }
    git tag "kept-r${ROUND}"
    echo "committed: kept-r${ROUND}"
    ;;

  revert)
    [[ ! -d "$SANDBOX/.git" ]] && { echo "ERROR: sandbox missing" >&2; exit 1; }
    cd "$SANDBOX"
    git checkout -q baseline -- .
    cp "$SANDBOX"/*.json "$EVENT_DIR/"
    echo "reverted event_dir to baseline (remember to rerun assemble_excel.py)"
    ;;

  cleanup)
    if [[ -d "$SANDBOX/.git" ]]; then
      mkdir -p "$HISTORY_DIR"
      TS=$(date +%Y%m%d-%H%M%S)
      LOG_FILE="${HISTORY_DIR}/${PDF_HASH}-${TS}.log"
      cd "$SANDBOX"
      {
        echo "# pdf_hash=${PDF_HASH} pdf=${PDF}"
        echo "# archived_at=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
        echo ""
        echo "## tags"
        git tag
        echo ""
        echo "## log"
        git log --oneline --decorate
      } > "$LOG_FILE"
      echo "history archived: $LOG_FILE"
      cd /
      rm -rf "$SANDBOX"
      echo "sandbox cleaned: $SANDBOX"
    else
      echo "no sandbox to clean (never prepared, or already cleaned)"
    fi
    ;;

  *)
    echo "unknown phase: $PHASE" >&2
    exit 2
    ;;
esac
