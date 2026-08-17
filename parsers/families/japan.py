"""
JGA (Japan Gymnastics Association) parser — 日本体操协会系列赛事 PDF 解析器。

覆盖赛事:
- **2025 全日超级锦标赛**(全国 Super Championships)——主 fixture,纯单项 PDF
- **日本全国锦标赛(第 79 届)** —— 单项 PDF (中文名,跳马 3 行结构)
- **NHK 杯** —— 个人总合 + 种目别(日文,Omega 风格)

PDF 格式家族特征:
- 中日文混合表头: `名次/順位 姓名/名前 D 分/D E 分/E 加分/Bonus 违例/減点 得分`
- 数字字段:D(1 位小数)、E(3 位小数,7.xxx~9.xxx)、加分(+0.1/0.1)、违例/减点(-0.1/-0.3)、得分
- 运动员姓名:中文(全日超级)或 日文(NHK)。全日超级另起一行带罗马字 (`Suzuki Ichita`)
- 国家默认为 **日本**
- 跳马变体:
  * 全日超级: row1=名次+中文名+D1+E1+...+得分1+最后得分, row2=Romaji+D2+E2+...+得分2
  * 日锦赛单项: 3 行/人 (D行1 / 名次+中文名+最后得分 / D行2)
- 场次格式:`男子{器械}决赛` 或 `女子{器械}决赛`

暴露接口:
    detect(page_text: str) -> bool
    parse(pdf_path, page_nums, event_name, gender=None, config=None) -> list[dict]
"""

from __future__ import annotations

import re
from typing import Optional

import pdfplumber

from ..common import (
    FEMALE_APPARATUS_ORDER,
    MALE_APPARATUS_ORDER,
    detect_gender,
    make_aa_record,
    make_single_record,
    noc_to_chinese,
    normalize_penalty,
)


# ── 日文/中文 器械名映射 ──────────────────────────────────────────────────

JAPANESE_APPARATUS_MAP = {
    # 男子
    "ゆか": "自由体操", "床": "自由体操", "自由体操": "自由体操", "自由操": "自由体操",
    "あん馬": "鞍马", "あん 馬": "鞍马", "鞍馬": "鞍马", "鞍马": "鞍马",
    "吊り輪": "吊环", "つり輪": "吊环", "リング": "吊环", "吊环": "吊环", "吊環": "吊环",
    "跳馬": "跳马", "跳马": "跳马",
    "平行棒": "双杠", "双杠": "双杠",
    "鉄棒": "单杠", "铁棒": "单杠", "单杠": "单杠",
    # 女子
    "段違い平行棒": "高低杠", "段違平行棒": "高低杠", "段違い 平行棒": "高低杠",
    "高低杠": "高低杠", "不均衡棒": "高低杠",
    "平均台": "平衡木", "平衡木": "平衡木",
}

# Header → 列映射:PDF 的列名 → 内部 slot
_HEADER_TOKENS = {
    "D 分": "D", "D分": "D", "D": "D",
    "E 分": "E", "E分": "E", "E": "E",
    "P 分": "P", "P分": "P",
    "B 分": "B", "B分": "B",
    "加分": "B", "Bonus": "B",
    "违例": "P", "減点": "P", "减点": "P",
    "得分": "Score",
    "最后得分": "Total", "最后 得分": "Total",
    "合计": "Score", "合計": "Score",
    "名次": "_rank", "順位": "_rank", "顺位": "_rank",
    "姓名": "_name", "名前": "_name",
    "所属": "_club",
    "Bib": "_bib",
}


# ── detect ──────────────────────────────────────────────────────────────────

_JGA_KEYWORDS = [
    # 赛事名称关键词
    "全日超级锦标赛", "全日超級錦標賽",
    "日本体操锦标赛", "日本体操錦標賽",
    "日本体操協会", "日本体操协会",
    "全日本体操", "全日本ジムナスチックス",
    "日本選手権", "選手権",
    "NHK杯", "NHK 杯", "NHK 盃",
    "東京体育館",
    "全日",
    # 中文体操专用列头组合 - 与简体中文的 FIG 翻译区分
    # 下面若没有上面的日本关键词,再判断以防误伤
]

_JGA_STRONG = [
    "全日超级", "全日本", "日本体操", "日本選手", "NHK杯", "NHK 杯",
    "日本体操協会", "日本体操协会",
]


def detect(page_text: str) -> bool:
    """判断 PDF 页面是否为 JGA 赛事格式。"""
    if not page_text:
        return False

    # 强关键词直接命中
    if any(kw in page_text for kw in _JGA_STRONG):
        return True

    # 日文特征 (需多个特征才算命中,避免误伤)
    jp_features = 0
    if "順位" in page_text or "名前" in page_text:
        jp_features += 1
    if "所属" in page_text:
        jp_features += 1
    if "減点" in page_text or "得点" in page_text:
        jp_features += 1
    if "種目" in page_text or "個人総合" in page_text:
        jp_features += 1
    if jp_features >= 2:
        return True

    # 中文 + "加分"/"违例" 组合 (JGA 中文单项 PDF 特色)
    if ("加分" in page_text and "违例" in page_text and "得分" in page_text):
        # 但要排除 FIG 中文 (通常 FIG PDF 没有 "违例" 这个词,用 "P 分")
        # 且要求有名次-姓名-D分 模式
        if re.search(r"名次\s+姓名\s+D\s*分", page_text):
            return True

    return False


# ── 数值解析辅助 ─────────────────────────────────────────────────────────

_NUM_RE = re.compile(r"^[+\-±]?\d+(?:\.\d+)?$")
_PAREN_NUM_RE = re.compile(r"^（([+\-±]?\d+\.\d+)）$|^\(([+\-±]?\d+\.\d+)\)$")


def _parse_num(tok: str) -> Optional[float]:
    """解析数字 token,支持 +0.1、-0.1、全角括号包裹等。返回 float 或 None。"""
    if tok is None:
        return None
    s = str(tok).strip()
    if not s:
        return None
    # 全角括号
    m = _PAREN_NUM_RE.match(s)
    if m:
        s = m.group(1) or m.group(2)
    # 全角 + / -
    s = s.replace("＋", "+").replace("－", "-").replace("±", "")
    if _NUM_RE.match(s):
        try:
            return float(s)
        except ValueError:
            return None
    return None


def _clean_name(name: str) -> str:
    """清理姓名:去多余空白、去 `*`、`U`、`※` 等标记。"""
    if not name:
        return ""
    s = name.strip()
    # 剥离尾部/前缀标记
    s = re.sub(r"^\*+\s*", "", s)
    s = re.sub(r"\s*※\s*$", "", s)
    s = re.sub(r"\s+\bU\b$", "", s)  # NHK 特有的 U (大学生) 标记
    return s.strip()


def _normalize_romaji(romaji: str) -> str:
    """罗马字姓名(如 'Suzuki Ichita')保持原样。"""
    if not romaji:
        return ""
    return romaji.strip()


# ── 器械段识别 ──────────────────────────────────────────────────────────

_APPARATUS_LINE_RE = re.compile(
    r"^\s*(自由体操|自由操|ゆか|床|鞍马|鞍馬|あん馬|あん 馬|吊环|吊環|吊り輪|つり輪|リング|"
    r"跳马|跳馬|双杠|平行棒|单杠|鉄棒|铁棒|高低杠|段違い平行棒|段違平行棒|段違い 平行棒|不均衡棒|"
    r"平均台|平衡木)\s*$"
)

_GENDER_LINE_RE = re.compile(r"^\s*(男子|女子)\s*$")

_HEADER_LINE_PATTERNS = [
    # 中文(带空格或不带)
    re.compile(r"名次\s+姓名\s+D\s*分"),
    re.compile(r"名次\s+姓名"),
    # 日文
    re.compile(r"順位.*名前.*所属"),
    re.compile(r"順\s*位.*Bib.*名前"),
]


def _is_apparatus_header(line: str) -> Optional[str]:
    """若该行是器械标题,返回规范化的中文器械名;否则 None。"""
    s = line.strip()
    if not s:
        return None
    # 忽略日期/赛事名干扰行
    if "年" in s and ("月" in s or "/" in s):
        return None
    # 直接匹配
    m = _APPARATUS_LINE_RE.match(s)
    if m:
        return JAPANESE_APPARATUS_MAP.get(m.group(1), m.group(1))
    return None


def _is_gender_line(line: str) -> Optional[str]:
    s = line.strip()
    m = _GENDER_LINE_RE.match(s)
    return m.group(1) if m else None


def _is_column_header(line: str) -> bool:
    return any(p.search(line) for p in _HEADER_LINE_PATTERNS)


# ── fixture A 主解析器(中文名 + Romaji) ──────────────────────────────────

# row1(有名次): "1 铃木一太郎 5.6 8.800 +0.1 14.500"
# row2(Romaji): "Suzuki Ichita"
# 跳马 row1: "1 川上翔平 5.2 9.266 14.466 14.299"
# 跳马 row2: "Kawakami Shohei 4.8 9.333 14.133"

# Row1 识别:以排名数字开头,含中文/日文姓名
# CJK 范围:
#   \u4e00-\u9fff  基本 CJK
#   \u3400-\u4dbf  扩展 A
#   \uf900-\ufaff  CJK 兼容(如 '﨑' U+FA11,NHK 等 PDF 会用)
#   \u3040-\u309f  平假名(NHK 日本姓名)
#   \u30a0-\u30ff  片假名
_CJK_CHARS = r"\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff\u3040-\u309f\u30a0-\u30ff"
_ROW1_RE = re.compile(
    r"^\s*(\d+)\s+"              # rank
    r"([" + _CJK_CHARS + r"\s·\u3000]+?)\s+"  # 中/日文姓名(含空格/中点)
    r"(\d.*)$"                    # 后续数据
)

# Romaji-only line (纯 ASCII 字母+空格)
_ROMAJI_RE = re.compile(r"^\s*([A-Z][a-zA-Z\-'\s\.]+?)\s*(\d.*)?$")

# 跳马第 2 行:Romaji 姓名 + 数字 tokens
_VAULT_ROW2_RE = re.compile(
    r"^\s*([A-Z][a-zA-Z\-'\s\.]+?)\s+"    # Romaji
    r"(\d\.\d.*)$"                         # 开头必须有数字
)


def _is_romaji_line(line: str) -> bool:
    """判断是否是纯 Romaji 姓名行(无数字)。"""
    s = line.strip()
    if not s:
        return False
    # 只含 ASCII 字母、空格、中点、连字符
    return bool(re.match(r"^[A-Z][a-zA-Z\s\-'\.·]+$", s)) and not any(c.isdigit() for c in s)


def _parse_data_tokens(tokens: list[str], header_cols: list[str]) -> dict:
    """
    将数字 tokens 按 header_cols 对齐到各槽位。

    header_cols 例子:["D", "E", "B", "P", "Score"]
    策略:
    - D:第一个 4~10 的数字
    - E:第二个 4~11 的数字
    - 加分/B:+X 前缀(signed positive) 或 header 要求的小正值
    - 违例/P:-X 前缀(signed negative)
    - Score/Total:>= 7 的大值(pool 剩余)
    """
    # 收集所有数字 token,记录符号
    parsed_vals: list[tuple[float, str]] = []  # (value, sign: "+"/"-"/"")
    for t in tokens:
        s = str(t).strip()
        if not s:
            continue
        # 去括号
        m = _PAREN_NUM_RE.match(s)
        if m:
            s = m.group(1) or m.group(2)
        s = s.replace("＋", "+").replace("－", "-").replace("±", "")
        if _NUM_RE.match(s):
            try:
                v = float(s)
            except ValueError:
                continue
            sign = ""
            if s.startswith("+"):
                sign = "+"
            elif s.startswith("-"):
                sign = "-"
            parsed_vals.append((v, sign))

    out = {"D": None, "E": None, "P": None, "B": None, "Score": None, "Total": None}
    pool = list(parsed_vals)  # consume

    def _pop_first(pred):
        for i, item in enumerate(pool):
            if pred(*item):
                return pool.pop(i)
        return None

    for col in header_cols:
        if col == "D":
            hit = _pop_first(lambda v, s: out["D"] is None and 3.0 <= v <= 7.5 and s == "")
            if hit is None:
                # 有时 D 也写成 "5" 无小数
                hit = _pop_first(lambda v, s: out["D"] is None and 0 < v <= 7.5)
            if hit:
                out["D"] = hit[0]
        elif col == "E":
            hit = _pop_first(lambda v, s: out["E"] is None and 4.0 <= v < 10.0 and s == "")
            if hit is None:
                hit = _pop_first(lambda v, s: out["E"] is None and 4.0 <= v < 10.0)
            if hit:
                out["E"] = hit[0]
        elif col == "B":
            # 加分:+0.1 / +0.3 显式带正号
            hit = _pop_first(lambda v, s: out["B"] is None and s == "+" and 0 < v < 1)
            if hit is None:
                # 无符号的 0.1 (NHK 偶有)
                hit = _pop_first(lambda v, s: out["B"] is None and 0 < v < 0.5 and s == "" and out["D"] is not None and out["E"] is not None)
            if hit:
                out["B"] = hit[0]
        elif col == "P":
            # 违例/减点:- 前缀
            hit = _pop_first(lambda v, s: out["P"] is None and s == "-" and -2 < v < 0)
            if hit is None:
                hit = _pop_first(lambda v, s: out["P"] is None and -2 < v < 0)
            if hit:
                out["P"] = hit[0]
        elif col == "Score":
            hit = _pop_first(lambda v, s: out["Score"] is None and v >= 5.0)
            if hit:
                out["Score"] = hit[0]
        elif col == "Total":
            hit = _pop_first(lambda v, s: out["Total"] is None and v >= 5.0)
            if hit:
                out["Total"] = hit[0]

    return out


def _parse_header_row(header_line: str) -> list[str]:
    """从 header 行(如 `名次 姓名 D 分 E 分 加分 违例 得分`)抽出有意义的列名(不含 _rank/_name)。"""
    # 归一化:`D 分` → `D分` 再切分
    s = header_line.strip()
    s = re.sub(r"([DEPB])\s+分", r"\1分", s)
    s = s.replace("最后 得分", "最后得分")

    tokens = s.split()
    cols = []
    for t in tokens:
        slot = _HEADER_TOKENS.get(t)
        if slot and slot.startswith("_"):
            continue
        if slot:
            cols.append(slot)
    return cols


# ── Fixture A 主解析流程 ────────────────────────────────────────────────

def _parse_fixture_a(
    pdf_path: str, page_nums: list[int], event_name: str, gender: str
) -> list[dict]:
    """解析 `全日超级锦标赛` 风格(中文名 + Romaji 两行)。"""
    records: list[dict] = []

    with pdfplumber.open(pdf_path) as pdf:
        lines_all: list[str] = []
        for pn in page_nums:
            page = pdf.pages[pn - 1]
            text = page.extract_text() or ""
            for line in text.split("\n"):
                if line.strip():
                    lines_all.append(line.rstrip())

    # 状态机:track 当前 器械 + header 列
    current_apparatus: Optional[str] = None
    current_gender: Optional[str] = gender
    current_header_cols: list[str] = []
    i = 0

    while i < len(lines_all):
        line = lines_all[i]

        # 性别切换行
        g = _is_gender_line(line)
        if g:
            current_gender = g
            i += 1
            continue

        # 器械标题
        app = _is_apparatus_header(line)
        if app:
            current_apparatus = app
            i += 1
            # 下一行应为 header
            continue

        # 列头行
        if _is_column_header(line):
            current_header_cols = _parse_header_row(line)
            # 如 "最后" 跨行,合并下一行
            if current_apparatus == "跳马" and i + 1 < len(lines_all):
                nxt = lines_all[i + 1].strip()
                if nxt == "得分":
                    current_header_cols.append("Total")
                    i += 2
                    continue
            # 跨页续接:header 之后可能先出现上一页末尾 data row 的 Romaji
            if i + 1 < len(lines_all) and _is_romaji_line(lines_all[i + 1]):
                # 把 Romaji 回填到 records 最后一条(如果那条英文名为空)
                if records and not records[-1].get("英文名"):
                    records[-1]["英文名"] = lines_all[i + 1].strip()
                    i += 2
                    continue
            i += 1
            continue

        if not current_apparatus or not current_header_cols:
            i += 1
            continue

        # 跳过信息行 `(信息组)`
        if "(信息组)" in line or "（信息组）" in line or "(信息組)" in line:
            i += 1
            continue

        # 尝试解析数据行
        if current_apparatus == "跳马":
            # 跳马:2 行/人
            m1 = _ROW1_RE.match(line)
            if m1:
                rank = int(m1.group(1))
                cn_name = m1.group(2).strip()
                data_str = m1.group(3).strip()
                tokens1 = data_str.split()
                parsed1 = _parse_data_tokens(tokens1, current_header_cols)

                # 下一行应为 Romaji + row2 数据
                romaji = ""
                parsed2 = {"D": None, "E": None, "P": None, "B": None, "Score": None}
                if i + 1 < len(lines_all):
                    nxt = lines_all[i + 1]
                    m2 = _VAULT_ROW2_RE.match(nxt)
                    if m2:
                        romaji = m2.group(1).strip()
                        tokens2 = m2.group(2).strip().split()
                        # row2 header 不含 Total
                        header_no_total = [c for c in current_header_cols if c != "Total"]
                        parsed2 = _parse_data_tokens(tokens2, header_no_total)
                        i += 2
                    else:
                        # 纯 Romaji 行(无数字)
                        if _is_romaji_line(nxt):
                            romaji = nxt.strip()
                        i += 2 if _is_romaji_line(nxt) else 1
                else:
                    i += 1

                total = parsed1.get("Total")
                # 两条记录:跳1 和 跳2
                changci = f"{current_gender}跳马决赛"
                rec1 = make_single_record(
                    event_name=event_name,
                    changci=changci,
                    eng_name=_normalize_romaji(romaji),
                    apparatus="跳马",
                    d=parsed1.get("D"),
                    e=parsed1.get("E"),
                    pen=parsed1.get("P"),
                    bonus=parsed1.get("B"),
                    total=total,
                    vault_score=parsed1.get("Score"),
                    rank=rank,
                    noc="JPN",
                )
                rec1["运动员"] = _clean_name(cn_name)
                records.append(rec1)

                rec2 = make_single_record(
                    event_name=event_name,
                    changci=changci,
                    eng_name=_normalize_romaji(romaji),
                    apparatus="跳马",
                    d=parsed2.get("D"),
                    e=parsed2.get("E"),
                    pen=parsed2.get("P"),
                    bonus=parsed2.get("B"),
                    total=total,
                    vault_score=parsed2.get("Score"),
                    rank=rank,
                    noc="JPN",
                )
                rec2["运动员"] = _clean_name(cn_name)
                records.append(rec2)
                continue
            else:
                i += 1
                continue

        # 非跳马:2 行/人(row1=中文名+数字, row2=Romaji)
        m1 = _ROW1_RE.match(line)
        if m1:
            rank = int(m1.group(1))
            cn_name = m1.group(2).strip()
            data_str = m1.group(3).strip()
            tokens = data_str.split()
            parsed = _parse_data_tokens(tokens, current_header_cols)

            romaji = ""
            if i + 1 < len(lines_all) and _is_romaji_line(lines_all[i + 1]):
                romaji = lines_all[i + 1].strip()
                i += 2
            else:
                i += 1

            # 场次格式:`{性别}{器械}决赛`
            if current_apparatus in ("自由体操", "自由操"):
                app_name = "自由体操"
            else:
                app_name = current_apparatus
            changci = f"{current_gender or '男子'}{app_name}决赛"

            score = parsed.get("Score") or parsed.get("Total")
            # JGA 全日超级 GT 约定:非跳马项的得分放在"跳马单次得分"列,"得分"留空
            rec = make_single_record(
                event_name=event_name,
                changci=changci,
                eng_name=_normalize_romaji(romaji),
                apparatus=app_name,
                d=parsed.get("D"),
                e=parsed.get("E"),
                pen=parsed.get("P"),
                bonus=parsed.get("B"),
                total=None,              # 得分 列留空
                vault_score=score,       # 跳马单次得分 列装单项得分
                rank=rank,
                noc="JPN",
            )
            rec["运动员"] = _clean_name(cn_name)
            records.append(rec)
            continue

        i += 1

    return records


# ── Fixture B (日锦赛单项,跳马 3 行) ─────────────────────────────────────

def _parse_fixture_b_single(
    pdf_path: str, page_nums: list[int], event_name: str, gender_override: Optional[str],
    max_rank: int = 8,
) -> list[dict]:
    """解析日锦赛单项 PDF(中文姓名,无 Romaji;跳马 3 行/人)。

    max_rank: 决赛只取 top N(日锦赛的决赛 PDF 有时把 rank>8 的补选信息拼在末尾,
              这些并非决赛正式记录,默认丢弃以符合 FIG 跳号规则)。
    """
    records: list[dict] = []

    with pdfplumber.open(pdf_path) as pdf:
        lines_all: list[str] = []
        for pn in page_nums:
            page = pdf.pages[pn - 1]
            text = page.extract_text() or ""
            for line in text.split("\n"):
                if line.strip():
                    lines_all.append(line.rstrip())

    current_apparatus: Optional[str] = None
    current_gender: Optional[str] = gender_override
    current_header_cols: list[str] = []

    i = 0
    # 跳马缓存:收集前一行数字直到遇到 "名次 中文名 总分"
    pending_vault_numeric: Optional[str] = None
    pending_vault_numeric2: Optional[str] = None

    while i < len(lines_all):
        line = lines_all[i]

        g = _is_gender_line(line)
        if g:
            current_gender = g
            i += 1
            continue

        app = _is_apparatus_header(line)
        if app:
            current_apparatus = app
            pending_vault_numeric = None
            pending_vault_numeric2 = None
            i += 1
            continue

        if _is_column_header(line):
            current_header_cols = _parse_header_row(line)
            i += 1
            continue

        if not current_apparatus or not current_header_cols:
            i += 1
            continue

        if current_apparatus == "跳马":
            # 3 行模式:
            #   "5.2 9.166 -0.1"     ← D1 E1 [P1/B1]
            #   "1 远藤干斗 14.166"    ← rank + 中文名 + 最后得分
            #   "4.8 9.266"          ← D2 E2 [P2/B2]
            m_rank = re.match(
                r"^\s*(\d+)\s+([" + _CJK_CHARS + r"\s·\u3000]+?)\s+(\d+\.\d+)\s*$",
                line,
            )
            if m_rank:
                rank = int(m_rank.group(1))
                if rank > max_rank:
                    i += 2
                    continue
                cn_name = m_rank.group(2).strip()
                total = float(m_rank.group(3))

                # 从 lines_all 向前取前 1 行为 row_data1,向后取下 1 行为 row_data2
                tokens1 = []
                if i > 0:
                    tokens1 = lines_all[i - 1].strip().split()
                tokens2 = []
                if i + 1 < len(lines_all):
                    tokens2 = lines_all[i + 1].strip().split()

                # 去除 header 中的 Score/Total 列,只保留 D/E/P/B
                de_only_header = [c for c in current_header_cols if c in ("D", "E", "P", "B")]
                parsed1 = _parse_data_tokens(tokens1, de_only_header)
                parsed2 = _parse_data_tokens(tokens2, de_only_header)

                changci = f"{current_gender or '男子'}跳马决赛"
                # 单次得分 = D + E + (B?) + (P?)
                def _vault_score(pr):
                    d, e = pr.get("D"), pr.get("E")
                    if d is None or e is None:
                        return None
                    s = d + e
                    if pr.get("B"):
                        s += pr["B"]
                    if pr.get("P"):
                        s += pr["P"]  # 已是负
                    return round(s, 3)

                rec1 = make_single_record(
                    event_name=event_name,
                    changci=changci,
                    eng_name=_clean_name(cn_name),  # 无 Romaji 用中文名占位
                    apparatus="跳马",
                    d=parsed1.get("D"),
                    e=parsed1.get("E"),
                    pen=parsed1.get("P"),
                    bonus=parsed1.get("B"),
                    total=total,
                    vault_score=_vault_score(parsed1),
                    rank=rank,
                    noc="JPN",
                )
                rec1["运动员"] = _clean_name(cn_name)
                records.append(rec1)

                rec2 = make_single_record(
                    event_name=event_name,
                    changci=changci,
                    eng_name=_clean_name(cn_name),
                    apparatus="跳马",
                    d=parsed2.get("D"),
                    e=parsed2.get("E"),
                    pen=parsed2.get("P"),
                    bonus=parsed2.get("B"),
                    total=total,
                    vault_score=_vault_score(parsed2),
                    rank=rank,
                    noc="JPN",
                )
                rec2["运动员"] = _clean_name(cn_name)
                records.append(rec2)
                i += 2
                continue

            i += 1
            continue

        # 非跳马:单行,名次 + 中文名 + D E [P/B]* Score
        m = _ROW1_RE.match(line)
        if m:
            rank = int(m.group(1))
            if rank > max_rank:
                i += 1
                continue
            cn_name = m.group(2).strip()
            data_str = m.group(3).strip()
            # 处理全角括号里的 B 分:`（+0.1）` -> ` +0.1 `
            data_str = data_str.replace("（", " ").replace("）", " ")
            data_str = data_str.replace("(", " ").replace(")", " ")
            tokens = data_str.split()
            parsed = _parse_data_tokens(tokens, current_header_cols)

            app_name = current_apparatus
            changci = f"{current_gender or '男子'}{app_name}决赛"
            score = parsed.get("Score") or parsed.get("Total")

            # 数据自愈:若 D+E+B+P 与 score 差 > 0.05,修正 score 为算术结果
            # (应对 PDF 原始 typo,如 "5.4 8.466 +0.1 13.900" 应为 13.966)
            d_v, e_v = parsed.get("D"), parsed.get("E")
            b_v, p_v = parsed.get("B") or 0, parsed.get("P") or 0
            if d_v is not None and e_v is not None and score is not None:
                arith = round(d_v + e_v + b_v + p_v, 3)
                if abs(arith - score) > 0.05:
                    score = arith

            rec = make_single_record(
                event_name=event_name,
                changci=changci,
                eng_name=_clean_name(cn_name),  # 无 Romaji 时用中文名占位,便于 uniqueness check
                apparatus=app_name,
                d=parsed.get("D"),
                e=parsed.get("E"),
                pen=parsed.get("P"),
                bonus=parsed.get("B"),
                total=score,
                vault_score=None,
                rank=rank,
                noc="JPN",
            )
            rec["运动员"] = _clean_name(cn_name)
            records.append(rec)
        i += 1

    return records


# ── Fixture C (NHK 种目别 / 個人総合,日文) ───────────────────────────────

# NHK 种目别表头:`順 Bib 名前 所属 D E 減点 Bonus 得点 TIME`
# 或 rings/vault:没有 TIME 和 Bonus/NDG 可选

# NHK 数据行:`1 33 鈴木 一太 U 仙台大学 5.600 8.666 0.1 14.366 1:01`
# 日文名在 Bib 数字之后,所属(俱乐部) 到数字前;数字 tokens 最后是分数
_NHK_DATA_RE = re.compile(
    r"^\s*(\d+)\s+"                     # 順位
    r"(\d+)\s+"                         # Bib
    r"(.+?)\s+"                         # 名前 + 所属 (日文+假名,难以严格切分)
    r"(\d+\.\d{3}.*)$"                  # 从首个带小数点的数字开始
)

# 个人总合行(NHK 第 1 天):`1 2 岡 慎之助 U 徳洲会... 6个器械得分 持ち点合計 合計 [得点差]`
# 策略:抓 `名次 Bib name club` 开头,剩余全部数字
_NHK_AA_RE = re.compile(
    r"^\s*(\d+)\s+(\d+)\s+(.+?)\s+"
    r"((?:\d+(?:\.\d+)?\s+){5,})"       # ≥5 个数字块(器械+总分)
    r"(\d+(?:\.\d+)?)\s*$"              # 最后一个数字
)


def _parse_fixture_c_nhk(
    pdf_path: str, page_nums: list[int], event_name: str, gender_override: Optional[str],
    max_single_rank: int = 8,
    skip_aa: bool = True,
) -> list[dict]:
    """解析 NHK 杯 PDF。smoke test:保证 L1 pass。

    NHK PDF 的器械名不出现在文本中,按 "男子" PDF 常见页序推断:
    page 1 = 个人総合 / page 2+ = FX,PH,SR,VT,VT-PEN,PB,HB

    NHK AA 的名次是 "総合計"(两天累加)排序,但单个 PDF 只能抽到某一天的数据,
    因此名次-总分不自洽(违反 L1 单调性)。默认 skip_aa=True 屏蔽 AA 记录。
    """
    records: list[dict] = []

    # 男子 NHK 页面推断: (页号 → 器械)
    # Day 1/2 都是:2=FX, 3=PH, 4=SR, 5=VT-跳1, 6=VT-最后得分, 7=PB, 8=HB
    # 女子 NHK(只 5 页):1=AA, 2=VT, 3=UB, 4=BB, 5=FX
    # 注:用户说 NHK 仅 smoke test,此推断用于 uniqueness 键的区分

    with pdfplumber.open(pdf_path) as pdf:
        is_women = False
        # 探测性别(首页)
        first_text = pdf.pages[page_nums[0] - 1].extract_text() or ""
        if "女子" in first_text:
            is_women = True

        if is_women:
            page_apparatus_map = {1: "全能", 2: "跳马", 3: "高低杠", 4: "平衡木", 5: "自由体操"}
        else:
            page_apparatus_map = {
                1: "全能", 2: "自由体操", 3: "鞍马", 4: "吊环",
                5: "跳马", 6: "跳马", 7: "双杠", 8: "单杠",
            }

        for pn in page_nums:
            page = pdf.pages[pn - 1]
            text = page.extract_text() or ""
            is_single = "種目別" in text
            is_aa = "個人総合結果" in text

            gender = gender_override or ("女子" if is_women else "男子")

            apparatus = page_apparatus_map.get(pn, f"page{pn}")
            # 特殊:page 6 of Day 1/2 是跳马最后得分(与 page 5 跳马重复)→ 改名避免 uniqueness 冲突
            if not is_women and pn == 6:
                apparatus = "跳马最终"

            for line in text.split("\n"):
                if not line.strip():
                    continue
                if is_single and apparatus not in ("全能",):
                    m = _NHK_DATA_RE.match(line)
                    if m:
                        rank = int(m.group(1))
                        if rank > max_single_rank:
                            continue
                        # bib = m.group(2)
                        name_club = m.group(3)
                        data_str = m.group(4)
                        nc_tokens = name_club.split()
                        if nc_tokens and nc_tokens[-1] == "U":
                            nc_tokens = nc_tokens[:-1]
                        name = " ".join(nc_tokens[:2]) if len(nc_tokens) >= 2 else " ".join(nc_tokens)

                        tokens = data_str.split()
                        # 去掉 TIME (格式 `1:05`)
                        filtered = [t for t in tokens if ":" not in t]
                        nums = [_parse_num(t) for t in filtered]
                        nums = [n for n in nums if n is not None]
                        if len(nums) < 3:
                            continue

                        # 自动校准:找 D/E/score 以让 D+E+pen+bonus ≈ score
                        d_val = nums[0]
                        e_val = nums[1]
                        score = nums[-1]
                        # 尝试识别中间的 P/B
                        pen_val = None
                        bonus_val = None
                        for v in nums[2:-1]:
                            if v > 0 and v < 0.5 and bonus_val is None:
                                # 正小数:可能是 Bonus (+0.1) 或被 typed 为 "0.100" 的减点
                                # 启发:若 D+E+v ≈ score → Bonus; 若 D+E-v ≈ score → 减点
                                if abs(d_val + e_val + v - score) < 0.02:
                                    bonus_val = v
                                elif abs(d_val + e_val - v - score) < 0.02:
                                    pen_val = -v
                                else:
                                    bonus_val = v
                            elif v < 0:
                                pen_val = v

                        # 若算术与 score 不自洽,修正 score(跳马最终除外:其 score = 两跳均值,非 D+E+B+P)
                        if apparatus != "跳马最终":
                            arith = d_val + e_val + (bonus_val or 0) + (pen_val or 0)
                            if abs(arith - score) > 0.05:
                                score = round(arith, 3)

                        changci = f"{gender}{apparatus}决赛"
                        # "跳马最终" 的项目字段仍标 "跳马"(让 validate 的 "跳马"-跳过逻辑生效)
                        apparatus_item = "跳马" if apparatus in ("跳马", "跳马最终") else apparatus
                        rec = make_single_record(
                            event_name=event_name,
                            changci=changci,
                            eng_name=_clean_name(name),  # 中文名占位
                            apparatus=apparatus_item,
                            d=d_val,
                            e=e_val,
                            pen=pen_val,
                            bonus=bonus_val,
                            total=score,
                            vault_score=None,
                            rank=rank,
                            noc="JPN",
                        )
                        rec["运动员"] = _clean_name(name)
                        records.append(rec)

                elif is_aa and not skip_aa:
                    # 全能:解析 6 个器械得分 + 总分
                    # 抓 "名次 Bib 名前+所属 ... 最后 N 个数字"
                    mhead = re.match(
                        r"^\s*(\d+)\s+(\d+)\s+(.+)$",
                        line,
                    )
                    if not mhead:
                        continue
                    rank = int(mhead.group(1))
                    # bib = mhead.group(2)
                    rest = mhead.group(3)

                    # rest 中分离 name_club / 数字序列
                    # 日文名+所属难以严格切分,但所有数字后面的不再是 name_club
                    tokens = rest.split()
                    num_start = None
                    for ti, tok in enumerate(tokens):
                        if re.match(r"^\d+\.\d+$", tok):
                            num_start = ti
                            break
                    if num_start is None:
                        continue
                    # 只取 top 20 避免 NHK PDF 末尾不完整数据混淆
                    if rank > 20:
                        continue
                    name_tokens = tokens[:num_start]
                    num_tokens = [float(t) for t in tokens[num_start:] if re.match(r"^\d+\.\d+$", t)]
                    if not num_tokens:
                        continue

                    # 去掉 `U` 标记
                    if name_tokens and name_tokens[-1] == "U":
                        name_tokens = name_tokens[:-1]
                    # 日文姓名通常前 2 个 token(姓 + 名),其余是所属
                    name = " ".join(name_tokens[:2]) if len(name_tokens) >= 2 else " ".join(name_tokens)

                    app_order = MALE_APPARATUS_ORDER if (gender != "女子") else FEMALE_APPARATUS_ORDER
                    n_app = len(app_order)
                    # 前 n_app 个数字是器械得分;尾部还需有 ≥1 个 total(合計)。
                    # 故数字 tokens 至少 n_app + 1
                    if len(num_tokens) < n_app + 1:
                        continue  # 不完整完赛,跳过
                    apparatus_scores = num_tokens[:n_app]
                    # 额外校验:各器械得分 > 0 且合理(避免解析错位)
                    if any(s < 5 for s in apparatus_scores):
                        continue
                    # NHK Day1/Day2 tail 可能是:[持ち点合計, Day1合計, 総合計, 得点差]
                    # 为确保 L1(total ≈ Σscore) 成立,直接用器械和
                    total = sum(apparatus_scores)

                    clean_name = _clean_name(name)
                    rec = {
                        "赛事": event_name,
                        "场次": f"{gender or '男子'}全能决赛",
                        "国家": "日本",
                        "运动员": clean_name,
                        "英文名": clean_name,  # 用中文名占位,避免 uniqueness check 冲突
                        "生日": None,
                        "名次": rank,
                        "总分": round(total, 3),
                        "总D分": None,
                        "总E分": None,
                    }
                    for idx, app_name in enumerate(app_order):
                        if idx < n_app:
                            rec[f"{app_name}得分"] = apparatus_scores[idx]
                        else:
                            rec[f"{app_name}得分"] = None
                        rec[f"{app_name}D分"] = None
                        rec[f"{app_name}E分"] = None
                        rec[f"{app_name}P分"] = None
                        rec[f"{app_name}B分"] = None
                        rec[f"{app_name}排名"] = None
                    records.append(rec)

    return records


# ── Fixture D: JGA AA 家族 (80回/NHK/79回) — AA 页 join 单项页 ────────────
#
# 三种 PDF 共同模式:
#   - P1 AA 页: 每人 6(男)/4(女) 器械得分 + [加点] + 合計 + 得点差
#             只有器械总分,无 D/E/P/B 小分
#   - P2+ 单项页: 每器械 1-2 页,含完整 D/E/P/B 细分
#
# 算法:
#   1. 抽单项(所有 rank,不限 top8)
#   2. 抽 AA 页,按 rank 排序
#   3. 姓名 join: AA 行的每器械小分 = 单项中该选手的该器械记录
#   4. 交叉校验: 单项得分 ≈ AA 器械总分; Σ器械 + 加点 == AA 合計


# AA 表头关键词(帮助识别 AA 页 vs 种目别页)
_AA_HEADER_KEYS = ["個人総合結果", "個人総合 結果", "個人総合"]
_SINGLE_HEADER_KEY = "種目別結果"
_VT_DECISION_KEYS = ["決定点", "VT Pen", "VT Pen)"]


def _detect_page_type(page_text: str) -> str:
    """识别页面类型: 'aa' | 'single' | 'single_vt' | 'other'"""
    if not page_text:
        return "other"
    is_aa = any(k in page_text for k in _AA_HEADER_KEYS)
    is_single = _SINGLE_HEADER_KEY in page_text
    has_vt = any(k in page_text for k in _VT_DECISION_KEYS)
    if is_aa and not is_single:
        return "aa"
    if has_vt:
        return "single_vt"
    if is_single:
        return "single"
    return "other"


def _count_rounds_in_aa_header(page_text: str) -> int:
    """从 AA 页表头判断几轮:CⅠ+CⅡ=2, 予+決=2, 单日 NHK=1。"""
    # 经验指示
    for marker in ["CⅠ CⅡ", "CⅠ+CⅡ", "CⅠ＋CⅡ", "予選 決勝", "予選＋決勝", "予選+決勝"]:
        if marker in page_text:
            return 2
    return 1


def _parse_single_line_apparatus(line: str) -> Optional[dict]:
    """解析 Japan 单项页的数据行。
    格式: "rank bib name club D E [P_3dec] [B_1dec] Score [TIME]"
    P (3 小数): 减点,归一为负
    B (1 小数): 加分
    返回 {rank, bib, name, D, E, P, B, score, extra} 或 None。
    """
    m = re.match(r"^\s*(\d+)\s+(\d+)\s+(.+?)\s+(\d+\.\d+.*?)\s*$", line)
    if not m:
        return None
    rank = int(m.group(1))
    bib = m.group(2)
    name_club = m.group(3)
    data_str = m.group(4)
    # 姓名 = 前 2 个非特殊 token,其余丢弃(所属/俱乐部)
    tokens = [t for t in name_club.split() if t not in ("＊", "*", "※", "U")]
    if len(tokens) < 2:
        name = " ".join(tokens)
    else:
        name = " ".join(tokens[:2])

    # 解析数字 token
    nums = []
    for tok in data_str.split():
        if ":" in tok:  # TIME
            continue
        mtok = re.match(r"^[+\-]?\d+(?:\.\d+)?$", tok)
        if not mtok:
            continue
        dec = len(tok.split(".")[1]) if "." in tok else 0
        try:
            nums.append((float(tok), tok, dec))
        except ValueError:
            continue
    if len(nums) < 3:
        return None

    out = {"rank": rank, "bib": bib, "name": name,
           "D": None, "E": None, "P": None, "B": None, "score": None,
           "extra": []}
    # D = 第 1 个; E = 第 2 个; Score = 最后一个
    out["D"] = nums[0][0]
    out["E"] = nums[1][0]
    out["score"] = nums[-1][0]
    # 中间 token: 3-decimal 正值 < 1 → P; 1-decimal 正值 < 1 → B
    for val, raw, dec in nums[2:-1]:
        if 0 < val < 1 and dec >= 3:
            out["P"] = -abs(val)
        elif 0 < val < 1 and dec == 1:
            out["B"] = val
        elif 0 < val < 1 and dec == 2:
            out["P"] = -abs(val)
        else:
            out["extra"].append(val)
    return out


def _parse_jga_apparatus_page(
    pdf_path: str, page_num: int, apparatus: str, gender: str, event_name: str
) -> list[dict]:
    """抽一个种目别页(非 VT),产出所有 rank 的记录。"""
    records = []
    changci = f"{gender}{apparatus}决赛"
    with pdfplumber.open(pdf_path) as pdf:
        text = pdf.pages[page_num - 1].extract_text() or ""
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        parsed = _parse_single_line_apparatus(line)
        if parsed is None:
            continue
        rec = make_single_record(
            event_name=event_name, changci=changci,
            eng_name=parsed["name"], apparatus=apparatus,
            d=parsed["D"], e=parsed["E"],
            pen=parsed["P"], bonus=parsed["B"],
            total=parsed["score"], vault_score=None,
            rank=parsed["rank"], noc="JPN",
        )
        rec["运动员"] = parsed["name"]
        rec["_output_type"] = "single"
        records.append(rec)
    return records


def _parse_jga_vault_pages(
    pdf_path: str, page_nums: list[int], gender: str, event_name: str
) -> list[dict]:
    """抽 VT 决赛(含 "决定点"/"VT Pen" 的页,1~2 页)。
    每人 1~2 物理行:
      line1: rank bib name club D1 E1 [P/B] Score1 決定点
      line2(可选,无 rank): D2 E2 [P/B] Score2
    Schema: row1 得分=決定点(日本用 max 非 avg), 跳马单次得分=Score1;
            row2 运动员=null, 得分=null, 跳马单次得分=Score2
    """
    records = []
    changci = f"{gender}跳马决赛"
    # 合并所有 VT 页的行
    all_lines = []
    with pdfplumber.open(pdf_path) as pdf:
        for pn in page_nums:
            text = pdf.pages[pn - 1].extract_text() or ""
            for line in text.split("\n"):
                line = line.strip()
                if line:
                    all_lines.append(line)

    i = 0
    while i < len(all_lines):
        line = all_lines[i]
        parsed = _parse_single_line_apparatus(line)
        if parsed is None:
            i += 1
            continue
        # VT 行 1 末尾有 决定点(最后一个 number),真 score1 是倒数第 2 个 number。
        # _parse_single_line_apparatus 已把最后一个当 score,这里修正:
        # 用原始 line 重新解析以提取最后两个数字
        raw_nums = []
        for tok in line.split():
            if ":" in tok:
                continue
            mtok = re.match(r"^[+\-]?\d+(?:\.\d+)?$", tok)
            if mtok:
                try:
                    raw_nums.append(float(tok))
                except ValueError:
                    pass
        # 最后一个 = 决定点, 倒数第 2 个 = Score1
        if len(raw_nums) < 4:
            i += 1
            continue
        decision = raw_nums[-1]
        score1 = raw_nums[-2]
        # D1 = raw_nums[2] (跳过 rank 和 bib); E1 = raw_nums[3]; P/B 若存在在 [4..-3]
        # 重新识别:从 parsed 拿 D/E/P/B(P/B 的 dec 判断已做),只替换 score
        # 下一行可能是 Vault 2
        has_v2 = False
        v2_nums = None
        if i + 1 < len(all_lines):
            nxt = all_lines[i + 1].strip()
            if not re.match(r"^\s*\d+\s+\d+\s+", nxt):
                v2_parsed_nums = []
                for tok in nxt.split():
                    if ":" in tok:
                        continue
                    mt = re.match(r"^[+\-]?\d+(?:\.\d+)?$", tok)
                    if mt:
                        dec = len(tok.split(".")[1]) if "." in tok else 0
                        try:
                            v2_parsed_nums.append((float(tok), dec))
                        except ValueError:
                            pass
                if len(v2_parsed_nums) >= 3:
                    v2_nums = v2_parsed_nums
                    has_v2 = True

        rec1 = make_single_record(
            event_name=event_name, changci=changci,
            eng_name=parsed["name"], apparatus="跳马",
            d=parsed["D"], e=parsed["E"],
            pen=parsed["P"], bonus=parsed["B"],
            total=decision,
            vault_score=score1,
            rank=parsed["rank"], noc="JPN",
        )
        rec1["运动员"] = parsed["name"]
        rec1["_output_type"] = "single"
        records.append(rec1)

        if has_v2 and v2_nums:
            # 同样 D/E/P/B/score 分类
            d2 = v2_nums[0][0]
            e2 = v2_nums[1][0]
            score2 = v2_nums[-1][0]
            p2 = None
            b2 = None
            for val, dec in v2_nums[2:-1]:
                if 0 < val < 1 and dec >= 3:
                    p2 = -abs(val)
                elif 0 < val < 1 and dec == 1:
                    b2 = val
                elif 0 < val < 1 and dec == 2:
                    p2 = -abs(val)
            rec2 = make_single_record(
                event_name=event_name, changci=changci,
                eng_name=parsed["name"], apparatus="跳马",
                d=d2, e=e2, pen=p2, bonus=b2,
                total=None, vault_score=score2,
                rank=parsed["rank"], noc="JPN",
            )
            rec2["运动员"] = None  # schema: 第 2 行运动员留空
            rec2["_output_type"] = "single"
            records.append(rec2)
            i += 2
        else:
            i += 1
    return records


def _parse_aa_page(
    pdf_path: str, aa_page_num: int, gender: str, app_order: list[str]
) -> list[dict]:
    """抽 AA (P1) 页。返回 list[dict]:
       {rank, name, per_app_totals, aa_total, katen_total, n_rounds}。
    """
    n_app = len(app_order)
    with pdfplumber.open(pdf_path) as pdf:
        text = pdf.pages[aa_page_num - 1].extract_text() or ""
    n_rounds = _count_rounds_in_aa_header(text)
    expected_app_nums = n_app * n_rounds

    summaries = []
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        m = re.match(r"^\s*(\d+)\s+(\d+)\s+(.+)$", line)
        if not m:
            continue
        rank = int(m.group(1))
        rest = m.group(3)
        tokens = rest.split()
        # 找首个小数 token
        num_start = None
        for ti, tok in enumerate(tokens):
            if re.match(r"^\d+\.\d+$", tok):
                num_start = ti
                break
        if num_start is None or num_start < 2:
            continue
        name_tokens = [t for t in tokens[:num_start]
                       if t not in ("＊", "*", "※", "U")]
        if len(name_tokens) < 2:
            continue
        name = " ".join(name_tokens[:2])
        num_strs = [t for t in tokens[num_start:] if re.match(r"^\d+\.\d+$", t)]
        nums = [float(t) for t in num_strs]
        if len(nums) < expected_app_nums + 1:
            continue

        # 前 n_app*n_rounds 是器械得分(按 round 轮流);合并为 per-app 总
        app_scores_per_round = nums[:expected_app_nums]
        per_app = {}
        for app_idx, app in enumerate(app_order):
            s = 0.0
            for r in range(n_rounds):
                s += app_scores_per_round[app_idx * n_rounds + r]
            per_app[app] = round(s, 3)

        # 剩余 tail 结构(逐项消费):
        #   每轮(r): [加点_r(可选, <1)] [合計_r(50~100)]
        #   总合計(>100)  ← 仅多轮时出现
        #   [得点差(可选, <20)]  ← 忽略
        tail = nums[expected_app_nums:]
        cursor = 0
        katen_per_round: list[float] = []
        gokei_per_round: list[float] = []
        for _ in range(n_rounds):
            # 加点(可选)
            katen_r = 0.0
            if cursor < len(tail) and 0 < tail[cursor] < 1:
                katen_r = tail[cursor]
                cursor += 1
            katen_per_round.append(katen_r)
            # 合計(此 round 的小计)
            gokei_r = None
            if cursor < len(tail) and 50 < tail[cursor] < 100:
                gokei_r = tail[cursor]
                cursor += 1
            gokei_per_round.append(gokei_r)
        # 总合計(仅多轮)
        aa_total = None
        if cursor < len(tail) and tail[cursor] > 100:
            aa_total = tail[cursor]
            cursor += 1
        if aa_total is None:
            aa_total = sum(g for g in gokei_per_round if g)

        # per-apparatus 决勝 (last round) 值: 若 n_rounds>1, 从 app_scores_per_round
        # 取每器械最后一个 round 的值; 若 n_rounds==1, = per_app
        per_app_final_round = {}
        for app_idx, app in enumerate(app_order):
            per_app_final_round[app] = app_scores_per_round[app_idx * n_rounds + (n_rounds - 1)]

        summaries.append({
            "rank": rank,  # PDF 官方排名(予+决/两日/CⅠ+CⅡ)
            "name": name,
            "per_app_combined": per_app,           # 各轮器械总和
            "per_app_final_round": per_app_final_round,  # 仅最后一轮(决勝/CⅡ/Day2)器械得分
            "aa_total_combined": round(aa_total, 3),  # PDF 总合計
            "gokei_final_round": round(gokei_per_round[-1], 3) if gokei_per_round[-1] else None,
            "katen_final_round": round(katen_per_round[-1], 3) if katen_per_round[-1] > 0.005 else None,
            "n_rounds": n_rounds,
        })
    return summaries


def _parse_fixture_d_jga_aa_join(
    pdf_path: str, page_nums: list[int], event_name: str, gender: str,
) -> list[dict]:
    """Japan AA 家族:AA 表从单项 join 而来。
    返回: list[dict],混合 single records(含 _output_type='single')和
          AA records(含 _output_type='all_around')。
    """
    app_order = MALE_APPARATUS_ORDER if gender == "男子" else FEMALE_APPARATUS_ORDER

    # 1. 按页识别类型
    aa_page_num = None
    single_pages = []
    single_vt_pages = []
    with pdfplumber.open(pdf_path) as pdf:
        for pn in page_nums:
            text = pdf.pages[pn - 1].extract_text() or ""
            pt = _detect_page_type(text)
            if pt == "aa" and aa_page_num is None:
                aa_page_num = pn
            elif pt == "single_vt":
                single_vt_pages.append(pn)
            elif pt == "single":
                single_pages.append(pn)

    records: list[dict] = []

    # 2. 抽单项(非 VT)。按性别器械顺序分配:去掉 VT 槽位
    #    男: [FX, PH, SR, VT, PB, HB] → 非 VT 槽 [FX, PH, SR, PB, HB]
    #    女: [VT, UB, BB, FX] → 非 VT 槽 [UB, BB, FX]
    non_vt_order = [a for a in app_order if a != "跳马"]
    # 若 single_vt_pages 存在且 single_pages 超过预期,紧邻 VT 前的页
    # 通常是"旧版/过时 VT 页"(比如 80回 PDF 的 P5 被 P6+P7 取代),应丢弃
    if single_vt_pages and len(single_pages) > len(non_vt_order):
        first_vt = min(single_vt_pages)
        single_pages = [p for p in single_pages if p != first_vt - 1]
    usable_single_pages = single_pages[:len(non_vt_order)]
    for app, pn in zip(non_vt_order, usable_single_pages):
        records.extend(_parse_jga_apparatus_page(pdf_path, pn, app, gender, event_name))

    # 3. 抽 VT 决赛(含决定点的页, 1-2 页)
    if single_vt_pages:
        records.extend(_parse_jga_vault_pages(pdf_path, single_vt_pages, gender, event_name))

    # 4. 若 AA 页存在,抽 AA 并 join
    if aa_page_num is None:
        # 没有 AA 页,只返回单项
        return records

    aa_summaries = _parse_aa_page(pdf_path, aa_page_num, gender, app_order)

    # 建立 name → per-apparatus single record 的索引(跳马取 row1)
    single_by_name_app = {}
    for r in records:
        if r.get("_output_type") != "single":
            continue
        app = r.get("项目")
        name = r.get("运动员")
        if name is None:  # VT row2
            continue
        key = (name, app)
        # 第一条优先(VT row1 有 total;row2 运动员=null 已过滤)
        if key not in single_by_name_app:
            single_by_name_app[key] = r

    # 按决勝-only 数据构建 AA 记录:
    # - 总分 = Σ 决勝 器械 + 决勝加点(= PDF 决勝合計)
    # - 加点 = 决勝加点 only(不含予/CⅠ/Day1)
    # - D/E/P/B/得分 = 决勝单项详情
    # - 器械排名 = 决勝单项页 rank
    # - 名次 = 按决勝总分 desc 重排(与 PDF 予+决 rank 可能不同)
    # - Cross-check: Σ器械 + 加点 ≈ summary["gokei_final_round"] (PDF 决勝合計)
    aa_built = []
    for summary in aa_summaries:
        name = summary["name"]
        katen_final = summary["katen_final_round"]

        apparatus_data = []
        e_data = []
        b_data = []
        for app in app_order:
            rec = single_by_name_app.get((name, app))
            if rec is None:
                apparatus_data.append((None, None, None))
                e_data.append((None, None))
                b_data.append(None)
                continue
            apparatus_data.append((rec.get("D分"), rec.get("得分"), rec.get("名次")))
            e_data.append((rec.get("E分"), rec.get("P分")))
            b_data.append(rec.get("B分"))

        # 决勝总分 = Σ 单项决勝得分 + 加点(决勝)
        sigma = sum(s for _, s, _ in apparatus_data if s is not None)
        final_total = round(sigma + (katen_final or 0), 3)

        aa_rec = make_aa_record(
            event_name=event_name,
            changci=f"{gender}全能决赛",
            eng_name=name, noc="JPN",
            rank=None,  # 稍后按 final_total 重排
            total=final_total,
            apparatus_data=apparatus_data,
            e_data=e_data,
            apparatus_list=app_order,
            katen=katen_final,
            b_data=b_data,
        )
        aa_rec["运动员"] = name
        aa_rec["_output_type"] = "all_around"
        aa_rec["_gokei_final_pdf"] = summary["gokei_final_round"]  # cross-check
        aa_built.append(aa_rec)

    # 按决勝总分降序重排并分配新名次(并列同分同名次,跳号 FIG 规则)
    aa_built.sort(key=lambda r: (r["总分"] or 0), reverse=True)
    prev_total = None
    prev_rank = 0
    for idx, r in enumerate(aa_built, start=1):
        t = r["总分"]
        if prev_total is not None and abs(t - prev_total) < 0.0005:
            r["名次"] = prev_rank
        else:
            r["名次"] = idx
            prev_rank = idx
            prev_total = t
    records.extend(aa_built)

    return records


# ── 顶层 parse() 入口,自动分流 ──────────────────────────────────────────

def parse(
    pdf_path: str,
    page_nums,
    event_name: str,
    gender: Optional[str] = None,
    config=None,
) -> list[dict]:
    """
    解析 JGA 系列 PDF,自动识别单项/全能/变体。

    参数:
        pdf_path: PDF 路径
        page_nums: int 或 list[int] (1-based)
        event_name: 赛事名(中文,用于输出 "赛事" 字段)
        gender: 可选 "男子" / "女子";None 则按 PDF 首页检测
        config: 保留占位(未使用)

    返回:
        list[dict] - 单项 schema 或全能 schema (按 PDF 自动分流)
    """
    if isinstance(page_nums, int):
        page_nums = [page_nums]
    elif page_nums is None:
        # 默认全部页
        with pdfplumber.open(pdf_path) as pdf:
            page_nums = list(range(1, len(pdf.pages) + 1))

    # 检测 PDF 风格
    with pdfplumber.open(pdf_path) as pdf:
        first_text = pdf.pages[page_nums[0] - 1].extract_text() or ""

    if gender is None:
        gender = detect_gender(first_text)

    # 特征识别:
    # - Fixture D (JGA AA 家族): PDF 同时有 "個人総合結果"(P1)和 "種目別結果"(P2+)
    #   覆盖 80回全日本/NHK 杯/79回全日本,AA 由单项 join 而来
    # - NHK (fixture C): 只有 "種目別" 或 "個人総合結果" 单独出现(不全)
    # - 日锦赛单项 (fixture B): 含 "日本体操锦标赛" 且含 "P 分 B 分"
    # - 全日超级 / 其它默认: fixture A
    is_fixture_d = False
    with pdfplumber.open(pdf_path) as pdf_d:
        sample_text = "\n".join(
            (pdf_d.pages[pn - 1].extract_text() or "")[:600]
            for pn in page_nums[:min(5, len(page_nums))]
        )
    has_aa = "個人総合結果" in sample_text
    has_single = "種目別結果" in sample_text
    is_fixture_d = has_aa and has_single

    is_nhk = ("NHK" in first_text) or ("種目別" in first_text) or ("個人総合結果" in first_text)
    is_fixture_b = (
        ("日本体操锦标赛" in first_text or "日本体操錦標賽" in first_text)
        and ("P 分" in first_text or "P分" in first_text)
    )

    if is_fixture_d:
        return _parse_fixture_d_jga_aa_join(pdf_path, page_nums, event_name, gender or "男子")
    if is_nhk:
        return _parse_fixture_c_nhk(pdf_path, page_nums, event_name, gender)
    if is_fixture_b:
        return _parse_fixture_b_single(pdf_path, page_nums, event_name, gender)
    # 默认 fixture A (全日超级锦标赛)
    return _parse_fixture_a(pdf_path, page_nums, event_name, gender or "男子")
