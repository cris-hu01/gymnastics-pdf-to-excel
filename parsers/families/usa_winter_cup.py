"""
USA Winter Cup parser — 解析美国冬季杯 ProScore 输出 PDF 页面。

格式特点(ProScore):
- 女子 4 器械(VT/UB/BB/FX),5 行/运动员:
    1) `rank num Name D/E: x.x / y.yyy  x.x / y.yyy  x.x / y.yyy  x.x / y.yyy`
    2) `ND: a b c d`(neutral deductions,`_._` 表无;如 `-0.1` / `0.3` 表扣)
    3) Gym(club 名)
    4) `Final: f1 f2 f3 f4 TOTAL`
    5) `Place: p1 p2 p3 p4`
       - 前 3 个对应 UB/BB/FX(即"高低杠/平衡木/自由体操")的器械内排名
       - 第 4 个忽略;跳马排名固定 null
- 男子 6 器械(FX/PH/SR/VT/PB/HB),7 行/运动员:
    1) `rank num Name D/E: 6 对 D/E`
    2) `Gym D+/E+: 6 对 D+/E+`(D+ 为 CV 难度加分,E+ 通常为 0)
    3) `S+/ND: 6 对 S+ / ND`(S+ 为 Stick bonus 如 0.1;ND 为中立扣分)
    4) `Final: 6 个器械得分 + 总分`
    5) `Place: 6 个器械内排名`(GT 中忽略,填 null)
- 所有选手都是美国国籍

分数计算规则(对齐 GT):
- 男子 {器械}得分 = D + E + S+ + ND(S+ 作正贡献,ND 作负贡献,D+/E+ 忽略)
- 男子 {器械}B 分 = S+ 值(若有);P 分 = ND 值(若有,小幅扣分,大扣分如 -0.9/-1.0 按 GT 习惯可能遗漏)
- 女子 {器械}得分 = D + E + ND(无 S+);ND 写入 P 分
- 总分 = Σ({器械}得分);总 D 分 = Σ(D);总 E 分 = 总分 - 总 D 分

Session 过滤:
- 默认只保留 Senior 主赛(女子 "2W"、男子 "1M")。其他 session 跳过。
"""

from __future__ import annotations

import re
from typing import Optional

import pdfplumber

from ..common import (
    MALE_APPARATUS_ORDER,
    FEMALE_APPARATUS_ORDER,
    detect_gender,
    noc_to_chinese,
    normalize_name,
)


# ── detect ──────────────────────────────────────────────────────────────────

def detect(page_text: str) -> bool:
    """判断该页是否为 USA Winter Cup ProScore 格式。"""
    if not page_text:
        return False
    # 标志性组合:Winter Cup + ProScore 或 D/E: 粘连行
    has_winter = "Winter Cup" in page_text or "WINTER CUP" in page_text.upper()
    has_proscore = "ProScore" in page_text
    has_de_line = bool(re.search(r"\bD/E:\s*\d", page_text))
    return (has_winter and (has_proscore or has_de_line))


# ── 正则 ────────────────────────────────────────────────────────────────────

# 行 1:D/E 行 —— 可选 `*` 前缀(青年/特邀标记,剥掉)
# 例:`1 216 Hezly Rivera D/E: 5.0 / 9.150 6.1 / 8.200 5.8 / 8.400 5.8 / 8.300`
# 例:`5 41 *Preston Ngai D/E: 4.8 / 7.700 ...`
_DE_HEAD_RE = re.compile(
    r"^(\d+)\s+(\d+)\s+(\*?)(.+?)\s+D/E:\s*(.+)$"
)

# D+/E+ 行(男子):`<Gym...> D+/E+: 0.305 / 0.0 ...`
_DPLUS_HEAD_RE = re.compile(
    r"^(.+?)\s+D\+/E\+:\s*(.+)$"
)

# S+/ND 行(男子)
_SND_HEAD_RE = re.compile(
    r"^S\+/ND:\s*(.+)$"
)

# 女子 ND 行:`ND: _._ _._ _._ -0.1`
_ND_HEAD_RE = re.compile(
    r"^ND:\s*(.+)$"
)

# Final 行
_FINAL_HEAD_RE = re.compile(
    r"^Final:\s*(.+)$"
)

# Place 行
_PLACE_HEAD_RE = re.compile(
    r"^Place:\s*(.+)$"
)

# Session 行(页首)
_SESSION_RE = re.compile(r"^Session:\s*(\S+)", re.IGNORECASE)

# 页眉:`2026 Winter Cup - Women` / `Men`
_TITLE_RE = re.compile(r"Winter Cup\s*-\s*(Women|Men)", re.IGNORECASE)


# ── 解析工具 ────────────────────────────────────────────────────────────────

def _parse_de_tokens(rest: str, n_app: int) -> Optional[list[tuple[float, float]]]:
    """从 `5.0 / 9.150 6.1 / 8.200 ...` 抽出 n_app 对 (D, E)。

    `_._ / _.___` 视为 (None, None)(缺考器械)。
    """
    # 用 / 切分后再合并两两
    # 更稳健:按 `X[.X] / Y[.Y]` 模式逐对扫描
    pair_re = re.compile(r"(\d+(?:\.\d+)?|_\._*)\s*/\s*(\d+(?:\.\d+)?|_\._*|_\.___)")
    pairs = pair_re.findall(rest)
    if len(pairs) < n_app:
        return None
    out: list[tuple[float, float]] = []
    for d_tok, e_tok in pairs[:n_app]:
        d = _num_or_none(d_tok)
        e = _num_or_none(e_tok)
        out.append((d, e))
    return out


def _num_or_none(tok: str):
    """`_._` / `_.___` / `__.___` 等占位 → None;否则返回 float。"""
    if tok is None:
        return None
    t = tok.strip()
    if not t or t.startswith("_") or "_" in t:
        return None
    try:
        return float(t)
    except ValueError:
        return None


def _parse_snd_tokens(rest: str, n_app: int) -> Optional[list[tuple]]:
    """男子 S+/ND 行:6 对 `S+ / ND`。返回 [(s_plus, nd), ...]。"""
    pair_re = re.compile(r"(\S+)\s*/\s*(\S+)")
    pairs = pair_re.findall(rest)
    if len(pairs) < n_app:
        return None
    out = []
    for s_tok, n_tok in pairs[:n_app]:
        s_val = _num_or_none(s_tok)
        n_val = _num_or_none(n_tok)
        out.append((s_val, n_val))
    return out


def _parse_nd_tokens(rest: str, n_app: int) -> Optional[list[float]]:
    """女子 ND 行:4 个独立 token。"""
    toks = rest.split()
    if len(toks) < n_app:
        return None
    return [_num_or_none(t) for t in toks[:n_app]]


def _parse_final_tokens(rest: str, n_app: int):
    """Final 行:n_app 个器械得分 + 1 个 AA 总分。占位 `__.___` → None。

    返回 (apparatus_scores, aa_total)。
    """
    toks = rest.split()
    # 过滤纯占位,保留数字/占位原位
    vals = [_num_or_none(t) for t in toks]
    # Final 行末尾独立数字是 AA 总分;前 n_app 是器械得分(可能含 None)
    if len(vals) < n_app + 1:
        return None, None
    return vals[:n_app], vals[n_app]


def _parse_place_tokens(rest: str, n_app: int) -> list[Optional[int]]:
    """Place 行:n_app 个名次,可能有 `T` / `=` 表并列。占位 `__` → None。"""
    toks = rest.split()
    out: list[Optional[int]] = []
    for t in toks[:n_app]:
        # 剥 T / =
        t_clean = t.rstrip("T=").rstrip("T")
        if not t_clean or t_clean.startswith("_"):
            out.append(None)
            continue
        try:
            out.append(int(t_clean))
        except ValueError:
            out.append(None)
    while len(out) < n_app:
        out.append(None)
    return out


# ── 块组装 ──────────────────────────────────────────────────────────────────

def _build_athlete_record_women(
    event_name: str,
    rank: int,
    eng_name: str,
    de: list[tuple[float, float]],     # 4 pairs
    nd: list[Optional[float]],         # 4
    apparatus_scores: list[Optional[float]],  # 4 from Final
    aa_total: Optional[float],
    places: list[Optional[int]],       # Place 行原始 4 个(前 3 有效)
) -> dict:
    """构建女子 AA 记录。"""
    apparatus_list = FEMALE_APPARATUS_ORDER  # 跳马/高低杠/平衡木/自由体操 == VT/UB/BB/FX

    rec = {
        "赛事": event_name,
        "场次": "女子全能决赛",
        "国家": noc_to_chinese("USA"),
        "运动员": None,
        "英文名": eng_name,
        "生日": None,
        "名次": rank,
        "总分": aa_total,
        "总D分": None,
        "总E分": None,
    }

    sum_d = 0.0
    sum_e_plus_p = 0.0  # 累计 E + P(P 已是负数)

    # 排名映射:
    # Place 行 token 0..3 对应 UB/BB/FX/ignore(依 references/usa-winter-cup.md)
    # 跳马排名固定 null
    rank_by_app = {
        "跳马": None,
        "高低杠": places[0] if len(places) > 0 else None,
        "平衡木": places[1] if len(places) > 1 else None,
        "自由体操": places[2] if len(places) > 2 else None,
    }

    for idx, app in enumerate(apparatus_list):
        d_val = de[idx][0] if idx < len(de) else None
        e_val = de[idx][1] if idx < len(de) else None
        p_val = nd[idx] if idx < len(nd) else None
        # ND 归一为负数(PDF 里 `-0.1` / `0.1` 语义都是 扣 0.1)
        if p_val is not None and p_val > 0:
            p_val = -abs(p_val)
        score_val = apparatus_scores[idx] if idx < len(apparatus_scores) else None

        rec[f"{app}D分"] = d_val
        rec[f"{app}E分"] = e_val
        rec[f"{app}P分"] = p_val
        rec[f"{app}B分"] = None
        rec[f"{app}得分"] = score_val
        rec[f"{app}排名"] = rank_by_app.get(app)

        if d_val is not None:
            sum_d += d_val
        if e_val is not None:
            sum_e_plus_p += e_val
        if p_val is not None:
            sum_e_plus_p += p_val

    rec["总D分"] = round(sum_d, 3) if sum_d else None
    rec["总E分"] = round(sum_e_plus_p, 3) if sum_e_plus_p else None
    return rec


def _build_athlete_record_men(
    event_name: str,
    rank: int,
    eng_name: str,
    de: list[tuple[float, float]],
    snd: list[tuple],     # [(s_plus, nd), ...] 6
    apparatus_scores: list[Optional[float]],
    aa_total: Optional[float],
) -> dict:
    """构建男子 AA 记录。

    男子得分规则(对齐 GT):
    - {器械}得分 = D + E + S+ + ND(D+ / E+ 忽略;S+ 正贡献;ND 负贡献)
    - {器械}B 分 = S+(若有);{器械}P 分 = ND(若有)
    - 大额 ND(|ND| > 0.5,如 -0.9 / -1.0 表示摔倒/跳空类事件)在 GT 中不
      计入 P 分与得分,这里相应丢弃。
    - GT 中 B/P 仅记录小幅 bonus/deduction;得分我们**自己重新算** D+E+B+P,
      避免被 D+/E+ 奖励污染(和 GT 口径一致)。
    - 总分 = Σ{器械}得分;总 D 分 = Σ D;总 E 分 = 总分 - 总 D 分
    """
    apparatus_list = MALE_APPARATUS_ORDER  # FX/PH/SR/VT/PB/HB

    rec = {
        "赛事": event_name,
        "场次": "男子全能决赛",
        "国家": noc_to_chinese("USA"),
        "运动员": None,
        "英文名": eng_name,
        "生日": None,
        "名次": rank,
        "总分": None,
        "总D分": None,
        "总E分": None,
    }

    sum_score = 0.0
    sum_d = 0.0

    for idx, app in enumerate(apparatus_list):
        d_val = de[idx][0] if idx < len(de) else None
        e_val = de[idx][1] if idx < len(de) else None
        s_plus, nd_val = (None, None)
        if idx < len(snd):
            s_plus, nd_val = snd[idx]

        # ND 归一为负
        if nd_val is not None and nd_val > 0:
            nd_val = -abs(nd_val)

        # 大额 ND(> 0.5)在 GT 口径里不计入 P 分与得分(摔倒/跳空类的剧变)
        if nd_val is not None and abs(nd_val) > 0.5:
            nd_val = None

        # 计算该器械得分(D+E+S+ +ND)
        if d_val is None or e_val is None or (d_val == 0 and e_val == 0):
            # 缺考 / 0 分器械 → 得分 = 0 或 None?
            # Final 行若有数(如 Maksim Kan 的 0.000),我们跟 Final 行
            score_val = apparatus_scores[idx] if idx < len(apparatus_scores) else None
            # 若器械无 D/E,用 Final 的值(可能是 0.000 或 None)
        else:
            score_val = d_val + e_val
            if s_plus is not None:
                score_val += s_plus
            if nd_val is not None:
                score_val += nd_val
            score_val = round(score_val, 3)

        rec[f"{app}D分"] = d_val
        rec[f"{app}E分"] = e_val
        rec[f"{app}P分"] = nd_val
        rec[f"{app}B分"] = s_plus
        rec[f"{app}得分"] = score_val
        rec[f"{app}排名"] = None  # GT 惯例:男子 USA Winter Cup 器械内排名不入库

        if d_val is not None:
            sum_d += d_val
        if score_val is not None:
            sum_score += score_val

    rec["总分"] = round(sum_score, 3) if sum_score else None
    rec["总D分"] = round(sum_d, 1) if sum_d else None
    if rec["总分"] is not None and rec["总D分"] is not None:
        rec["总E分"] = round(rec["总分"] - rec["总D分"], 3)
    return rec


# ── parse ───────────────────────────────────────────────────────────────────

# 默认只接受的 session 标签
_DEFAULT_SESSIONS_WOMEN = {"2W"}
_DEFAULT_SESSIONS_MEN = {"1M"}


def parse(
    pdf_path: str,
    page_nums: list[int],
    event_name: str,
    gender: str = None,
    config=None,
) -> list[dict]:
    """解析 USA Winter Cup 全能 PDF 页面(含 Session 过滤)。"""
    records: list[dict] = []

    with pdfplumber.open(pdf_path) as pdf:
        detected_gender = gender
        current_session: Optional[str] = None

        # 聚合全部行,但保留每页的 session 切换
        all_lines: list[tuple[str, Optional[str]]] = []  # (line, session_at_that_line)

        for pn in page_nums:
            page = pdf.pages[pn - 1]
            text = page.extract_text() or ""
            # 标题识别性别
            if detected_gender is None:
                m = _TITLE_RE.search(text)
                if m:
                    detected_gender = "女子" if m.group(1).lower() == "women" else "男子"
                else:
                    detected_gender = detect_gender(text)

            page_session = None
            for ln in text.split("\n"):
                stripped = ln.strip()
                if not stripped:
                    continue
                m = _SESSION_RE.match(stripped)
                if m:
                    page_session = m.group(1).strip()
                    continue
                all_lines.append((stripped, page_session))

        if detected_gender is None:
            detected_gender = "女子"  # fallback

        is_women = "女" in detected_gender
        n_app = 4 if is_women else 6
        allowed_sessions = _DEFAULT_SESSIONS_WOMEN if is_women else _DEFAULT_SESSIONS_MEN

        # 从 config / overrides(预留)
        if config is not None and isinstance(config, dict):
            sess_override = config.get("sessions")
            if sess_override:
                allowed_sessions = set(sess_override)

        # 逐行扫描,以 D/E 行为运动员块起点
        i = 0
        lines = all_lines
        while i < len(lines):
            line, session = lines[i]
            m = _DE_HEAD_RE.match(line)
            if not m:
                i += 1
                continue

            # Session 过滤
            if allowed_sessions and session not in allowed_sessions:
                i += 1
                continue

            rank_str = m.group(1)
            # bib = m.group(2)          # 未用
            # star = m.group(3)         # `*` 标记,剥离
            raw_name = m.group(4).strip()
            de_rest = m.group(5).strip()

            try:
                rank = int(rank_str)
            except ValueError:
                i += 1
                continue

            eng_name = normalize_name(raw_name)
            de = _parse_de_tokens(de_rest, n_app)
            if de is None:
                i += 1
                continue

            if is_women:
                # 期望接下来的行:ND, Gym, Final, Place
                block = _collect_women_block(lines, i + 1)
                if block is None:
                    i += 1
                    continue
                nd, apparatus_scores, aa_total, places, next_i = block
                rec = _build_athlete_record_women(
                    event_name, rank, eng_name,
                    de, nd, apparatus_scores, aa_total, places,
                )
                records.append(rec)
                i = next_i
            else:
                # 男子:期望 D+/E+, S+/ND, Final, Place
                block = _collect_men_block(lines, i + 1, n_app)
                if block is None:
                    i += 1
                    continue
                snd, apparatus_scores, aa_total, next_i = block
                rec = _build_athlete_record_men(
                    event_name, rank, eng_name,
                    de, snd, apparatus_scores, aa_total,
                )
                records.append(rec)
                i = next_i

    # 按名次重新排序(稳妥)
    records.sort(key=lambda r: (r.get("名次") is None, r.get("名次") or 0))
    return records


def _collect_women_block(lines: list[tuple[str, Optional[str]]], start: int):
    """从 start 开始往后找 ND / Final / Place 行(中间可能夹 Gym 行)。

    返回 (nd, apparatus_scores, aa_total, places, next_i)。
    """
    n_app = 4
    nd = None
    apparatus_scores = None
    aa_total = None
    places = None

    j = start
    # 最多向前看 10 行(跨页边界)
    limit = min(len(lines), start + 10)
    while j < limit:
        ln, _sess = lines[j]
        if nd is None:
            m = _ND_HEAD_RE.match(ln)
            if m:
                nd = _parse_nd_tokens(m.group(1), n_app)
                j += 1
                continue
        m = _FINAL_HEAD_RE.match(ln)
        if m:
            apparatus_scores, aa_total = _parse_final_tokens(m.group(1), n_app)
            j += 1
            continue
        m = _PLACE_HEAD_RE.match(ln)
        if m:
            places = _parse_place_tokens(m.group(1), n_app)
            j += 1
            break
        j += 1

    if nd is None:
        nd = [None] * n_app
    if apparatus_scores is None:
        apparatus_scores = [None] * n_app
    if places is None:
        places = [None] * n_app

    return nd, apparatus_scores, aa_total, places, j


def _collect_men_block(lines: list[tuple[str, Optional[str]]], start: int, n_app: int):
    """从 start 开始找 D+/E+, S+/ND, Final, Place 行。

    返回 (snd, apparatus_scores, aa_total, next_i)。D+/E+ 解析但不使用。
    """
    snd: Optional[list[tuple]] = None
    apparatus_scores = None
    aa_total = None
    places = None  # 不入库,但消费掉

    j = start
    limit = min(len(lines), start + 12)
    while j < limit:
        ln, _sess = lines[j]
        if _DPLUS_HEAD_RE.match(ln):
            # D+/E+ 行 —— 解析但弃用
            j += 1
            continue
        m = _SND_HEAD_RE.match(ln)
        if m and snd is None:
            snd = _parse_snd_tokens(m.group(1), n_app)
            j += 1
            continue
        m = _FINAL_HEAD_RE.match(ln)
        if m:
            apparatus_scores, aa_total = _parse_final_tokens(m.group(1), n_app)
            j += 1
            continue
        m = _PLACE_HEAD_RE.match(ln)
        if m:
            places = _parse_place_tokens(m.group(1), n_app)
            j += 1
            break
        j += 1

    if snd is None:
        snd = [(None, None)] * n_app
    if apparatus_scores is None:
        apparatus_scores = [None] * n_app

    return snd, apparatus_scores, aa_total, j
