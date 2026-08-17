"""Config dataclasses for pluggable PDF parsers.

Design intent (see 参考pdf整理/_pluggable-parser-design.md):

    骨架(固定代码) + 配置(每种 PDF 变体 1 份)

Skeleton parses tokens; config tells it which column is which, whether Pen/Bonus
exist, NOC pattern, vault row layout, session filter etc.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable


# 列名符号 — 在 col_order 中使用
COL_D = "D"
COL_E = "E"
COL_PEN = "Pen"
COL_BONUS = "Bonus"
COL_SCORE = "Score"   # 单跳/单项得分(介于 D+E 和 Total 之间的大数值)
COL_TOTAL = "Total"   # 最终得分


@dataclass
class SinglePDFConfig:
    """单项决赛/资格赛 PDF 的列布局。"""

    name: str = "fig_default"

    # 识别页面:header_match 中**所有** token 必须出现,header_exclude 中**任一**出现即排除
    header_match_keywords: list[str] = field(default_factory=list)
    header_exclude_keywords: list[str] = field(default_factory=list)

    # NOC 之后的列顺序(按 PDF 列头声明的顺序),parser 按 col_order 中出现的项决定哪些列存在
    # 合法项:D, E, Pen, Bonus, Score, Total
    col_order: list[str] = field(default_factory=lambda: [COL_D, COL_E, COL_PEN, COL_SCORE, COL_BONUS, COL_TOTAL])

    # NOC 正则(FIG 标准 3 字母,AIN1/AIN2 需要 4 字符)
    noc_pattern: str = r"[A-Z]{3}\d?"

    # 跳马布局
    vault_rows_per_athlete: int = 2   # 每运动员占几物理行(Baku VT qual = 1)
    vault_row_prefix: str | None = None  # "1"/"2" 前缀(老 FIG), None = 无前缀

    # 数值阈值
    pen_bonus_abs_max: float = 2.0    # 小于该值视为 Pen/Bonus;反之为 Score/Total

    # 可选资格标签(Q/R1/NR/Q*)— 当出现在 tokens 尾部时剥离
    qual_markers: tuple[str, ...] = ("Q", "R1", "R2", "R3", "NR", "DNF", "DNS", "DSQ", "!")

    # 场次命名后缀(兼容 GT 命名),默认 "决赛"
    changci_suffix: str = "决赛"

    # 是否接受资格赛页(默认否,兼容 legacy 仅识别 Finals)
    allow_qualification: bool = False


@dataclass
class AAPDFConfig:
    """全能决赛 PDF 的列布局。"""

    name: str = "fig_default"

    header_match_keywords: list[str] = field(default_factory=list)
    header_exclude_keywords: list[str] = field(default_factory=list)

    # 器械行标签(D 行 / E 行)
    d_row_label: str = "D"
    e_row_label: str = "E"

    # 每器械的布局
    # "fig_standard" — D 行 含粘连的 D+Score(6.20014.833), E 行 含 E 分(和穿插的 P 分)
    # "fisu_extended" — 每器械占 6 子列(D / Total / Rk / E / Pen / B)展开表格
    per_apparatus_layout: str = "fig_standard"

    # B 分行为
    has_bonus_column: bool = False          # PDF 是否显式含 B 列
    infer_bonus_from_arithmetic: bool = True  # 在无 B 列时:B = Score - D - E

    # Session 过滤(FISU 等多 session 混合 PDF)
    session_whitelist: list[str] = field(default_factory=list)

    # P 分阈值
    p_abs_max: float = 2.0

    # 器械顺序覆盖(空 = 按性别默认)
    apparatus_order: list[str] = field(default_factory=list)


@dataclass
class TeamPDFConfig:
    """团体决赛 PDF 的列布局。"""

    name: str = "fig_default"

    header_match_keywords: list[str] = field(default_factory=list)
    header_exclude_keywords: list[str] = field(default_factory=list)

    apparatus_order: list[str] = field(default_factory=list)

    # 运动员行结构(每队每运动员 D 行 + E 行)
    athlete_d_row_label: str = "D"
    athlete_e_row_label: str = "E"

    # 队伍汇总行正则(含 rank, NOC, Country, 分数对..., total)
    team_summary_noc_pattern: str = r"[A-Z]{3}\d?"
