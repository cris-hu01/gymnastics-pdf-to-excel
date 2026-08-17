#!/usr/bin/env python3
"""L2 PDF 交叉验证 — 列位对齐 + 反向覆盖(v2)。

相对 v1("值含于浮点集合"):新增 2 条独立检查,能抓列位错乱和漏字段:

    3a. 反向覆盖率 (🟡):  PDF 候选行出现的浮点数,是否全部被 xlsx 记录某字段抓到
                          典型命中:Jade Carey VT row2 Pen=-2.0 漏抓
    3b. 列位对齐    (🔴):  对 FIG 单项 xlsx 行,用 skeleton 的 col_order 推断 +
                          _map_tokens_to_cols 重解 PDF 原 data 行,比对重解结果
                          vs xlsx 实际值
                          典型命中:v1 Jade Carey VT row2 B分=12.9、跳马单次=-2.0 颠倒

运行默认全量(--sample 1.0),保留 --sample 0.3 兜底大 PDF 场景。

Exit:
    0  全 ✅
    1  任一 🔴        (PDF 找不到行 OR 列位对齐失败)
    2  仅有 🟡        (反向覆盖缺失 / 值不匹配)
"""

from __future__ import annotations

import argparse
import json
import math
import random
import re
import sys
import time
from pathlib import Path
from typing import Any, Optional

import openpyxl
import pdfplumber

# ── skeleton 复用 ───────────────────────────────────────────────────────────
# 把 skill 根目录加入 sys.path,以便导入 parsers.*
SKILL_ROOT = Path(__file__).resolve().parent.parent
if str(SKILL_ROOT) not in sys.path:
    sys.path.insert(0, str(SKILL_ROOT))

try:
    from parsers.skeleton.fig_single import (  # type: ignore
        _parse_float,
        _collect_leading_numbers,
        _infer_col_order_from_header,
        _map_tokens_to_cols,
        _default_config,
        _strip_tail_markers,
    )
    from parsers.configs.schema import (  # type: ignore
        COL_D,
        COL_E,
        COL_PEN,
        COL_BONUS,
        COL_SCORE,
        COL_TOTAL,
        SinglePDFConfig,
    )
    _SKELETON_OK = True
    _SKELETON_ERR = None
except Exception as e:  # pragma: no cover
    _SKELETON_OK = False
    _SKELETON_ERR = repr(e)
    COL_D = "D"
    COL_E = "E"
    COL_PEN = "Pen"
    COL_BONUS = "Bonus"
    COL_SCORE = "Score"
    COL_TOTAL = "Total"


HEADER_ROW = 1
DATA_START = 2
NUM_RE = re.compile(r"-?\d+\.?\d*")
# "单 token" 数值正则 — 比 NUM_RE 严格(要求左右是非字母数字/点的边界,避免把"6.00015.166"拆成"6.00015"这种脏值)
_CLEAN_NUM_RE = re.compile(r"^-?\d+(?:\.\d+)?$")

# xlsx 不参与反向覆盖比对的噪声列(非数值/身份列)
NOISE_COLS = {
    "赛事", "场次", "运动员", "英文名", "生日", "项目",
    "备注：国家", "国家", "备注:国家",
}

# xlsx 中是 rank/排名 类整数的列,用于从 missing 集合里过滤 rank 噪声
RANK_COLS = {
    "名次",
    "跳马排名", "鞍马排名", "吊环排名", "双杠排名", "单杠排名",
    "自由体操排名", "高低杠排名", "平衡木排名",
}

# FIG 八大器械(中文),用于判断 xlsx 行是否为单项(3b 列位对齐只对单项跑)
FIG_APPARATUS_CN = {
    "自由体操", "鞍马", "吊环", "跳马", "双杠", "单杠", "高低杠", "平衡木",
}

# 器械 中文 → 常见英文关键词(用于页面过滤)
APPARATUS_CN_TO_EN = {
    "自由体操": ["Floor Exercise", "Floor"],
    "鞍马": ["Pommel Horse"],
    "吊环": ["Rings", "Still Rings"],
    "跳马": ["Vault"],
    "双杠": ["Parallel Bars"],
    "单杠": ["Horizontal Bar", "High Bar"],
    "高低杠": ["Uneven Bars"],
    "平衡木": ["Balance Beam"],
}


# ── 工具 ────────────────────────────────────────────────────────────────────

def load_noc_map():
    path = Path(__file__).parent.parent / "assets" / "noc_mapping.json"
    m = json.loads(path.read_text(encoding="utf-8"))
    rev = {}
    for code, name in m.items():
        if name not in rev:
            rev[name] = code
    return m, rev


def _f(v) -> Optional[float]:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (ValueError, TypeError):
        return None


def _r3(x: float) -> float:
    return round(x, 3)


def load_xlsx(path: str) -> list[dict]:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    wb.close()
    if len(rows) <= HEADER_ROW:
        return []
    headers = list(rows[HEADER_ROW])
    records: list[dict] = []
    for i, row in enumerate(rows[DATA_START:]):
        if all(v is None for v in row):
            continue
        rec = {h: row[j] if j < len(row) else None for j, h in enumerate(headers) if h is not None}
        rec["_row"] = i + DATA_START + 1
        records.append(rec)
    return records


# ── PDF 索引 ────────────────────────────────────────────────────────────────

def _clean_num_from_token(tok: str) -> Optional[float]:
    """把单个 whitespace-token 解析为 float(处理 FIG 标记 ! * 尾缀)。

    重要:要求整个 token 匹配 _CLEAN_NUM_RE,这样 "6.00015.166"(AA 粘连)不会产生脏数字。
    """
    if not tok:
        return None
    s = tok
    if s.startswith("!"):
        s = s[1:]
    if s.endswith("*"):
        s = s[:-1]
    # 尾部可能还有字母(如 Q 标记,应剥掉)
    while s and s[-1].isalpha():
        s = s[:-1]
    if not _CLEAN_NUM_RE.match(s):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _extract_clean_floats(line: str) -> list[float]:
    """按空白切 token,每个 token 必须是"干净数值"才计入(避免 D+Score 粘连脏数字)。"""
    out: list[float] = []
    for tok in line.split():
        v = _clean_num_from_token(tok)
        if v is not None:
            out.append(v)
    return out


def build_pdf_index(pdf_path: str) -> list[dict]:
    """预扫 PDF,每行记录 page/行文本/干净浮点集合/页整页文本。

    返回 list[{
        'page': int,           # 1-based
        'line': str,           # 原始行文本
        'line_idx': int,       # 在 page 中的行号(0-based)
        'num_tokens': list[str],   # whitespace-split 后仅保留"干净数值"的 token
        'nums': set[float],     # round(x,3) 干净浮点集合(用于 3a 反向覆盖)
        'floats': list[float],  # 干净浮点有序列表(用于 3b 列位对齐)
        'page_text': str,       # 所在页整页文本
        'all_lines': list[str], # 所在页所有行(按 idx 访问用,用于取 VT 第 2 行)
    }]
    """
    index: list[dict] = []
    with pdfplumber.open(pdf_path) as p:
        for pn, page in enumerate(p.pages):
            t = page.extract_text() or ""
            page_lines = t.split("\n")
            for li, raw in enumerate(page_lines):
                line = raw.strip()
                if not line:
                    continue
                floats: list[float] = []
                num_tokens: list[str] = []
                for tok in line.split():
                    v = _clean_num_from_token(tok)
                    if v is not None:
                        floats.append(v)
                        num_tokens.append(tok)
                nums: set[float] = {_r3(f) for f in floats}
                index.append({
                    "page": pn + 1,
                    "line": line,
                    "line_idx": li,
                    "num_tokens": num_tokens,
                    "nums": nums,
                    "floats": floats,
                    "page_text": t,
                    "all_lines": page_lines,
                })
    return index


# ── 名字匹配 ────────────────────────────────────────────────────────────────

def _page_matches_context(page_text: str, apparatus: Optional[str], changci: Optional[str]) -> bool:
    """判断 PDF 页是否符合 xlsx 记录的 场次 (apparatus + round-type) 上下文。

    - apparatus: 中文器械(如 "跳马") → 页面必须含对应英文 keyword
    - changci:   中文 场次(如 "女子跳马决赛") → 页面含 "Final" (决赛) 或 "Qualification" (资格赛)

    未指定则不过滤(回落到宽松名字匹配)。
    """
    if apparatus:
        ens = APPARATUS_CN_TO_EN.get(apparatus, [])
        if ens and not any(e in page_text for e in ens):
            return False
    if changci:
        if "决赛" in changci:
            if not re.search(r"\b(?:Final|Finals)\b", page_text, re.IGNORECASE):
                return False
        elif "资格赛" in changci or "预赛" in changci:
            if not re.search(r"\b(?:Qualification|Qualifications|Qualifying)\b", page_text, re.IGNORECASE):
                return False
    return True


def find_pdf_rows(
    index: list[dict],
    eng_name: str,
    noc_codes: list,
    apparatus: Optional[str] = None,
    changci: Optional[str] = None,
) -> list[dict]:
    """找出符合条件的 PDF 行:

    - 行文本包含 eng_name 所有 tokens
    - noc_codes 任一(或无 noc 要求 fallback)
    - 该行所在页满足 apparatus + changci 上下文(若提供)
    """
    tokens = eng_name.split() if eng_name else []
    if not tokens:
        return []
    name_parts = [t.upper() for t in tokens]
    matches: list[dict] = []
    for entry in index:
        # 先做 page 级过滤(apparatus/round 命中)
        if apparatus or changci:
            if not _page_matches_context(entry["page_text"], apparatus, changci):
                continue
        line_upper = entry["line"].upper()
        if all(p in line_upper for p in name_parts):
            if noc_codes:
                if any(c in entry["line"] for c in noc_codes):
                    matches.append(entry)
            else:
                matches.append(entry)
    return matches


def find_vault_row2(index_row1: dict) -> Optional[dict]:
    """对 VT 场景,取 row1 下一行作为 row2(第 2 跳行,通常无姓名)。

    Args:
        index_row1: row 1 的 entry dict

    Returns:
        row2 的简化 dict {line, floats, nums, num_tokens, page, line_idx} 或 None
    """
    page_lines = index_row1["all_lines"]
    li = index_row1["line_idx"]
    if li + 1 >= len(page_lines):
        return None
    next_line = page_lines[li + 1].strip()
    if not next_line:
        return None
    # 要求 next_line 是 "2 + 小数... " 模式(VT 第 2 跳,或至少含 3 个干净 float)
    # 启发:不含 3 个大写字母(NOC)、开头不含运动员全大写 token
    if re.search(r"[A-Z]{3}\b", next_line):
        # 若下一行有 NOC,可能是下一个 athlete,跳过
        return None
    floats = _extract_clean_floats(next_line)
    if len(floats) < 2:
        return None
    num_tokens = [t for t in next_line.split() if _clean_num_from_token(t) is not None]
    nums = {_r3(f) for f in floats}
    return {
        "line": next_line,
        "num_tokens": num_tokens,
        "nums": nums,
        "floats": floats,
        "page": index_row1["page"],
        "line_idx": li + 1,
        "page_text": index_row1["page_text"],
        "all_lines": page_lines,
    }


# ── per-page col_order 缓存 ─────────────────────────────────────────────────

_page_col_order_cache: dict[tuple[str, int], Optional[list[str]]] = {}


def _get_page_col_order(page_text: str, page_num: int) -> Optional[list[str]]:
    """per-page 缓存:从整页文本推断 col_order,失败返回 None。"""
    key = (page_text[:60], page_num)  # 文本开头 + 页号近似唯一
    if key in _page_col_order_cache:
        return _page_col_order_cache[key]
    order = None
    if _SKELETON_OK:
        try:
            order = _infer_col_order_from_header(page_text)
        except Exception:
            order = None
    _page_col_order_cache[key] = order
    return order


# ── 噪声过滤 ────────────────────────────────────────────────────────────────

def _collect_rank_ints(rec: dict) -> set[int]:
    """xlsx 记录里所有 rank 类整数 — 用于反向覆盖时剔除 PDF 行里的 rank/order 噪声。"""
    s: set[int] = set()
    for col in RANK_COLS:
        v = rec.get(col)
        if v is None:
            continue
        try:
            iv = int(v)
            if iv > 0:
                s.add(iv)
        except (ValueError, TypeError):
            pass
    # 额外把 startorder(xlsx 没这字段但 PDF 常有)位置的小整数视为已知噪声 —— 保守不加,
    # 若想加可根据实测扩展
    return s


def _iter_xlsx_numeric_values(rec: dict):
    """遍历 xlsx 记录中所有数值字段(非 NOISE_COLS)。返回 (col, float)。"""
    for col, val in rec.items():
        if col is None:
            continue
        if col in NOISE_COLS:
            continue
        if isinstance(col, str) and col.startswith("_"):
            continue
        fv = _f(val)
        if fv is None:
            continue
        yield col, fv


def _is_tail_rank_noise(num: float, rank_ints: set[int]) -> bool:
    """启发:PDF 行里常见的非赛分整数噪声 —
    rank / startorder / **bib number** 等,与 D/E/得分 不同域。

    判定为噪声:
    - 纯整数(num == int(num))
    - 且 iv > 0 且 iv ≤ 999(bib 通常 3 位数,如 311..395)
    - 且 (iv 在 xlsx rank 列出现过 OR iv ≥ 50 (典型 bib 下限) OR iv ≤ 50 (典型 rank/order 上限))
      简化:凡是"整数 + 0 < iv ≤ 999"一律视为 rank/order/bib 类,不计入真实赛分
      注:真实 D/E/P/B/得分 都带小数位(5.800、14.133、-2.0 等)。整数型大数(如 15.000)
          parse 时显示 "15.0" 仍是 float,不是整数字串。但 15.000 在 round(x,3) 集合里
          是 15.0 — 与 xlsx 15.0 完全相等,不会进入 pdf_nums - xlsx_nums 差集。
    """
    if num != int(num):
        return False
    iv = int(num)
    # 负整数永远不当噪声(Pen 可能是 -2、-1、-0.5,前两者是整数)
    if iv < 0:
        return False
    if iv == 0:
        return False
    if iv in rank_ints:
        return True
    # 正整数 1..999:典型 rank/order/bib 范围
    if iv <= 999:
        return True
    return False


# ── 3a. 反向覆盖率 ──────────────────────────────────────────────────────────

def check_reverse_coverage(rec: dict, matched_rows: list[dict]) -> list[dict]:
    """把所有 matched_rows 的浮点 token 合并,比对 xlsx 记录数值。

    返回 mismatch list:每项 {type: 'missing_in_xlsx', value, pdf_rows_preview}
    """
    pdf_nums: set[float] = set()
    for entry in matched_rows:
        pdf_nums |= entry["nums"]

    xlsx_nums: set[float] = {_r3(v) for _, v in _iter_xlsx_numeric_values(rec)}
    rank_ints = _collect_rank_ints(rec)

    missing = []
    for x in sorted(pdf_nums - xlsx_nums):
        if _is_tail_rank_noise(x, rank_ints):
            continue
        # 排除 0(PDF 中可能有多处 0,如 "0.0" 占位)
        if x == 0.0:
            continue
        missing.append(x)

    if not missing:
        return []
    return [{
        "type": "missing_in_xlsx",
        "values": missing,
        "pdf_rows_preview": [r["line"][:100] for r in matched_rows[:2]],
    }]


# ── 3b. 列位对齐 ────────────────────────────────────────────────────────────

def _xlsx_is_fig_single(rec: dict) -> bool:
    """判断 xlsx 记录是否为 FIG 单项行(3b 只对单项跑)。"""
    proj = rec.get("项目")
    if not proj or not isinstance(proj, str):
        return False
    return proj.strip() in FIG_APPARATUS_CN


def _strip_name_prefix(line: str, eng_name: str) -> str:
    """把行首的 'rank startorder FIRST LAST NOC' 前缀剥掉,返回 NOC 之后的部分。

    策略:找到 line 中 eng_name 最后一个 token 的位置 → 在其之后找第一个 3 字母大写 NOC
    token → 返回该 NOC 之后的内容。匹配不到就返回原 line。
    """
    if not eng_name:
        return line
    tokens = eng_name.split()
    if not tokens:
        return line
    # 用末 token 定位
    last_tok = tokens[-1].upper()
    line_upper = line.upper()
    idx = line_upper.rfind(last_tok)
    if idx == -1:
        return line
    after = line[idx + len(last_tok):]
    # 跳过空白,找下一个 3-4 字母全大写 token(NOC)
    m = re.match(r"\s+([A-Z]{3}\d?)\b", after)
    if m:
        return after[m.end():].strip()
    return after.strip()


def check_column_alignment(
    rec: dict,
    matched_rows: list[dict],
    pdf_index: list[dict],
    is_vt_row2_flag: bool = False,
) -> list[dict]:
    """用 skeleton 重解 PDF 原 data 行,比对 D/E/P/B/得分/跳马单次/名次。

    对应策略:
      1. 过滤出 "纯数据行"(含英文名 + NOC + ≥ 3 个数值 token)
      2. 对每条候选行,取该 page 的 col_order(header 推断)作为 cfg
      3. 跳马:本实现简化为只对第 1 行(含两跳均值 total)做对齐
         —— 第 2 跳行对齐在未来可迭代
      4. 把 _map_tokens_to_cols 的结果 vs xlsx 字段按 D/E/P/B/得分/单次对应比对
         不一致 → 🔴
    """
    if not _SKELETON_OK:
        return [{
            "type": "skeleton_import_failed",
            "reason": _SKELETON_ERR or "unknown",
        }]
    if not _xlsx_is_fig_single(rec):
        return []

    # xlsx 期望值
    x_d = _f(rec.get("D分"))
    x_e = _f(rec.get("E分"))
    x_p = _f(rec.get("P分"))
    x_b = _f(rec.get("B分"))
    x_score = _f(rec.get("得分"))
    x_vault = _f(rec.get("跳马单次得分"))

    proj = rec.get("项目", "").strip()
    is_vault = proj == "跳马"

    eng_name = rec.get("英文名") or ""
    is_vt_row2 = is_vt_row2_flag

    # 筛选 "pure data row":含足够数值 token
    candidate = None
    for r in matched_rows:
        if len(r["num_tokens"]) < 3:
            continue
        candidate = r
        break
    if candidate is None:
        return []

    # 推 col_order
    col_order = _get_page_col_order(candidate["page_text"], candidate["page"])

    cfg_default = _default_config()
    if col_order is None:
        col_order = cfg_default.col_order

    # VT 页默认 skeleton 会剥 Bonus(与 skeleton 同步)
    if is_vault and COL_BONUS in col_order:
        col_order = [c for c in col_order if c != COL_BONUS]

    cfg = SinglePDFConfig(
        name="validate+auto",
        col_order=col_order,
        noc_pattern=cfg_default.noc_pattern,
        vault_rows_per_athlete=cfg_default.vault_rows_per_athlete,
        vault_row_prefix=cfg_default.vault_row_prefix,
        pen_bonus_abs_max=cfg_default.pen_bonus_abs_max,
        qual_markers=cfg_default.qual_markers,
        changci_suffix=cfg_default.changci_suffix,
        allow_qualification=True,
    )

    # 行前缀处理
    # - 非 VT row2:是含姓名的行 → 剥 "rank bib NAME NOC"
    # - VT row2:通常无姓名,以 "2" 开头
    if is_vt_row2:
        raw_after = candidate["line"]
        tokens = raw_after.split()
        if tokens and tokens[0] == "2":
            tokens = tokens[1:]
    else:
        after_noc = _strip_name_prefix(candidate["line"], eng_name)
        tokens = after_noc.split()
        # 跳马 row1 "1" 前缀
        if is_vault and tokens and tokens[0] == "1":
            tokens = tokens[1:]

    tokens = _strip_tail_markers(tokens, cfg)
    values = _collect_leading_numbers(tokens)

    if len(values) < 2:
        return []

    expect_total = not is_vt_row2
    try:
        parsed = _map_tokens_to_cols(values, cfg, expect_total=expect_total)
    except Exception as e:
        return [{
            "type": "parser_error",
            "reason": repr(e),
            "line": candidate["line"][:120],
        }]

    if parsed is None:
        return [{
            "type": "realign_unparseable",
            "reason": "skeleton._map_tokens_to_cols 返回 None",
            "line": candidate["line"][:120],
            "values": values,
            "col_order": col_order,
            "expect_total": expect_total,
        }]

    def _eq_opt(a: Optional[float], b: Optional[float]) -> bool:
        if a is None and b is None:
            return True
        if a is None or b is None:
            return False
        return abs(a - b) < 0.005

    mismatches: list[dict] = []
    pairs = [
        ("D分", x_d, parsed.get(COL_D)),
        ("E分", x_e, parsed.get(COL_E)),
        ("P分", x_p, parsed.get(COL_PEN)),
        ("B分", x_b, parsed.get(COL_BONUS)),
    ]
    if is_vault:
        if is_vt_row2:
            # VT row 2:xlsx "得分"=None、"跳马单次得分"=Score,不比对 Total
            pairs.append(("跳马单次得分", x_vault, parsed.get(COL_SCORE)))
        else:
            pairs.append(("得分", x_score, parsed.get(COL_TOTAL)))
            pairs.append(("跳马单次得分", x_vault, parsed.get(COL_SCORE)))
    else:
        pairs.append(("得分", x_score, parsed.get(COL_TOTAL)))

    for col, xv, pv in pairs:
        if not _eq_opt(xv, pv):
            mismatches.append({
                "type": "realign_mismatch",
                "col": col,
                "xlsx": xv,
                "parser_reparse": pv,
                "line": candidate["line"][:120],
                "col_order": col_order,
                "vt_row2": is_vt_row2,
            })

    return mismatches


# ── 主校验 ──────────────────────────────────────────────────────────────────

def _rec_apparatus(rec: dict) -> Optional[str]:
    p = rec.get("项目")
    if isinstance(p, str) and p.strip() in FIG_APPARATUS_CN:
        return p.strip()
    return None


def _rec_changci(rec: dict) -> Optional[str]:
    c = rec.get("场次")
    return c.strip() if isinstance(c, str) else None


def _is_vt_row2(rec: dict, prev_rec: Optional[dict] = None) -> bool:
    """VT 第 2 跳行:项目=跳马 AND 得分为空 AND 跳马单次非空 AND **前一行**是同一运动员同项目且有得分。

    无 prev_rec 时退化为旧启发(可能把"xlsx 缺 得分 的 VT row 1"误判为 row 2,但已知风险)。
    """
    if _rec_apparatus(rec) != "跳马":
        return False
    if not (rec.get("得分") is None and rec.get("跳马单次得分") is not None):
        return False
    if prev_rec is None:
        return True
    # 前一行必须是同一运动员 + 同项目 + 得分 非空
    if prev_rec.get("英文名") != rec.get("英文名"):
        return False
    if _rec_apparatus(prev_rec) != "跳马":
        return False
    if prev_rec.get("得分") is None:
        return False
    return True


def verify_record(
    rec: dict,
    pdf_index: list[dict],
    rev_noc_map: dict,
    prev_rec: Optional[dict] = None,
) -> tuple[str, dict]:
    """返回 (status, detail).

    status:
        '✅'    全过
        '🟡'    反向覆盖缺失 / 字段值不匹配(非致命)
        '🔴'    PDF 找不到行 / 列位对齐失败
        '⏭️'    无英文名,跳过
    """
    eng_name = rec.get("英文名")
    if not eng_name:
        return "⏭️", {"reason": "无英文名,跳过"}

    country = rec.get("备注：国家") or rec.get("国家") or ""
    noc_codes: list[str] = []
    noc_lookup_failed = False
    if country:
        code = rev_noc_map.get(str(country).strip())
        if code:
            noc_codes.append(code)
        else:
            clean = str(country).strip().rstrip("*").strip()
            code = rev_noc_map.get(clean)
            if code:
                noc_codes.append(code)
            else:
                noc_lookup_failed = True

    apparatus = _rec_apparatus(rec)
    changci = _rec_changci(rec)

    # 优先按 apparatus + changci 严格过滤(只在该 session 的页上找);若找不到再 fallback
    rows = find_pdf_rows(pdf_index, eng_name, noc_codes, apparatus=apparatus, changci=changci)
    if not rows:
        rows = find_pdf_rows(pdf_index, eng_name, [], apparatus=apparatus, changci=changci)
    if not rows:
        # 最后放宽 session 要求
        rows = find_pdf_rows(pdf_index, eng_name, noc_codes)
        if not rows:
            rows = find_pdf_rows(pdf_index, eng_name, [])
        if not rows:
            return "🔴", {
                "reason": "PDF 中找不到",
                "eng_name": eng_name,
                "country": country,
                "noc_codes": noc_codes,
                "noc_lookup_failed": noc_lookup_failed,
                "apparatus": apparatus,
                "changci": changci,
            }

    # 排序候选行:优先选看上去是"data 行"的(含较多干净浮点)
    rows = sorted(rows, key=lambda r: len(r["floats"]), reverse=True)

    # 对 VT 第 2 跳行:取 row1 的"下一物理行"为真正的 data row(通常不含姓名)
    vt_row2_as_target = _is_vt_row2(rec, prev_rec)
    target_rows: list[dict] = rows
    if vt_row2_as_target:
        # 从排序后的候选中找 "data row"(含 ≥ 4 个浮点)
        row1 = None
        for r in rows:
            if len(r["floats"]) >= 4:
                row1 = r
                break
        if row1 is None:
            row1 = rows[0]
        row2 = find_vault_row2(row1)
        if row2 is not None:
            target_rows = [row2]
        else:
            # 保留 row1(含第 1 跳数据 + athlete 行)降级
            target_rows = [row1]

    # 3a. 反向覆盖 —— 只针对 target_rows(不要把 AA 页行也并进来)
    coverage_issues = check_reverse_coverage(rec, target_rows)

    # 3b. 列位对齐(单项才跑),使用 target_rows
    align_issues = check_column_alignment(rec, target_rows, pdf_index, is_vt_row2_flag=vt_row2_as_target)

    # 软: 字段值 in 集合(覆盖非 FIG 单项场景,比如全能/团体在此文件不会进入,但防御)
    pdf_nums: set[float] = set()
    for r in target_rows:
        pdf_nums |= r["nums"]
    value_mismatches: list[dict] = []
    check_fields = {
        "D分": rec.get("D分"),
        "E分": rec.get("E分"),
        "得分": rec.get("得分"),
    }
    if rec.get("P分") is not None:
        check_fields["P分"] = rec.get("P分")
    if rec.get("B分") is not None:
        check_fields["B分"] = rec.get("B分")

    if not _xlsx_is_fig_single(rec):
        for k, v in check_fields.items():
            fv = _f(v)
            if fv is None:
                continue
            hit = any(abs(fv - pn) < 0.005 for pn in pdf_nums)
            if not hit:
                value_mismatches.append({
                    "field": k,
                    "xlsx": fv,
                    "pdf_nums_sample": sorted(pdf_nums)[:10],
                })

    # 严重性
    has_red = any(
        m.get("type") in ("realign_mismatch", "realign_unparseable")
        for m in align_issues
    )
    has_yellow = bool(coverage_issues) or bool(value_mismatches)
    soft_issues = [
        m for m in align_issues if m.get("type") in ("parser_error", "skeleton_import_failed")
    ]
    if soft_issues:
        has_yellow = True

    detail: dict[str, Any] = {
        "eng_name": eng_name,
        "country": country,
        "noc_lookup_failed": noc_lookup_failed,
        "apparatus": apparatus,
        "changci": changci,
        "coverage_issues": coverage_issues,
        "align_issues": align_issues,
        "value_mismatches": value_mismatches,
        "matched_pdf_rows": [r["line"][:100] for r in target_rows[:2]],
        "vt_row2_mode": vt_row2_as_target,
    }

    if has_red:
        return "🔴", detail
    if has_yellow:
        return "🟡", detail
    return "✅", detail


# ── CLI ─────────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True, help="xlsx 路径")
    ap.add_argument("--pdf", required=True, help="PDF 路径")
    ap.add_argument("--sample", type=float, default=1.0,
                    help="抽样比例(0.0-1.0),默认 1.0 = 全量。保留用于大 PDF 兜底")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--json", dest="json_out", default=None,
                    help="可选:把审计结果写到指定路径(默认 /tmp/pdf_sample_*.json)")
    args = ap.parse_args()

    noc_map, rev_noc_map = load_noc_map()
    records = load_xlsx(args.input)
    if not records:
        print("⚠️  xlsx 为空")
        sys.exit(0)

    candidates = [r for r in records if r.get("英文名")]
    if args.sample >= 0.999:
        sampled = candidates
        n = len(sampled)
    else:
        n = max(5, math.ceil(len(candidates) * args.sample))
        n = min(n, len(candidates))
        rng = random.Random(args.seed)
        sampled = rng.sample(candidates, n)

    print(f"=== L2 PDF 交叉验证 v2 [{Path(args.input).name}] ===")
    print(f"总记录 {len(records)},候选 {len(candidates)},抽样 {n}(sample={args.sample} seed={args.seed})")
    if not _SKELETON_OK:
        print(f"⚠️  skeleton 导入失败,3b 列位对齐降级为 TODO: {_SKELETON_ERR}")
    else:
        print(f"skeleton 导入 OK,将同时跑 3a 反向覆盖 + 3b 列位对齐")
    print("PDF 索引构建中...")
    t0 = time.time()
    pdf_index = build_pdf_index(args.pdf)
    print(f"PDF 索引 {len(pdf_index)} 行,耗时 {time.time()-t0:.1f}s\n")

    # 为 VT row2 判定,构造"按英文名 + 项目 索引的前一行"映射
    # 用 records 原顺序(不是采样后的 sampled)查 prev_rec
    _rec_by_key = {(r.get("英文名"), r.get("项目"), r.get("_row")): r for r in records}
    _records_sorted = sorted(records, key=lambda r: r.get("_row", 0))
    # 简单取直接前一行(按 _row 排序)
    _prev_by_row: dict[int, dict] = {}
    for i, r in enumerate(_records_sorted):
        if i > 0:
            _prev_by_row[r.get("_row", 0)] = _records_sorted[i - 1]

    results = []
    red, yellow, green, skipped = 0, 0, 0, 0
    t1 = time.time()
    for r in sampled:
        prev_rec = _prev_by_row.get(r.get("_row", 0))
        status, detail = verify_record(r, pdf_index, rev_noc_map, prev_rec=prev_rec)
        item = {"status": status, "eng_name": r.get("英文名"), "_row": r.get("_row"), **detail}
        results.append(item)
        # 找 PDF 页号,用于"建议人工核对第 N 页"的引导
        matched_rows = detail.get("matched_pdf_rows", [])
        pdf_pages = []
        for res in [it for it in pdf_index if it.get("line") in
                    {ln if isinstance(ln, str) else ln[:100] for ln in matched_rows}]:
            if res["page"] not in pdf_pages:
                pdf_pages.append(res["page"])
        page_hint = f"PDF 第 {pdf_pages[0]} 页" if pdf_pages else "PDF"
        name = r.get("英文名")
        if status == "🔴":
            red += 1
            # 🔴 列位对齐失败:xlsx 某列的值 ≠ parser 重新解这一行 PDF 得到的值
            align_mis = [m for m in detail.get("align_issues", [])
                         if m.get("type") == "realign_mismatch"]
            if align_mis:
                print(f"🔴 [{name}] 列错位:Excel 某列数据像是填错了")
                for m in align_mis[:3]:
                    print(f"    {m.get('col')}: Excel 写的是 {m.get('xlsx')},但按 PDF 这一行应该是 {m.get('parser_reparse')}")
                print(f"    → 人工核对 {page_hint} 该运动员行")
            else:
                print(f"🔴 [{name}] PDF 里找不到这个运动员")
                print(f"    Excel 里有 '{name}' ({detail.get('country', '?')}),但 PDF 全文搜不到")
                print(f"    → 检查英文名拼写 / 国家代码 / 是否抽错页")
        elif status == "🟡":
            yellow += 1
            cov = detail.get("coverage_issues", [])
            if cov:
                vals = cov[0].get("values", [])[:6]
                print(f"🟡 [{name}] 疑似漏字段")
                print(f"    {page_hint} 这一行有数值 {vals} 没写进 Excel 任何一列")
                print(f"    可能是:罚分/B 分未抓 / 或 PDF 的资格赛参考列(不需要录入)")
                print(f"    → 人工核对 {page_hint} 确认")
            elif detail.get("value_mismatches"):
                vm = detail["value_mismatches"]
                mis_desc = ", ".join(f"{m['field']}={m['xlsx']}" for m in vm[:3])
                print(f"🟡 [{name}] 值对不上 PDF:{mis_desc}")
                print(f"    → 人工核对 {page_hint}")
            else:
                print(f"🟡 [{name}] 其他警告(详见 JSON 报告)")
        elif status == "✅":
            green += 1
        elif status == "⏭️":
            skipped += 1

    elapsed = time.time() - t1

    # 审计 JSON
    out_path = args.json_out or f"/tmp/pdf_sample_{int(time.time())}.json"
    Path(out_path).write_text(json.dumps({
        "input": args.input,
        "pdf": args.pdf,
        "seed": args.seed,
        "sample": args.sample,
        "total": len(records),
        "sampled": n,
        "red": red,
        "yellow": yellow,
        "green": green,
        "skipped": skipped,
        "elapsed_sec": round(elapsed, 2),
        "skeleton_ok": _SKELETON_OK,
        "skeleton_err": _SKELETON_ERR,
        "results": results,
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n✅ {green}  🟡 {yellow}  🔴 {red}  ⏭️ {skipped}")
    print(f"校验耗时 {elapsed:.1f}s,完整报告: {out_path}")

    if red > 0:
        sys.exit(1)
    elif yellow > 0:
        sys.exit(2)
    sys.exit(0)


if __name__ == "__main__":
    main()
