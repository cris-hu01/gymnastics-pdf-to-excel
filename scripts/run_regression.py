#!/usr/bin/env python3
"""回归跑固定测试集（logs/regression-set/*），用 compare.py 校验每份。

注意：本脚本**不自己跑 skill 的 PDF→xlsx 抽取**（那是 LLM 主 agent 的活）。
主 agent 先对每个 case 跑完 skill，把结果写到指定 actual_xlsx 路径，
然后调本脚本做 compare.py 汇总。

用法：
    python run_regression.py --actual-dir /tmp/regression-run-20260415/

actual-dir 下需要有和 regression-set 同名的 {case_name}.xlsx 文件。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

LOGS = Path(__file__).resolve().parent.parent / "logs"
REGRESSION_SET = LOGS / "regression-set"
COMPARE_SCRIPT = Path(__file__).resolve().parent / "compare.py"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def check_case(case_dir: Path, actual_dir: Path) -> dict:
    meta_path = case_dir / "meta.json"
    expected_path = case_dir / "expected.xlsx"
    pdf_path = case_dir / "source.pdf"
    actual_path = actual_dir / f"{case_dir.name}.xlsx"

    if not meta_path.exists():
        return {"case": case_dir.name, "status": "skip", "reason": "no meta.json"}
    meta = json.loads(meta_path.read_text())

    if not expected_path.exists():
        return {"case": case_dir.name, "status": "skip", "reason": "no expected.xlsx"}

    # Verify expected checksum if recorded
    if "expected_sha256" in meta:
        actual_sha = sha256(expected_path)
        if actual_sha != meta["expected_sha256"]:
            return {
                "case": case_dir.name,
                "status": "fail",
                "reason": f"expected.xlsx checksum changed (meta={meta['expected_sha256'][:8]} actual={actual_sha[:8]})",
            }

    if not actual_path.exists():
        return {"case": case_dir.name, "status": "fail", "reason": f"actual missing: {actual_path}"}

    sheet = meta.get("sheet", "")
    cmd = [
        sys.executable, str(COMPARE_SCRIPT),
        "--predicted", str(actual_path),
        "--truth", str(expected_path),
        "--predicted-sheet", sheet,
        "--truth-sheet", sheet,
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        return {"case": case_dir.name, "status": "fail", "reason": "compare.py timeout"}

    # compare.py exit 0 = match; non-zero = mismatch
    return {
        "case": case_dir.name,
        "status": "pass" if result.returncode == 0 else "fail",
        "format_family": meta.get("format_family"),
        "compare_stdout": result.stdout[-2000:] if result.stdout else "",
        "compare_stderr": result.stderr[-500:] if result.stderr else "",
    }


def _case_families(case_dir: Path) -> str | None:
    """Read meta.json.format_family for family filter. Return None if missing."""
    meta_path = case_dir / "meta.json"
    if not meta_path.exists():
        return None
    try:
        return json.loads(meta_path.read_text()).get("format_family")
    except (json.JSONDecodeError, OSError):
        return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--actual-dir", required=True, help="Directory containing {case}.xlsx files")
    ap.add_argument("--families", default=None,
                    help="Comma-separated format_family whitelist (e.g. fig_english_aa,usa_winter_cup). "
                         "If omitted, run all cases (default, backward-compatible).")
    args = ap.parse_args()

    actual_dir = Path(args.actual_dir)
    if not actual_dir.is_dir():
        print(f"ERROR: actual-dir not found: {actual_dir}", file=sys.stderr)
        return 1

    all_cases = sorted(p for p in REGRESSION_SET.iterdir() if p.is_dir() and not p.name.startswith("."))
    if not all_cases:
        print("WARNING: regression-set empty — no cases to run", file=sys.stderr)
        return 0

    if args.families:
        wanted = {f.strip() for f in args.families.split(",") if f.strip()}
        cases = [c for c in all_cases if _case_families(c) in wanted]
        skipped_families = [c.name for c in all_cases if c not in cases]
        if not cases:
            print(f"ERROR: --families={args.families} matched 0 cases. "
                  f"Available families: "
                  f"{sorted({_case_families(c) for c in all_cases if _case_families(c)})}",
                  file=sys.stderr)
            return 1
        print(f"# family filter: ran {len(cases)}/{len(all_cases)} cases "
              f"(skipped: {skipped_families})", file=sys.stderr)
    else:
        cases = all_cases

    results = [check_case(c, actual_dir) for c in cases]

    report = {
        "total": len(results),
        "pass": sum(1 for r in results if r["status"] == "pass"),
        "fail": sum(1 for r in results if r["status"] == "fail"),
        "skip": sum(1 for r in results if r["status"] == "skip"),
        "all_pass": all(r["status"] == "pass" for r in results),
        "family_filter": args.families,
        "cases": results,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["all_pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
