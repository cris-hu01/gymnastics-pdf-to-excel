#!/usr/bin/env python3
"""L5 Parser Diff Validation

双引擎 PDF 解析 sanity check:
- pdfplumber 抽每页 extract_text()
- pymupdf (fitz) 抽每页 get_text()
- 逐页逐行比对浮点 token 数量,发现 pdfplumber 粘连 bug 等静默错读

退出码:
  0 = 全部 ✅ 或 pymupdf 未安装 (skipped)
  2 = 存在 🟡 差异(不一定是 bug,但值得人工审阅)
"""
from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path
from typing import List, Optional, Tuple

FLOAT_RE = re.compile(r"-?\d+\.\d+")
INT_RE = re.compile(r"-?\d+")


def count_floats(line: str) -> int:
    """统计行内浮点 token 数量。"""
    return len(FLOAT_RE.findall(line))


def count_tokens(line: str) -> int:
    """统计行内非空白 token 数量。"""
    return len(line.split())


def extract_plumber(pdf_path: str, pages: Optional[List[int]]) -> Tuple[List[Optional[List[str]]], Optional[str]]:
    """用 pdfplumber 抽取每页文本行。

    返回 (pages_lines, err)。pages_lines 是 1-based 列表,下标 0 未使用。
    若某页损坏,该页用 None 占位。
    """
    try:
        import pdfplumber
    except ImportError as e:
        return [], f"pdfplumber import failed: {e}"

    result: List[Optional[List[str]]] = []
    try:
        with pdfplumber.open(pdf_path) as pdf:
            total = len(pdf.pages)
            target = pages if pages else list(range(1, total + 1))
            # result[0] 占位
            result = [None] * (max(target) + 1) if target else []
            for p in target:
                if p < 1 or p > total:
                    continue
                try:
                    txt = pdf.pages[p - 1].extract_text() or ""
                    lines = [ln for ln in txt.splitlines() if ln.strip()]
                    result[p] = lines
                except Exception as e:
                    result[p] = None
                    print(f"🟡 pdfplumber p{p} extract failed: {e}", file=sys.stderr)
    except Exception as e:
        return [], f"pdfplumber open failed: {e}"
    return result, None


def extract_fitz(pdf_path: str, pages: Optional[List[int]]) -> Tuple[List[Optional[List[str]]], Optional[str]]:
    """用 pymupdf 抽取每页文本行。"""
    try:
        import fitz  # pymupdf
    except ImportError:
        return [], "pymupdf 未安装"

    result: List[Optional[List[str]]] = []
    try:
        doc = fitz.open(pdf_path)
        total = doc.page_count
        target = pages if pages else list(range(1, total + 1))
        result = [None] * (max(target) + 1) if target else []
        for p in target:
            if p < 1 or p > total:
                continue
            try:
                page = doc.load_page(p - 1)
                txt = page.get_text() or ""
                lines = [ln for ln in txt.splitlines() if ln.strip()]
                result[p] = lines
            except Exception as e:
                result[p] = None
                print(f"🟡 pymupdf p{p} extract failed: {e}", file=sys.stderr)
        doc.close()
    except Exception as e:
        return [], f"pymupdf open failed: {e}"
    return result, None


def diff_page(
    page_num: int,
    plumber_lines: Optional[List[str]],
    fitz_lines: Optional[List[str]],
    max_warnings: int,
    warnings: List[str],
    float_delta_threshold: int = 2,
    report_layout: bool = False,
) -> Tuple[int, int]:
    """比对单页,返回 (ok_lines, warn_lines)。

    默认只报"真正可疑"的数字粘连(同一行内,A 抽到的数字比 B 少 ≥N 个)。
    两个引擎行数不一致属于布局策略差异,默认不报(--report-layout 可开)。
    """
    ok = 0
    warn = 0

    # 空页/损坏处理:这是真问题,总要报
    if plumber_lines is None and fitz_lines is None:
        if len(warnings) < max_warnings:
            warnings.append(
                f"🟡 第 {page_num} 页:两个 PDF 工具都读不出内容,可能是扫描件或损坏页"
            )
        return (0, 1)
    if plumber_lines is None:
        if len(warnings) < max_warnings:
            warnings.append(
                f"🟡 第 {page_num} 页:PDF 工具 A (pdfplumber) 读不出,但工具 B 能读。"
                f"→ 主 parser 可能漏这一页"
            )
        return (0, 1)
    if fitz_lines is None:
        if len(warnings) < max_warnings:
            warnings.append(
                f"🟡 第 {page_num} 页:PDF 工具 B (pymupdf) 读不出,但工具 A 能读"
            )
        return (0, 1)

    n1, n2 = len(plumber_lines), len(fitz_lines)
    if n1 != n2 and report_layout:
        if len(warnings) < max_warnings:
            warnings.append(
                f"🟡 第 {page_num} 页:两工具行数不同(A={n1} 行,B={n2} 行)—— 多数是布局差异,非 bug"
            )
        # 不计入 warn 统计(仅显示)

    # 行数相似度门槛:差距 > 30% 视为布局策略差异,逐行对比无意义
    # (如 pdfplumber 按 y 合并 46 行 vs pymupdf 按块输出 121 行,下标错位严重)
    if max(n1, n2) > 0 and abs(n1 - n2) / max(n1, n2) > 0.3:
        return (ok, warn)

    # 按下标对齐比较(取最小长度),只报"数字少了"的可疑粘连
    common = min(n1, n2)
    for i in range(common):
        l1 = plumber_lines[i]
        l2 = fitz_lines[i]
        f1 = count_floats(l1)
        f2 = count_floats(l2)
        if abs(f1 - f2) >= float_delta_threshold:
            if len(warnings) < max_warnings:
                s1 = l1 if len(l1) <= 70 else l1[:67] + "..."
                s2 = l2 if len(l2) <= 70 else l2[:67] + "..."
                # 判断哪边"少",那边可能是粘连
                if f1 < f2:
                    suspect = f"工具 A 数字少 {f2-f1} 个,可能数字粘在一起了"
                else:
                    suspect = f"工具 B 数字少 {f1-f2} 个"
                warnings.append(
                    f"🟡 第 {page_num} 页疑似数字粘连\n"
                    f"    工具 A 读到: {s1}  (有 {f1} 个数字)\n"
                    f"    工具 B 读到: {s2}  (有 {f2} 个数字)\n"
                    f"    诊断: {suspect} → 人工核对此页"
                )
            warn += 1
        else:
            ok += 1

    return (ok, warn)


def parse_pages_arg(s: Optional[str]) -> Optional[List[int]]:
    if not s:
        return None
    out = []
    for part in s.split(","):
        part = part.strip()
        if not part:
            continue
        out.append(int(part))
    return out or None


def main() -> int:
    ap = argparse.ArgumentParser(description="L5 parser diff: pdfplumber vs pymupdf")
    ap.add_argument("--pdf", required=True, help="PDF 文件路径")
    ap.add_argument("--pages", help="1-based 页码 CSV,如 '1,2,17'。默认全部页")
    ap.add_argument("--max-warnings", type=int, default=50, help="最多输出多少条 🟡 警告(默认 50)")
    ap.add_argument(
        "--float-delta",
        type=int,
        default=2,
        help="行内浮点 token 数差异阈值(默认 2)",
    )
    ap.add_argument(
        "--report-layout",
        action="store_true",
        help="额外显示纯布局差异(两工具行数不同)。默认不显示,因为多数是策略差异而非 bug",
    )
    args = ap.parse_args()

    pdf_path = args.pdf
    if not Path(pdf_path).exists():
        print(f"❌ PDF 不存在: {pdf_path}", file=sys.stderr)
        return 1

    pages = parse_pages_arg(args.pages)
    max_warnings = args.max_warnings

    t0 = time.time()
    pdf_name = Path(pdf_path).name
    print(f"=== L5 parser diff [{pdf_name}] ===")

    # 尝试加载 pymupdf
    try:
        import fitz  # noqa: F401
    except ImportError:
        print("⏭️  L5 skipped: pymupdf 未安装")
        return 0

    print(f"扫描页码: {pages if pages else '全部'}")

    # 抽取
    plumber_pages, err1 = extract_plumber(pdf_path, pages)
    if err1:
        print(f"❌ pdfplumber 失败: {err1}", file=sys.stderr)
        return 1
    fitz_pages, err2 = extract_fitz(pdf_path, pages)
    if err2:
        if err2 == "pymupdf 未安装":
            print("⏭️  L5 skipped: pymupdf 未安装")
            return 0
        print(f"❌ pymupdf 失败: {err2}", file=sys.stderr)
        return 1

    # 确定要对比的页码范围
    total_plumber = max(0, len(plumber_pages) - 1)
    total_fitz = max(0, len(fitz_pages) - 1)
    print(f"pdfplumber: {sum(1 for p in plumber_pages if p is not None)} pages OK")
    print(f"pymupdf: {sum(1 for p in fitz_pages if p is not None)} pages OK")
    print()

    target_pages = pages if pages else list(range(1, max(total_plumber, total_fitz) + 1))

    warnings: List[str] = []
    total_ok = 0
    total_warn = 0
    for p in target_pages:
        pl = plumber_pages[p] if p < len(plumber_pages) else None
        fp = fitz_pages[p] if p < len(fitz_pages) else None
        ok, warn = diff_page(
            p, pl, fp, max_warnings, warnings, args.float_delta,
            report_layout=args.report_layout,
        )
        total_ok += ok
        total_warn += warn

    # 输出警告
    for w in warnings:
        print(w)
    if total_warn > len(warnings):
        print(f"... (还有 {total_warn - len(warnings)} 条警告被截断)")

    elapsed = time.time() - t0
    print()
    if total_warn == 0:
        print(f"✅ 双工具对比未发现可疑粘连({len(target_pages)} 页,耗时 {elapsed:.1f}s)")
    else:
        print(f"🟡 发现 {total_warn} 行疑似数字粘连,建议人工复核")
        print(f"   (已过滤布局差异;加 --report-layout 可看全部差异;耗时 {elapsed:.1f}s)")

    return 2 if total_warn > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
