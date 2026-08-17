#!/usr/bin/env python3
"""L3 团体公式校验:队伍汇总行 D/E/得分 = Σ 成员。

非团体表自动跳过(exit 0)。

Exit: 0 / 1(有队伍不一致)
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path

import openpyxl

HEADER_ROW = 1
DATA_START = 2


def _f(v):
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (ValueError, TypeError):
        return None


def eq3(a, b) -> bool:
    """Display-precision 精确等于(3 位小数)。两者任一 None 返回 False。"""
    if a is None or b is None:
        return False
    return round(float(a), 3) == round(float(b), 3)


def load(path):
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    wb.close()
    headers = list(rows[HEADER_ROW])
    records = []
    for row in rows[DATA_START:]:
        if all(v is None for v in row):
            continue
        rec = {h: row[j] if j < len(row) else None for j, h in enumerate(headers) if h is not None}
        records.append(rec)
    return headers, records


def is_team(headers):
    return "国家" in headers and "总D分" in headers and "项目" not in headers


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    args = ap.parse_args()

    headers, records = load(args.input)
    print(f"=== L3 团体公式 [{Path(args.input).name}] ===")
    if not is_team(headers):
        print("not a team xlsx, skipped")
        sys.exit(0)

    # 找器械列(以"D分"结尾且非"总D分"):同 assemble_excel 逻辑
    app_d_cols = [h for h in headers if isinstance(h, str) and h.endswith("D分") and h != "总D分"]
    app_score_cols = [h for h in headers if isinstance(h, str) and h.endswith("得分") and h not in ("总分", "跳马单次得分")]

    # 按 (场次, 国家) 分组
    groups = defaultdict(list)
    for r in records:
        key = (r.get("场次"), r.get("国家"))
        groups[key].append(r)

    errors = []
    for (changci, country), rs in groups.items():
        if not country:
            continue
        # 汇总行:运动员为空 或 运动员==国家
        summary = None
        members = []
        for r in rs:
            athlete = r.get("运动员")
            if athlete is None or str(athlete).strip() == "" or athlete == country:
                if summary is None:
                    summary = r
                else:
                    members.append(r)
            else:
                members.append(r)
        if summary is None or not members:
            errors.append(f"🟡 [{changci}/{country}] 缺汇总行或成员")
            continue

        # 逐列核对
        for col in app_d_cols + app_score_cols + ["总D分", "总分"]:
            if col not in headers:
                continue
            summary_val = _f(summary.get(col))
            if summary_val is None:
                continue
            member_sum = sum(_f(m.get(col)) or 0 for m in members)
            if not eq3(summary_val, member_sum):
                errors.append(f"🔴 [{changci}/{country}] {col}={summary_val} 但 Σ 成员={member_sum:.3f}(差={summary_val-member_sum:+.3f})")

    print(f"队伍数:{len(groups)}")
    print(f"🔴 错误:{sum(1 for e in errors if e.startswith('🔴'))}")
    for e in errors:
        print(e)

    if any(e.startswith("🔴") for e in errors):
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
