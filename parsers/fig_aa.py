"""
FIG 全能决赛 parser — 解析 FIG All-Around Final PDF 页面。

每名运动员占 2 个物理行（D 行 + E 行），宽表包含所有器械的分数。
男子 6 器械 (FX/PH/SR/VT/PB/HB)，女子 4 器械 (VT/UB/BB/FX)。
"""

from __future__ import annotations

import re
from typing import Optional

import pdfplumber

from .common import (
    get_apparatus_order,
    make_aa_record,
    normalize_name,
    normalize_penalty,
    noc_to_chinese,
    split_d_score_pair,
    detect_gender,
)

# ── detect ──────────────────────────────────────────────────────────────────

# 全能决赛特征关键词
_AA_KEYWORDS = [
    "All-Around Final",
    "All Around Final",
    "ALL-AROUND FINAL",
    "ALL AROUND FINAL",
    "Individual All-Around",
    "Individual All Around",
]


def detect(page_text: str) -> bool:
    """判断该页是否为 FIG 全能决赛格式。"""
    if not page_text:
        return False
    text_upper = page_text.upper()
    # 条件1：含 All-Around 关键词（可以和 Final 不在同一行）
    has_aa = any(kw in text_upper for kw in [
        "ALL-AROUND", "ALL AROUND", "INDIVIDUAL ALL",
        "個人総合", "CONCOURS MULTIPLE",  # 日文/法文（奥运 PDF）
    ])
    if not has_aa:
        return False
    # 条件2：含 Final 关键词
    has_final = any(kw in text_upper for kw in ["FINAL", "決勝", "FINALE"])
    if not has_final:
        return False
    # 条件3：必须有粘连 D+Score 对（如 6.20014.833）——全能宽表的标志性特征
    # 且不能是 Team 页面（Team 也有粘连对，但有队伍汇总行）
    if not re.search(r"\d\.\d{3}\d{2}\.\d{3}", page_text):
        return False
    # 排除 Team 页面
    if re.search(r"\bTeam\b", page_text, re.IGNORECASE):
        return False
    return True


# ── 内部解析工具 ─────────────────────────────────────────────────────────────

# D 行正则：rank bib NAME NOC D <tokens...> total
# 示例：1 146 HASHIMOTO Daiki JPN D 6.20014.833 (2) 6.50015.166 (1) ... 88.465
# NOC 支持 AIN1/AIN2 等数字后缀;D 标记与 NOC 之间的空格可选(pdfplumber 偶尔粘连,如 SWED)
_D_LINE_RE = re.compile(
    r"^(\d+)\s+"           # rank
    r"(\d+)\s+"            # bib
    r"(.+?)\s+"            # name (greedy until NOC)
    r"([A-Z]{3}\d?)\s*"    # NOC(可带数字后缀)
    r"D\s+"                # literal "D"
    r"(.+)$"               # rest: D+score pairs + total
)

# E 行正则：仅以 E 开头
_E_LINE_RE = re.compile(r"^\s*E\s+(.+)$")

# DNF / DNS 行
_DNF_RE = re.compile(
    r"^(\d+)\s+(\d+)\s+(.+?)\s+([A-Z]{3}\d?)\s+(?:DNF|DNS|DSQ)"
)

# 粘连分数对 + 器械内排名(容忍空格分隔和单位数 apparatus 得分)
_PAIR_RE = re.compile(r"(\d\.\d{3}\s*\d{1,2}\.\d{3})\s*\((\d+)\)")


def _parse_d_line(line: str, n_apparatus: int):
    """解析 D 行，返回 (rank, bib, name, noc, apparatus_data, total) 或 None。

    apparatus_data: [(d_score, apparatus_score, apparatus_rank), ...]
    """
    m = _D_LINE_RE.match(line.strip())
    if not m:
        return None

    rank = int(m.group(1))
    bib = m.group(2)
    raw_name = m.group(3).strip()
    noc = m.group(4)
    rest = m.group(5).strip()

    # 提取所有粘连分数对
    pairs = _PAIR_RE.findall(rest)
    if len(pairs) < n_apparatus:
        # 可能不够器械数量，尝试宽松解析
        return None

    apparatus_data = []
    for token, app_rank in pairs[:n_apparatus]:
        result = split_d_score_pair(token)
        if result is None:
            return None
        d_score, app_score = result
        apparatus_data.append((d_score, app_score, int(app_rank)))

    # 总分：rest 末尾的独立数字
    # 移除所有已匹配的 pair+rank 部分后剩余的数字
    remainder = _PAIR_RE.sub("", rest).strip()
    # 总分是最后一个独立的数值 token
    total_match = re.search(r"(\d+\.\d+)\s*$", remainder)
    total = float(total_match.group(1)) if total_match else None

    return rank, bib, raw_name, noc, apparatus_data, total


def _parse_e_line(line: str, n_apparatus: int):
    """解析 E 行，返回 [(e_score, penalty_or_None), ...] 长度 = n_apparatus。

    P 分归属于前面最近的 E 分。
    """
    m = _E_LINE_RE.match(line.strip())
    if not m:
        return None

    tokens = m.group(1).split()

    # 先收集所有 E 分和穿插的 P 分
    values = []
    for t in tokens:
        try:
            values.append(float(t))
        except ValueError:
            continue

    # 分离 E 分(大值)和 P 分(小值),P 归属前一个 E
    # 启发:abs(v) < 2 视为 P(E 分正常范围 5-10,P 正常范围 -0.5~-3 或 0.1~0.3);负数一定是 P
    result: list[tuple[float, Optional[float]]] = []
    for v in values:
        is_penalty = v < 0 or abs(v) < 2
        if is_penalty:
            if result:
                prev_e, prev_p = result[-1]
                # 统一归一为负数贡献
                p_val = -abs(v) if v != 0 else 0.0
                new_p = (prev_p or 0.0) + p_val
                result[-1] = (prev_e, new_p)
        else:
            result.append((v, None))

    if len(result) < n_apparatus:
        return None

    return result[:n_apparatus]


# ── parse ───────────────────────────────────────────────────────────────────

def parse(
    pdf_path: str,
    page_nums: list[int],
    event_name: str,
    gender: str = None,
    config=None,
) -> list[dict]:
    """
    解析 FIG 全能决赛页面。

    Parameters
    ----------
    pdf_path : str
        PDF 文件路径
    page_nums : list[int]
        1-based 页码列表（只取含数据的页）
    event_name : str
        赛事名称
    gender : str, optional
        '男子' 或 '女子'，若 None 则自动检测
    config : AAPDFConfig, optional
        列布局配置(未来扩展用,目前默认 FIG 标准布局)
    """
    records = []

    with pdfplumber.open(pdf_path) as pdf:
        all_lines = []
        detected_gender = gender

        for pn in page_nums:
            page = pdf.pages[pn - 1]  # 0-based indexing
            text = page.extract_text() or ""

            if detected_gender is None:
                detected_gender = detect_gender(text)

            # 收集非空行
            for line in text.split("\n"):
                stripped = line.strip()
                if stripped:
                    all_lines.append(stripped)

        if detected_gender is None:
            detected_gender = "男子"  # fallback

        apparatus_list = get_apparatus_order(detected_gender)
        n_app = len(apparatus_list)

        # 确定场次
        changci = f"{detected_gender}全能决赛"

        # 逐行配对 D 行 + E 行
        i = 0
        while i < len(all_lines):
            line = all_lines[i]

            # 尝试 DNF/DNS
            dnf_m = _DNF_RE.match(line)
            if dnf_m:
                rank = int(dnf_m.group(1))
                raw_name = dnf_m.group(3).strip()
                noc = dnf_m.group(4)
                eng_name = normalize_name(raw_name)
                rec = make_aa_record(
                    event_name, changci, eng_name, noc,
                    rank, None, None, None,
                    apparatus_list, None, None,
                )
                records.append(rec)
                i += 1
                continue

            # 尝试 D 行
            d_result = _parse_d_line(line, n_app)
            if d_result is None:
                i += 1
                continue

            rank, bib, raw_name, noc, apparatus_data, total = d_result
            eng_name = normalize_name(raw_name)

            # 下一行应该是 E 行
            e_result = None
            if i + 1 < len(all_lines):
                e_result = _parse_e_line(all_lines[i + 1], n_app)

            if e_result is None:
                # 没找到 E 行，仍生成记录但 E 分为空
                rec = make_aa_record(
                    event_name, changci, eng_name, noc,
                    rank, total, apparatus_data, None,
                    apparatus_list, None, None,
                )
                records.append(rec)
                i += 1
                continue

            rec = make_aa_record(
                event_name, changci, eng_name, noc,
                rank, total, apparatus_data, e_result,
                apparatus_list, None, None,
            )
            records.append(rec)
            i += 2  # skip D + E lines

    return records
