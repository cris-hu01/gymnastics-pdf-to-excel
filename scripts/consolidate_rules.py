#!/usr/bin/env python3
"""扫 learned-issues.jsonl，找出需要回补主规则的 (category, column) 组。

触发规则：
- 初次：同 tag active issue ≥ 3 条
- 被 rejected 一次后：该 tag 阈值翻倍（3 → 6 → 12 → 24 ...）

输出：JSON 格式的 candidates 列表。主 agent 据此判断是否启动 rule-consolidation 回补流程。
"""

from __future__ import annotations

import collections
import fcntl
import json
import sys
from pathlib import Path

LOGS = Path(__file__).resolve().parent.parent / "logs"
ISSUES_FILE = LOGS / "learned-issues.jsonl"
THRESHOLD_FRESH = 3


def load_issues() -> list[dict]:
    if not ISSUES_FILE.exists():
        return []
    with open(ISSUES_FILE) as f:
        fcntl.flock(f, fcntl.LOCK_SH)
        try:
            return [json.loads(line) for line in f if line.strip()]
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def find_candidates() -> list[dict]:
    issues = load_issues()
    active = [i for i in issues if i.get("status", "active") == "active"]

    by_tag: dict[str, list[dict]] = collections.defaultdict(list)
    for i in active:
        tag = i.get("tag") or f"{i.get('category','?')}__{i.get('column','?')}"
        by_tag[tag].append(i)

    rejected_history = [i for i in issues if i.get("status") == "rejected"]
    rejected_by_tag = collections.Counter(
        (r.get("tag") or f"{r.get('category','?')}__{r.get('column','?')}")
        for r in rejected_history
    )

    candidates = []
    for tag, group in by_tag.items():
        rejected_times = rejected_by_tag[tag]
        threshold = THRESHOLD_FRESH * (2 ** rejected_times)
        if len(group) >= threshold:
            candidates.append({
                "tag": tag,
                "count": len(group),
                "threshold": threshold,
                "rejected_history": rejected_times,
                "issues": group,
            })
    return candidates


def main() -> int:
    cands = find_candidates()
    print(json.dumps(cands, ensure_ascii=False, indent=2))
    return 0 if not cands else 2  # exit 2 = candidates found, main agent should react


if __name__ == "__main__":
    sys.exit(main())
