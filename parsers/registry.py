"""
Parser 注册表 — 根据页面文本自动路由到正确的 parser。

用法：
    from parsers.registry import detect_and_parse, get_parser

    # 自动检测格式并解析
    records = detect_and_parse(pdf_path, page_num, event_name)

    # 或手动指定 parser
    parser = get_parser("fig_single")
    records = parser.parse(pdf_path, page_num, event_name, gender="男子")
"""

import importlib
from pathlib import Path
from typing import Optional

import pdfplumber

from . import common

# ── Parser 注册表 ────────────────────────────────────────────────────────
# key = parser 名称, value = 模块路径（相对于 parsers 包）
# 检测顺序：从上到下，先匹配先用
_REGISTRY = [
    # 非 FIG 家族优先(识别关键词更特异),再 FIG 兜底
    ("usa_winter_cup",  "parsers.families.usa_winter_cup"),
    ("usa_mixed_team",  "parsers.families.usa_mixed_team"),
    ("fisu_university", "parsers.families.fisu_university"),
    ("bg_british",      "parsers.families.bg_british"),
    ("japan",           "parsers.families.japan"),
    ("fig_team",        "parsers.fig_team"),
    ("fig_aa",          "parsers.fig_aa"),
    ("fig_single",      "parsers.fig_single"),
    # 后续扩展：
    # ("chinese_table",  "parsers.families.chinese_table"),
]

_loaded_parsers: dict = {}


def _load_parser(module_path: str):
    """懒加载 parser 模块。"""
    if module_path not in _loaded_parsers:
        mod = importlib.import_module(module_path, package="parsers")
        _loaded_parsers[module_path] = mod
    return _loaded_parsers[module_path]


def get_parser(name: str):
    """
    按名称获取 parser 模块。

    返回的模块必须实现：
      - detect(page_text: str) -> bool
      - parse(pdf_path, page_num(s), event_name, gender=None) -> list[dict]
    """
    for pname, mpath in _REGISTRY:
        if pname == name:
            return _load_parser(mpath)
    raise ValueError(f"Unknown parser: {name}. Available: {[n for n, _ in _REGISTRY]}")


def detect_parser(page_text: str) -> Optional[str]:
    """
    根据页面文本内容自动检测应使用哪个 parser。

    返回 parser 名称（如 "fig_single"），或 None（无匹配）。
    检测顺序按 _REGISTRY 定义（team > aa > single），因为 team 和 aa
    的关键词更具体，single 是兜底。
    """
    for pname, mpath in _REGISTRY:
        try:
            mod = _load_parser(mpath)
            if mod.detect(page_text):
                return pname
        except Exception:
            continue
    return None


def detect_and_parse(
    pdf_path: str,
    page_nums: int | list[int],
    event_name: str,
    gender: str = None,
) -> list[dict]:
    """
    自动检测格式并解析。

    参数：
        pdf_path: PDF 文件路径
        page_nums: 1-based 页码（int 或 list[int]）
        event_name: 赛事名（如 "2020年东京奥运会"）
        gender: 性别（"男子"/"女子"），None 则自动检测

    返回：记录列表

    异常：
        ValueError: 无法识别格式
    """
    if isinstance(page_nums, int):
        page_nums = [page_nums]

    # 读取第一页文本用于检测
    with pdfplumber.open(pdf_path) as pdf:
        first_page_text = pdf.pages[page_nums[0] - 1].extract_text() or ""

    # 自动检测性别
    if gender is None:
        gender = common.detect_gender(first_page_text)

    # 自动检测 parser
    parser_name = detect_parser(first_page_text)
    if parser_name is None:
        raise ValueError(
            f"无法识别 {pdf_path} 第 {page_nums} 页的格式。"
            f"页面文本前200字符：{first_page_text[:200]}"
        )

    parser = get_parser(parser_name)

    # 根据 parser 类型调用不同签名
    # fig_single 接受单页，fig_aa/fig_team 接受页码列表
    if parser_name == "fig_single":
        # 单项逐页解析
        all_records = []
        for pn in page_nums:
            recs = parser.parse(pdf_path, pn, event_name, gender)
            all_records.extend(recs)
        return all_records
    else:
        # 全能/团体接受页码列表
        return parser.parse(pdf_path, page_nums, event_name, gender)


def list_parsers() -> list[dict]:
    """列出所有已注册的 parser 及其状态。"""
    result = []
    for pname, mpath in _REGISTRY:
        try:
            mod = _load_parser(mpath)
            result.append({
                "name": pname,
                "module": mpath,
                "status": "loaded",
                "has_detect": hasattr(mod, "detect"),
                "has_parse": hasattr(mod, "parse"),
            })
        except Exception as e:
            result.append({
                "name": pname,
                "module": mpath,
                "status": f"error: {e}",
            })
    return result
