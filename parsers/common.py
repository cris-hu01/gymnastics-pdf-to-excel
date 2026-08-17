"""
公共工具库 — 所有 parser 共享的函数。

职责：英文名归一、NOC→中文映射、P分归一、D+score 拆分、性别/器械检测、记录构造。
"""

import json
import re
from pathlib import Path
from typing import Optional

# ── NOC 映射 ─────────────────────────────────────────────────────────────

_NOC_MAP_PATH = Path(__file__).parent.parent / "assets" / "noc_mapping.json"
_NOC_MAP = json.loads(_NOC_MAP_PATH.read_text(encoding="utf-8"))
# 补充常见但 noc_mapping.json 未收录的代码
_NOC_MAP.update({
    "ROC": "俄罗斯", "RGF": "俄罗斯", "AIN": "俄罗斯",
    "IRL": "爱尔兰", "SRB": "塞尔维亚", "VIE": "越南",
    "GEO": "格鲁吉亚", "NGR": "尼日利亚", "ALB": "阿尔巴尼亚",
    "QAT": "卡塔尔", "KUW": "科威特", "BRN": "巴林",
    "TUN": "突尼斯", "DOM": "多米尼加", "ECU": "厄瓜多尔",
    "PAR": "巴拉圭", "URU": "乌拉圭", "BOL": "玻利维亚",
    "MLT": "马耳他", "PHI": "菲律宾", "PAN": "巴拿马",
    "PAK": "巴基斯坦", "LAT": "拉脱维亚", "LTU": "立陶宛",
    "EST": "爱沙尼亚", "ISR": "以色列", "MEX": "墨西哥",
    "HAI": "海地",
})


def noc_to_chinese(code: str) -> str:
    """NOC 3字母码 → 中文国名。未映射则原样返回。"""
    return _NOC_MAP.get(code.strip(), code.strip())


# ── 英文名归一 ───────────────────────────────────────────────────────────

_PARTICLES = {"van", "von", "de", "der", "du", "le", "la", "da", "dos",
              "al", "di", "el", "bin", "del", "delle"}


_COMMON_SHORT_SURNAMES = {"LI", "DI", "VI", "MI", "LU", "MA", "DU", "LI", "HE", "XU", "YU", "WU", "XI", "JI"}


def _is_caps_surname_token(t: str) -> bool:
    """判断是否是"姓氏式"全大写 token。

    规则:
    - 必须全英文字母且全大写(允许连字符,如 SCHAEFER-BETZ、O'CONNOR)
    - 长度 ≥ 2
    - 纯罗马数字 pattern(如 II/III/IV)一般**不**算姓,但中文两字母姓(LI/WU/MA 等)是姓不是罗马数字
    """
    if not t:
        return False
    # 复合姓:SCHAEFER-BETZ / O'CONNOR —— 剥离连字符和撇号后再判断
    cleaned = t.replace('-', '').replace("'", '')
    if not cleaned.isalpha():
        return False
    if cleaned != cleaned.upper():
        return False
    if len(cleaned) < 2:
        return False
    if re.match(r'^[IVXLCDM]+$', cleaned) and cleaned not in _COMMON_SHORT_SURNAMES:
        return False
    return True


def normalize_name(raw: str) -> str:
    """
    将 PDF 的运动员姓名规范化为 'Surname Given' Title Case。

    覆盖 3 种 PDF 书写习惯:
    - **前导全大写姓**:`LI Hongyan`, `HASHIMOTO Daiki`    → `Li Hongyan`
    - **尾部全大写姓**:`Hongyan LI`, `Karl Jahrel YULO`   → `Li Hongyan`, `Yulo Karl Jahrel`
    - **已规范格式**:`Li Hongyan`                        → `Li Hongyan`

    规则:
    - 小写粒子 (van/de/der/...) 保留小写,归到姓一侧
    - 罗马数字 (II/III/IV) 保持全大写
    """
    if not raw or not raw.strip():
        return raw or ""
    raw = raw.strip()
    parts = raw.split()
    if not parts:
        return raw

    # 1) 检测前导全大写姓(可选前置粒子)
    lead_end = 0
    # 前置粒子
    while lead_end < len(parts) and parts[lead_end].lower() in _PARTICLES:
        lead_end += 1
    # 连续全大写
    lead_cap_start = lead_end
    while lead_end < len(parts) and _is_caps_surname_token(parts[lead_end]):
        lead_end += 1

    has_leading_caps = lead_end > lead_cap_start

    # 2) 检测尾部全大写姓
    tail_start = len(parts)
    while tail_start > 0 and _is_caps_surname_token(parts[tail_start - 1]):
        tail_start -= 1
    # 尾部粒子(少见,保留对称性)
    while tail_start > 0 and parts[tail_start - 1].lower() in _PARTICLES:
        tail_start -= 1

    has_trailing_caps = tail_start < len(parts) and not has_leading_caps

    def fmt(p: str) -> str:
        if p.lower() in _PARTICLES:
            return p.lower()
        # 罗马数字后缀保持全大写(II/III/IV/V...)
        if re.match(r'^[IVXLCDM]+$', p) and p not in _COMMON_SHORT_SURNAMES:
            return p
        return p.title() if p == p.upper() else p

    if has_leading_caps:
        surname = parts[:lead_end]
        given = parts[lead_end:]
    elif has_trailing_caps:
        surname = parts[tail_start:]
        given = parts[:tail_start]
    else:
        # 两端都无全大写,假定已是 Title Case
        return " ".join(fmt(p) for p in parts)

    result = [fmt(p) for p in surname] + [fmt(p) for p in given]
    return " ".join(result)


# ── P 分归一 ─────────────────────────────────────────────────────────────

def normalize_penalty(val) -> float | None:
    """正数 → 负数；None/0 → None。"""
    if val is None:
        return None
    v = float(val)
    if v == 0:
        return None
    return -abs(v)


# ── D+Score 拆分 ─────────────────────────────────────────────────────────

def split_d_score_pair(token: str):
    """
    拆分粘连的 D分+器械得分，如 '6.20014.833' → (6.200, 14.833)。

    D分: X.XXX (5 chars, 值 < 10)
    器械得分: XX.XXX (6 chars, 值 >= 10) 或 X.XXX (5 chars, 值 < 10)
    """
    cleaned = token.replace(" ", "")
    if len(cleaned) == 11 and '.' in cleaned[:5] and '.' in cleaned[5:]:
        try:
            d = float(cleaned[:5])
            s = float(cleaned[5:])
            if d < 10 and s >= 10:
                return (d, s)
        except ValueError:
            pass
    if len(cleaned) == 10 and '.' in cleaned[:5] and '.' in cleaned[5:]:
        try:
            d = float(cleaned[:5])
            s = float(cleaned[5:])
            if d < 10 and s < 10:
                return (d, s)
        except ValueError:
            pass
    return None


# ── 器械名映射 ───────────────────────────────────────────────────────────

APPARATUS_EN_TO_CN = {
    "Floor Exercise": "自由体操", "Floor": "自由体操", "FX": "自由体操",
    "Pommel Horse": "鞍马", "PH": "鞍马",
    "Still Rings": "吊环", "Rings": "吊环", "SR": "吊环",
    "Vault": "跳马", "VT": "跳马",
    "Parallel Bars": "双杠", "Parellel Bars": "双杠", "PB": "双杠",  # "Parellel" = PDF 拼写错误
    "Horizontal Bar": "单杠", "High Bar": "单杠", "HB": "单杠",       # "High Bar" 是俗称
    "Uneven Bars": "高低杠", "UB": "高低杠",
    "Balance Beam": "平衡木", "BB": "平衡木",
}

MALE_APPARATUS_ORDER = ["自由体操", "鞍马", "吊环", "跳马", "双杠", "单杠"]
FEMALE_APPARATUS_ORDER = ["跳马", "高低杠", "平衡木", "自由体操"]


def detect_gender(text: str) -> str | None:
    """从页面文本检测性别。返回 '男子' / '女子' / None。"""
    if any(k in text for k in ("Women's", "WAG", "女子", "GARW")):
        return "女子"
    if any(k in text for k in ("Men's", "MAG", "男子", "GARM")):
        return "男子"
    return None


def detect_apparatus(text: str) -> str | None:
    """从页面文本检测器械名(中文)。大小写不敏感,长关键词优先。"""
    sorted_keys = sorted(APPARATUS_EN_TO_CN.keys(), key=len, reverse=True)
    text_lower = text.lower()
    for eng in sorted_keys:
        if len(eng) <= 2:
            # 2 字母缩写用词边界,保持大小写敏感(避免误匹配 "pb", "vt" 普通单词)
            if re.search(r'\b' + eng + r'\b', text):
                return APPARATUS_EN_TO_CN[eng]
        else:
            # 长关键词大小写不敏感("Pommel horse" / "Floor exercise" 等小写变体)
            if eng.lower() in text_lower:
                return APPARATUS_EN_TO_CN[eng]
    return None


def get_apparatus_order(gender: str) -> list[str]:
    """根据性别返回器械顺序。"""
    return MALE_APPARATUS_ORDER if "男" in gender else FEMALE_APPARATUS_ORDER


# ── 输出记录构造辅助 ─────────────────────────────────────────────────────

def make_single_record(
    event_name: str, changci: str, eng_name: str, apparatus: str,
    d: float, e: float, pen, bonus, total, vault_score, rank: int, noc: str
) -> dict:
    """构造一条单项记录。"""
    return {
        "赛事": event_name,
        "场次": changci,
        "运动员": None,
        "英文名": eng_name,
        "生日": None,
        "项目": apparatus,
        "D分": d,
        "E分": e,
        "P分": normalize_penalty(pen),
        "B分": float(bonus) if bonus else None,
        "得分": total,
        "跳马单次得分": vault_score,
        "名次": rank,
        "备注：国家": noc_to_chinese(noc),
    }


def make_aa_record(
    event_name: str,
    changci: str,
    eng_name: str,
    noc: str,
    rank: int,
    total: Optional[float],
    apparatus_data: Optional[list],   # [(d, score, app_rank), ...]
    e_data: Optional[list],           # [(e, penalty), ...]
    apparatus_list: list,
    total_d: Optional[float] = None,
    total_e: Optional[float] = None,
    katen: Optional[float] = None,
    b_data: Optional[list] = None,    # [(b), ...] 可选,Japan 赛事直接提供 B 分
) -> dict:
    """构造全能宽表单条记录。

    参数:
        katen: 大会级奖励分(日本赛事专用)。若提供,`总分 = Σ器械得分 + katen`
        b_data: 可选,每器械 B 分。若不提供则从 score - D - E - P 推算

    约定:
        - 总E分 = 总分 - 总D分 - 加点(GT 约定:总E 已含 ΣP、ΣB,不含加点)
    """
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
        "加点": katen,
    }

    sum_d = 0.0
    sum_e = 0.0  # E + P(P 为负数)
    sum_b = 0.0

    for idx, app_name in enumerate(apparatus_list):
        if apparatus_data and idx < len(apparatus_data):
            d_score, app_score, app_rank = apparatus_data[idx]
            rec[f"{app_name}D分"] = d_score
            rec[f"{app_name}得分"] = app_score
            rec[f"{app_name}排名"] = app_rank
            if d_score is not None:
                sum_d += d_score
        else:
            rec[f"{app_name}D分"] = None
            rec[f"{app_name}得分"] = None
            rec[f"{app_name}排名"] = None

        if e_data and idx < len(e_data):
            e_score, penalty = e_data[idx]
            rec[f"{app_name}E分"] = e_score
            rec[f"{app_name}P分"] = penalty
            if e_score is not None:
                sum_e += e_score + (penalty or 0.0)
        else:
            rec[f"{app_name}E分"] = None
            rec[f"{app_name}P分"] = None

        # B 分:优先用 b_data 明确值,否则从算术推算
        if b_data and idx < len(b_data) and b_data[idx] is not None:
            b_val = float(b_data[idx])
            rec[f"{app_name}B分"] = b_val if abs(b_val) >= 0.01 else None
            if rec[f"{app_name}B分"]:
                sum_b += rec[f"{app_name}B分"]
        else:
            d_v = rec.get(f"{app_name}D分")
            e_v = rec.get(f"{app_name}E分")
            s_v = rec.get(f"{app_name}得分")
            p_v = rec.get(f"{app_name}P分")
            if d_v is not None and e_v is not None and s_v is not None:
                b_raw = s_v - d_v - e_v - (p_v or 0.0)
                b_round = round(b_raw, 3)
                if abs(b_round) < 0.01:
                    rec[f"{app_name}B分"] = None
                else:
                    rec[f"{app_name}B分"] = b_round
                    sum_b += b_round
            else:
                rec[f"{app_name}B分"] = None

    rec["总D分"] = round(sum_d, 3) if apparatus_data else None
    # 总E分:总分 - 总D分 - 加点(GT 约定)
    if total is not None and apparatus_data:
        rec["总E分"] = round(total - sum_d - (katen or 0.0), 3)
    else:
        rec["总E分"] = round(sum_e + sum_b, 3) if e_data else None

    return rec
