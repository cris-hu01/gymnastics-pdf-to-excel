"""FIG 单项决赛/资格赛 parser — 骨架(config-driven)。

负责解析 Apparatus Final/Qualification 页,按 ``SinglePDFConfig.col_order`` 把
运动员行的数值 token 映射到 D/E/Pen/Bonus/Score/Total 等语义列。
具体每种赛事的列顺序由 ``parsers.configs.*`` 提供。

兼容层:``parsers/fig_single.py`` 是 shim,调用本模块并传默认 config
(Cairo/OMEGA 布局)。
"""

from __future__ import annotations

import re
from typing import Optional

import pdfplumber

from ..common import (
    APPARATUS_EN_TO_CN,
    detect_apparatus,
    detect_gender,
    make_single_record,
    normalize_name,
    normalize_penalty,
)
from ..configs.schema import (
    COL_BONUS,
    COL_D,
    COL_E,
    COL_PEN,
    COL_SCORE,
    COL_TOTAL,
    SinglePDFConfig,
)

# ── 检测 ────────────────────────────────────────────────────────────────────

_FINAL_KEYWORDS = re.compile(
    r"\b(?:Apparatus\s+Finals?|Event\s+Finals?|Finals?)\b",
    re.IGNORECASE,
)
# 资格赛关键词(config 中 allow_qualification=True 时使用)
_QUAL_KEYWORDS = re.compile(
    r"\b(?:Qualifications?|Results?\s+By\s+Apparatus)\b",
    re.IGNORECASE,
)


# 列头 token 到语义列的映射
_HEADER_TOKEN_MAP = {
    # D 分
    "D": COL_D, "D-SCORE": COL_D, "DSCORE": COL_D, "DIFFICULTY": COL_D,
    # E 分
    "E": COL_E, "E-SCORE": COL_E, "ESCORE": COL_E, "EXECUTION": COL_E,
    # 扣分
    "PEN": COL_PEN, "PENALTY": COL_PEN, "P": COL_PEN, "ND": COL_PEN,
    # 奖励
    "BONUS": COL_BONUS, "B": COL_BONUS,
    # 单跳/单项得分
    "SCORE": COL_SCORE,
    # 总分
    "TOTAL": COL_TOTAL,
}


def _infer_col_order_from_header(text: str) -> list[str] | None:
    """从页面文本中找列头行(含换行),推断 col_order。

    找含 "Rank"/"Name"/"NOC" + Total/Score 的那一行 (可能占 2 行),
    对 NOC 之后的 token 查 _HEADER_TOKEN_MAP,返回语义列顺序。
    """
    lines = text.split("\n")
    for i, ln in enumerate(lines):
        u = ln.upper()
        if "RANK" in u and "NAME" in u and "NOC" in u:
            # 同时合并下一行(处理换行的列名 如 "Vault\nScore")
            header_blob = ln + " " + (lines[i + 1] if i + 1 < len(lines) else "")
            # NOC 可能后跟 "Code"(Baku 风格:NOC Code)
            after_noc = re.split(r"\bNOC(?:\s+Code)?\b", header_blob, maxsplit=1, flags=re.IGNORECASE)
            if len(after_noc) < 2:
                continue
            header_part = after_noc[1]
            # 特殊处理:"Vault\nScore" 这类跨行列名 → "VaultScore"
            header_part = re.sub(r"Vault\s+Score", "VaultScore", header_part, flags=re.IGNORECASE)

            tokens = re.findall(r"[A-Za-z][A-Za-z\-]*", header_part)
            col_order: list[str] = []
            seen = set()
            score_pending = False  # 见到 "VaultScore" 要标记为 Score 列
            for t in tokens:
                key_no_dash = t.upper().replace("-", "")
                # 特殊:VaultScore = Score 列
                if key_no_dash == "VAULTSCORE":
                    if COL_SCORE not in seen:
                        col_order.append(COL_SCORE)
                        seen.add(COL_SCORE)
                    continue
                # 忽略 "Vault" 单独出现(器械名,非列)
                if key_no_dash == "VAULT":
                    continue
                col = _HEADER_TOKEN_MAP.get(key_no_dash)
                if col and col not in seen:
                    col_order.append(col)
                    seen.add(col)
            # Baku VT 特殊修正:header 换行导致 "Total" 被先识别,"Score" 后识别,
            # 但数据行实际是 ...Score Total 顺序。VT 页统一:Score 在 Total 之前。
            is_vault_page = bool(re.search(r"\bVault\b", text) and not re.search(r"\bVault\s+Finals\b", text))
            if (is_vault_page and COL_TOTAL in col_order and COL_SCORE in col_order
                    and col_order.index(COL_TOTAL) < col_order.index(COL_SCORE)):
                col_order.remove(COL_SCORE)
                col_order.insert(col_order.index(COL_TOTAL), COL_SCORE)
            # 至少要有 D/E + (Total 或 Score)
            if COL_D in col_order and COL_E in col_order and (COL_TOTAL in col_order or COL_SCORE in col_order):
                return col_order
    return None


def _detect_vault_prefix(text: str, athlete_re: re.Pattern) -> bool:
    """检测 VT 页是否采用 '1'/'2' 行首前缀(Baku/FIG 标准)。

    查看第一个 athlete 行:如果 NOC 之后的第一个 token 是 "1" 且随后还有 >= 4 个数值,
    认为使用前缀。
    """
    lines = text.split("\n")
    for ln in lines:
        m = athlete_re.match(ln.strip())
        if m:
            after = ln[m.end():].split()
            if after and after[0] == "1" and len(after) >= 5:
                # 验证后续是数值
                try:
                    float(after[1].lstrip("!"))
                    return True
                except (ValueError, IndexError):
                    pass
            return False
    return False


def _default_config() -> SinglePDFConfig:
    """Cairo/OMEGA 默认列布局:D E Pen Score Bonus Total。"""
    return SinglePDFConfig(
        name="fig_omega_default",
        col_order=[COL_D, COL_E, COL_PEN, COL_SCORE, COL_BONUS, COL_TOTAL],
        vault_rows_per_athlete=2,
        vault_row_prefix=None,
    )


def _build_athlete_line_re(config: SinglePDFConfig) -> re.Pattern:
    """按 config.noc_pattern 构造运动员行正则。

    允许 1 个或多个姓名 token(PDF 偶尔会丢掉 given name,仅剩 surname)。
    """
    noc = config.noc_pattern
    return re.compile(
        r"^\s*(\d{1,2})\s+(\d{1,4})\s+"
        r"([A-Za-z][\w\-\'\.]*(?:\s+[A-Za-z\-\'\.]+)*)\s+"
        r"(" + noc + r")\s+",
        re.MULTILINE,
    )


def detect(page_text: str, config: Optional[SinglePDFConfig] = None) -> bool:
    """判断该页是否为 FIG 单项决赛/资格赛格式。"""
    if not page_text:
        return False
    # 排除辅助页
    if "Tie Break" in page_text:
        return False
    # Medals standing 页
    if "Medals Standing" in page_text or "Medal Standing" in page_text:
        return False

    cfg = config or _default_config()
    # config 级别的 include/exclude
    for kw in cfg.header_exclude_keywords:
        if kw in page_text:
            return False
    if cfg.header_match_keywords:
        if not all(kw in page_text for kw in cfg.header_match_keywords):
            return False

    has_final = bool(_FINAL_KEYWORDS.search(page_text))
    has_qual = bool(_QUAL_KEYWORDS.search(page_text)) if getattr(cfg, "allow_qualification", False) else False
    has_round = has_final or has_qual
    has_apparatus = any(eng in page_text for eng in APPARATUS_EN_TO_CN)
    athlete_re = _build_athlete_line_re(cfg)
    has_athlete = bool(athlete_re.search(page_text))
    return has_round and has_apparatus and has_athlete


# ── 数值工具 ────────────────────────────────────────────────────────────────

_NUM_RE = re.compile(r"^-?\d+(?:\.\d+)?$")


def _parse_float(s: str) -> Optional[float]:
    # 剥离 FIG 标记:"!" 前缀(score under inquiry)、"*" 后缀(Bonus applied on Vault)
    if not s:
        return None
    if s[0] == "!":
        s = s[1:]
    if s and s[-1] == "*":
        s = s[:-1]
    try:
        if not _NUM_RE.match(s):
            return None
        return float(s)
    except (ValueError, TypeError):
        return None


def _collect_leading_numbers(tokens: list[str]) -> list[float]:
    """从开头收集连续数值 token(遇到非数值 token 停止)。"""
    result = []
    for t in tokens:
        v = _parse_float(t)
        if v is None:
            break
        result.append(v)
    return result


# ── 列映射核心 ───────────────────────────────────────────────────────────────

_REQUIRED_COLS = {COL_D, COL_E}
_OPTIONAL_SMALL_COLS = {COL_PEN, COL_BONUS}


def _map_tokens_to_cols(
    values: list[float],
    config: SinglePDFConfig,
    expect_total: bool = True,
) -> Optional[dict]:
    """按 config.col_order 把数值 token 列表映射到语义列。

    设计:col_order **就是声明**。解析时:
    - "大"值(>= 10) 对应 Score/Total 这两个大分(按 col_order 中出现顺序)
    - "小"值(< 10) 对应 D/E/Pen/Bonus 这四类(按 col_order 中声明的子顺序)
    - 可选列(Pen/Bonus) 在 value 不足时可跳过(用值域判别:D/E 通常 >= 2,Pen/Bonus 通常 < 2)
    - 必填列(D/E)永远要填

    返回 dict,keys 是 6 个语义列。若必填不齐或 expect_total 时 Total 缺失,返回 None。
    """
    if len(values) < 2:
        return None

    threshold = 10.0  # Score/Total 是 >= 10,其余都 < 10
    small_threshold = config.pen_bonus_abs_max

    col_order = config.col_order

    # 先截断 Total 之后的尾部 token(典型 FIG 页在 Total 后还带 QualRank/StartOrder)。
    # 放在 fast path 之前,避免尾部整数被误当作 Bonus/Total。
    # 策略:
    # (1) 优先找最右侧的"小数型"score(>= threshold 且非整数)—— 真实体操总分几乎总带小数
    # (2) 如果没有小数型 score(如 Ou Yushan BB 13.000 恰为整数),则只剥 < threshold 的尾部小整数,
    #     保留最后一个 ≥ threshold 的值(可以是整数 Total)
    if expect_total:
        rightmost_float_score = None
        for i in range(len(values) - 1, -1, -1):
            v = values[i]
            if v >= threshold and v != int(v):
                rightmost_float_score = i
                break
        if rightmost_float_score is not None:
            values = values[: rightmost_float_score + 1]
        else:
            # 无小数型 score:剥尾部整数(rank/order),只在**多于 col_order 列数**时剥离。
            # 防止 clean 行(如 Osijek UB `D E ND Total = 5.6 6.7 0.3 12.000`)的
            # 整数 Total 被误当 rank 剥掉。Cairo 的 QualRank/StartOrder 尾部因
            # values 多于 col_order 仍会被剥。
            while (len(values) > max(3, len(col_order))
                   and values[-1] == int(values[-1])
                   and values[-1] < 30):  # rank 最大通常 ~30
                values = values[:-1]
        if len(values) < 2:
            return None

    # ── Fast path:tokens 数与 col_order 完全匹配时严格按位置映射 ──
    # 处理异常 Total(如巴库女 Heron 跳马 Total=6.216 < 10 因第 2 跳 0 分)
    if len(values) == len(col_order):
        result = {c: None for c in [COL_D, COL_E, COL_PEN, COL_BONUS, COL_SCORE, COL_TOTAL]}
        for col, v in zip(col_order, values):
            if col == COL_PEN:
                result[COL_PEN] = -abs(v) if v != 0 else None
            elif col == COL_BONUS:
                result[COL_BONUS] = v if v != 0 else None
            else:
                result[col] = v
        if result[COL_D] is not None and result[COL_E] is not None:
            if expect_total and COL_TOTAL in col_order and result[COL_TOTAL] is None:
                pass  # fall through
            elif not expect_total and COL_SCORE in col_order and result[COL_SCORE] is None:
                pass
            else:
                return result

    # ── Slow path:按值域启发式分配 ──
    # values 已在函数开头被截断至 Total(最后一个 big)之前
    big_cols_in_order = [c for c in col_order if c in (COL_SCORE, COL_TOTAL)]
    other_cols_in_order = [c for c in col_order if c in (COL_D, COL_E, COL_PEN, COL_BONUS)]

    big_values = [v for v in values if v >= threshold]
    small_values = [v for v in values if v < threshold]

    result: dict = {c: None for c in [COL_D, COL_E, COL_PEN, COL_BONUS, COL_SCORE, COL_TOTAL]}

    # 映射大分
    # - expect_total:最后一个大 = Total,倒数第二大 = Score(若 col_order 有 Score)
    # - not expect_total(跳马第2行):最后一个大 = Score
    if big_values:
        if expect_total:
            if COL_TOTAL in col_order:
                result[COL_TOTAL] = big_values[-1]
            if COL_SCORE in col_order and len(big_values) >= 2:
                result[COL_SCORE] = big_values[-2]
        else:
            if COL_SCORE in col_order:
                result[COL_SCORE] = big_values[-1]
            elif COL_TOTAL in col_order:
                result[COL_TOTAL] = big_values[-1]

    # 映射小分 — 贪心按 col_order 声明位置消费 small_values
    vi = 0
    for col in other_cols_in_order:
        if vi >= len(small_values):
            break
        val = small_values[vi]
        # 可选列但值处于 D/E 范围 → 跳过该列
        if col in _OPTIONAL_SMALL_COLS and abs(val) >= small_threshold:
            continue
        # 填入
        if col == COL_PEN:
            result[COL_PEN] = -abs(val) if val != 0 else None
        elif col == COL_BONUS:
            result[COL_BONUS] = val if val != 0 else None
        else:
            result[col] = val
        vi += 1

    # 单中间值歧义消解(Pen vs Bonus):仅在出现"只 assign 到 Pen 或 Bonus 之一"时
    # 用 arithmetic 尝试纠正(D+E+m ≈ Score/Total → Bonus;D+E-m ≈ ... → Pen)
    d = result[COL_D]
    e = result[COL_E]
    if d is not None and e is not None:
        # 如果仅一个小数值被 assign 到 Pen/Bonus 之一,且另一个是 None,尝试用算术判定
        ref = result[COL_SCORE] if result[COL_SCORE] is not None else result[COL_TOTAL]
        if ref is not None:
            # 情况 A:Pen 有值 Bonus 无,但实际应为 Bonus
            if result[COL_PEN] is not None and result[COL_BONUS] is None:
                p = result[COL_PEN]  # 负值
                m = abs(p)
                if abs(d + e + m - ref) < 0.05 and abs(d + e - m - ref) > 0.05:
                    result[COL_PEN] = None
                    result[COL_BONUS] = m
            # 情况 B:Bonus 有值 Pen 无,但应为 Pen
            elif result[COL_BONUS] is not None and result[COL_PEN] is None:
                b = result[COL_BONUS]
                if abs(d + e - b - ref) < 0.05 and abs(d + e + b - ref) > 0.05:
                    result[COL_BONUS] = None
                    result[COL_PEN] = -abs(b) if b != 0 else None

    # ── DNF/弃跳救援:leading 全 0 行(如 Asato Keisuke 第 1 跳失败 "0.000 0.000 0.000")──
    # 特征:原 values 前 3 个都是 0(D=0、E=0、Score=0),之后可能有 QualScore/QualRank 等尾部 noise
    # 这类合法 DNF 行不应被丢弃 —— 用户需要知道该运动员参赛了但第 N 跳归零
    # 注意:第 1 跳 balk 但两跳聚合 Total 仍可能 > 0(如 Asato (0+13.2)/2=6.6),
    # 从 values[3:] 里找第一个非整数浮点作为 Total,否则回退到 0.
    if (result[COL_D] is None or result[COL_D] == 0) and \
       (result[COL_E] is None or result[COL_E] == 0) and \
       len(values) >= 3 and all(v == 0 for v in values[:3]):
        result[COL_D] = 0.0
        result[COL_E] = 0.0
        if COL_SCORE in col_order:
            result[COL_SCORE] = 0.0
        aggregate_total = 0.0
        for v in values[3:]:
            if v != int(v):  # 非整数浮点(排除 rank/order 整数)
                aggregate_total = v
                break
        if expect_total and COL_TOTAL in col_order:
            result[COL_TOTAL] = aggregate_total
        return result

    # 合法性检查
    if result[COL_D] is None or result[COL_E] is None:
        return None
    if expect_total and COL_TOTAL in col_order and result[COL_TOTAL] is None:
        return None
    if not expect_total and COL_SCORE in col_order and result[COL_SCORE] is None:
        return None

    return result


# ── 主解析 ──────────────────────────────────────────────────────────────────

def _is_vault(apparatus: str) -> bool:
    return apparatus == "跳马"


def _strip_tail_markers(tokens: list[str], config: SinglePDFConfig) -> list[str]:
    """剥离尾部的资格/备注标记(Q/R1/NR 等)。"""
    qm = set(config.qual_markers)
    while tokens and tokens[-1] in qm:
        tokens = tokens[:-1]
    return tokens


def parse(
    pdf_path: str,
    page_num: int,
    event_name: str,
    gender: Optional[str] = None,
    config: Optional[SinglePDFConfig] = None,
) -> list[dict]:
    """解析一页单项决赛/资格赛。

    Parameters
    ----------
    pdf_path
        PDF 路径
    page_num
        1-based 页码
    event_name
        中文赛事名
    gender
        '男子'/'女子',None 则自动检测
    config
        ``SinglePDFConfig``,None 则使用 Cairo 默认布局
    """
    cfg = config or _default_config()
    athlete_re = _build_athlete_line_re(cfg)

    with pdfplumber.open(pdf_path) as pdf:
        page = pdf.pages[page_num - 1]
        text = page.extract_text() or ""

    # 自动从列头推断 col_order(比 config 更精准,per-page);失败时用 config.col_order
    inferred_cols = _infer_col_order_from_header(text)
    vault_prefix_detected = _detect_vault_prefix(text, athlete_re)
    # 始终覆写 vault_row_prefix(独立于 col_order 推断);col_order 仅在推断成功时覆写
    new_prefix = "1" if vault_prefix_detected else cfg.vault_row_prefix
    # VT 默认列布局应无 Bonus(否则尾部 QualRank/StartOrder 会被塞入 Bonus 列)
    is_vault_local = (detect_apparatus(text) == "跳马")
    effective_col_order = inferred_cols if inferred_cols else cfg.col_order
    if is_vault_local and not inferred_cols and COL_BONUS in effective_col_order:
        effective_col_order = [c for c in effective_col_order if c != COL_BONUS]
    if inferred_cols or new_prefix != cfg.vault_row_prefix or effective_col_order != cfg.col_order:
        cfg = SinglePDFConfig(
            name=f"{cfg.name}+auto",
            header_match_keywords=cfg.header_match_keywords,
            header_exclude_keywords=cfg.header_exclude_keywords,
            col_order=effective_col_order,
            noc_pattern=cfg.noc_pattern,
            vault_rows_per_athlete=cfg.vault_rows_per_athlete,
            vault_row_prefix=new_prefix,
            pen_bonus_abs_max=cfg.pen_bonus_abs_max,
            qual_markers=cfg.qual_markers,
            changci_suffix=cfg.changci_suffix,
            allow_qualification=getattr(cfg, "allow_qualification", False),
        )

    if not gender:
        gender = detect_gender(text) or "未知"
    apparatus = detect_apparatus(text) or "未知"
    is_vault = _is_vault(apparatus)

    # 场次后缀:默认"决赛"(兼容 ground truth 命名);若 config 指定 suffix,优先用
    suffix = getattr(cfg, "changci_suffix", None) or "决赛"
    changci = f"{gender}{apparatus}{suffix}" if gender != "未知" else f"{apparatus}{suffix}"

    lines = text.split("\n")
    records: list[dict] = []

    i = 0
    while i < len(lines):
        line = lines[i].strip()
        m = athlete_re.match(line)
        if not m:
            i += 1
            continue

        rank = int(m.group(1))
        raw_name = m.group(3).strip()
        noc = m.group(4).strip()
        eng_name = normalize_name(raw_name)

        # NOC 之后的 tokens
        remainder = line[m.end():].strip()
        tokens = remainder.split()
        tokens = _strip_tail_markers(tokens, cfg)

        # 跳马前缀 "1"(第 1 跳)—— 第 2 跳的前缀 "2" 在后续行中检测
        if is_vault and cfg.vault_row_prefix == "1" and tokens and tokens[0] == "1":
            tokens = tokens[1:]

        values = _collect_leading_numbers(tokens)

        if is_vault:
            # 第 1 行:有 Total(两跳平均)
            parsed1 = _map_tokens_to_cols(values, cfg, expect_total=True)
            if parsed1 is None:
                i += 1
                continue

            records.append(make_single_record(
                event_name=event_name,
                changci=changci,
                eng_name=eng_name,
                apparatus=apparatus,
                d=parsed1[COL_D],
                e=parsed1[COL_E],
                pen=parsed1[COL_PEN],
                bonus=parsed1[COL_BONUS],
                total=parsed1[COL_TOTAL],
                vault_score=parsed1[COL_SCORE],
                rank=rank,
                noc=noc,
            ))

            i += 1

            # 第 2 行(若 vault_rows_per_athlete == 2)
            if cfg.vault_rows_per_athlete >= 2 and i < len(lines):
                line2 = lines[i].strip()
                tokens2 = line2.split()
                tokens2 = _strip_tail_markers(tokens2, cfg)
                # Baku 风格:第 2 跳以 "2" 开头
                if cfg.vault_row_prefix == "1" and tokens2 and tokens2[0] == "2":
                    tokens2 = tokens2[1:]
                elif cfg.vault_row_prefix == "2" and tokens2 and tokens2[0] == "2":
                    tokens2 = tokens2[1:]
                values2 = _collect_leading_numbers(tokens2)
                # 第 2 行判定:不能被下一个 athlete 行拿去
                if values2 and not athlete_re.match(line2):
                    parsed2 = _map_tokens_to_cols(values2, cfg, expect_total=False)
                    if parsed2 is not None and parsed2[COL_SCORE] is not None:
                        # VT 第 2 行只含本跳分,Total(均分)不重复填
                        records.append(make_single_record(
                            event_name=event_name,
                            changci=changci,
                            eng_name=eng_name,
                            apparatus=apparatus,
                            d=parsed2[COL_D],
                            e=parsed2[COL_E],
                            pen=parsed2[COL_PEN],
                            bonus=parsed2[COL_BONUS],
                            total=None,
                            vault_score=parsed2[COL_SCORE],
                            rank=rank,
                            noc=noc,
                        ))
                        i += 1
        else:
            parsed = _map_tokens_to_cols(values, cfg, expect_total=True)
            if parsed is None:
                i += 1
                continue
            records.append(make_single_record(
                event_name=event_name,
                changci=changci,
                eng_name=eng_name,
                apparatus=apparatus,
                d=parsed[COL_D],
                e=parsed[COL_E],
                pen=parsed[COL_PEN],
                bonus=parsed[COL_BONUS],
                total=parsed[COL_TOTAL],
                vault_score=None,
                rank=rank,
                noc=noc,
            ))
            i += 1

    return records
