#!/usr/bin/env python3
"""Issue-tag 集合棘轮: 对比 baseline 和 new 的 validate_all.py --json 报告,
决定 per-PDF fixup 是 keep 还是 revert.

不引入打分机制 —— 直接比较 tag 集合:
- 引入任何新 red tag → revert
- 引入新 yellow tag 且 strict 模式 → revert
- 总 tag 数未减少 → revert
- 否则 keep (严格子集改进)

Tag 定义 (MVP): "{layer}__{red/yellow_example 原文}"
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def extract_tags(report: dict) -> dict:
    """从 validate_all.py --json 输出抽 tag 集合.

    实际 schema (见 validate_all.py:71-91):
        report["layers"][L]["red_examples"]   -> list[str]
        report["layers"][L]["yellow_examples"] -> list[str]
    """
    red, yellow = set(), set()
    for name, info in report.get("layers", {}).items():
        for ex in info.get("red_examples", []):
            red.add(f"{name}__{ex.strip()}")
        for ex in info.get("yellow_examples", []):
            yellow.add(f"{name}__{ex.strip()}")
    return {"red_tags": sorted(red), "yellow_tags": sorted(yellow)}


def decide(baseline: dict, new: dict, strict: bool = True) -> dict:
    br = set(baseline["red_tags"])
    bw = set(baseline["yellow_tags"])
    nr = set(new["red_tags"])
    nw = set(new["yellow_tags"])

    new_red = nr - br
    new_yellow = nw - bw
    resolved = sorted((br | bw) - (nr | nw))
    improved = (len(nr) + len(nw)) < (len(br) + len(bw))

    baseline_count = len(br) + len(bw)
    new_count = len(nr) + len(nw)
    common = {"baseline_count": baseline_count, "new_count": new_count}

    if new_red:
        return {"decision": "revert", "reason": "new_red_tags",
                "new_red_tags": sorted(new_red), **common}
    if new_yellow and strict:
        return {"decision": "revert", "reason": "new_yellow_tags_strict",
                "new_yellow_tags": sorted(new_yellow), **common}
    if not improved:
        return {"decision": "revert", "reason": "no_net_improvement", **common}

    return {"decision": "keep", "reason": "strict_subset_improvement",
            "resolved": resolved, **common}


def load_tags(path: Path) -> dict:
    """接受两种输入格式:
    1. .baseline.json sidecar: {"baseline_red_tags": [...], "baseline_yellow_tags": [...]}
    2. validate_all --json 原始输出: {"layers": {...}}
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    if "baseline_red_tags" in data:
        return {"red_tags": data["baseline_red_tags"],
                "yellow_tags": data["baseline_yellow_tags"]}
    if "red_tags" in data:
        return data
    return extract_tags(data)


def freeze_baseline(report_path: Path, out_path: Path) -> dict:
    """从 validate_all --json 报告提取 tag 集合,写入 .baseline.json sidecar."""
    import datetime
    tags = extract_tags(json.loads(report_path.read_text(encoding="utf-8")))
    sidecar = {
        "frozen_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "baseline_red_tags": tags["red_tags"],
        "baseline_yellow_tags": tags["yellow_tags"],
    }
    out_path.write_text(json.dumps(sidecar, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    return sidecar


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", help=".baseline.json 或 validate_all --json 输出")
    ap.add_argument("--new", help="本轮 validate_all --json 输出")
    ap.add_argument("--lenient", action="store_true",
                    help="允许新 yellow tag(只要总 tag 数减)")
    ap.add_argument("--out", help="把决策结果写到这个 JSON (可选)")
    ap.add_argument("--freeze-baseline",
                    help="从 validate_all --json 冻结 baseline tag 集合到这个路径; "
                         "需搭配 --new <report.json>")
    args = ap.parse_args()

    # freeze-baseline 模式
    if args.freeze_baseline:
        if not args.new:
            print("ERROR: --freeze-baseline 需要 --new <report.json>", file=sys.stderr)
            sys.exit(2)
        sidecar = freeze_baseline(Path(args.new), Path(args.freeze_baseline))
        print(f"baseline frozen: {len(sidecar['baseline_red_tags'])} 🔴 + "
              f"{len(sidecar['baseline_yellow_tags'])} 🟡 → {args.freeze_baseline}")
        sys.exit(0)

    # 正常决策模式
    if not args.baseline or not args.new:
        print("ERROR: 需要 --baseline 和 --new 两个参数", file=sys.stderr)
        sys.exit(2)

    baseline = load_tags(Path(args.baseline))
    new = load_tags(Path(args.new))

    result = decide(baseline, new, strict=not args.lenient)
    out = json.dumps(result, ensure_ascii=False, indent=2)
    print(out)
    if args.out:
        Path(args.out).write_text(out, encoding="utf-8")

    sys.exit(0 if result["decision"] == "keep" else 1)


if __name__ == "__main__":
    main()
