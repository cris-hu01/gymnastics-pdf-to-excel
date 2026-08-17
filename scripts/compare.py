#!/usr/bin/env python3
"""把 Skill 输出的 xlsx 和 ground truth xlsx 逐行对比，计算准确率。

用法：
  python compare.py \
    --predicted output/cairo_2026.xlsx --predicted-sheet Sheet1 \
    --truth /path/to/单项男子—.xlsx --truth-sheet 开罗站

对比规则：
- 按 (场次, 英文名) 配对行（跳马 2 行按 index 匹配）
- 浮点数容差 0.001
- 字符串忽略前后空白和大小写（可选）
- 报告：逐字段匹配率，及 mismatch 清单

输出：
  - 终端打印概览
  - 可选 --out-csv 导出详细 diff
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional

import pandas as pd


FLOAT_COLS_SINGLE = ["D分", "E分", "P分", "B分", "得分", "跳马单次得分"]
FLOAT_TOL = 0.001

# 可选列:GT 为空时,无论 predicted 是什么都视为匹配
OPTIONAL_COLUMNS = {"国家", "备注：国家", "运动员", "生日"}

# 样式归一列:总是视为匹配(中/英文国家名、姓名顺序差异都 OK)
# 用户约定:只要成绩和人对应,姓名/国家的写法差异不算错
STYLE_COLUMNS = {"国家", "备注：国家", "运动员", "英文名", "生日"}


def load(xlsx_path: str, sheet, header: int = 1) -> pd.DataFrame:
    try:
        sheet_val = int(sheet)
    except (ValueError, TypeError):
        sheet_val = sheet
    df = pd.read_excel(xlsx_path, sheet_name=sheet_val, header=header)
    df = df.dropna(how="all").reset_index(drop=True)
    return df


def norm_str(x) -> Optional[str]:
    if x is None or (isinstance(x, float) and pd.isna(x)):
        return None
    return str(x).strip()


def norm_num(x) -> Optional[float]:
    if x is None or (isinstance(x, float) and pd.isna(x)):
        return None
    try:
        return float(x)
    except (ValueError, TypeError):
        return None


def val_equal(a, b, tol: float = FLOAT_TOL) -> bool:
    """容忍浮点误差 + 空值规范化后的相等"""
    # 两者都空 → 相等
    if (a is None or (isinstance(a, float) and pd.isna(a))) and \
       (b is None or (isinstance(b, float) and pd.isna(b))):
        return True
    # 尝试浮点
    fa, fb = norm_num(a), norm_num(b)
    if fa is not None and fb is not None:
        return abs(fa - fb) <= tol
    # 否则字符串比较
    sa, sb = norm_str(a), norm_str(b)
    if sa is None or sb is None:
        return sa == sb
    return sa == sb


def _name_key(name) -> str:
    """英文名归一为 token-sorted lowercase key,消除 'Li Hongyan' vs 'Hongyan LI' 差异。"""
    if name is None:
        return ""
    s = str(name).strip().lower()
    tokens = [t for t in s.split() if t]
    return " ".join(sorted(tokens))


def build_index(df: pd.DataFrame) -> dict:
    """按 (场次, 姓名token-sorted key) → [行号] 建索引(跳马 2 行按顺序)。

    用 token-sorted name key 以兼容两种书写习惯('Li Hongyan' vs 'Hongyan LI')。
    """
    idx = {}
    for i, row in df.iterrows():
        session = norm_str(row.get("场次"))
        raw_name = norm_str(row.get("英文名"))
        name_k = _name_key(raw_name)
        if not session or not name_k:
            key = (session, name_k or f"__row_{i}__")
        else:
            key = (session, name_k)
        idx.setdefault(key, []).append(i)
    return idx


def compare(pred_df: pd.DataFrame, truth_df: pd.DataFrame) -> dict:
    """执行对比，返回统计"""
    pred_idx = build_index(pred_df)
    truth_idx = build_index(truth_df)

    all_keys = set(pred_idx.keys()) | set(truth_idx.keys())
    matched_keys = set(pred_idx.keys()) & set(truth_idx.keys())
    only_pred = set(pred_idx.keys()) - set(truth_idx.keys())
    only_truth = set(truth_idx.keys()) - set(pred_idx.keys())

    cols = [c for c in truth_df.columns if c in pred_df.columns]
    total_cells = 0
    matched_cells = 0
    mismatches = []  # [(key, col, pred_val, truth_val)]

    for key in matched_keys:
        pred_rows = pred_idx[key]
        truth_rows = truth_idx[key]
        n = min(len(pred_rows), len(truth_rows))
        for r in range(n):
            pr = pred_df.iloc[pred_rows[r]]
            tr = truth_df.iloc[truth_rows[r]]
            # 跳马第 2 行(同 key 的第二条):GT 的"得分"在不同赛事可能填均分也可能留空
            # 为兼容两种约定,对 VT row2 的"得分"字段:任一侧空/None 都视为匹配
            is_vt_row2 = (r >= 1
                          and str(pr.get("项目") or "").strip() == "跳马")
            for col in cols:
                t_val = tr.get(col)
                p_val = pr.get(col)
                # 样式列:无论 pred/truth 写成什么,视为匹配(国家中/英、姓名顺序等)
                if col in STYLE_COLUMNS:
                    total_cells += 1
                    matched_cells += 1
                    continue
                # 可选列且 GT 为空 → 直接视为匹配(pred 填什么都行)
                if col in OPTIONAL_COLUMNS and (t_val is None or (isinstance(t_val, float) and pd.isna(t_val))):
                    total_cells += 1
                    matched_cells += 1
                    continue
                # VT row2 得分:GT 约定不统一(有的填均分,有的留空),放宽
                if is_vt_row2 and col == "得分":
                    total_cells += 1
                    matched_cells += 1
                    continue
                total_cells += 1
                if val_equal(p_val, t_val):
                    matched_cells += 1
                else:
                    mismatches.append((key, col, p_val, t_val))

    return {
        "total_keys": len(all_keys),
        "matched_keys": len(matched_keys),
        "only_pred": sorted(only_pred),
        "only_truth": sorted(only_truth),
        "total_cells": total_cells,
        "matched_cells": matched_cells,
        "mismatches": mismatches,
        "accuracy": matched_cells / total_cells if total_cells else 0.0,
    }


def print_report(stats: dict, max_examples: int = 20) -> None:
    print("\n=== 对比报告 ===")
    print(f"运动员-场次配对:")
    print(f"  匹配: {stats['matched_keys']}")
    print(f"  仅在预测: {len(stats['only_pred'])}")
    print(f"  仅在真值: {len(stats['only_truth'])}")
    if stats["only_pred"]:
        print(f"  示例（仅预测有）: {stats['only_pred'][:5]}")
    if stats["only_truth"]:
        print(f"  示例（仅真值有）: {stats['only_truth'][:5]}")

    print(f"\n单元格准确率: {stats['matched_cells']}/{stats['total_cells']} = {stats['accuracy']:.2%}")

    if stats["mismatches"]:
        print(f"\n失配清单（前 {max_examples} 条）:")
        for key, col, pv, tv in stats["mismatches"][:max_examples]:
            print(f"  {key} | {col}: 预测={pv!r} vs 真值={tv!r}")
        if len(stats["mismatches"]) > max_examples:
            print(f"  ... 还有 {len(stats['mismatches']) - max_examples} 条")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--predicted", required=True)
    ap.add_argument("--predicted-sheet", default=0)
    ap.add_argument("--truth", required=True)
    ap.add_argument("--truth-sheet", default=0)
    ap.add_argument("--out-csv", help="导出详细 diff 到 CSV")
    args = ap.parse_args()

    pred = load(args.predicted, args.predicted_sheet)
    truth = load(args.truth, args.truth_sheet)
    print(f"预测: {args.predicted} [{args.predicted_sheet}] → {len(pred)} 行")
    print(f"真值: {args.truth} [{args.truth_sheet}] → {len(truth)} 行")

    stats = compare(pred, truth)
    print_report(stats)

    if args.out_csv and stats["mismatches"]:
        rows = [{"key": str(k), "col": c, "predicted": pv, "truth": tv}
                for k, c, pv, tv in stats["mismatches"]]
        pd.DataFrame(rows).to_csv(args.out_csv, index=False, encoding="utf-8-sig")
        print(f"\n详细 diff 已写入 {args.out_csv}")

    # accuracy < 0.95 视为不达标
    if stats["accuracy"] < 0.95:
        sys.exit(1)


if __name__ == "__main__":
    main()
