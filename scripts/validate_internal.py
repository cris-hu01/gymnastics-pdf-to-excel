#!/usr/bin/env python3
"""L1 内部一致性校验。

检查项:
- 单项行级 D+E+P+B ≈ 得分
- 全能总分 ≈ 总D+总E
- 名次单调(FIG 跳号规则)
- NOC 不是 3 字母 IOC 码(应已映射)
- 跳马两行 NOC 一致
- 同场次 (英文名, 项目) 唯一
- 行数合理性(🟡)

Exit: 0 全通过 / 1 有 🔴
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path

import openpyxl

HEADER_ROW = 1  # 0-based:第 2 行为表头
DATA_START = 2  # 0-based:第 3 行起为数据
RANK_CMP_TOL = 0.001  # 极小容差防浮点噪声(仅用于名次 vs 得分单调性比较)

IOC_CODE_RE = re.compile(r"^[A-Z]{3}\d?$")


def load_xlsx(path: str):
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    wb.close()
    if len(rows) < DATA_START + 1:
        return [], []
    headers = [h for h in rows[HEADER_ROW] if h is not None]
    records = []
    for row in rows[DATA_START:]:
        if all(v is None for v in row):
            continue
        rec = {}
        for i, h in enumerate(rows[HEADER_ROW]):
            if h is None:
                continue
            rec[h] = row[i] if i < len(row) else None
        records.append(rec)
    return headers, records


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


def _is_team(headers: list) -> bool:
    has_country = "国家" in headers
    has_total_d = "总D分" in headers
    has_item = "项目" in headers
    return has_country and has_total_d and not has_item


def _is_aa(headers: list) -> bool:
    has_total = "总分" in headers
    has_total_d = "总D分" in headers
    has_item = "项目" in headers
    return has_total and has_total_d and not has_item


def check_single_row_sum(records, errors, warnings):
    """单项:D + E + P + B = 得分(display-precision 精确等于)。跳马跳过(得分是双跳平均,非单行可算)。"""
    for i, r in enumerate(records):
        if r.get("项目") == "跳马":
            continue  # 跳马"得分"是两跳平均,不做单行校验
        d, e, p, b, score = _f(r.get("D分")), _f(r.get("E分")), _f(r.get("P分")), _f(r.get("B分")), _f(r.get("得分"))
        if score is None or d is None or e is None:
            continue
        calc = d + e + (p or 0) + (b or 0)
        if not eq3(calc, score):
            errors.append(f"🔴 行 {i+3} [{r.get('运动员') or r.get('英文名')}] 得分={score} 但 D+E+P+B={calc:.3f} (≠)")


def check_aa_totals(records, headers, errors, warnings):
    """全能:总分 = 总D + 总E + 加点(GT 约定 总E 已含 ΣP、ΣB, 不含加点);display-precision 精确等于。"""
    app_score_cols = [h for h in headers if h.endswith("得分") and h not in ("总分", "跳马单次得分")]
    for i, r in enumerate(records):
        total = _f(r.get("总分"))
        total_d = _f(r.get("总D分"))
        total_e = _f(r.get("总E分"))
        katen = _f(r.get("加点")) or 0
        if total is None:
            continue
        if total_d is not None and total_e is not None:
            calc = total_d + total_e + katen
            if not eq3(calc, total):
                diff = total - calc
                errors.append(f"🔴 全能行 {i+3} [{r.get('英文名')}] 总分={total} 但 总D+总E+加点={calc:.3f} (差={diff:+.3f})")
        if total is not None and app_score_cols:
            sum_score = sum((_f(r.get(c)) or 0) for c in app_score_cols) + katen
            if not eq3(total, sum_score):
                diff = total - sum_score
                errors.append(f"🔴 全能行 {i+3} [{r.get('英文名')}] 总分={total} 但 Σ 器械得分+加点={sum_score:.3f} (差={diff:+.3f})")


APPARATUS_NAMES = [
    "自由体操", "鞍马", "吊环", "跳马", "双杠", "单杠", "高低杠", "平衡木",
]


def check_aa_apparatus_arith(records, headers, errors, warnings):
    """AA/团体 per-apparatus 算术自洽:
    - 每人每(非跳马)器械 D + E + (P or 0) + (B or 0) = 器械得分 (🔴)
    - 每人 总分 = Σ 器械得分 (🔴,需所有器械得分非空;否则 🟡)
    - 每人 总D分 = Σ 器械D分 (🔴,需所有 D 非空;否则 🟡)
    - 每人 总E分 = 总分 - 总D分 (🔴,GT 约定:总E 已含 ΣP、ΣB)
    跳马跳过 D/E/P/B 六元组算术,但 Σ 器械得分/D 仍计入跳马。
    """
    # 扫 headers 找所有器械:需同时存在 D分 + E分 + 得分 三列
    present = []
    for app in APPARATUS_NAMES:
        if f"{app}D分" in headers and f"{app}E分" in headers and f"{app}得分" in headers:
            present.append(app)
    if not present:
        return

    for i, r in enumerate(records):
        name = r.get("运动员") or r.get("英文名") or r.get("国家") or "?"
        # 1) per-apparatus 六元组(跳过跳马)
        for app in present:
            if app == "跳马":
                continue
            d = _f(r.get(f"{app}D分"))
            e = _f(r.get(f"{app}E分"))
            p = _f(r.get(f"{app}P分"))
            b = _f(r.get(f"{app}B分"))
            score = _f(r.get(f"{app}得分"))
            if d is None or score is None:
                continue
            if e is None:
                continue
            calc = d + e + (p or 0) + (b or 0)
            if not eq3(calc, score):
                errors.append(
                    f"🔴 行 {i+3} [{name}] {app}: D+E+P+B={calc:.3f} 但 得分={score} (≠)"
                )

        # 2) 总分 = Σ 器械得分 + 加点(加点无值按 0)
        total = _f(r.get("总分"))
        katen = _f(r.get("加点")) or 0
        if total is not None:
            score_vals = [_f(r.get(f"{app}得分")) for app in present]
            if any(v is None for v in score_vals):
                missing = [app for app, v in zip(present, score_vals) if v is None]
                warnings.append(
                    f"🟡 行 {i+3} [{name}] 总分校验跳过:缺少器械得分 {missing}"
                )
            else:
                sum_s = sum(score_vals) + katen
                if not eq3(total, sum_s):
                    diff = total - sum_s
                    errors.append(
                        f"🔴 行 {i+3} [{name}] 总分={total} 但 Σ 器械得分+加点={sum_s:.3f} (差={diff:+.3f})"
                    )

        # 3) 总D分 = Σ 器械D分
        total_d = _f(r.get("总D分"))
        if total_d is not None:
            d_vals = [_f(r.get(f"{app}D分")) for app in present]
            if any(v is None for v in d_vals):
                missing = [app for app, v in zip(present, d_vals) if v is None]
                warnings.append(
                    f"🟡 行 {i+3} [{name}] 总D分校验跳过:缺少器械D分 {missing}"
                )
            else:
                sum_d = sum(d_vals)
                if not eq3(total_d, sum_d):
                    diff = total_d - sum_d
                    errors.append(
                        f"🔴 行 {i+3} [{name}] 总D分={total_d} 但 Σ 器械D分={sum_d:.3f} (差={diff:+.3f})"
                    )

        # 4) 总E分 = 总分 - 总D分 - 加点(GT 约定 总E 已含 ΣP、ΣB, 不含加点)
        total_e = _f(r.get("总E分"))
        if total_e is not None and total is not None and total_d is not None:
            calc_e = total - total_d - katen
            if not eq3(total_e, calc_e):
                diff = total_e - calc_e
                errors.append(
                    f"🔴 行 {i+3} [{name}] 总E分={total_e} 但 总分-总D分-加点={calc_e:.3f} (差={diff:+.3f})"
                )


def check_rank_monotone(records, errors):
    """FIG 跳号规则:按场次分组,名次 vs 得分/总分 单调"""
    groups = defaultdict(list)
    for r in records:
        changci = r.get("场次")
        if not changci:
            continue
        score = _f(r.get("得分")) or _f(r.get("总分"))
        rank = r.get("名次")
        if score is None or rank is None:
            continue
        try:
            rank_int = int(rank)
        except (ValueError, TypeError):
            continue
        groups[changci].append((rank_int, score, r.get("英文名")))

    for changci, items in groups.items():
        items_sorted = sorted(items, key=lambda x: x[0])
        # 检查名次高的分数 >= 名次低的
        for i in range(len(items_sorted) - 1):
            r1, s1, n1 = items_sorted[i]
            r2, s2, n2 = items_sorted[i + 1]
            if r1 < r2 and s1 < s2 - RANK_CMP_TOL:
                errors.append(f"🔴 场次[{changci}] 名次 {r1}({n1})得分 {s1} < 名次 {r2}({n2})得分 {s2}")
        # 检查跳号:并列后应 += 并列人数(按 distinct 英文名 计,避免跳马 2 行/人 膨胀)
        distinct_per_rank = defaultdict(set)
        for rank_int, _, name in items_sorted:
            distinct_per_rank[rank_int].add(name)
        expected = 1
        seen = set()
        for rank_int, _, _ in items_sorted:
            if rank_int in seen:
                continue
            seen.add(rank_int)
            if rank_int != expected:
                errors.append(f"🔴 场次[{changci}] 名次序列违反 FIG 跳号规则:期望 {expected},实得 {rank_int}")
                break
            expected += len(distinct_per_rank[rank_int])


def check_noc(records, errors):
    """NOC 字段不应是 3 字母 IOC 码"""
    for i, r in enumerate(records):
        noc_val = r.get("备注：国家") or r.get("国家")
        if noc_val is None:
            continue
        if IOC_CODE_RE.match(str(noc_val).strip()):
            errors.append(f"🔴 行 {i+3} [{r.get('英文名') or r.get('运动员')}] 国家字段未映射:'{noc_val}'")


def check_vault_pairs(records, headers, errors):
    """跳马单项:连续两行同英文名,NOC 必须一致"""
    if "项目" not in headers:
        return
    i = 0
    while i < len(records) - 1:
        r1, r2 = records[i], records[i + 1]
        if r1.get("项目") != "跳马":
            i += 1
            continue
        n1 = r1.get("英文名")
        n2 = r2.get("英文名")
        # 第 2 行运动员为空也算承接
        if n2 is None or n1 == n2:
            noc1 = r1.get("备注：国家") or r1.get("国家")
            noc2 = r2.get("备注：国家") or r2.get("国家")
            if noc2 is not None and noc1 != noc2:
                errors.append(f"🔴 跳马组 [{n1}] NOC 不一致:{noc1} vs {noc2}")
            i += 2
        else:
            i += 1


def check_uniqueness(records, headers, errors):
    """同场次 (英文名, 项目) 唯一;团体汇总行跳过;跳马单项允许 2 行(双跳)。"""
    seen = defaultdict(list)
    for i, r in enumerate(records):
        changci = r.get("场次")
        name = r.get("英文名")
        item = r.get("项目")
        athlete = r.get("运动员")
        if not name and not athlete:
            continue
        key = (changci, name, item)
        seen[key].append(i + 3)
    for key, rows in seen.items():
        # 跳马单项决赛每人 2 行
        max_allowed = 2 if key[2] == "跳马" else 1
        if len(rows) > max_allowed:
            errors.append(f"🔴 场次[{key[0]}] 英文名[{key[1]}] 项目[{key[2]}] 重复 {len(rows)} 次,行 {rows}")


def check_row_count(records, headers, warnings):
    """行数合理性 🟡"""
    groups = defaultdict(int)
    for r in records:
        if r.get("英文名") or r.get("运动员"):
            groups[r.get("场次")] += 1
    for changci, cnt in groups.items():
        if not changci:
            continue
        if "跳马" in str(changci) and "决赛" in str(changci):
            if cnt not in range(14, 18):
                warnings.append(f"🟡 跳马决赛 [{changci}] 行数={cnt}(预期 16)")
        elif "决赛" in str(changci) and "全能" not in str(changci) and "团体" not in str(changci):
            if cnt not in range(6, 10):
                warnings.append(f"🟡 单项决赛 [{changci}] 行数={cnt}(预期 8)")
        elif "全能" in str(changci):
            if cnt < 15 or cnt > 40:
                warnings.append(f"🟡 全能 [{changci}] 行数={cnt}(预期 20-30)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    args = ap.parse_args()

    headers, records = load_xlsx(args.input)
    if not records:
        print(f"⚠️  xlsx 为空:{args.input}")
        sys.exit(0)

    errors = []
    warnings = []

    is_team = _is_team(headers)
    is_aa = _is_aa(headers)

    if not is_team and not is_aa:
        # 单项表
        check_single_row_sum(records, errors, warnings)
        check_vault_pairs(records, headers, errors)
    if is_aa:
        check_aa_totals(records, headers, errors, warnings)
    if is_aa or is_team:
        check_aa_apparatus_arith(records, headers, errors, warnings)

    check_rank_monotone(records, errors)
    check_noc(records, errors)
    check_uniqueness(records, headers, errors)
    check_row_count(records, headers, warnings)

    print(f"=== L1 内部一致性 [{Path(args.input).name}] ===")
    print(f"记录数:{len(records)}  表类型:{'团体' if is_team else '全能' if is_aa else '单项'}")
    print(f"🔴 错误:{len(errors)}  🟡 警告:{len(warnings)}")
    for e in errors:
        print(e)
    for w in warnings:
        print(w)

    if errors:
        print("\n❌ L1 失败")
        sys.exit(1)
    print("\n✅ L1 通过")
    sys.exit(0)


if __name__ == "__main__":
    main()
