#!/usr/bin/env python3
"""对 assemble_excel.py 输出的 xlsx 做一致性自检。

检查：
1. 行数合理性（警告，不是错误）
2. 每个运动员 `总分 ≈ Σ 器械得分 ± 0.01`（仅全能/团体）
3. 跳马 2 行约定：第 1 行有"得分"、第 2 行"运动员"为空（仅单项）
4. `备注：国家` 列的值都在 noc_mapping.json 中（warning）
5. 必填字段是否完整

用法：
  python validate.py --input result.xlsx
  python validate.py --input result.xlsx --sheet "开罗站"
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd


ASSETS = Path(__file__).resolve().parent.parent / "assets"


def load_noc_mapping() -> dict:
    path = ASSETS / "noc_mapping.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def detect_type(columns: list) -> str:
    """从列头猜 output_type"""
    col_set = set(columns)
    if "跳马单次得分" in col_set and "项目" in col_set:
        return "single"
    if any(c.endswith("D分") and not c.startswith("总") for c in col_set):
        return "all_around"
    return "unknown"


def validate_single(df: pd.DataFrame) -> list:
    """单项格式检查。决赛行数硬规则；资格赛软警告。"""
    issues = []
    # 分场次检查行数
    for session, sub in df.groupby("场次"):
        n = len(sub)
        session_str = str(session)
        is_vault = "跳马" in session_str
        is_final = "决赛" in session_str
        is_qual = "资格赛" in session_str

        if is_final and is_vault:
            # 决赛跳马：8 人 × 2 = 16 行标准；14-17 容忍（并列/只跳 1 跳）；其他硬错
            if n == 16:
                pass
            elif 14 <= n <= 17:
                issues.append(f"[WARN] 场次 {session}: 行数 {n}（预期 16 = 8 人 × 2 跳）—— 可能有并列或只跳 1 跳的运动员")
            else:
                issues.append(f"[ERROR] 场次 {session}: 行数 {n} ≠ 16（决赛跳马应为 8 人 × 2 跳）—— 很可能**漏行**或**多抽**")
        elif is_final and not is_vault:
            # 决赛非跳马：8 人标准；7 或 9 容忍（并列）；其他硬错
            if n == 8:
                pass
            elif n in (7, 9):
                issues.append(f"[WARN] 场次 {session}: 行数 {n}（预期 8 人）—— 可能并列或缺席")
            else:
                issues.append(f"[ERROR] 场次 {session}: 行数 {n} ≠ 8（决赛应为 8 人）—— 很可能**漏行**或**多抽**")
        elif is_qual and is_vault:
            # 资格赛跳马：宽松，通常 ≥ 16
            if n < 8:
                issues.append(f"[ERROR] 场次 {session}: 行数 {n}（资格赛跳马应 ≥ 8 行）")
            elif n < 16:
                issues.append(f"[WARN] 场次 {session}: 行数 {n}（资格赛跳马典型 ≥ 16 行）")
        elif is_qual and not is_vault:
            # 资格赛非跳马：宽松，通常 ≥ 10
            if n < 5:
                issues.append(f"[ERROR] 场次 {session}: 行数 {n}（资格赛单项应 ≥ 5 人）")
            elif n < 10:
                issues.append(f"[WARN] 场次 {session}: 行数 {n}（资格赛单项典型 ≥ 10 人）")
        else:
            # 无法分类决赛/资格赛：保留旧的宽松警告
            if is_vault and n not in (8, 14, 15, 16, 17):
                issues.append(f"[WARN] 场次 {session}: 行数 {n} 不是典型的跳马行数（8/14-17）")
            elif not is_vault and (n < 6 or n > 40):
                issues.append(f"[WARN] 场次 {session}: 行数 {n} 偏离典型单项范围（6-40）")

    # 跳马 2 行约定：跳马场次中，奇偶数行的"运动员"/"得分"交替
    vault_df = df[df["项目"] == "跳马"]
    for (session, name_bin), sub in vault_df.groupby(["场次", df["英文名"].fillna("")]):
        if len(sub) == 2:
            # 第 1 行应有"得分"，第 2 行"运动员"应空
            first = sub.iloc[0]
            second = sub.iloc[1]
            if pd.isna(first.get("得分")) and not pd.isna(second.get("得分")):
                issues.append(f"[ERROR] 跳马 {session} {name_bin}: 第 1/2 行得分顺序错误")

    return issues


def validate_all_around(df: pd.DataFrame) -> list:
    """全能/团体交叉校验：总分 ≈ Σ 器械得分"""
    issues = []
    # 识别器械列：所有以"得分"结尾、不以"总"开头的列
    score_cols = [
        c for c in df.columns
        if c.endswith("得分") and not c.startswith("总") and c != "跳马单次得分"
    ]
    if not score_cols:
        return issues

    for idx, row in df.iterrows():
        total = row.get("总分")
        if pd.isna(total):
            continue
        try:
            total = float(total)
        except (ValueError, TypeError):
            continue
        # 累加各器械得分
        sub = 0.0
        n_ok = 0
        for col in score_cols:
            v = row.get(col)
            try:
                sub += float(v)
                n_ok += 1
            except (ValueError, TypeError):
                pass
        if n_ok == len(score_cols):
            diff = abs(sub - total)
            if diff > 0.01:
                name = row.get("运动员") or row.get("英文名") or f"row {idx}"
                issues.append(
                    f"[ERROR] {name}: 总分={total:.3f} ≠ Σ器械得分={sub:.3f}（差 {diff:.3f}）"
                )
    return issues


def validate_noc(df: pd.DataFrame, noc_map: dict) -> list:
    """国家代码是否都在 noc_mapping 里"""
    issues = []
    if not noc_map:
        return issues

    # 找国家列
    col = None
    if "备注：国家" in df.columns:
        col = "备注：国家"
    elif "国家" in df.columns:
        col = "国家"

    if not col:
        return issues

    values = df[col].dropna().astype(str).unique()
    missing = []
    for v in values:
        v = v.strip().rstrip("*")
        # 跳过已中文化和空值
        if not v or any("\u4e00" <= ch <= "\u9fff" for ch in v):
            continue
        if v not in noc_map:
            missing.append(v)
    if missing:
        issues.append(
            f"[WARN] 以下国家代码未在 noc_mapping.json 中：{sorted(set(missing))}"
        )
    return issues


def validate_required(df: pd.DataFrame, output_type: str) -> list:
    """必填字段是否完整"""
    issues = []
    if output_type == "single":
        required = ["赛事", "场次", "英文名", "项目", "D分", "E分", "名次", "备注：国家"]
    else:
        required = ["赛事", "场次", "名次", "总分"]
    for col in required:
        if col not in df.columns:
            issues.append(f"[ERROR] 缺少必填列 {col}")
            continue
        null_count = df[col].isna().sum()
        # 团体表的队伍行运动员为空，个人行名次为空——不是错误
        # 单项跳马第 2 行的"运动员"和"得分"为空——不是错误
        if null_count > 0 and col in ("赛事", "场次"):
            issues.append(f"[ERROR] 列 {col} 有 {null_count} 个空值（必填）")
    return issues


def print_summary(df: pd.DataFrame, output_type: str) -> None:
    """打印概览"""
    print(f"\n=== 概览 ===")
    print(f"输出类型: {output_type}")
    print(f"总行数: {len(df)}")
    if "场次" in df.columns:
        sessions = df["场次"].value_counts().sort_index()
        print(f"场次分布:")
        for s, n in sessions.items():
            print(f"  {s}: {n}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True, help="xlsx 文件路径")
    ap.add_argument("--sheet", default=0, help="sheet 名或索引")
    args = ap.parse_args()

    sheet = args.sheet
    try:
        sheet = int(sheet)
    except (ValueError, TypeError):
        pass

    df = pd.read_excel(args.input, sheet_name=sheet, header=1)
    df = df.dropna(how="all")

    output_type = detect_type(df.columns.tolist())
    print(f"读取 {args.input} sheet={args.sheet} → {len(df)} 行 × {len(df.columns)} 列")

    issues = []
    issues += validate_required(df, output_type)

    if output_type == "single":
        issues += validate_single(df)
    elif output_type == "all_around":
        issues += validate_all_around(df)

    issues += validate_noc(df, load_noc_mapping())

    print_summary(df, output_type)

    if issues:
        print(f"\n=== 发现 {len(issues)} 条问题 ===")
        errors = [i for i in issues if i.startswith("[ERROR")]
        warnings = [i for i in issues if i.startswith("[WARN")]
        for i in errors:
            print(i)
        for i in warnings:
            print(i)
        if errors:
            sys.exit(1)
    else:
        print("\n=== ✓ 通过所有校验 ===")


if __name__ == "__main__":
    main()
