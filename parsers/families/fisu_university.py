"""
FISU World University Games parser — 世界大学生运动会体操 PDF 解析器。

覆盖场次:
- AA Final / Qualification(男女): 3 行一运动员的宽表(D/Total/Rk + E/Pen + B)
- Apparatus Final(男女单项): 每项一页"Results By Apparatus"
- Teams Qualification(男女团体): 队伍汇总行 + 多位运动员,运动员可缺项目

关键特征(Essen 2025):
- 页眉: "Messe Essen Halle 4" + "Men's/Women's Artistic Gymnastics"
- 页脚: `GARM1AA---FNL---`, `GARW1APVT---FNL---`, `GARMTEAM---QUAL---` 等编码
- Session 白名单: 仅接受 "Artistic Gymnastics"(排除 Rhythmic/Trampoline 等)
- 男子器械列(左→右): FX, PH, SR, VT, PB, HB
- 女子器械列(左→右): VT, UB, BB, FX

输入 page_nums 可以是完整 PDF 页码列表(parser 会自己挑出 AA/Single/Team 页,
跳过 Start List/Entry List/Medal 页)。

返回的记录是 AA/single/team schema 的混合体;调用方按 `场次` 字段过滤,
或直接分别调用 `parse_aa` / `parse_single` / `parse_team` 子函数。
"""

from __future__ import annotations

import re
from typing import Optional

import pdfplumber

from ..common import (
    MALE_APPARATUS_ORDER,
    FEMALE_APPARATUS_ORDER,
    noc_to_chinese,
    normalize_name,
    normalize_penalty,
    make_single_record,
)


# ── 常量 ─────────────────────────────────────────────────────────────────

# 器械码(PDF 页脚中) → 中文名
APP_CODE_TO_CN = {
    "FX": "自由体操", "PH": "鞍马", "SR": "吊环",
    "VT": "跳马",    "PB": "双杠", "HB": "单杠",
    "UB": "高低杠",  "BB": "平衡木",
}

# 完整页脚编码示例:
#   GARM1AA---------------FNL---------_C73G
#   GARM1APFX-------------FNL---------_C73I   (单项 Floor)
#   GARMTEAM--------------QUAL--------_C73C   (男团资格)
#   GARW1AA---------------QUAL--------_C73H
_FOOTER_RE = re.compile(
    r"GAR([MW])(1(?:AA|AP(FX|PH|SR|VT|PB|HB|UB|BB))|TEAM)[-\w]*"
    r"(QUAL|FNL)"
)

# Session 白名单 —— 仅接受 Artistic Gymnastics
SESSION_WHITELIST = ("Artistic Gymnastics",)
SESSION_BLACKLIST = (
    "Rhythmic Gymnastics", "Trampoline Gymnastics", "Aerobic Gymnastics",
    "Acrobatic Gymnastics", "Parkour",
)


# ── detect ──────────────────────────────────────────────────────────────

def detect(page_text: str) -> bool:
    """判断该页是否为 FISU 世大运格式(严格)。

    必须含 FISU 特异关键词,避免 `GARM...FNL` 页脚与 FIG 世界杯 PDF 重复造成误判。
    """
    if not page_text:
        return False
    # 排除非艺术体操学科
    if any(b in page_text for b in SESSION_BLACKLIST):
        return False
    if "Messe Essen" in page_text:
        return True
    if re.search(r"\b(FISU|Universiade|World\s+University\s+Games)\b",
                 page_text, re.IGNORECASE):
        return True
    return False


# ── Session 过滤 ────────────────────────────────────────────────────────

def _is_artistic_gymnastics(page_text: str) -> bool:
    """Session 白名单检查:该页是否属于 Artistic Gymnastics。

    Essen 2025 PDF 整本都是 Artistic(no multi-discipline mixing),
    但保留判断以防将来其它届大运会是混合 PDF。
    """
    if not page_text:
        return False
    for b in SESSION_BLACKLIST:
        if b in page_text:
            return False
    return "Artistic Gymnastics" in page_text


# ── 页面分类 ────────────────────────────────────────────────────────────

# 结果类型
PAGE_KIND_AA_RESULTS = "aa_results"       # 全能完整结果表
PAGE_KIND_SINGLE = "single_results"        # 单项 Results By Apparatus
PAGE_KIND_TEAM = "team_results"            # 团体 Team Results
PAGE_KIND_SKIP = "skip"                    # 启动单/判分单/封面等


def _classify_page(page_text: str) -> tuple[str, Optional[str], Optional[str], Optional[str]]:
    """分类页面,返回 (kind, gender, apparatus_code, round)。

    round: "FNL"/"QUAL"/None
    apparatus_code: 单项页返回 "FX"/"PH"/...,其它返回 None
    """
    if not page_text or not _is_artistic_gymnastics(page_text):
        return PAGE_KIND_SKIP, None, None, None

    # 排除明显的非结果页
    skip_markers = [
        "Start List", "Entry List", "Team Composition",
        "Judges Assignment", "Medallists",
        "Competition Schedule", "Number of Entries",
        "Medals Standing", "Medallists By Event",
        "Tie Break",  # Tie Break 不是结果页,跳过
    ]
    # 只有在没有真实结果表的情况下跳过
    has_results_header = ("Results By Apparatus" in page_text
                          or "All-Around Results" in page_text
                          or "Team Results" in page_text)
    if not has_results_header:
        for mk in skip_markers:
            if mk in page_text:
                return PAGE_KIND_SKIP, None, None, None
        return PAGE_KIND_SKIP, None, None, None

    # 用页脚编码获取 gender / apparatus / round
    m = _FOOTER_RE.search(page_text)
    gender = None
    app_code = None
    rnd = None
    if m:
        gender = "男子" if m.group(1) == "M" else "女子"
        kind_tok = m.group(2)
        rnd = m.group(4)
        if kind_tok.startswith("1AP"):
            app_code = m.group(3)  # 单项
    else:
        # 无页脚编码时从标题文本推断
        if "Men's" in page_text:
            gender = "男子"
        elif "Women's" in page_text:
            gender = "女子"

    # 分类
    if "All-Around Results" in page_text:
        return PAGE_KIND_AA_RESULTS, gender, None, rnd
    if "Team Results" in page_text:
        return PAGE_KIND_TEAM, gender, None, rnd
    if "Results By Apparatus" in page_text and app_code:
        return PAGE_KIND_SINGLE, gender, app_code, rnd
    return PAGE_KIND_SKIP, gender, None, rnd


# ── 数值 helper ─────────────────────────────────────────────────────────

_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")


def _split_sticky_numbers(s: str) -> list[str]:
    """拆 D 行粘连数字(较少出现)。

    D 行的典型单元是 '5.2' / '14.366' / '1',空格分隔,极少粘连。
    """
    if s is None:
        return []
    return _NUM_RE.findall(s.strip())


def _split_erow_sticky(s: str) -> list[str]:
    """拆 E 行粘连 token,区分 Pen/B/E。

    E 行原子:
    - Pen: 2 位小数, `0.XX` 或 `-X.XX`(如 `0.00`, `-0.30`)
    - B:   1 位小数, `0.X`(如 `0.1`)
    - E:   3 位小数, `X.XXX` 或 `XX.XXX`(如 `9.200`, `14.366`)

    PDF 的典型粘连模式:
        '0.000.1'       → Pen `0.00` + B `0.1`
        '0.000.19.200'  → Pen `0.00` + B `0.1` + E `9.200`
        '0.000.08.600'  → Pen `0.00` + B `0.0` + E `8.600`
        '-0.300.1'      → Pen `-0.30` + B `0.1`

    关键启发:Pen 一定是第一个(若 token 以 0. 或 -0. 开头),之后若再出现 0.X
    那就是 B,再之后的大值是下一器械的 E。
    """
    if s is None:
        return []
    s = s.strip()
    if not s:
        return []
    out = []
    pos = 0
    n = len(s)
    started_pen = False
    while pos < n:
        rest = s[pos:]
        # 负号 Pen: -0.XX
        if rest.startswith("-"):
            m = re.match(r"-\d\.\d{2}", rest)
            if m:
                out.append(m.group(0))
                pos += len(m.group(0))
                started_pen = True
                continue
            pos += 1
            continue
        # 0.X 开头: 首原子是 Pen(2dp), 已过 Pen 后是 B(1dp)
        if re.match(r"0\.\d", rest):
            if not started_pen:
                m = re.match(r"0\.\d{2}", rest)
                if m:
                    out.append(m.group(0))
                    pos += len(m.group(0))
                    started_pen = True
                    continue
                m = re.match(r"0\.\d", rest)
                out.append(m.group(0))
                pos += len(m.group(0))
                continue
            else:
                m = re.match(r"0\.\d", rest)
                out.append(m.group(0))
                pos += len(m.group(0))
                continue
        # ≥1 数字开头 → E (3dp), 重置 pen 状态(进入新器械)
        m = re.match(r"[1-9]\d?\.\d{3}", rest)
        if m:
            out.append(m.group(0))
            pos += len(m.group(0))
            started_pen = False
            continue
        # fallback 整数
        m = re.match(r"\d+", rest)
        if m:
            out.append(m.group(0))
            pos += len(m.group(0))
            continue
        pos += 1
    return out


def _group_rows_by_y(words, y_tol: float = 2.5) -> list[list]:
    """把 words 按 y(top) 聚成行。返回按 y 升序的 [(y, [word,...])]。"""
    if not words:
        return []
    sorted_w = sorted(words, key=lambda w: (w["top"], w["x0"]))
    rows = []
    cur_top = sorted_w[0]["top"]
    cur = []
    for w in sorted_w:
        if abs(w["top"] - cur_top) <= y_tol:
            cur.append(w)
        else:
            rows.append((cur_top, sorted(cur, key=lambda x: x["x0"])))
            cur = [w]
            cur_top = w["top"]
    if cur:
        rows.append((cur_top, sorted(cur, key=lambda x: x["x0"])))
    return rows


def _tokens_with_x(row_words, erow: bool = False) -> list[tuple[float, str]]:
    """展开一行 words,把粘连数字拆开,带回左侧 x 坐标。

    erow=True 时用 _split_erow_sticky(E 行专用);否则用普通 _split_sticky_numbers。
    粘连拆出的子 token x 按 token 内字符偏移估计(每字符约 4.7 pt)。
    """
    out = []
    for w in row_words:
        txt = w["text"]
        x0 = w["x0"]
        if erow:
            nums = _split_erow_sticky(txt)
        else:
            nums = _split_sticky_numbers(txt)
        if nums and re.fullmatch(r"[\-\d\.]+", txt) and len(nums) > 1:
            offset = 0
            for n in nums:
                idx = txt.find(n, offset)
                if idx < 0:
                    idx = offset
                out.append((x0 + idx * 4.7, n))
                offset = idx + len(n)
        elif nums and re.fullmatch(r"[\-\d\.]+", txt):
            # 单值,原样
            out.append((x0, nums[0]))
        else:
            out.append((x0, txt))
    out.sort(key=lambda t: t[0])
    return out


def _to_float(s: str) -> Optional[float]:
    try:
        return float(s)
    except (ValueError, TypeError):
        return None


# ── AA parser ───────────────────────────────────────────────────────────

def _extract_aa_columns_x(header_words) -> list[float]:
    """从 D 行表头定位每个器械列(D 字母)的 x 坐标。返回 6(男)或 4(女)个 x。

    注意:表头 D 字母 x0 比数据行 D 值 x0 大约 5 单位(数据更左)。调用方
    应相应减 5 得到"数据 D 列 x0"。
    """
    xs = []
    for w in header_words:
        if w["text"] == "D":
            xs.append(w["x0"])
    return sorted(xs)


def _header_to_data_x(col_headers: list[float]) -> list[float]:
    """把 D 表头 x0 转为数据行的 D 值 x0(左移 ~5)。"""
    return [x - 5.0 for x in col_headers]


def _column_zone(x: float, col_d_xs: list[float]) -> int:
    """返回 x 所属的器械列索引。col_d_xs 是每列 D 值数据的 x0 位置。

    列 n 的区间 = [col_d_xs[n] - 5, col_d_xs[n+1] - 5];最后一列到 +80。
    """
    n = len(col_d_xs)
    for i in range(n):
        left = col_d_xs[i] - 5
        right = col_d_xs[i + 1] - 5 if i + 1 < n else col_d_xs[i] + 85
        if left <= x < right:
            return i
    if x < col_d_xs[0]:
        return 0
    return n - 1


def _sub_slot(x: float, col_d_x: float) -> str:
    """判定 x 在一个器械列内的子列:D / Total / Rk / ?。

    列内 D 对齐 col_d_x,Total 约 col_d_x+28,Rk 约 col_d_x+54。
    """
    dx = x - col_d_x
    if -5 <= dx < 18:
        return "D"
    if 18 <= dx < 45:
        return "Total"
    if 45 <= dx < 80:
        return "Rk"
    return "?"


def _parse_aa_page(pdf_page, event_name: str, gender: str, rnd: str) -> list[dict]:
    """解析一页 AA 页,返回 AA 宽表记录列表。"""
    apparatus_list = (MALE_APPARATUS_ORDER if gender == "男子"
                      else FEMALE_APPARATUS_ORDER)
    n_app = len(apparatus_list)
    changci_round = "决赛" if rnd == "FNL" else ("资格赛" if rnd == "QUAL" else "决赛")
    changci = f"{gender}全能{changci_round}"

    words = pdf_page.extract_words()
    rows = _group_rows_by_y(words)

    # 找 D 表头行(第一个含 'D'+'Total'+'Rk.' 的行)
    header_row = None
    header_idx = -1
    for i, (_, rw) in enumerate(rows):
        txts = [w["text"] for w in rw]
        if txts.count("D") == n_app and txts.count("Total") >= n_app and "Rk." in txts:
            header_row = rw
            header_idx = i
            break
    if header_row is None:
        return []
    col_starts = _header_to_data_x(_extract_aa_columns_x(header_row))
    if len(col_starts) != n_app:
        return []

    # 找 "E Pen." 子头行(略过)
    data_start = header_idx + 1
    if data_start < len(rows):
        e_row_txts = [w["text"] for w in rows[data_start][1]]
        if e_row_txts and e_row_txts[0] in ("E", "E Pen."):
            data_start += 1

    records = []
    i = data_start
    while i < len(rows):
        _, rw = rows[i]
        txts = [w["text"] for w in rw]
        line = " ".join(txts)

        # LEGEND 或新页脚 → 结束
        if "LEGEND" in line or _FOOTER_RE.search(line):
            break

        # 尝试识别 D 数据行:纯数字+可能的 '!' 标记
        tokens = _tokens_with_x(rw, erow=False)
        # 过滤非数字 token (如 '!' 注意标记)
        num_tokens = [(x, t) for x, t in tokens
                      if re.fullmatch(r"-?\d+(?:\.\d+)?", t)]

        # 一个 D 数据行典型 = n_app * 3 个数字 (D + Total + Rk)
        # 有的运动员缺项(DNS)→ 数量更少。宽松判定:至少 n_app*2 个数字
        is_d_row = (len(num_tokens) >= n_app * 2
                    and all(t in ("!", "Rk.", "Total", "D")
                            or re.fullmatch(r"-?\d+(?:\.\d+)?", t)
                            for t in txts))
        if is_d_row:
            d_vals = [None] * n_app
            total_vals = [None] * n_app
            rk_vals = [None] * n_app

            for (x, t) in num_tokens:
                ci = _column_zone(x, col_starts)
                col_x = col_starts[ci]
                slot = _sub_slot(x, col_x)
                v = _to_float(t)
                if v is None:
                    continue
                if slot == "D" and d_vals[ci] is None and v < 10:
                    d_vals[ci] = v
                elif slot == "Total" and total_vals[ci] is None and v >= 5:
                    total_vals[ci] = v
                elif slot == "Rk" and rk_vals[ci] is None and abs(v - int(v)) < 0.01:
                    rk_vals[ci] = int(v)

            # 继续:Info 行(rank bib NAME NOC [SJPen] Total [Q/NR/...])
            if i + 1 >= len(rows):
                break
            info_rw = rows[i + 1][1]
            info_txts = [w["text"] for w in info_rw]

            # 期望:行首是整数 rank, 然后 bib(整数),然后 Name tokens,NOC(3 字母大写),可选 pen,最后 Total
            # DNF/DNS 情况可能不同
            info_rank = None
            info_bib = None
            info_name_parts = []
            info_noc = None
            info_total = None
            info_sj_pen = None

            # 按 x 排序
            sorted_info = sorted(info_rw, key=lambda w: w["x0"])
            # 解析
            state = "rank"
            for w in sorted_info:
                t = w["text"]
                x = w["x0"]
                if state == "rank":
                    if re.fullmatch(r"\d+", t):
                        info_rank = int(t)
                        state = "bib"
                    else:
                        # 可能是 DNF/DNS 无 rank 行 → 跳
                        pass
                elif state == "bib":
                    if re.fullmatch(r"\d+", t):
                        info_bib = t
                        state = "name"
                    elif re.fullmatch(r"[A-Z]{3}", t) and t not in ("DNS", "DNF", "DSQ"):
                        # 少见:bib 跟 noc 粘在一起? 直接当 NOC
                        info_noc = t
                        state = "total"
                elif state == "name":
                    if re.fullmatch(r"[A-Z]{3}", t) and x > 200 and t not in ("DNS", "DNF", "DSQ"):
                        info_noc = t
                        state = "total"
                    else:
                        info_name_parts.append(t)
                elif state == "total":
                    # 可能先出现 SJ Pen (小数如 0.3),然后 Total
                    if re.fullmatch(r"\d+\.\d+", t):
                        v = float(t)
                        if v < 5 and info_sj_pen is None:
                            info_sj_pen = v
                        else:
                            info_total = v
                            state = "flag"
                    elif t in ("DNS", "DNF", "DSQ"):
                        state = "flag"
                elif state == "flag":
                    pass  # Q/NR/R1/.. flag, 忽略

            raw_name = " ".join(info_name_parts).strip()
            if not info_noc or not raw_name:
                i += 1
                continue
            eng_name = normalize_name(raw_name)

            # E 行(rows[i+2])
            e_vals = [None] * n_app
            p_vals = [None] * n_app
            b_vals = [None] * n_app
            if i + 2 < len(rows):
                e_rw = rows[i + 2][1]
                e_tokens = _tokens_with_x(e_rw, erow=True)
                per_col = [[] for _ in range(n_app)]
                for (x, t) in e_tokens:
                    if t in ("E", "Pen.", "B"):
                        continue
                    v = _to_float(t)
                    if v is None:
                        continue
                    ci = _column_zone(x, col_starts)
                    per_col[ci].append(v)

                # 男子 PH(idx 1)无 B 列;女子 4 项全无 B 列。
                has_b = [True] * n_app
                if gender == "男子":
                    has_b = [True, False, True, True, True, True]
                else:
                    has_b = [False] * n_app

                for ci in range(n_app):
                    vals = per_col[ci]
                    e_slot, p_slot, b_slot = None, None, None
                    idx_e = -1
                    for k, v in enumerate(vals):
                        if v >= 5 and e_slot is None:
                            e_slot = v
                            idx_e = k
                            break
                    if idx_e >= 0:
                        rest = vals[idx_e + 1:]
                        if has_b[ci]:
                            if len(rest) >= 1:
                                p_slot = rest[0]
                            if len(rest) >= 2:
                                b_slot = rest[1]
                        else:
                            if len(rest) >= 1:
                                p_slot = rest[0]
                    e_vals[ci] = e_slot
                    p_vals[ci] = p_slot
                    b_vals[ci] = b_slot

            # DNF/DNS 行处理:Info 行没有 Total,但我们有 rank
            # 如果 info_total 没读到但 info_rank 也没读到 → 跳过
            if info_rank is None:
                # DNF 专用行:一些 DNF 运动员没有 rank。尝试从 Info 行读 "DNF" 或类似
                # 直接跳过 D/E 行组合
                i += 3
                continue

            rec = _make_aa_record(
                event_name=event_name,
                changci=changci,
                eng_name=eng_name,
                noc=info_noc,
                rank=info_rank,
                total=info_total,
                d_vals=d_vals,
                total_vals=total_vals,
                rk_vals=rk_vals,
                e_vals=e_vals,
                p_vals=p_vals,
                b_vals=b_vals,
                apparatus_list=apparatus_list,
            )
            records.append(rec)
            i += 3
            continue

        i += 1

    return records


def _make_aa_record(
    event_name: str, changci: str, eng_name: str, noc: str,
    rank: Optional[int], total: Optional[float],
    d_vals: list, total_vals: list, rk_vals: list,
    e_vals: list, p_vals: list, b_vals: list,
    apparatus_list: list[str],
) -> dict:
    rec = {
        "赛事": event_name,
        "场次": changci,
        "国家": noc_to_chinese(noc),
        "运动员": None,
        "英文名": eng_name,
        "生日": None,
        "名次": rank,
        "总分": total,
        "总D分": None,
        "总E分": None,
    }
    # GT 约定:
    # - 男子(含 B 列):P 分 = 负数,总E = sum(E)+sum(B)+sum(P_negative)
    # - 女子(无 B 列):P 分 = 正数(绝对值),总E = sum(E) (不减 P)
    # 通过 apparatus_list 推断性别
    is_male = "鞍马" in apparatus_list

    sum_d = 0.0
    sum_e = 0.0
    has_e_any = False
    for idx, app in enumerate(apparatus_list):
        rec[f"{app}D分"] = d_vals[idx]
        rec[f"{app}E分"] = e_vals[idx]
        p_raw = p_vals[idx]
        if p_raw is not None:
            if abs(p_raw) < 1e-6:
                p_stored = None
                p_signed = 0.0
            elif is_male:
                p_stored = -abs(p_raw)
                p_signed = -abs(p_raw)
            else:
                p_stored = abs(p_raw)
                p_signed = 0.0  # 女子 GT 不把 P 算进 总E
        else:
            p_stored = None
            p_signed = 0.0
        rec[f"{app}P分"] = p_stored
        # B 归一: 0 → None
        b_val = b_vals[idx]
        if b_val is not None and abs(b_val) < 1e-6:
            b_val = None
        rec[f"{app}B分"] = b_val
        rec[f"{app}得分"] = total_vals[idx]
        rec[f"{app}排名"] = rk_vals[idx]
        if d_vals[idx] is not None:
            sum_d += d_vals[idx]
        if e_vals[idx] is not None:
            has_e_any = True
            sum_e += e_vals[idx] + (b_val or 0.0) + p_signed
    if any(v is not None for v in d_vals):
        rec["总D分"] = round(sum_d, 1)
    if has_e_any:
        rec["总E分"] = round(sum_e, 3)
    return rec


# ── Single parser ──────────────────────────────────────────────────────

def _parse_single_page(
    pdf_page, event_name: str, gender: str, app_code: str, rnd: str,
) -> list[dict]:
    """解析单项决赛页(Apparatus Final → Results By Apparatus)。

    格式:
      非跳马: Rank Bib Name Country [D] [E] [B] [Pen] Total
      跳马:   Rank Bib Name Country Vault E D B Pen Total
              (每人 2 行,第 1 行末尾有平均 Score)
    """
    app_cn = APP_CODE_TO_CN.get(app_code)
    if not app_cn:
        return []
    changci_round = "决赛" if rnd == "FNL" else ("资格赛" if rnd == "QUAL" else "决赛")
    changci = f"{gender}{app_cn}{changci_round}"

    text = pdf_page.extract_text() or ""
    if "Results By Apparatus" not in text:
        return []

    lines = [l for l in text.split("\n") if l.strip()]

    # 从 header 行推断列顺序
    # 候选:
    #   D E B Penalty Total        → d_e_b_pen_total
    #   E D Penalty Total          → e_d_pen_total (no B)
    #   Vault E D B Pen Total      → vault(跳马)
    #   Vault E D Pen Total        → vault no B
    header_order = None
    for ln in lines:
        lns = ln.strip()
        if lns.startswith("Rank") and "Bib" in lns:
            if "Vault" in lns:
                header_order = "vault_b" if " B " in f" {lns} " else "vault_no_b"
            elif "D E B" in lns:
                header_order = "d_e_b_pen_total"
            elif "E D" in lns:
                header_order = "e_d_pen_total"
            break
    if header_order is None:
        return []

    records = []

    if app_code == "VT":
        # 跳马: 2 行/人
        # 男子 header: Vault E D B Pen Total Score (5~6 nums after vault#)
        # 女子 header: Vault E D Pen Total Score (3~4 nums after vault#)
        has_b_vault = (header_order == "vault_b")

        started = False
        current = None
        for ln in lines:
            if not started:
                if re.match(r"^\d+\s+\d+\s+[A-Z]", ln):
                    started = True
                else:
                    continue
            if "LEGEND" in ln or "NOTE" in ln or _FOOTER_RE.search(ln):
                break
            m1 = re.match(
                r"^(\d+)\s+(\d+)\s+(.+?)\s+([A-Z]{3})\s+1\s+(.+)$", ln,
            )
            if m1:
                rank = int(m1.group(1))
                raw_name = m1.group(3).strip()
                noc = m1.group(4)
                tail1 = m1.group(5)
                # 检测 Score 末尾 '*' 标记 (+0.2 vault bonus)
                has_bonus_asterisk = "*" in tail1
                nums = [float(x) for x in re.findall(r"-?\d+\.\d+", tail1)]
                e = d = b = pen = total1 = score_avg = None
                if has_b_vault:
                    if len(nums) == 5:
                        e, d, b, total1, score_avg = nums
                    elif len(nums) >= 6:
                        e, d, b, pen, total1, score_avg = nums[:6]
                else:
                    if len(nums) == 4:
                        e, d, total1, score_avg = nums
                    elif len(nums) >= 5:
                        e, d, pen, total1, score_avg = nums[:5]
                    elif len(nums) == 3:
                        e, d, total1 = nums
                if pen is not None and pen >= 0:
                    pen = None
                current = {
                    "rank": rank, "raw_name": raw_name, "noc": noc,
                    "e1": e, "d1": d, "b1": b, "pen1": pen,
                    "total1": total1, "score_avg": score_avg,
                    "bonus": has_bonus_asterisk,
                }
                continue
            m2 = re.match(r"^2\s+(.+)$", ln)
            if m2 and current is not None:
                nums = [float(x) for x in re.findall(r"-?\d+\.\d+", m2.group(1))]
                e = d = b = pen = total2 = None
                if has_b_vault:
                    if len(nums) == 4:
                        e, d, b, total2 = nums
                    elif len(nums) >= 5:
                        e, d, b, pen, total2 = nums[:5]
                else:
                    if len(nums) == 3:
                        e, d, total2 = nums
                    elif len(nums) >= 4:
                        e, d, pen, total2 = nums[:4]
                if pen is not None and pen >= 0:
                    pen = None
                # 女子跳马 +0.2 bonus: 若 row 1 Score 带 '*', 把 row 2 的 B=0.2
                if gender == "女子" and current.get("bonus") and b is None:
                    b = 0.2
                eng = normalize_name(current["raw_name"])
                # 女子单项 GT: "跳马单次得分" 列承担所有 total, "得分" 列留空。
                # 男子单项 GT: "得分" 列 = 该跳 total, "总得分" 列 = avg(row1 only)。
                if gender == "女子":
                    rec1 = make_single_record(
                        event_name, changci, eng, app_cn,
                        current["d1"], current["e1"], current["pen1"],
                        current["b1"] if current["b1"] else None,
                        None,  # 得分 留空
                        current["total1"],  # 跳马单次得分 = total1
                        current["rank"], current["noc"],
                    )
                    rec2 = make_single_record(
                        event_name, changci, eng, app_cn,
                        d, e, pen, b if b else None,
                        None,
                        total2,
                        current["rank"], current["noc"],
                    )
                else:
                    rec1 = make_single_record(
                        event_name, changci, eng, app_cn,
                        current["d1"], current["e1"], current["pen1"],
                        current["b1"] if current["b1"] else None,
                        current["total1"],   # 得分 = total1
                        current["score_avg"],  # 跳马单次得分 承担 avg
                        current["rank"], current["noc"],
                    )
                    rec2 = make_single_record(
                        event_name, changci, eng, app_cn,
                        d, e, pen, b if b else None,
                        total2, None, current["rank"], current["noc"],
                    )
                records.append(rec1)
                records.append(rec2)
                current = None
        return records

    # 非跳马
    started = False
    for ln in lines:
        if not started:
            if re.match(r"^\d+\s+\d+\s+[A-Z]", ln):
                started = True
            else:
                continue
        if "LEGEND" in ln or "NOTE" in ln or _FOOTER_RE.search(ln):
            break
        m = re.match(
            r"^(\d+)\s+(\d+)\s+(.+?)\s+([A-Z]{3})\s+(.+)$", ln,
        )
        if not m:
            continue
        rank = int(m.group(1))
        raw_name = m.group(3).strip()
        noc = m.group(4)
        tail = m.group(5)
        nums = re.findall(r"-?\d+\.\d+", tail)
        if not nums:
            continue

        d_val = e_val = b_val = pen_val = total = None

        if header_order == "d_e_b_pen_total":
            # nums = D E B [Pen] Total
            d_val = float(nums[0])
            e_val = float(nums[1])
            b_val = float(nums[2]) if len(nums) >= 3 else None
            if len(nums) == 5:
                pen_val = float(nums[3])
                total = float(nums[4])
            else:
                pen_val = None
                total = float(nums[3]) if len(nums) >= 4 else float(nums[-1])
        elif header_order == "e_d_pen_total":
            # nums = E D [Pen] Total
            e_val = float(nums[0])
            d_val = float(nums[1])
            b_val = None
            if len(nums) == 4:
                pen_val = float(nums[2])
                total = float(nums[3])
            else:
                pen_val = None
                total = float(nums[2]) if len(nums) >= 3 else float(nums[-1])

        # Pen 一般是负值,若正值且很小视作 None
        if pen_val is not None and pen_val >= 0:
            pen_val = None

        eng = normalize_name(raw_name)
        # 女子单项 GT 的"跳马单次得分"列承担了所有单项的总得分(GT 没有独立"得分"列)。
        # 为了兼容对齐,女子非跳马事件把 total 同时填入 跳马单次得分 和 得分。
        vault_single = total if gender == "女子" else None
        rec = make_single_record(
            event_name, changci, eng, app_cn,
            d_val, e_val, pen_val,
            b_val if b_val else None,
            total, vault_single, rank, noc,
        )
        records.append(rec)
    return records


# ── Team parser ────────────────────────────────────────────────────────

# 团体页个人块行分类常量
_ROW_TEAM = "team"      # 队伍汇总行(有 rank)
_ROW_DNF_TEAM = "dnf"   # 无 rank 的 DNF 队伍行,跳过
_ROW_DROW = "d_row"     # 运动员 D 行 (全是数字/DNS)
_ROW_NAME = "name_row"  # 运动员姓名 + personal total
_ROW_EROW = "e_row"     # 运动员 E 行 (E + Pen, 无 B)
_ROW_SKIP = "skip"      # 页眉/footer/LEGEND/NOTE 等


def _team_line_match(line: str, n_app: int):
    """匹配队伍汇总行文本。

    男子 6 apparatus: ``{rank} {country...} {NOC} s1 s2 s3 s4 s5 s6 [sj_pen] total``
    女子 4 apparatus: ``{rank} {country...} {NOC} s1 s2 s3 s4 [sj_pen] total``

    返回 (rank, noc, apparatus_totals, team_total) 或 None。
    """
    s = line.strip()
    # 必须以整数 rank 开头
    m_rank = re.match(r"^(\d+)\s+", s)
    if not m_rank:
        return None
    rank = int(m_rank.group(1))
    # NOC 前有国名(可多词),NOC 是 3 大写字母,后面是 n_app 个分数 + 可选 SJ Pen + 总分
    # 最稳妥:从右往左剥数字,剩下的最末 3 大写字母 token 是 NOC。
    m = re.match(
        r"^\d+\s+(.+?)\s+([A-Z]{3})\s+((?:\d+\.\d+\s+){%d,%d})(\d+\.\d+)\s*$"
        % (n_app, n_app + 1),  # n_app 个器械分数 + 可选 SJ Pen(1.0 形式)
        s,
    )
    if not m:
        return None
    noc = m.group(2)
    # DNS/DNF 不是 NOC
    if noc in ("DNS", "DNF", "DSQ", "NOC"):
        return None
    mid_scores = m.group(3).split()
    team_total = float(m.group(4))
    # mid_scores 应该 = n_app 个器械分;若多 1 个,最后那个是 SJ Pen
    if len(mid_scores) == n_app:
        app_totals = [float(x) for x in mid_scores]
    elif len(mid_scores) == n_app + 1:
        app_totals = [float(x) for x in mid_scores[:n_app]]
        # SJ Pen 保存在 app_totals 之外;目前不单独输出(已反映在 team_total)
    else:
        return None
    return rank, noc, app_totals, team_total


def _is_dnf_team_line(line: str) -> bool:
    """检测形如 'Italy ITA 37.899 32.599 8.866 DNF' 的 DNF 队伍行(无 rank)。"""
    s = line.strip()
    # 开头不是数字,但含 3 大写字母 NOC,末尾 DNF
    if re.match(r"^\d", s):
        return False
    if not s.endswith("DNF"):
        return False
    if not re.search(r"\b[A-Z]{3}\b", s):
        return False
    return True


def _is_name_line(line: str) -> bool:
    """运动员姓名行: 至少有 1 个全大写 token(姓),末尾是 X.XXX(personal total)。"""
    s = line.strip()
    m = re.match(r"^([A-Z][A-Za-z',\-\.\s]*[A-Za-z])\s+(\d+\.\d+)\s*$", s)
    if not m:
        return False
    name = m.group(1)
    # 必须有全大写 token(姓)
    return any(t.isalpha() and t == t.upper() and len(t) >= 2
               for t in name.split())


def _classify_team_line(line: str, n_app: int) -> str:
    """给定一行文本,返回类别常量。"""
    s = line.strip()
    if not s:
        return _ROW_SKIP
    # 页眉/LEGEND/NOTE/footer
    if s in ("NOC", "Code") or s.startswith("Messe Essen") or s.startswith("Men's") \
       or s.startswith("Women's") or s in ("Teams", "Qualification", "Team Results"):
        return _ROW_SKIP
    if s.startswith("Rank Name") or s.startswith("D Total") or s.startswith("E Pen") \
       or s.startswith("NOTE") or s.startswith("LEGEND") \
       or s.startswith("Italics indicate") or s.startswith("E Execution"):
        return _ROW_SKIP
    if _FOOTER_RE.search(s):
        return _ROW_SKIP
    # 有排名的队伍行
    if _team_line_match(s, n_app) is not None:
        return _ROW_TEAM
    # 无排名的 DNF 队伍行
    if _is_dnf_team_line(s):
        return _ROW_DNF_TEAM
    # 姓名行
    if _is_name_line(s):
        return _ROW_NAME
    # 其余:判断是 D 行还是 E 行
    # D 行: 数字中有整数排名(如 "28","8"),含 X.X D 值;或是全 DNS
    # E 行: 数字都是 3/2 位小数 E 或 0.X Pen,无整数排名
    tokens = s.split()
    # 过滤 token 必须是数字或 DNS
    if not tokens or not all(
        t == "DNS" or re.fullmatch(r"-?\d+\.\d+", t)
        or re.fullmatch(r"\d+", t) for t in tokens
    ):
        return _ROW_SKIP
    # 全 DNS 行也算 D 行(如 Canada LAWSON: "DNS DNS DNS DNS")
    all_dns = all(t == "DNS" for t in tokens)
    if all_dns:
        return _ROW_DROW
    has_int_rank = any(
        re.fullmatch(r"\d+", t) and 1 <= int(t) <= 200 for t in tokens
    )
    if has_int_rank:
        return _ROW_DROW
    # 无整数 → 可能 E 行
    return _ROW_EROW


def _parse_dline_by_x(d_line_y: float, words: list, col_starts: list[float],
                      n_app: int) -> tuple:
    """按 x 坐标解析 D 行,返回 (d_vals, total_vals, rk_vals)。

    D 行每器械可能完整(D Total Rk)或缺席(DNS/空白)。
    """
    d_vals = [None] * n_app
    total_vals = [None] * n_app
    rk_vals = [None] * n_app
    for w in words:
        if abs(w["top"] - d_line_y) > 2.5:
            continue
        t = w["text"]
        if t == "DNS" or t == "DNF":
            continue
        if not re.fullmatch(r"-?\d+(?:\.\d+)?", t):
            continue
        x = w["x0"]
        ci = _column_zone(x, col_starts)
        col_x = col_starts[ci]
        slot = _sub_slot(x, col_x)
        v = _to_float(t)
        if v is None:
            continue
        if slot == "D" and d_vals[ci] is None and v < 10:
            d_vals[ci] = v
        elif slot == "Total" and total_vals[ci] is None and v >= 5:
            total_vals[ci] = v
        elif slot == "Rk" and rk_vals[ci] is None and abs(v - int(v)) < 0.01 \
                and 1 <= v <= 200:
            rk_vals[ci] = int(v)
    return d_vals, total_vals, rk_vals


def _parse_eline_by_x(e_line_y: float, words: list, col_starts: list[float],
                      n_app: int) -> tuple:
    """按 x 坐标解析 E 行,返回 (e_vals, p_vals_signed) — P 值为负数。

    团体 E 行原子只有 E(3dp, ≥1) 和 Pen(2-3dp, 0<v<1);无 B 列。
    """
    e_vals = [None] * n_app
    p_vals = [None] * n_app  # 存储为负数(GT 约定)
    # 放宽 y_tol,大 E 值可能在略不同基线
    for w in words:
        if abs(w["top"] - e_line_y) > 3.5:
            continue
        t = w["text"]
        if not re.fullmatch(r"-?\d+\.\d+", t):
            continue
        v = _to_float(t)
        if v is None:
            continue
        x = w["x0"]
        ci = _column_zone(x, col_starts)
        # E 是大值(>=1.0,典型 >= 5),Pen 是小值(< 1.0 或形如 0.X)
        if v >= 1.0 and e_vals[ci] is None:
            e_vals[ci] = v
        elif 0 < v < 1.0 and p_vals[ci] is None:
            p_vals[ci] = -abs(v)
    return e_vals, p_vals


def _parse_team_page(pdf_page, event_name: str, gender: str, rnd: str) -> list[dict]:
    """解析团体页。

    设计:
    - 按 pdfplumber 的 extract_text() 行序扫描,维护当前队伍 NOC。
    - 队伍汇总行(有 rank)→ 产出队伍记录,只填 名次/国家/各器械`得分`/总分。
      (团体 D/E 由 assemble_excel.py 的 _add_team_formulas 从运动员行回推。)
    - 运动员块:D 行 + NAME 行 + E 行 3 连;用对应 y 坐标在 words 中按列回填。
    - DNF 队伍行(无 rank) + 其运动员一并跳过;只保留有排名的队伍。
    - B 分从 `Total - D - E - P_signed` 反推(FISU 团体 PDF 的 E 行不显式显示 B)。
    """
    apparatus_list = (MALE_APPARATUS_ORDER if gender == "男子"
                      else FEMALE_APPARATUS_ORDER)
    n_app = len(apparatus_list)
    # FISU 大运会的团体:只有 Qualification PDF,最终排名即 QUAL 的结果。
    # GT 写作 "团体决赛"(视 Qualification = Final),我们保持一致。
    changci = f"{gender}团体决赛"

    # 1. 用 words 找 D 表头获取列起点 x
    words = pdf_page.extract_words()
    rows = _group_rows_by_y(words)
    col_starts = None
    for _, rw in rows:
        txts = [w["text"] for w in rw]
        if txts.count("D") == n_app and txts.count("Total") >= n_app and "Rk." in txts:
            col_starts = _header_to_data_x(_extract_aa_columns_x(rw))
            break
    if col_starts is None or len(col_starts) != n_app:
        return []

    # 2. 文本行扫描
    text = pdf_page.extract_text() or ""
    text_lines = text.split("\n")

    # 每个 text_line 的估计 y 坐标: 通过把行内第一个非空 word 与 words 对齐
    # (pdfplumber 的 text 行顺序 = 自上而下)
    # 我们用 rows(已按 y 聚合)做映射:按顺序一一对应。
    # 但 text 行和 y-rows 数量可能不同(pdfplumber 内部切分规则不一样),
    # 因此改用:按行内容近似匹配 y 行。简化:用 rows 的 y 序列,尝试按内容找回去。
    # 实际上 rows 粒度和 text 行粒度通常对齐(都是按 y)。
    # 这里采用更稳妥的做法:对每个"块"(team_line + 个人块),使用 words 的 y 值。

    records = []
    current_team_noc = None
    skip_current_team = False  # 当前队伍是 DNF 无排名时跳过其运动员

    # 用 rows 的 y 建立"行号→y"映射,并复用 rows 里的 words 做解析。
    # 由于 rows 按 y 聚合,个人块(D/NAME/E)通常是 3 个连续 y 行。
    i = 0
    n_rows = len(rows)
    while i < n_rows:
        y, rw = rows[i]
        # 组装文本行
        line = " ".join(w["text"] for w in sorted(rw, key=lambda w: w["x0"]))
        kind = _classify_team_line(line, n_app)

        if kind == _ROW_SKIP:
            i += 1
            continue

        if kind == _ROW_TEAM:
            parsed = _team_line_match(line, n_app)
            if parsed is None:
                i += 1
                continue
            rank, noc, app_totals, team_total = parsed
            current_team_noc = noc
            skip_current_team = False
            # 构造队伍汇总记录 —— 只填 名次/国家/各器械`得分`/总分。
            # (assemble_excel 会从运动员 D 回推 team D/E。)
            rec = {
                "赛事": event_name,
                "场次": changci,
                "国家": noc_to_chinese(noc),
                "运动员": None,
                "英文名": None,
                "生日": None,
                "名次": rank,
                "总分": team_total,
                "总D分": None,
                "总E分": None,
            }
            for idx, app in enumerate(apparatus_list):
                rec[f"{app}D分"] = None
                rec[f"{app}E分"] = None
                rec[f"{app}P分"] = None
                rec[f"{app}B分"] = None
                rec[f"{app}得分"] = app_totals[idx]
                rec[f"{app}排名"] = None
            records.append(rec)
            i += 1
            continue

        if kind == _ROW_DNF_TEAM:
            # 跳过 DNF 队伍 + 其运动员(直到下个 TEAM/DNF_TEAM/LEGEND)。
            current_team_noc = None
            skip_current_team = True
            i += 1
            continue

        if kind == _ROW_DROW and not skip_current_team:
            # 运动员块: D 行(i) + NAME 行(i+1) + E 行(i+2)
            d_y = y
            d_vals, total_vals, rk_vals = _parse_dline_by_x(
                d_y, rw, col_starts, n_app,
            )
            # NAME 行
            if i + 1 >= n_rows:
                break
            name_y, name_rw = rows[i + 1]
            name_line = " ".join(w["text"] for w in sorted(name_rw, key=lambda w: w["x0"]))
            if not _is_name_line(name_line):
                # 结构异常(如 D 行后紧跟另一个 D 行),跳过
                i += 1
                continue
            # 提取姓名 + personal_total
            name_tokens = name_line.split()
            personal_total = None
            if re.fullmatch(r"\d+\.\d+", name_tokens[-1]):
                personal_total = float(name_tokens[-1])
                name_parts = name_tokens[:-1]
            else:
                name_parts = name_tokens
            raw_name = " ".join(name_parts).strip()
            eng_name = normalize_name(raw_name) if raw_name else ""
            # E 行
            e_vals = [None] * n_app
            p_vals = [None] * n_app
            e_consumed = 0
            if i + 2 < n_rows:
                e_y, e_rw = rows[i + 2]
                # E 行必须也靠近 name 行(y 距离 ≤ 12),否则可能是下一运动员的 D 行
                if e_y - name_y <= 15:
                    # 试解析:E 行的 token 全为小数(无整数排名)
                    e_line = " ".join(w["text"] for w in sorted(e_rw, key=lambda w: w["x0"]))
                    if _classify_team_line(e_line, n_app) == _ROW_EROW:
                        e_vals, p_vals = _parse_eline_by_x(
                            e_y, e_rw, col_starts, n_app,
                        )
                        e_consumed = 1
            # B 分反推: B = 得分 - D - E - P  (P 已是负值)
            b_vals = [None] * n_app
            for ci in range(n_app):
                if (total_vals[ci] is not None and d_vals[ci] is not None
                        and e_vals[ci] is not None):
                    b = total_vals[ci] - d_vals[ci] - e_vals[ci] - (p_vals[ci] or 0.0)
                    # 四舍五入到 0.1
                    b_rounded = round(b * 10) / 10
                    if abs(b_rounded) >= 0.05:
                        b_vals[ci] = round(b_rounded, 1)
            # 构造运动员记录
            rec = {
                "赛事": event_name,
                "场次": changci,
                "国家": noc_to_chinese(current_team_noc or ""),
                "运动员": None,
                "英文名": eng_name,
                "生日": None,
                "名次": None,
                "总分": None,  # assemble_excel 会重算
                "总D分": None,
                "总E分": None,
            }
            for idx, app in enumerate(apparatus_list):
                rec[f"{app}D分"] = d_vals[idx]
                rec[f"{app}E分"] = e_vals[idx]
                rec[f"{app}P分"] = p_vals[idx]
                rec[f"{app}B分"] = b_vals[idx]
                rec[f"{app}得分"] = total_vals[idx]
                rec[f"{app}排名"] = rk_vals[idx]
            records.append(rec)
            i += 2 + e_consumed
            continue

        # 默认推进
        i += 1

    return records


# ── 入口 parse ─────────────────────────────────────────────────────────

def parse(
    pdf_path: str,
    page_nums: list[int],
    event_name: str,
    gender: str = None,
    config=None,
) -> list[dict]:
    """解析 FISU 大运会 PDF 页。

    自动分类每一页为 AA/Single/Team/Skip,然后分流解析。

    参数 gender 仅做过滤(只保留该性别的记录);不指定则全部保留。

    返回:records 列表(所有类型混合),调用方按 `场次` 或 `项目` 字段区分。
    """
    if isinstance(page_nums, int):
        page_nums = [page_nums]

    records = []
    with pdfplumber.open(pdf_path) as pdf:
        for pn in page_nums:
            if pn < 1 or pn > len(pdf.pages):
                continue
            page = pdf.pages[pn - 1]
            text = page.extract_text() or ""

            kind, g, app_code, rnd = _classify_page(text)
            if kind == PAGE_KIND_SKIP:
                continue
            if g is None:
                continue
            if gender and g != gender:
                continue

            if kind == PAGE_KIND_AA_RESULTS:
                records.extend(_parse_aa_page(page, event_name, g, rnd))
            elif kind == PAGE_KIND_SINGLE:
                records.extend(_parse_single_page(
                    page, event_name, g, app_code, rnd,
                ))
            elif kind == PAGE_KIND_TEAM:
                records.extend(_parse_team_page(page, event_name, g, rnd))

    return records


# ── 工具函数(对外可见):分流入口 ──────────────────────────────────────

def parse_aa(pdf_path: str, page_nums: list[int],
             event_name: str, gender: str = None) -> list[dict]:
    """只解析 AA 页并返回。"""
    if isinstance(page_nums, int):
        page_nums = [page_nums]
    records = []
    with pdfplumber.open(pdf_path) as pdf:
        for pn in page_nums:
            if pn < 1 or pn > len(pdf.pages):
                continue
            page = pdf.pages[pn - 1]
            text = page.extract_text() or ""
            kind, g, _, rnd = _classify_page(text)
            if kind != PAGE_KIND_AA_RESULTS or g is None:
                continue
            if gender and g != gender:
                continue
            records.extend(_parse_aa_page(page, event_name, g, rnd))
    return records


def parse_single(pdf_path: str, page_nums: list[int],
                 event_name: str, gender: str = None) -> list[dict]:
    """只解析单项页并返回。"""
    if isinstance(page_nums, int):
        page_nums = [page_nums]
    records = []
    with pdfplumber.open(pdf_path) as pdf:
        for pn in page_nums:
            if pn < 1 or pn > len(pdf.pages):
                continue
            page = pdf.pages[pn - 1]
            text = page.extract_text() or ""
            kind, g, app_code, rnd = _classify_page(text)
            if kind != PAGE_KIND_SINGLE or g is None or app_code is None:
                continue
            if gender and g != gender:
                continue
            records.extend(_parse_single_page(page, event_name, g, app_code, rnd))
    return records


def parse_team(pdf_path: str, page_nums: list[int],
               event_name: str, gender: str = None) -> list[dict]:
    """只解析团体页并返回。"""
    if isinstance(page_nums, int):
        page_nums = [page_nums]
    records = []
    with pdfplumber.open(pdf_path) as pdf:
        for pn in page_nums:
            if pn < 1 or pn > len(pdf.pages):
                continue
            page = pdf.pages[pn - 1]
            text = page.extract_text() or ""
            kind, g, _, rnd = _classify_page(text)
            if kind != PAGE_KIND_TEAM or g is None:
                continue
            if gender and g != gender:
                continue
            records.extend(_parse_team_page(page, event_name, g, rnd))
    return records
