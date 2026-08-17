"""FIG 单项决赛 parser — 兼容入口(shim)。

实际解析由 ``parsers.skeleton.fig_single`` 完成;本文件保持旧签名给
``registry.detect_and_parse`` 使用。使用默认 config(Cairo/OMEGA 布局),
行为与历史版本兼容。
"""

from __future__ import annotations

from typing import Optional

from .configs.schema import SinglePDFConfig
from .skeleton.fig_single import detect as _detect_impl
from .skeleton.fig_single import parse as _parse_impl


def detect(page_text: str) -> bool:
    """判断该页是否为 FIG 单项决赛(默认 config)。"""
    return _detect_impl(page_text, config=None)


def parse(
    pdf_path: str,
    page_num: int,
    event_name: str,
    gender: Optional[str] = None,
    config: Optional[SinglePDFConfig] = None,
) -> list[dict]:
    """解析一页 FIG 单项决赛。

    ``config`` 可选,None 则走默认 Cairo/OMEGA 列布局(D E Pen Score Bonus Total)。
    """
    return _parse_impl(pdf_path, page_num, event_name, gender, config=config)
