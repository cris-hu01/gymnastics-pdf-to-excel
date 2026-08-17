#!/usr/bin/env python3
"""5 层校验 orchestrator(L1 内部 + L2 PDF 交叉 + L3 团体公式 + L4 GT + L5 parser diff)。

按顺序跑每层,任一 🔴 即阻塞(exit 1)。

Usage:
  validate_all.py --input <xlsx> [--pdf <pdf>] [--truth <gt_xlsx>] [--sheet <name>]
                  [--type single|all_around|team]
                  [--json <aggregated-report.json>] [--strict]

--strict:让 🟡 也阻塞(默认只 🔴 阻塞)。
--json:把所有层的输出聚合到单个 JSON 文件,供 reviewer agent 消费。
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

SCRIPTS = Path(__file__).parent
PY = sys.executable


# ── 捕获每层输出 ────────────────────────────────────────────────────────────

def run_and_capture(cmd: list[str], label: str) -> dict:
    """运行子进程,捕获 stdout+stderr+exit code。返回结构化 dict。"""
    print(f"\n{'='*60}\n▶ {label}\n{'='*60}")
    t0 = time.time()
    r = subprocess.run([PY] + cmd, capture_output=True, text=True)
    elapsed = time.time() - t0
    out = r.stdout or ""
    err = r.stderr or ""
    # 实时回显(保持当前用户体验)
    if out:
        print(out, end="" if out.endswith("\n") else "\n")
    if err:
        print(err, end="" if err.endswith("\n") else "\n", file=sys.stderr)
    return {
        "label": label,
        "cmd": cmd,
        "exit_code": r.returncode,
        "stdout": out,
        "stderr": err,
        "elapsed_sec": round(elapsed, 2),
    }


# ── 从 stdout 提取 🔴/🟡 计数和示例 ──────────────────────────────────────────

# 只计"具体错误行",不计 summary 行(如 "🔴 错误:0")
_RED_RE = re.compile(r"🔴[^\n]*")
_YELLOW_RE = re.compile(r"🟡[^\n]*")
# 一条 "summary" 片段的模式:emoji 紧跟数字(可能带"错误:" / "警告:")
# 如 "🔴 错误:3" / "🟡 警告:0" / "🔴 0" / "🟡 1"
# emoji 后紧跟数字(可选"错误:"/"警告:"前缀)——这是 summary 片段,不是 real error
# 如 "🔴 错误:3" / "🔴 0  ⏭️ 0" / "🟡 警告:0"
_SUMMARY_FRAG_RE = re.compile(r"^(🔴|🟡)\s*(错误|警告)?[:：]?\s*\d+(\b|\s)")


def _is_summary_line(frag: str) -> bool:
    """判断一个 🔴/🟡 起头的 stdout 片段是否是 count summary(而非 real error 行)。"""
    return bool(_SUMMARY_FRAG_RE.match(frag.strip()))


def extract_issues(stdout: str, exit_code: int, max_examples: int = 50) -> dict:
    """从 stdout 抽具体 🔴/🟡 行(过滤 summary 行)。
    但 **阻塞判定**以 exit_code 为准(0=pass,1=🔴,2=仅🟡,其他=crash)。
    """
    reds = [ln for ln in _RED_RE.findall(stdout) if not _is_summary_line(ln)]
    yellows = [ln for ln in _YELLOW_RE.findall(stdout) if not _is_summary_line(ln)]
    if exit_code == 0:
        status = "✅"
    elif exit_code == 1:
        status = "🔴"
    elif exit_code == 2:
        status = "🟡"
    else:
        status = "💥"
    return {
        "status": status,
        "red_count": len(reds),
        "yellow_count": len(yellows),
        "red_examples": reds[:max_examples],
        "yellow_examples": yellows[:max_examples],
    }


# ── 主流程 ──────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--pdf")
    ap.add_argument("--truth")
    ap.add_argument("--sheet")
    ap.add_argument("--type", choices=["single", "all_around", "team"])
    ap.add_argument("--sample", type=float, default=1.0,
                    help="L2 抽样比例,默认 1.0 全量")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--json", dest="json_out", default=None,
                    help="聚合报告 JSON 路径")
    ap.add_argument("--strict", action="store_true",
                    help="让 🟡 也阻塞(默认只 🔴 阻塞)")
    args = ap.parse_args()

    print(f"\n╔══════════════════════════════════════════════════════════╗")
    print(f"║  体操 xlsx 5 层校验:{Path(args.input).name}")
    print(f"╚══════════════════════════════════════════════════════════╝")

    layers: dict[str, dict] = {}

    # ── L1:必跑 ────────────────────────────────────────────────────────────
    l1 = run_and_capture(
        [str(SCRIPTS / "validate_internal.py"), "--input", args.input],
        "L1 内部一致性",
    )
    l1.update(extract_issues(l1["stdout"], l1["exit_code"]))
    layers["L1"] = l1

    # ── L2:有 pdf 才跑 ────────────────────────────────────────────────────
    if args.pdf:
        # 让 L2 把自身的结构化 JSON 写到可预测位置,供聚合报告引用
        l2_side_json = f"/tmp/validate_all_l2_{int(time.time())}.json"
        l2 = run_and_capture(
            [
                str(SCRIPTS / "validate_pdf_sample.py"),
                "--input", args.input,
                "--pdf", args.pdf,
                "--sample", str(args.sample),
                "--seed", str(args.seed),
                "--json", l2_side_json,
            ],
            "L2 PDF 交叉验证(列位对齐 + 反向覆盖)",
        )
        l2.update(extract_issues(l2["stdout"], l2["exit_code"]))
        # 引入 L2 侧 JSON(每条记录的详细 detail)
        try:
            l2["detail_json_path"] = l2_side_json
            l2["detail"] = json.loads(Path(l2_side_json).read_text(encoding="utf-8"))
        except Exception as e:
            l2["detail_err"] = repr(e)
        layers["L2"] = l2

    # ── L3:仅团体跑 ────────────────────────────────────────────────────────
    if args.type == "team":
        l3 = run_and_capture(
            [str(SCRIPTS / "validate_team_formula.py"), "--input", args.input],
            "L3 团体公式",
        )
        l3.update(extract_issues(l3["stdout"], l3["exit_code"]))
        layers["L3"] = l3

    # ── L4:有 truth 才跑 ──────────────────────────────────────────────────
    if args.truth and args.sheet:
        l4 = run_and_capture(
            [
                str(SCRIPTS / "validate_groundtruth.py"),
                "--input", args.input,
                "--truth", args.truth,
                "--sheet", args.sheet,
            ],
            "L4 Ground Truth 对比",
        )
        l4.update(extract_issues(l4["stdout"], l4["exit_code"]))
        layers["L4"] = l4

    # ── L5:有 pdf 才跑 ────────────────────────────────────────────────────
    if args.pdf:
        l5 = run_and_capture(
            [str(SCRIPTS / "validate_parser_diff.py"), "--pdf", args.pdf],
            "L5 parser diff(pdfplumber vs pymupdf)",
        )
        l5.update(extract_issues(l5["stdout"], l5["exit_code"]))
        layers["L5"] = l5

    # ── 汇总 ────────────────────────────────────────────────────────────────
    _LABEL = {
        "L1": "算术自洽",
        "L2": "PDF 交叉核对",
        "L3": "团体公式",
        "L4": "与人工 Excel 对比",
        "L5": "双 PDF 工具对比",
    }
    print(f"\n╔══════════════════════════════════════════════════════════╗")
    print(f"║  校验汇总")
    print(f"╠══════════════════════════════════════════════════════════╣")
    for name, info in layers.items():
        rc = info["exit_code"]
        label = _LABEL.get(name, name)
        yellow = info.get("yellow_count", 0)
        red = info.get("red_count", 0)
        if rc == 0:
            verdict = "✅ 通过"
        elif rc == 1:
            verdict = f"🔴 有 {red} 处错误,需修改"
        elif rc == 2:
            verdict = f"🟡 有 {yellow} 处疑似问题,建议人工复核"
        else:
            verdict = f"💥 脚本崩溃 (exit={rc})"
        print(f"║  [{name}] {label:<10} {verdict}")
    print(f"╚══════════════════════════════════════════════════════════╝")

    # 阻塞判定:以 **exit_code** 为权威(1=🔴,0=pass,2=仅🟡,其他=crash)
    any_red = any(info["exit_code"] == 1 for info in layers.values())
    any_crash = any(info["exit_code"] not in (0, 1, 2) for info in layers.values())
    any_yellow = any(info["exit_code"] == 2 for info in layers.values())
    blocking_red = any_red or any_crash
    blocking_yellow = args.strict and any_yellow
    approve = not (blocking_red or blocking_yellow)
    # 用于 JSON 和简单显示
    total_red = sum(1 for info in layers.values() if info["exit_code"] == 1)
    total_yellow = sum(1 for info in layers.values() if info["exit_code"] == 2)

    # 一句话结论
    total_warn_items = sum(info.get("yellow_count", 0) for info in layers.values())
    if blocking_red:
        print(f"\n【结论】❌ 数据有明确错误,请按上面提示修改后再用")
    elif blocking_yellow:
        print(f"\n【结论】⚠️  strict 模式:共 {total_warn_items} 处疑似问题全部需人工复核")
    elif total_yellow > 0:
        print(f"\n【结论】✅ 基本可用 —— 但有 {total_warn_items} 处建议人工抽查(见上)")
    else:
        print(f"\n【结论】✅ 全部通过,数据可直接使用")

    # ── 写聚合 JSON ────────────────────────────────────────────────────────
    if args.json_out:
        summary_lines = []
        for name, info in layers.items():
            summary_lines.append(
                f"{name}: exit={info['exit_code']} "
                f"🔴{info.get('red_count', 0)} 🟡{info.get('yellow_count', 0)}"
            )
        report = {
            "input": args.input,
            "pdf": args.pdf,
            "truth": args.truth,
            "sheet": args.sheet,
            "type": args.type,
            "sample": args.sample,
            "strict": args.strict,
            "total_red": total_red,
            "total_yellow": total_yellow,
            "approve": approve,
            "summary": " | ".join(summary_lines),
            "layers": layers,
        }
        Path(args.json_out).write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"聚合报告已写入: {args.json_out}")

    # ── 退出码 ─────────────────────────────────────────────────────────────
    if blocking_red:
        print("\n🔴 有阻塞级错误,拒绝发布")
        sys.exit(1)
    if blocking_yellow:
        print("\n🟡 strict 模式下 🟡 也阻塞,拒绝发布")
        sys.exit(1)
    if total_yellow > 0:
        print("\n🟡 存在警告(非阻塞)")
        sys.exit(2)
    print("\n✅ 全部通过")
    sys.exit(0)


if __name__ == "__main__":
    main()
