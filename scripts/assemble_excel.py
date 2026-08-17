#!/usr/bin/env python3
"""将 JSON 抽取结果组装成标准 Excel。

输入：JSON 文件（schema 见 extraction-rules.md 末尾）
输出：xlsx 文件，第 1 行警告、第 2 行表头、第 3 行起数据

用法：
  python assemble_excel.py --input records.json --output result.xlsx

  或指定覆盖 meta（如果 JSON 里没填）：
  python assemble_excel.py --input records.json --type single --gender 男子 --output result.xlsx

如果输出类型是 all_around/team，脚本会按 meta.apparatus_order 或性别默认顺序生成列。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, List, Optional

import pandas as pd
from openpyxl import Workbook


WARNING_TEXT = (
    "注意：赛事和场次名需要与系统中名称保持一致，"
    "项目名需与下拉内容保持一致，运动员姓名需与系统保持一致"
)

APPARATUS_ORDER = {
    "男子": ["自由体操", "鞍马", "吊环", "跳马", "双杠", "单杠"],
    "女子": ["跳马", "高低杠", "平衡木", "自由体操"],
}

# 单项 14 列
SINGLE_COLUMNS = [
    "赛事", "场次", "运动员", "英文名", "生日", "项目",
    "D分", "E分", "P分", "B分", "得分", "跳马单次得分",
    "名次", "备注：国家",
]

# 全能/团体基础 11 列(含 Japan 加点)
AA_BASE_COLUMNS = [
    "赛事", "场次", "国家", "运动员", "英文名", "生日",
    "名次", "总分", "总D分", "总E分", "加点",
]

# 每器械的 6 字段
AA_FIELDS = ["D分", "E分", "P分", "B分", "得分", "排名"]


def make_aa_columns(apparatus_list: List[str]) -> List[str]:
    """生成全能/团体的完整列列表"""
    cols = list(AA_BASE_COLUMNS)
    for app in apparatus_list:
        for field in AA_FIELDS:
            cols.append(f"{app}{field}")
    return cols


def records_to_dataframe(
    records: List[Dict],
    output_type: str,
    columns: List[str],
) -> pd.DataFrame:
    """把 records 列表转成 DataFrame，保留列顺序；缺失列填 None"""
    df = pd.DataFrame(records)
    for col in columns:
        if col not in df.columns:
            df[col] = None
    # 只保留定义的列（额外字段丢弃）
    df = df[columns]
    return df


def col_number_format(col_name: str) -> Optional[str]:
    """按列名返回 Excel 数字格式：
    - 整数列（名次/排名）→ '0'
    - D/P/B 类 → '0.0'（1 位小数）
    - E/得分/总分 类 → '0.000'（3 位小数）
    - 其他（文本列）→ None（不设格式）
    """
    if col_name == "名次" or col_name.endswith("排名"):
        return "0"
    if col_name.endswith("E分") or col_name.endswith("得分") or col_name == "总分":
        return "0.000"
    if col_name == "加点":
        return "0.000"          # 加点可含 3 位小数(如 0.025); 用 0.0 会显示成 0.0 造成误读
    if col_name.endswith("D分") or col_name.endswith("P分") or col_name.endswith("B分"):
        return "0.0"
    return None


def _cell_num(ws, r: int, c: int) -> float:
    """读单元格数值，None/非数字返回 0.0"""
    v = ws.cell(r, c).value
    return float(v) if isinstance(v, (int, float)) else 0.0


def _add_team_formulas(ws, columns: List[str], n_data_rows: int) -> None:
    """为团体 Excel 计算并填入数值（非公式）。

    运动员行：总分=Σ项目得分, 总D分=Σ项目D分, 总E分=总分-总D分
    队伍行：项目D=Σ运动员D, 项目E=项目得分-D, 总分/总D分/总E分 同上
    """
    col_map = {name: i + 1 for i, name in enumerate(columns)}

    # (d_col, e_col, score_col) 1-based indices
    apparatus = []
    for i, name in enumerate(columns):
        if name.endswith("D分") and name != "总D分":
            apparatus.append((i + 1, i + 2, i + 5))

    h_ci, i_ci, j_ci = col_map["总分"], col_map["总D分"], col_map["总E分"]
    rank_ci = col_map["名次"]

    data_start, data_end = 3, 3 + n_data_rows - 1

    # Detect team blocks
    blocks = []
    cur_team, cur_aths = None, []
    for r in range(data_start, data_end + 1):
        if ws.cell(r, rank_ci).value is not None:
            if cur_team is not None:
                blocks.append((cur_team, cur_aths))
            cur_team, cur_aths = r, []
        else:
            cur_aths.append(r)
    if cur_team is not None:
        blocks.append((cur_team, cur_aths))

    for team_row, ath_rows in blocks:
        if not ath_rows:
            continue

        # --- Athlete rows ---
        for ar in ath_rows:
            h_val = sum(_cell_num(ws, ar, sc) for _, _, sc in apparatus)
            i_val = sum(_cell_num(ws, ar, dc) for dc, _, _ in apparatus)
            j_val = round(h_val - i_val, 3)
            ws.cell(ar, h_ci).value = round(h_val, 3)
            ws.cell(ar, i_ci).value = round(i_val, 1)
            ws.cell(ar, j_ci).value = j_val

        # --- Team row: apparatus D sum & E ---
        for d_ci_a, e_ci_a, s_ci_a in apparatus:
            d_sum = round(sum(_cell_num(ws, ar, d_ci_a) for ar in ath_rows), 1)
            score_val = _cell_num(ws, team_row, s_ci_a)
            e_val = round(score_val - d_sum, 3)
            ws.cell(team_row, d_ci_a).value = d_sum
            ws.cell(team_row, e_ci_a).value = e_val

        # --- Team row: H / I / J ---
        h_val = sum(_cell_num(ws, team_row, sc) for _, _, sc in apparatus)
        i_val = sum(_cell_num(ws, team_row, dc) for dc, _, _ in apparatus)
        j_val = round(h_val - i_val, 3)
        ws.cell(team_row, h_ci).value = round(h_val, 3)
        ws.cell(team_row, i_ci).value = round(i_val, 1)
        ws.cell(team_row, j_ci).value = j_val


def write_excel(
    df: pd.DataFrame, columns: List[str], out_path: Path, output_type: str = "single",
) -> None:
    """写 Excel：第 1 行 A1 是警告，第 2 行是表头，第 3 行起是数据"""
    wb = Workbook()
    ws = wb.active
    ws.title = "Sheet1"

    # Row 1: 警告（仅 A1）
    ws.cell(row=1, column=1, value=WARNING_TEXT)

    # Row 2: 表头
    for ci, col in enumerate(columns, start=1):
        ws.cell(row=2, column=ci, value=col)

    # 预计算每列的数字格式
    col_fmts = [col_number_format(c) for c in columns]

    # Row 3+: 数据（空值也应用格式，用户手动填值时显示一致）
    for ri, row in enumerate(df.itertuples(index=False), start=3):
        for ci, value in enumerate(row, start=1):
            is_null = value is None or (isinstance(value, float) and pd.isna(value))
            cell = ws.cell(row=ri, column=ci, value=None if is_null else value)
            fmt = col_fmts[ci - 1]
            if fmt:
                cell.number_format = fmt

    if output_type == "team":
        _add_team_formulas(ws, columns, len(df))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)


def detect_record_gender(record: Dict) -> Optional[str]:
    """按 '场次' 字段开头识别记录性别：'男子...' / '女子...' / '混合...'"""
    session = record.get("场次") or ""
    for g in ("男子", "女子", "混合"):
        if session.startswith(g):
            return g
    return None


def columns_for(output_type: str, gender: Optional[str], meta: Dict) -> List[str]:
    if output_type == "single":
        return SINGLE_COLUMNS
    if output_type in ("all_around", "team"):
        apparatus_list = meta.get("apparatus_order")
        if not apparatus_list:
            if gender not in APPARATUS_ORDER:
                raise ValueError(f"全能/团体需要指定 gender 或 meta.apparatus_order")
            apparatus_list = APPARATUS_ORDER[gender]
        return make_aa_columns(apparatus_list)
    raise ValueError(f"未知 output_type={output_type!r}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True, help="JSON 文件路径")
    ap.add_argument("--output", required=True,
                    help="输出 xlsx 路径。--split-by-gender 时作 basename（自动追加 -男子/-女子/-混合）")
    ap.add_argument("--type", choices=["single", "all_around", "team"],
                    help="输出类型（覆盖 JSON meta）")
    ap.add_argument("--gender", choices=["男子", "女子", "混合"],
                    help="性别（覆盖 JSON meta，不分性别的单一文件模式用）")
    ap.add_argument("--split-by-gender", action="store_true",
                    help="按性别拆成多个 xlsx（男子/女子各一份）；默认**开启**，显式 --no-split 可关")
    ap.add_argument("--no-split", action="store_true",
                    help="关闭按性别拆分，输出单个 xlsx（默认行为已改为拆分）")
    args = ap.parse_args()

    data = json.loads(Path(args.input).read_text(encoding="utf-8"))
    meta = data.get("meta", {}) if isinstance(data, dict) else {}
    records = data.get("records", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])

    output_type = args.type or meta.get("output_type")
    cli_gender = args.gender or meta.get("gender")

    # 默认开启 split（用户明确 --no-split 才关）
    split = not args.no_split

    if not split:
        # 单文件模式
        try:
            columns = columns_for(output_type, cli_gender, meta)
        except ValueError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            sys.exit(1)
        df = records_to_dataframe(records, output_type, columns)
        out = Path(args.output)
        write_excel(df, columns, out, output_type=output_type)
        print(f"OK: 写入 {out}  ({len(df)} 条记录, {len(columns)} 列)")
        return

    # 按 record["场次"] 开头分组
    groups: Dict[str, List[Dict]] = {}
    for rec in records:
        g = detect_record_gender(rec) or cli_gender or "未知"
        groups.setdefault(g, []).append(rec)

    # 为每个性别分别输出
    base = Path(args.output)
    stem = base.stem
    out_dir = base.parent
    suffix = base.suffix or ".xlsx"

    for g, recs in groups.items():
        try:
            cols = columns_for(output_type, g if g in APPARATUS_ORDER else cli_gender, meta)
        except ValueError as e:
            print(f"ERROR({g}): {e}", file=sys.stderr)
            continue
        df = records_to_dataframe(recs, output_type, cols)
        out_path = out_dir / f"{stem}-{g}{suffix}"
        write_excel(df, cols, out_path, output_type=output_type)
        print(f"OK: 写入 {out_path}  ({len(df)} 条记录, {len(cols)} 列)")


if __name__ == "__main__":
    main()
