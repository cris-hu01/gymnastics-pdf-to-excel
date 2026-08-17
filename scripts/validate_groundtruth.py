#!/usr/bin/env python3
"""L4 与 ground truth xlsx 精确逐行对比。

复用现有 compare.py 的对比逻辑,但把阈值收紧:任一字段不符即 exit 1。

Usage:
  validate_groundtruth.py --input <xlsx> --truth <gt_xlsx> --sheet <sheet>
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import compare as cmp_mod


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--truth", required=True)
    ap.add_argument("--sheet", required=True, help="ground truth sheet 名或索引")
    ap.add_argument("--predicted-sheet", default=0, help="预测 xlsx 的 sheet,默认 0")
    args = ap.parse_args()

    print(f"=== L4 Ground Truth [{Path(args.input).name} vs {Path(args.truth).name}#{args.sheet}] ===")

    pred_df = cmp_mod.load(args.input, args.predicted_sheet, header=1)
    gt_df = cmp_mod.load(args.truth, args.sheet, header=1)

    # 调 compare 的核心对比函数
    result = cmp_mod.compare_dfs(pred_df, gt_df) if hasattr(cmp_mod, "compare_dfs") else None

    # 若 compare.py 没暴露 compare_dfs,降级:直接子进程调用
    if result is None:
        import subprocess
        r = subprocess.run([
            sys.executable,
            str(Path(__file__).parent / "compare.py"),
            "--predicted", args.input,
            "--predicted-sheet", str(args.predicted_sheet),
            "--truth", args.truth,
            "--truth-sheet", str(args.sheet),
        ], capture_output=True, text=True)
        print(r.stdout)
        if r.stderr:
            print(r.stderr, file=sys.stderr)
        # 简单:根据 compare.py 输出里的 mismatch 数解析
        has_mismatch = "mismatch" in r.stdout.lower() and "0 mismatch" not in r.stdout.lower()
        if has_mismatch or r.returncode != 0:
            print("❌ L4 失败")
            sys.exit(1)
        print("✅ L4 通过")
        sys.exit(0)

    # 走 compare_dfs 路径
    mismatches = result.get("mismatches", [])
    if mismatches:
        print(f"🔴 {len(mismatches)} 处不一致")
        for m in mismatches[:20]:
            print(f"  {m}")
        sys.exit(1)
    print("✅ L4 通过")
    sys.exit(0)


if __name__ == "__main__":
    main()
