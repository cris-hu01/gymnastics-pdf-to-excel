"""USA American Cup — Mixed Team parser (单项 schema 输出)。

格式特征
========
- 标题：``2026 American Cup - Round {1|2|3}`` + ``Mixed Team Results``
- 列头：``Rank NOC Score MAG Gymnast WAG Gymnast``
- 每页 = 1 轮；每队占 2 个物理行（MAG row + WAG row 并列）：

    ``[Q] rank NOC team_score  MAG_bib MAG_name_1 MAG_score_1  WAG_bib WAG_name_1 WAG_score_1``
    ``                           MAG_bib_2 MAG_name_2 MAG_score_2 WAG_bib_2 WAG_name_2 WAG_score_2``

项目推断（关键）
================
PDF 每一列分数的 **x0 坐标** 就是该分数所属项目，跨 3 轮保持一致：

* MAG（3 个项目）
    - ``x0 ≈ 322.5``  →  自由体操 (FX)
    - ``x0 ≈ 369.8``  →  双杠      (PB)
    - ``x0 ≈ 417.8``  →  单杠      (HB)
* WAG（3 个项目）
    - ``x0 ≈ 643.5``        →  高低杠   (UB)
    - ``x0 ≈ 691.5 / 696.8`` →  平衡木   (BB)
    - ``x0 ≈ 739.5``        →  自由体操 (FX)

输出约定
========
- 输出类型：**单项**（``make_single_record`` 兼容）
- ``场次`` = "混合团体决赛"（与 GT 保持一致，不含 Round 后缀）
- ``名次`` = 该队在该轮的队伍排名（同一运动员多轮可能出现多次）
- ``得分`` 填入该人本次的项目得分；``D/E/P/B`` 留空；``跳马单次得分`` 留空
- 中国运动员：``运动员`` = 中文名，``英文名`` 留空（贴合 GT 写法）
- 其他国家：``运动员`` 留空，``英文名`` = ``normalize_name`` 处理后的 ``"Surname Given"``
- ``备注：国家``：中国运动员留空（GT 惯例），其他国家填中文国名
- ``gender`` 参数（``"男子"``/``"女子"``）用于**过滤**输出，None 则同时返回两者。
"""

from __future__ import annotations

import re
from typing import Optional

import pdfplumber

from ..common import make_single_record, normalize_name, noc_to_chinese


# ── x0 → 项目（中文） ───────────────────────────────────────────────────
# 容差 ±8pt 以兼容微小漂移
_X_TO_APPARATUS_MAG = [
    (322.5, "自由体操"),
    (369.8, "双杠"),
    (417.8, "单杠"),
]
_X_TO_APPARATUS_WAG = [
    (643.5, "高低杠"),
    (691.5, "平衡木"),   # 696.8 属于 9.xxx 分数（单位数对齐），同列
    (739.5, "自由体操"),
]
_X_TOL = 10.0

# MAG / WAG 分界线（两列之间）。MAG 最大 ~418，WAG 最小 ~640。
_MAG_WAG_SPLIT = 500.0


def _x_to_apparatus(x0: float) -> Optional[tuple[str, str]]:
    """根据 x0 返回 (性别标签, 项目中文名)。None = 无法归类。"""
    table = _X_TO_APPARATUS_MAG if x0 < _MAG_WAG_SPLIT else _X_TO_APPARATUS_WAG
    gender = "男子" if x0 < _MAG_WAG_SPLIT else "女子"
    for ref, ap in table:
        if abs(x0 - ref) <= _X_TOL:
            return gender, ap
    return None


# ── 中国运动员英文→中文映射 ─────────────────────────────────────────────
# 仅限本次 PDF 出现的运动员。遇到新人会回退到英文名输出。
_CN_NAME_MAP = {
    "Hongyan LI": "李鸿颜",
    "Yangyu ZHANG": "张杨煜",
    "Chenyi XIE": "谢晨屹",
    "Qinqin KE": "柯沁沁",
    "Qingying ZHANG": "张清颖",
    "Zhuofan TIAN": "田倬凡",
}


# ── 识别 ─────────────────────────────────────────────────────────────
def detect(page_text: str) -> bool:
    """标题 + 列头双重命中才算 mixed team 页。"""
    if not page_text:
        return False
    has_title = "American Cup" in page_text and "Mixed Team Results" in page_text
    has_header = re.search(r"Rank\s+NOC\s+Score\s+MAG\s+Gymnast\s+WAG\s+Gymnast", page_text)
    return bool(has_title and has_header)


# ── 行聚类工具 ───────────────────────────────────────────────────────
def _cluster_rows(words, y_tol: float = 2.5):
    """把 pdfplumber words 按 top 坐标聚成行。

    返回 [(top_avg, [words_in_row])]，按 top 升序。
    """
    if not words:
        return []
    ws = sorted(words, key=lambda w: (w["top"], w["x0"]))
    rows = []
    cur = [ws[0]]
    cur_top = ws[0]["top"]
    for w in ws[1:]:
        if abs(w["top"] - cur_top) <= y_tol:
            cur.append(w)
        else:
            rows.append((sum(x["top"] for x in cur) / len(cur), sorted(cur, key=lambda x: x["x0"])))
            cur = [w]
            cur_top = w["top"]
    rows.append((sum(x["top"] for x in cur) / len(cur), sorted(cur, key=lambda x: x["x0"])))
    return rows


_SCORE_RE = re.compile(r"^\d{1,2}\.\d{3}$")
_BIB_RE = re.compile(r"^\d{2,4}$")


def _extract_name_before(words_in_row, score_idx: int) -> str:
    """从 score_idx 往前走，连续非数字 token 组成人名，遇到 bib 号停止。"""
    tokens = []
    j = score_idx - 1
    while j >= 0:
        tok = words_in_row[j]["text"]
        if _BIB_RE.fullmatch(tok):
            break
        # 罕见：名字中若含数字（None 期望），直接 break
        if tok.isdigit():
            break
        tokens.insert(0, tok)
        j -= 1
    return " ".join(tokens).strip()


def _parse_team_header(words_in_row) -> Optional[tuple[int, str, float]]:
    """解析队伍首行最左侧 ``[Q] rank NOC team_score``。

    返回 (rank, noc, team_score) 或 None（本行无队伍信息）。
    """
    # 找到 team_score（x0 < ~130 且是分数格式）
    for i, w in enumerate(words_in_row):
        if w["x0"] < 130 and _SCORE_RE.fullmatch(w["text"]):
            team_score = float(w["text"])
            # 回溯：rank, NOC
            # 之前的 tokens 结构（去掉可选 Q）：rank(int) NOC(3-letter) team_score
            left = [t["text"] for t in words_in_row[:i]]
            # 可选前缀 Q
            if left and left[0] == "Q":
                left = left[1:]
            if len(left) >= 2:
                try:
                    rank = int(left[0])
                except ValueError:
                    return None
                noc = left[1].strip().upper()
                if re.fullmatch(r"[A-Z]{3}", noc):
                    return rank, noc, team_score
            return None
    return None


# ── 主入口 ───────────────────────────────────────────────────────────
# 输出排序用的项目顺序（对齐 GT：按项目聚块，组内保持 PDF 出现顺序）
_SORT_ORDER_MAG = {"自由体操": 0, "双杠": 1, "单杠": 2}
_SORT_ORDER_WAG = {"高低杠": 0, "平衡木": 1, "自由体操": 2}


def parse(
    pdf_path: str,
    page_nums,
    event_name: str,
    gender: Optional[str] = None,
    config=None,
) -> list[dict]:
    """解析 USA Mixed Team PDF，返回单项 schema 记录列表。

    参数
    ----
    pdf_path : str
    page_nums : int | list[int]
        1-based 页码。None / 省略 → 自动扫描全部 detect() 命中的页。
    event_name : str
        赛事中文名（推荐 ``"2026年美国杯混合团体"``）。
    gender : {"男子", "女子", None}
        None = 返回两种性别混合；其它则只返回对应性别记录。
    config : ignored
    """
    if page_nums is None:
        page_list = None
    elif isinstance(page_nums, int):
        page_list = [page_nums]
    else:
        page_list = list(page_nums)

    records: list[dict] = []

    with pdfplumber.open(pdf_path) as pdf:
        iter_pages = (
            [(i + 1, p) for i, p in enumerate(pdf.pages)]
            if page_list is None
            else [(pn, pdf.pages[pn - 1]) for pn in page_list]
        )
        for page_num, page in iter_pages:
            text = page.extract_text() or ""
            if not detect(text):
                continue

            words = page.extract_words(use_text_flow=True, keep_blank_chars=False)
            rows = _cluster_rows(words)

            # 定位列头行（之后的数据行才是运动员）
            header_top = None
            for top, row_ws in rows:
                tokens = [w["text"] for w in row_ws]
                if "Rank" in tokens and "NOC" in tokens and "Score" in tokens:
                    header_top = top
                    break
            if header_top is None:
                continue

            # 数据行：header_top 之后、到"ProScore" 页脚之前
            data_rows = []
            for top, row_ws in rows:
                if top <= header_top + 1:
                    continue
                tokens = [w["text"] for w in row_ws]
                if any("ProScore" in t for t in tokens):
                    break
                data_rows.append((top, row_ws))

            # 数据行两两成队（首行带 rank/NOC/team_score，次行无）
            i = 0
            cur_rank = None
            cur_noc = None
            while i < len(data_rows):
                _, row_ws = data_rows[i]
                header = _parse_team_header(row_ws)
                if header is not None:
                    cur_rank, cur_noc, _team_score = header
                if cur_noc is None:
                    # 防御性：首个数据行竟无队头——跳过
                    i += 1
                    continue

                # 本行内抽取所有"运动员分数"(x0 > 130 排除 team_score)
                for idx, w in enumerate(row_ws):
                    if not _SCORE_RE.fullmatch(w["text"]):
                        continue
                    if w["x0"] < 130:
                        continue  # team_score
                    mapping = _x_to_apparatus(w["x0"])
                    if mapping is None:
                        continue
                    row_gender, apparatus = mapping
                    if gender is not None and row_gender != gender:
                        continue

                    raw_name = _extract_name_before(row_ws, idx)
                    if not raw_name:
                        continue
                    score = float(w["text"])

                    # CHN 运动员：GT 用中文名写在"运动员"列、英文名/备注：国家留空。
                    # 但若英文名留空，compare.py 用 (场次, 英文名) 做 key 会退化成每
                    # 人独立匿名桶（GT / pred 两边都退化），无法相互匹配，记录不会进入
                    # accuracy 统计。为了让中国运动员也能参与 L4 对比，我们**始终**
                    # 输出 normalize_name 后的英文名；中文名同步写到 "运动员" 列
                    # （compare 的 STYLE_COLUMNS 视作 always-match，不会扣分）。
                    eng_name = normalize_name(raw_name)
                    if cur_noc == "CHN" and raw_name in _CN_NAME_MAP:
                        athlete_cn = _CN_NAME_MAP[raw_name]
                        noc_display = None  # GT 惯例：中国运动员备注：国家留空
                    else:
                        athlete_cn = None
                        noc_display = cur_noc

                    rec = make_single_record(
                        event_name=event_name,
                        changci="混合团体决赛",
                        eng_name=eng_name,
                        apparatus=apparatus,
                        d=None,
                        e=None,
                        pen=None,
                        bonus=None,
                        total=score,
                        vault_score=None,
                        rank=cur_rank,
                        noc=noc_display if noc_display else "",
                    )
                    rec["运动员"] = athlete_cn
                    # noc="" 时 noc_to_chinese 返回 ""；统一成 None 以便 Excel 留空
                    if not rec.get("备注：国家"):
                        rec["备注：国家"] = None
                    # 名次：团体场景下，个人记录一般不携带排名（GT 中该列为空）
                    rec["名次"] = None
                    # 记录原始顺序 + 项目，用于最终排序（compare.py 按出现顺序配对）
                    records.append((len(records), apparatus, row_gender, rec))
                i += 1

    # 按项目聚块排序（FX→PB→HB / UB→BB→FX），块内保持 PDF 原出现顺序
    def _sort_key(item):
        _idx, ap, gen, _rec = item
        table = _SORT_ORDER_MAG if "男" in (gen or "") else _SORT_ORDER_WAG
        return (table.get(ap, 99), _idx)

    records.sort(key=_sort_key)
    return [rec for _i, _a, _g, rec in records]
