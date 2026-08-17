"""
FIG 团体决赛 parser -- 解析 FIG 格式的 Team Final 页面。

核心难点：运动员可能只参加部分器械，纯文本无法确定分数属于哪个器械。
使用 pdfplumber extract_words() 获取 x 坐标，通过最近邻匹配到队伍汇总行的列锚点。
"""

import re
import pdfplumber

from .common import (
    detect_gender,
    get_apparatus_order,
    noc_to_chinese,
    normalize_name,
    normalize_penalty,
    split_d_score_pair,
)

# ── 检测 ────────────────────────────────────────────────────────────────────

_TEAM_KEYWORDS = re.compile(
    r"\b(?:Team|Par\s+[eé]quipes|団体)\b", re.IGNORECASE
)
_FINAL_KEYWORDS = re.compile(
    r"\b(?:Final|[Ff]inale|決勝)\b", re.IGNORECASE
)
# 队伍汇总行：rank NOC - Country score(rank) ... total
_TEAM_LINE_RE = re.compile(
    r"^\s*(\d{1,2})\s+([A-Z]{3})\s+-\s+(.+?)\s+"
    r"(\d+\.\d+\(\d+\)(?:\s+\d+\.\d+\(\d+\))+)\s+"
    r"(\d+\.\d+)\s*$",
    re.MULTILINE,
)
# 运动员 D 行：bibNAME Given D d_score_pairs...
_ATHLETE_D_RE = re.compile(
    r"^(\d{1,4})([A-Za-z][A-Za-z\-\']+(?:\s+[A-Za-z\-\'\.]+)*)\s+D(?:\s|$)"
)
# E 行(替补运动员行只有孤零零一个 E 字母,后面无分数)
_E_LINE_RE = re.compile(r"^\s*E(?:\s|$)")


def detect(page_text: str) -> bool:
    """判断该页是否为 FIG 团体决赛格式。"""
    if not page_text:
        return False
    has_team = bool(_TEAM_KEYWORDS.search(page_text))
    has_final = bool(_FINAL_KEYWORDS.search(page_text))
    has_team_line = bool(_TEAM_LINE_RE.search(page_text))
    return has_team and has_final and has_team_line


# ── x 坐标映射 ──────────────────────────────────────────────────────────────

def _get_column_anchors(words: list[dict], team_line_y: float,
                        apparatus_count: int, y_tol: float = 3.0) -> list[float]:
    """
    从队伍汇总行的 extract_words 中提取器械列 x_center 锚点。

    在 team_line_y 附近找 score(rank) 模式的 word，取其 x_center。
    """
    score_rank_re = re.compile(r"^\d+\.\d+\(\d+\)$")
    candidates = []
    for w in words:
        if abs(w["top"] - team_line_y) <= y_tol and score_rank_re.match(w["text"]):
            x_center = (w["x0"] + w["x1"]) / 2
            candidates.append(x_center)
    candidates.sort()
    if len(candidates) == apparatus_count:
        return candidates
    # 如果数量不对，尝试放宽 y_tol
    if len(candidates) < apparatus_count and y_tol < 100:
        return _get_column_anchors(words, team_line_y, apparatus_count, y_tol + 3)
    # 数量不够或太多，返回已有的
    return candidates[:apparatus_count] if candidates else []


def _nearest_apparatus(x_center: float, anchors: list[float],
                       app_order: list[str]) -> str:
    """x 坐标最近邻 -> 器械名。"""
    dists = [abs(x_center - a) for a in anchors]
    return app_order[dists.index(min(dists))]


def _nearest_apparatus_idx(x_center: float, anchors: list[float]) -> int:
    """x 坐标最近邻 -> 器械列索引。"""
    dists = [abs(x_center - a) for a in anchors]
    return dists.index(min(dists))


# ── 行提取辅助 ──────────────────────────────────────────────────────────────

def _words_on_line(words: list[dict], target_y: float,
                   y_tol: float = 3.0) -> list[dict]:
    """获取指定 y 附近的所有 word，按 x0 排序。"""
    result = [w for w in words if abs(w["top"] - target_y) <= y_tol]
    result.sort(key=lambda w: w["x0"])
    return result


def _find_team_summary_y(words: list[dict], rank_text: str, noc_text: str,
                         y_tol: float = 3.0) -> float | None:
    """找到队伍汇总行的 y 坐标。"""
    for w in words:
        if w["text"] == rank_text:
            # 在同一 y 行找 NOC
            for w2 in words:
                if (abs(w2["top"] - w["top"]) <= y_tol
                        and w2["text"] == noc_text
                        and w2["x0"] > w["x0"]):
                    return w["top"]
    return None


# ── 解析队伍汇总行 ──────────────────────────────────────────────────────────

_SCORE_RANK_PATTERN = re.compile(r"^(\d+\.\d+)\((\d+)\)$")


def _parse_team_summary(line: str, app_order: list[str]) -> dict | None:
    """
    解析队伍汇总文本行。
    返回 {rank, noc, country, apparatus_scores: {app: (score, rank)}, total}
    """
    m = _TEAM_LINE_RE.match(line.strip())
    if not m:
        return None
    rank = int(m.group(1))
    noc = m.group(2)
    country = m.group(3).strip()
    scores_text = m.group(4)
    total = float(m.group(5))

    score_tokens = scores_text.strip().split()
    if len(score_tokens) != len(app_order):
        return None

    apparatus_scores = {}
    for i, token in enumerate(score_tokens):
        sm = _SCORE_RANK_PATTERN.match(token)
        if sm:
            apparatus_scores[app_order[i]] = (float(sm.group(1)), int(sm.group(2)))

    return {
        "rank": rank,
        "noc": noc,
        "country": country,
        "apparatus_scores": apparatus_scores,
        "total": total,
    }


# ── 解析运动员 D+E 行（使用 x 坐标） ──────────────────────────────────────

def _parse_athlete_d_line(line_words: list[dict], anchors: list[float],
                          app_order: list[str]) -> dict:
    """
    解析运动员 D 行 words -> {app: {"d": float, "score": float}}

    line_words: 该 y 行的所有 word（按 x0 排序）

    两种常见形态:
    - 粘连: 单个 word 形如 '5.60013.666' (D=5.6, score=13.666),score>=10
    - 分离: 两个相邻 word 形如 '4.200' '9.600' (D<10 且 score<10,失误低分)
            或 '0.000' '0.000' (未完成项目)
    """
    result = {}
    consumed_ids = set()

    # 第一轮: 识别粘连 D+score pair
    for idx, w in enumerate(line_words):
        pair = split_d_score_pair(w["text"])
        if pair:
            d_val, score_val = pair
            x_center = (w["x0"] + w["x1"]) / 2
            app = _nearest_apparatus(x_center, anchors, app_order)
            result[app] = {"d": d_val, "score": score_val}
            consumed_ids.add(idx)

    # 第二轮: 识别分离的 D / score 数字对
    # 收集未消费的单 float token (形如 X.XXX),按 x 排序
    remaining = []
    for idx, w in enumerate(line_words):
        if idx in consumed_ids:
            continue
        text = w["text"]
        if text == "D":
            continue
        try:
            val = float(text)
        except ValueError:
            continue
        # 只接受形如 X.XXX 的 5 char 数字(D/score token 典型长度)
        if not re.match(r"^\d+\.\d{1,3}$", text):
            continue
        x_center = (w["x0"] + w["x1"]) / 2
        remaining.append((x_center, val, idx))

    remaining.sort(key=lambda t: t[0])

    # 两两配对: (D, score) —— D 的 x 更靠左; score 通常是下一个 token
    i = 0
    while i + 1 < len(remaining):
        x_d, d_val, _ = remaining[i]
        x_s, score_val, _ = remaining[i + 1]
        # D 必须 < 10; score 可 < 10(失误)也可 >=10
        if d_val < 10 and (x_s - x_d) < 40:  # 同一器械内的两个数字距离通常 < 40
            # 以 D 的 x 映射器械
            app = _nearest_apparatus(x_d, anchors, app_order)
            # 如果该器械已经被粘连 pair 填过,跳过,避免覆盖
            if app not in result:
                result[app] = {"d": d_val, "score": score_val}
            i += 2
        else:
            i += 1

    return result


def _parse_athlete_e_line(line_words: list[dict], anchors: list[float],
                          app_order: list[str]) -> dict:
    """
    解析运动员 E 行 words -> {app: {"e": float, "pen": float|None}}

    P 值（负数）不按自身 x 坐标映射，而是归属于前一个 E 值对应的器械。
    """
    result = {}
    last_app = None

    for w in line_words:
        text = w["text"]
        # 跳过 E 标签
        if text == "E":
            continue
        try:
            val = float(text)
        except ValueError:
            continue

        if val < 0:
            # P 值：归属于前一个 E 值的器械
            if last_app is not None:
                if last_app not in result:
                    result[last_app] = {"e": None, "pen": None}
                result[last_app]["pen"] = val
            # P 值不更新 last_app
        elif val >= 1.0:
            # E 值：按 x 坐标映射
            x_center = (w["x0"] + w["x1"]) / 2
            app = _nearest_apparatus(x_center, anchors, app_order)
            if app not in result:
                result[app] = {"e": None, "pen": None}
            result[app]["e"] = val
            last_app = app
        else:
            # 小正数（< 1.0），可能也是 P 值（如 0.1, 0.3）
            # 但在 E 行中，如果值 < 1.0 且前面有 E 值，当作 P
            if last_app is not None:
                if last_app not in result:
                    result[last_app] = {"e": None, "pen": None}
                result[last_app]["pen"] = -abs(val)
            # 不更新 last_app

    return result


# ── 运动员行识别 ────────────────────────────────────────────────────────────

def _extract_athlete_name(text: str):
    """
    从 'bibNAME Given' 格式提取 (bib, raw_name)。
    bib 和姓之间没有空格。
    """
    m = re.match(r"^(\d{1,4})([A-Z][A-Za-z\-\']+)$", text)
    if m:
        return m.group(1), m.group(2)
    return None, None


# ── 主解析 ──────────────────────────────────────────────────────────────────

def parse(
    pdf_path: str,
    page_nums: list[int],
    event_name: str,
    gender: str = None,
    config=None,
) -> list[dict]:
    """
    解析 FIG 团体决赛页面。

    Parameters
    ----------
    pdf_path : str
        PDF 文件路径
    page_nums : list[int]
        1-based 页码列表（团体通常 2 页）
    event_name : str
        赛事名称
    gender : str, optional
        性别（'男子'/'女子'），None 则自动检测
    config : TeamPDFConfig, optional
        列布局配置(未来扩展用,目前默认 FIG 标准布局)
    """
    records: list[dict] = []

    with pdfplumber.open(pdf_path) as pdf:
        # 首先检测性别
        if not gender:
            first_page = pdf.pages[page_nums[0] - 1]
            text0 = first_page.extract_text() or ""
            gender = detect_gender(text0) or "男子"

        app_order = get_apparatus_order(gender)
        apparatus_count = len(app_order)
        changci = f"{gender}团体决赛"

        for page_num in page_nums:
            page = pdf.pages[page_num - 1]
            text = page.extract_text() or ""
            words = page.extract_words()
            lines = text.split("\n")

            # 按 y 对 words 建索引（方便后续查找）
            # 收集所有独特 y 值
            all_y = sorted(set(round(w["top"], 1) for w in words))

            # 找所有队伍汇总行和运动员行
            i = 0
            while i < len(lines):
                line = lines[i].strip()

                # ── 队伍汇总行 ──
                team = _parse_team_summary(line, app_order)
                if team:
                    # 找该行在 words 中的 y 坐标
                    team_y = _find_team_summary_y(
                        words, str(team["rank"]), team["noc"]
                    )
                    if team_y is None:
                        # 备选：通过 score(rank) 模式寻找
                        score_rank_re = re.compile(r"^\d+\.\d+\(\d+\)$")
                        for w in words:
                            if score_rank_re.match(w["text"]):
                                line_words = _words_on_line(words, w["top"])
                                sr_count = sum(
                                    1 for lw in line_words
                                    if score_rank_re.match(lw["text"])
                                )
                                if sr_count == apparatus_count:
                                    team_y = w["top"]
                                    break

                    anchors = (
                        _get_column_anchors(words, team_y, apparatus_count)
                        if team_y is not None
                        else []
                    )

                    # 构造队伍汇总记录（宽表）
                    team_record = {
                        "赛事": event_name,
                        "场次": changci,
                        "国家": noc_to_chinese(team["noc"]),
                        "运动员": None,
                        "英文名": None,
                        "名次": team["rank"],
                        "总分": team["total"],
                    }
                    for app in app_order:
                        if app in team["apparatus_scores"]:
                            score, rank = team["apparatus_scores"][app]
                            team_record[f"{app}得分"] = score
                            team_record[f"{app}排名"] = rank
                        else:
                            team_record[f"{app}得分"] = None
                            team_record[f"{app}排名"] = None
                        # 队伍行不需要 D/E/P/B 分
                        team_record[f"{app}D分"] = None
                        team_record[f"{app}E分"] = None
                        team_record[f"{app}P分"] = None
                        team_record[f"{app}B分"] = None
                    records.append(team_record)

                    # ── 解析该队下的运动员行 ──
                    current_noc = team["noc"]
                    i += 1

                    while i < len(lines):
                        aline = lines[i].strip()

                        # 遇到下一个队伍汇总行，退出内循环
                        if _TEAM_LINE_RE.match(aline):
                            break

                        # 跳过非运动员行
                        am = _ATHLETE_D_RE.match(aline)
                        if not am:
                            i += 1
                            continue

                        # 提取运动员名字
                        # bib 和名字粘连在第一个 word 中
                        bib_str = am.group(1)
                        name_part = am.group(2).strip()
                        # 后续名字部分在 D 标签之前
                        rest = aline[am.start(2) + len(am.group(2)):].strip()
                        # rest 以 "D " 开头
                        raw_name = name_part
                        # 如果名字只有姓，需要从行中提取 given name
                        # 完整正则解析：bib SURNAME Given D ...
                        full_m = re.match(
                            r"^\d{1,4}([A-Z][A-Za-z\-\']+(?:\s+[A-Za-z\-\'\.]+)*)\s+D(?:\s|$)",
                            aline
                        )
                        if full_m:
                            raw_name = full_m.group(1).strip()

                        eng_name = normalize_name(raw_name)

                        # 找 D 行 y 坐标：在 words 中找包含 bibSURNAME 的 word
                        bib_name_key = bib_str + raw_name.split()[0]
                        d_line_y = None
                        for w in words:
                            if w["text"].startswith(bib_name_key[:6]):
                                d_line_y = w["top"]
                                break

                        # 如果没找到，尝试用粘连数字找
                        if d_line_y is None:
                            # 在 D 行上找 D 标签
                            for w in words:
                                if (w["text"] == "D"
                                        and w not in []):
                                    # 检查同一行是否有粘连数字
                                    nearby = _words_on_line(words, w["top"])
                                    has_pair = any(
                                        split_d_score_pair(nw["text"])
                                        for nw in nearby
                                    )
                                    if has_pair:
                                        d_line_y = w["top"]
                                        # 需要验证这一行还没被处理过
                                        break

                        # D 行解析
                        d_data = {}
                        if d_line_y is not None and anchors:
                            d_words = _words_on_line(words, d_line_y)
                            d_data = _parse_athlete_d_line(
                                d_words, anchors, app_order
                            )

                        # E 行解析：D 行下方的 E 行
                        e_data = {}
                        i += 1
                        if i < len(lines):
                            eline = lines[i].strip()
                            if _E_LINE_RE.match(eline):
                                # 找 E 行的 y 坐标
                                if d_line_y is not None:
                                    # E 行 y 通常在 D 行 y + 7~10
                                    e_line_y = None
                                    for w in words:
                                        if (w["text"] == "E"
                                                and w["top"] > d_line_y
                                                and w["top"] < d_line_y + 15):
                                            e_line_y = w["top"]
                                            break
                                    if e_line_y is not None and anchors:
                                        e_words = _words_on_line(
                                            words, e_line_y
                                        )
                                        e_data = _parse_athlete_e_line(
                                            e_words, anchors, app_order
                                        )
                                i += 1

                        # 构造运动员记录（宽表）
                        athlete_record = {
                            "赛事": event_name,
                            "场次": changci,
                            "国家": noc_to_chinese(current_noc),
                            "运动员": None,
                            "英文名": eng_name,
                            "名次": None,
                            "总分": None,
                        }
                        for app in app_order:
                            d_info = d_data.get(app)
                            e_info = e_data.get(app)
                            athlete_record[f"{app}D分"] = (
                                d_info["d"] if d_info else None
                            )
                            athlete_record[f"{app}E分"] = (
                                e_info["e"] if e_info else None
                            )
                            pen = e_info["pen"] if e_info else None
                            athlete_record[f"{app}P分"] = (
                                normalize_penalty(pen) if pen is not None
                                else None
                            )
                            athlete_record[f"{app}B分"] = None
                            athlete_record[f"{app}得分"] = (
                                d_info["score"] if d_info else None
                            )
                            athlete_record[f"{app}排名"] = None
                        records.append(athlete_record)

                    continue  # 不要 i += 1，内循环已经推进了 i

                i += 1

    return records
