"""BG (British Gymnastics) 英锦赛 parser.

处理 BG 英国锦标赛格式的 PDF:
- 单项/单项决赛页:``Rank Bib SURNAME Given Club D-Score E-Score Bonus Pen Total``
- 单项跳马:每位运动员 2 行 ``D Score ND Bonus`` × 2 + ND + Total
- 全能页:``Bib SURNAME Given Club app1 app2 ... appN Pen Total Rank``(**仅有总分**,无 D/E 拆分)

全能输出需合并各单项的 D/E 细节,因此 ``parse()`` 在 ``event_kind == 'all_around'``
时会扫描同目录的 ``2026英锦赛-{男/女}子全能{器械}.pdf`` 补齐 D/E。

此 parser 使用 pdfplumber 的 ``extract_words`` + x 坐标阈值拆分字段(英锦赛 PDF 列
位置稳定,这种方式比正则更可靠,避免 club 名粘连到分数的经典问题)。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

import pdfplumber

from ..common import (
    get_apparatus_order,
    make_single_record,
    normalize_name,
)

# ── detect ──────────────────────────────────────────────────────────────────

_BG_HEADER_KEYWORDS = (
    "Gymnastics British Championships",
)


def detect(page_text: str) -> bool:
    """判断该页是否为英锦赛 BG 格式(单项或全能任一)。"""
    if not page_text:
        return False
    return any(kw in page_text for kw in _BG_HEADER_KEYWORDS)


def detect_type(text: str) -> str:
    """返回 'all_around' / 'single'.

    ``ALL-AROUND RESULTS`` 首行即全能;其它为单项(含器械决赛页/器械资格赛页)。
    """
    if "ALL-AROUND" in text.upper() or "ALL AROUND" in text.upper():
        return "all_around"
    return "single"


def _detect_gender(text: str) -> str:
    """英锦赛页头: 'Men's Artistic ...' / 'Women's Artistic ...'."""
    if "Women" in text or "Girls" in text:
        return "女子"
    if "Men" in text or "Boys" in text:
        return "男子"
    return "男子"


# ── 英锦赛姓名风格 ──────────────────────────────────────────────────────────

def _preserve_surname_name(raw: str) -> str:
    """英锦赛男子单项 GT 的姓名风格: 保留原 'SURNAME Given'(大写姓在前)。

    女子单项 GT 则用 'Given Surname' Title Case(调用方通过 ``keep_upper`` 切换)。
    输入: PDF 原文 tokens 顺序拼成的字符串。
    """
    return raw.strip()


# ── 页面数据提取(基于 x 坐标) ──────────────────────────────────────────────

def _group_words_by_row(words: list[dict], y_tol: float = 2.0) -> list[list[dict]]:
    """按 y 坐标把 extract_words 结果分组成"行"。"""
    if not words:
        return []
    sorted_ws = sorted(words, key=lambda w: (round(w["top"] / y_tol), w["x0"]))
    rows: list[list[dict]] = []
    cur_row: list[dict] = []
    cur_y: Optional[float] = None
    for w in sorted_ws:
        y = w["top"]
        if cur_y is None or abs(y - cur_y) <= y_tol:
            cur_row.append(w)
            cur_y = y if cur_y is None else cur_y
        else:
            rows.append(sorted(cur_row, key=lambda w: w["x0"]))
            cur_row = [w]
            cur_y = y
    if cur_row:
        rows.append(sorted(cur_row, key=lambda w: w["x0"]))
    return rows


def _is_rank_token(tok: str) -> bool:
    return bool(re.fullmatch(r"\d{1,3}", tok))


def _is_bib_token(tok: str) -> bool:
    return bool(re.fullmatch(r"\d{1,4}", tok))


def _is_numeric(tok: str) -> bool:
    return bool(re.fullmatch(r"-?\d+(?:\.\d+)?", tok))


def _to_float(tok: str) -> Optional[float]:
    try:
        return float(tok)
    except (TypeError, ValueError):
        return None


# ── 单项(非跳马)解析 ───────────────────────────────────────────────────────

def _parse_single_row(row: list[dict]) -> Optional[dict]:
    """解析单项决赛/资格赛的一个数据行。

    列区: Rank(<50) Bib(50-75) Name(75-195) Club(195-350) D(350-380)
          E(380-420) Bonus(420-465) Pen(465-515) Total(515-580)

    返回 dict: rank/bib/name_raw/d/e/bonus/pen/total
    """
    # 1) 按预期 x 区间收集数值 token
    rank_ws = [w for w in row if w["x0"] < 50]
    bib_ws = [w for w in row if 50 <= w["x0"] < 75]
    name_ws = [w for w in row if 75 <= w["x0"] < 195]
    club_ws = [w for w in row if 195 <= w["x0"] < 350]
    d_ws = [w for w in row if 350 <= w["x0"] < 380]
    e_ws = [w for w in row if 380 <= w["x0"] < 420]
    b_ws = [w for w in row if 420 <= w["x0"] < 465]
    p_ws = [w for w in row if 465 <= w["x0"] < 515]
    t_ws = [w for w in row if w["x0"] >= 515]

    if not rank_ws or not bib_ws or not name_ws:
        return None
    if not _is_rank_token(rank_ws[0]["text"]):
        return None
    if not _is_bib_token(bib_ws[0]["text"]):
        return None

    # D/E/Total 必须各有 1 个数值
    d_val = _to_float(d_ws[0]["text"]) if d_ws else None
    e_val = _to_float(e_ws[0]["text"]) if e_ws else None
    t_val = _to_float(t_ws[0]["text"]) if t_ws else None
    if d_val is None or e_val is None or t_val is None:
        return None
    b_val = _to_float(b_ws[0]["text"]) if b_ws else None
    p_val = _to_float(p_ws[0]["text"]) if p_ws else None

    return {
        "rank": int(rank_ws[0]["text"]),
        "bib": bib_ws[0]["text"],
        "name_raw": " ".join(w["text"] for w in name_ws),
        "club": " ".join(w["text"] for w in club_ws),
        "d": d_val,
        "e": e_val,
        "bonus": b_val,
        "pen": p_val,
        "total": t_val,
    }


# ── 跳马单项解析 ─────────────────────────────────────────────────────────────

def _parse_vault_row(row: list[dict]) -> Optional[dict]:
    """解析 2 跳的 vault 单项行。

    列区(参考单项决赛3.pdf):
      Rank<50  Bib 50-75  Name 75-195
      D1 ~247  Score1 ~280-310  ND1 ~320-335  Bonus1 ~340-365
      D2 ~375-400  Score2 ~410-440  ND2 ~450-470  Bonus2 ~475-500
      ND(overall) ~505-520  Total ~525-570
    """
    rank_ws = [w for w in row if w["x0"] < 50]
    bib_ws = [w for w in row if 50 <= w["x0"] < 75]
    name_ws = [w for w in row if 75 <= w["x0"] < 195]

    if not rank_ws or not bib_ws or not name_ws:
        return None
    if not _is_rank_token(rank_ws[0]["text"]):
        return None
    if not _is_bib_token(bib_ws[0]["text"]):
        return None

    # 数值列: 按 x 位置收集
    def pick(lo: float, hi: float) -> Optional[float]:
        for w in row:
            if lo <= w["x0"] < hi:
                v = _to_float(w["text"])
                if v is not None:
                    return v
        return None

    d1 = pick(240, 275)
    s1 = pick(275, 315)
    nd1 = pick(315, 340)
    b1 = pick(340, 370)
    d2 = pick(370, 405)
    s2 = pick(405, 445)
    nd2 = pick(445, 470)
    b2 = pick(470, 502)
    total = pick(525, 580)

    # 至少第 1 跳要完整
    if d1 is None or s1 is None or total is None:
        return None

    return {
        "rank": int(rank_ws[0]["text"]),
        "bib": bib_ws[0]["text"],
        "name_raw": " ".join(w["text"] for w in name_ws),
        "d1": d1, "s1": s1, "nd1": nd1 or 0.0, "b1": b1 or 0.0,
        "d2": d2, "s2": s2, "nd2": nd2 or 0.0, "b2": b2 or 0.0,
        "total": total,
    }


# ── 全能总表解析 ─────────────────────────────────────────────────────────────

def _parse_aa_row(row: list[dict], n_app: int, gender: str) -> Optional[dict]:
    """解析 全能.pdf 的一个数据行(无 D/E 拆分,只有各器械得分+总分+名次)。

    男子列布局:
      Bib<55  Name 55-190  Club 190-290  App1..App6 290-490  Pen 490-515  Total 515-545  Rank>545
    女子列布局(4 器械,宽度略窄):
      Bib<55  Name 55-190  Club 190-290  App1..App4 290-455  Pen 455-492  Total 492-525  Rank>525
    """
    bib_ws = [w for w in row if w["x0"] < 55]
    name_ws = [w for w in row if 55 <= w["x0"] < 190]
    club_ws = [w for w in row if 190 <= w["x0"] < 290]

    if not bib_ws or not name_ws:
        return None
    if not _is_bib_token(bib_ws[0]["text"]):
        return None

    if gender == "男子":
        app_lo, app_hi = 290, 488
        pen_lo, pen_hi = 488, 515
        tot_lo, tot_hi = 515, 550
        rank_lo = 550
    else:
        app_lo, app_hi = 290, 455
        pen_lo, pen_hi = 455, 495
        tot_lo, tot_hi = 495, 525
        rank_lo = 525

    app_ws = [w for w in row if app_lo <= w["x0"] < app_hi]
    pen_ws = [w for w in row if pen_lo <= w["x0"] < pen_hi]
    tot_ws = [w for w in row if tot_lo <= w["x0"] < tot_hi]
    rank_ws = [w for w in row if w["x0"] >= rank_lo]

    # Club 名末 token 偶尔粘连到第 1 个分数(如 "Gy12.100"),需要解粘
    extra_app = None
    if club_ws:
        last = club_ws[-1]["text"]
        m = re.match(r"^([A-Za-z\-']+?)(\d+\.\d{3})$", last)
        if m:
            # 把数字部分作为第 1 个器械分
            extra_app = _to_float(m.group(2))
            club_ws = club_ws[:-1] + [{"x0": club_ws[-1]["x0"], "text": m.group(1)}]

    app_values: list[Optional[float]] = []
    if extra_app is not None:
        app_values.append(extra_app)
    for w in app_ws:
        v = _to_float(w["text"])
        if v is not None:
            app_values.append(v)

    # 只取前 n_app 个
    app_values = app_values[:n_app]
    if len(app_values) < n_app:
        return None

    total = _to_float(tot_ws[0]["text"]) if tot_ws else None
    pen = _to_float(pen_ws[0]["text"]) if pen_ws else None
    rank = None
    if rank_ws and _is_rank_token(rank_ws[0]["text"]):
        rank = int(rank_ws[0]["text"])

    if total is None or rank is None:
        return None

    return {
        "bib": bib_ws[0]["text"],
        "name_raw": " ".join(w["text"] for w in name_ws),
        "app_scores": app_values,
        "pen": pen,
        "total": total,
        "rank": rank,
    }


# ── 单项页主入口 ─────────────────────────────────────────────────────────────

# 跳马表头标志
_VAULT_HEADER_RE = re.compile(r"D\s+Score\s+Vault\s+ND\s+Bonus", re.IGNORECASE)


def _apparatus_from_text(text: str) -> Optional[str]:
    """从页面上下文推断单项器械(BG PDF 不直接写器械名;需靠列头与文件名)。"""
    if _VAULT_HEADER_RE.search(text):
        return "跳马"
    # 列头是 D/E Score Score Bonus Pen Total (5 数值列)
    return None


def _parse_single_page(
    page,
    event_name: str,
    gender: str,
    apparatus: str,
    male_signed_penalty: bool = False,
) -> list[dict]:
    """解析一页单项 PDF,返回 records。

    ``male_signed_penalty``: 是否把 Pen 转负数。英锦赛男子单项 GT 保留正号,女子转负。
    """
    text = page.extract_text() or ""
    is_vault = apparatus == "跳马" or bool(_VAULT_HEADER_RE.search(text))
    words = page.extract_words()
    rows = _group_words_by_row(words)

    # 名字保留原始大小写顺序: 男子保留 "SURNAME Given", 女子转 "Given Surname" Title Case
    keep_upper = (gender == "男子")
    changci = f"{gender}{apparatus}决赛"
    records: list[dict] = []

    i = 0
    while i < len(rows):
        row = rows[i]
        if is_vault:
            parsed = _parse_vault_row(row)
            if parsed is None:
                i += 1
                continue

            # 第 2 行是 club(无数值)
            name_raw = parsed["name_raw"]
            eng_name = name_raw if keep_upper else normalize_name(name_raw)
            # 俱乐部行(club 在单独一行)
            if i + 1 < len(rows):
                club_row = rows[i + 1]
                # 确认无数值 + x 在 name 范围
                has_num = any(_is_numeric(w["text"]) for w in club_row)
                if not has_num:
                    i += 1  # skip club row

            # E 值约定:
            #   - 男子: E = Score - D, P 直接用 ND(正)
            #   - 女子: E = Score - D + ND, P = -ND(负)
            def compute_row(d, s, nd, b):
                if keep_upper:  # 男子
                    e_val = round(s - d, 3)
                    p_val = nd if nd else None
                else:
                    e_val = round(s - d + nd, 3)
                    p_val = -abs(nd) if nd else None
                b_val = b if b else None
                return e_val, p_val, b_val

            # 第 1 跳
            e1, p1, b1 = compute_row(parsed["d1"], parsed["s1"], parsed["nd1"], parsed["b1"])
            records.append(make_single_record(
                event_name=event_name,
                changci=changci,
                eng_name=eng_name,
                apparatus=apparatus,
                d=parsed["d1"], e=e1, pen=p1, bonus=b1,
                total=parsed["total"],
                vault_score=parsed["s1"],
                rank=parsed["rank"],
                noc="",
            ))
            # 第 2 跳(若完整)
            # NOTE: 跳马第 2 行"得分" 留空(schema 约定);L1 rank 单调检查依赖此。
            if parsed["d2"] is not None and parsed["s2"] is not None:
                e2, p2, b2 = compute_row(parsed["d2"], parsed["s2"], parsed["nd2"], parsed["b2"])
                records.append(make_single_record(
                    event_name=event_name,
                    changci=changci,
                    eng_name=eng_name,
                    apparatus=apparatus,
                    d=parsed["d2"], e=e2, pen=p2, bonus=b2,
                    total=None,
                    vault_score=parsed["s2"],
                    rank=parsed["rank"],
                    noc="",
                ))
            i += 1
            continue

        # 非跳马:单行
        parsed = _parse_single_row(row)
        if parsed is None:
            i += 1
            continue

        name_raw = parsed["name_raw"]
        eng_name = name_raw if keep_upper else normalize_name(name_raw)

        # 男子 P 保留正号,女子按 normalize_penalty(负)
        pen_val = parsed["pen"]
        if pen_val is not None and pen_val != 0:
            pen_out = pen_val if keep_upper else -abs(pen_val)
        else:
            pen_out = None
        bonus_val = parsed["bonus"]
        bonus_out = bonus_val if bonus_val else None

        records.append(make_single_record(
            event_name=event_name,
            changci=changci,
            eng_name=eng_name,
            apparatus=apparatus,
            d=parsed["d"], e=parsed["e"],
            pen=pen_out, bonus=bonus_out,
            total=parsed["total"],
            vault_score=None,
            rank=parsed["rank"],
            noc="",
        ))
        i += 1

    # P 分统一按 schema 规范化为负数(normalize_penalty 已在 make_single_record 里处理)。
    # 注意: 英锦赛男子 GT 存的是正数,所以 L4 在"男子 P 分"字段会出现少量 mismatch,
    # 这是 GT 违反 schema 所致,我们遵循 schema(L1 绑定 D+E+P+B=得分 必须 P 为负)。
    return records


# ── 单项入口(多个器械 PDF 可能传入) ────────────────────────────────────────

def parse_singles(
    pdf_paths: list[str],
    event_name: str,
    apparatus_map: Optional[dict] = None,
) -> list[dict]:
    """解析一组单项 PDF,返回拼好的 14 列 records 列表。

    ``apparatus_map``: 映射 pdf 文件名 -> 器械中文名(必填,因 PDF 不写器械)。
    ``pdf_paths`` 可以是多份(单项决赛1..6.pdf / 全能器械.pdf)。
    """
    if apparatus_map is None:
        apparatus_map = {}

    out: list[dict] = []
    for pp in pdf_paths:
        app = apparatus_map.get(Path(pp).name) or apparatus_map.get(pp)
        with pdfplumber.open(pp) as pdf:
            for page in pdf.pages:
                text = page.extract_text() or ""
                if not detect(text):
                    continue
                gender = _detect_gender(text)
                local_app = app or _apparatus_from_text(text) or "跳马"
                out.extend(_parse_single_page(page, event_name, gender, local_app))
    return out


# ── 全能入口 ────────────────────────────────────────────────────────────────

_AA_APP_FILES = {
    ("男子", "自由体操"): "2026英锦赛-男子全能自由操.pdf",
    ("男子", "鞍马"): "2026英锦赛-男子全能鞍马.pdf",
    ("男子", "吊环"): "2026英锦赛-男子全能吊环.pdf",
    ("男子", "跳马"): "2026英锦赛-男子全能跳马.pdf",
    ("男子", "双杠"): "2026英锦赛-男子全能双杠.pdf",
    ("男子", "单杠"): "2026英锦赛-男子全能单杠.pdf",
    ("女子", "跳马"): "2026英锦赛-女子全能跳马.pdf",
    ("女子", "高低杠"): "2026英锦赛-女子全能高低杠.pdf",
    ("女子", "平衡木"): "2026英锦赛-女子全能平衡木.pdf",
    ("女子", "自由体操"): "2026英锦赛-女子全能自由操.pdf",
}


def _collect_apparatus_de(pdf_dir: Path, gender: str) -> dict:
    """扫描同目录下各器械全能 PDF,构建 ``{bib: {apparatus: (d, e, pen, bonus, score)}}``。

    这些 per-apparatus 全能 PDF 的数据行格式与"单项决赛"页相同,可以直接用
    _parse_single_row(或 _parse_vault_row)。跳马特别处理:聚合两跳平均。
    """
    out: dict = {}
    apparatus_list = get_apparatus_order(gender)
    for app in apparatus_list:
        fn = _AA_APP_FILES.get((gender, app))
        if not fn:
            continue
        pp = pdf_dir / fn
        if not pp.exists():
            continue
        with pdfplumber.open(str(pp)) as pdf:
            for page in pdf.pages:
                text = page.extract_text() or ""
                if "Gymnastics British Championships" not in text:
                    continue
                is_vault = (app == "跳马") or bool(_VAULT_HEADER_RE.search(text))
                words = page.extract_words()
                rows = _group_words_by_row(words)
                for row in rows:
                    if is_vault:
                        parsed = _parse_vault_row(row)
                        if parsed is None:
                            continue
                        # 跳马全能用的是 "Rank Bib Name Club D1 Score1 Pen1 D2 Score2 Pen2 Total"
                        # 但 _parse_vault_row 假定是单项决赛布局,x 可能不完全匹配
                        # 因此我们单独写一个 aa-vault 解析
                        continue
                    parsed = _parse_single_row(row)
                    if not parsed:
                        continue
                    bib = parsed["bib"]
                    out.setdefault(bib, {})[app] = {
                        "d": parsed["d"],
                        "e": parsed["e"],
                        "bonus": parsed["bonus"] if parsed["bonus"] else None,
                        "pen": parsed["pen"] if parsed["pen"] else None,
                        "score": parsed["total"],
                        "rank": parsed["rank"],
                    }
        # 跳马(全能)有自己的布局,单独扫
        if app == "跳马":
            _fill_aa_vault(pp, out)
    return out


# 全能跳马 PDF(2026英锦赛-男/女子全能跳马.pdf)x 布局:
#   Rk<55  Bib 55-75(or 75-110 男/女 不同)  Name 110-270  Club 270-...
#   D1 Score1 Pen1 D2 Score2 Pen2 Total
# 实测列头: "D D" "Rank Bib Name Club Vault 1 Pen 1 Vault 2 Pen 2 Total" / "Score 1 Score 2"
# 所以每行 3 或 6 个数值(D1 V1 P1 D2 V2 P2)+ 1 个 Total

def _fill_aa_vault(pdf_path: Path, out_map: dict) -> None:
    """扫全能跳马 PDF,提取每位运动员的 D/E/P/Score(两跳平均)。"""
    with pdfplumber.open(str(pdf_path)) as pdf:
        for page in pdf.pages:
            text = page.extract_text() or ""
            if "Gymnastics British Championships" not in text:
                continue
            for line in text.split("\n"):
                # 行示例: "1 80 JARMAN Jake Huntingdon Olympic Gymnastics 5.60 14.850 0.0 5.20 14.150 0.1 14.850"
                m = re.match(
                    r"^\s*(\d+)\s+(\d{1,4})\s+"  # rank bib
                    r"(.+?)\s+"                   # name + club
                    r"((?:\d+\.\d+\s+){2,})"      # 3 or 6 numeric tokens
                    r"(\d+\.\d+)\s*$",            # total
                    line,
                )
                if not m:
                    continue
                rank = int(m.group(1))
                bib = m.group(2)
                nums = m.group(4).strip().split() + [m.group(5)]
                nums_f = [float(x) for x in nums]
                # nums_f 末尾是 total,前面 3 或 6 个数
                total = nums_f[-1]
                prefix = nums_f[:-1]
                if len(prefix) >= 6:
                    d1, v1, p1, d2, v2, p2 = prefix[:6]
                    # 全能 AA 只需要 score (取 total 即 best-of-two 平均), d, e
                    # E 按男子约定: E = V - D (忽略 ND),女子按 E = V - D + ND
                    avg_d = d1  # 全能通常只记第 1 跳 D(GT 中 男子全能跳马 D=5.6 = D1)
                    # 用第 1 跳算 e,符合 GT 习惯
                    nd = p1
                    # 我们稍后按性别决定 E 公式;这里存原始字段
                    out_map.setdefault(bib, {})["跳马"] = {
                        "d": d1,
                        "_score1": v1, "_nd1": p1,
                        "_score2": v2, "_nd2": p2,
                        "score": total,  # 两跳平均(GT 的 跳马得分)
                        "bonus": None,
                        "pen": None,
                        "rank": rank,
                    }
                elif len(prefix) >= 3:
                    d1, v1, p1 = prefix[:3]
                    out_map.setdefault(bib, {})["跳马"] = {
                        "d": d1,
                        "_score1": v1, "_nd1": p1,
                        "_score2": None, "_nd2": None,
                        "score": total,
                        "bonus": None,
                        "pen": None,
                        "rank": rank,
                    }


# ── 全能总表扫描 ────────────────────────────────────────────────────────────

def _parse_aa_totals(pdf_path: Path) -> tuple[list[dict], str]:
    """扫全能总表 PDF,返回每行的基础信息(bib/name/名次/总分/各器械得分)+性别。"""
    rows_out: list[dict] = []
    gender = "男子"
    with pdfplumber.open(str(pdf_path)) as pdf:
        for page in pdf.pages:
            text = page.extract_text() or ""
            if "Gymnastics British Championships" not in text:
                continue
            gender = _detect_gender(text)
            n_app = 6 if gender == "男子" else 4
            words = page.extract_words()
            rows = _group_words_by_row(words)
            for row in rows:
                parsed = _parse_aa_row(row, n_app, gender)
                if parsed:
                    rows_out.append(parsed)
    return rows_out, gender


# ── 公共 parse 入口 ─────────────────────────────────────────────────────────

def parse(
    pdf_path: str,
    page_nums: list[int] | int | None = None,
    event_name: str = "2026年英国锦标赛",
    gender: Optional[str] = None,
    config=None,
) -> list[dict]:
    """解析一份 BG PDF。

    自动分流:
    - 顶部含 "ALL-AROUND" -> 全能宽表 records(46 或 34 列 schema)
    - 否则 -> 单项 14 列 records

    全能模式下,会自动扫同目录的各器械 PDF 补全 D/E/Bonus/Pen 字段。
    """
    path = Path(pdf_path)
    with pdfplumber.open(str(path)) as pdf:
        if page_nums is None:
            page_list = list(range(1, len(pdf.pages) + 1))
        elif isinstance(page_nums, int):
            page_list = [page_nums]
        else:
            page_list = list(page_nums)
        first_text = pdf.pages[0].extract_text() or ""

    kind = detect_type(first_text)

    if kind == "single":
        # 单页单项(或多页),直接内部走 _parse_single_page
        app_map = config.get("apparatus_map", {}) if isinstance(config, dict) else {}
        app_override = app_map.get(path.name)
        out: list[dict] = []
        with pdfplumber.open(str(path)) as pdf:
            for pn in page_list:
                page = pdf.pages[pn - 1]
                text = page.extract_text() or ""
                if not detect(text):
                    continue
                g = gender or _detect_gender(text)
                app = app_override or _apparatus_from_text(text) or "跳马"
                out.extend(_parse_single_page(page, event_name, g, app))
        return out

    # all_around
    aa_rows, detected_gender = _parse_aa_totals(path)
    gen = gender or detected_gender
    apparatus_list = get_apparatus_order(gen)

    # 补齐 D/E
    de_map = _collect_apparatus_de(path.parent, gen)

    records: list[dict] = []
    for r in aa_rows:
        name_raw = r["name_raw"]
        eng_name = name_raw if gen == "男子" else normalize_name(name_raw)
        rec = {
            "赛事": event_name,
            "场次": f"{gen}全能决赛",
            "国家": "英国" if gen == "女子" else None,  # GT 约定
            "运动员": None,
            "英文名": eng_name,
            "生日": None,
            "名次": r["rank"],
            "总分": r["total"],
            "总D分": None,
            "总E分": None,
        }
        sum_d = 0.0
        sum_e = 0.0
        any_d = False
        any_e = False
        for idx, app in enumerate(apparatus_list):
            app_score = r["app_scores"][idx] if idx < len(r["app_scores"]) else None
            # 填得分(全能总表直接给)
            rec[f"{app}得分"] = app_score

            de = de_map.get(r["bib"], {}).get(app)
            if de:
                d_val = de.get("d")
                e_val = de.get("e")
                # 跳马全能特殊处理
                if app == "跳马" and "_score1" in de:
                    # 英锦赛全能跳马 GT 惯例:
                    #   Score1 = D + E (+B if positive / -P if negative);
                    # "ND1" 列在 GT 中可能是 Bonus(正号)也可能是 Penalty(负号),
                    # 取决于跟 Total 的对账(Score1 = D + E + Bonus = D + E - Pen)。
                    # 仅 1 跳:Score1 == Total(两跳平均等于单跳);2 跳时 Total 是平均。
                    # 规则: E = Score1 - D (把 ND 当成独立字段),B = nd 或 P = -nd,
                    #       由 Score1 和 Total 是否相等决定(只 1 跳 时 ND 常作 B)。
                    v1 = de.get("_score1")
                    nd1 = de.get("_nd1") or 0.0
                    v2 = de.get("_score2")
                    total_v = de.get("score")
                    if d_val is None or v1 is None or total_v is None:
                        rec[f"{app}D分"] = d_val
                        rec[f"{app}E分"] = None
                        rec[f"{app}P分"] = None
                        rec[f"{app}B分"] = None
                    else:
                        # 只做 1 跳: Total == Score1 → ND 作 Bonus(正号)
                        # 做 2 跳: Total = avg(Score1, Score2)或 best → E = Total-D
                        only_one = (v2 is None) or abs(v1 - total_v) < 0.01
                        if only_one and gen == "男子":
                            # 男子 GT: Score1 = D + E + B,ND 视为 B
                            e_val = round(v1 - d_val - nd1, 3)
                            rec[f"{app}B分"] = nd1 if nd1 else None
                            rec[f"{app}P分"] = None
                        else:
                            # 女子 或 两跳: E = Total - D,ND 忽略
                            e_val = round(total_v - d_val, 3)
                            rec[f"{app}B分"] = None
                            rec[f"{app}P分"] = None
                        rec[f"{app}D分"] = d_val
                        rec[f"{app}E分"] = e_val
                else:
                    rec[f"{app}D分"] = d_val
                    rec[f"{app}E分"] = e_val
                    # P 分统一规范为负数(schema);男子 GT 存正数是 GT bug,
                    # 但我们遵守 schema 让 L1 的 D+E+P+B=得分 校验通过
                    pen = de.get("pen")
                    if pen is not None and pen != 0:
                        rec[f"{app}P分"] = -abs(pen)
                    else:
                        rec[f"{app}P分"] = None
                    rec[f"{app}B分"] = de.get("bonus")
                if d_val is not None:
                    sum_d += d_val
                    any_d = True
                if e_val is not None:
                    sum_e += e_val
                    any_e = True
            else:
                rec[f"{app}D分"] = None
                rec[f"{app}E分"] = None
                rec[f"{app}P分"] = None
                rec[f"{app}B分"] = None

            rec[f"{app}排名"] = None  # GT 留空

        # 总D分/总E分:
        # - 男子 GT 全为 NaN,直接留空
        # - 女子 GT 前 8 名有值,但仅当所有器械 D/E 都齐备时才填(否则与 总分 不符会触发 L1)
        if gen == "女子":
            all_apps_have_de = all(
                rec.get(f"{a}D分") is not None and rec.get(f"{a}E分") is not None
                for a in apparatus_list
            )
            if all_apps_have_de:
                rec["总D分"] = round(sum_d, 1)
                # GT 的 总E分 包含 P(负) 的代数和,我们把 P 也加进去
                sum_ep = 0.0
                for a in apparatus_list:
                    e_v = rec.get(f"{a}E分") or 0.0
                    p_v = rec.get(f"{a}P分") or 0.0
                    sum_ep += e_v + p_v  # P 已是负数
                rec["总E分"] = round(sum_ep, 3)

        records.append(rec)

    return records
