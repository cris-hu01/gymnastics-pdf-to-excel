#!/usr/bin/env python3
"""Create a portable gymnastics OCR workspace.

The skill must work for users who do not have any pre-existing folders. This
script creates the workspace directories used by the extraction workflow and
prints a short, machine-readable summary.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path


REQUIRED_DIRS = [
    "待处理PDF",
    "skill输出",
    "对比验证",
    "归档/已处理PDF",
    "_logs",
]


def default_workspace() -> Path:
    env = os.environ.get("GYMNASTICS_WORKSPACE")
    if env:
        return Path(env).expanduser()
    return Path.cwd() / "gymnastics-ocr-workspace"


def init_workspace(root: Path) -> dict:
    root = root.expanduser().resolve()
    created: list[str] = []
    existing: list[str] = []

    root.mkdir(parents=True, exist_ok=True)
    for rel in REQUIRED_DIRS:
        path = root / rel
        if path.exists():
            existing.append(str(path))
        else:
            path.mkdir(parents=True, exist_ok=True)
            created.append(str(path))

    return {
        "workspace": str(root),
        "created": created,
        "existing": existing,
        "input_dir": str(root / "待处理PDF"),
        "output_dir": str(root / "skill输出"),
        "groundtruth_dir": str(root / "对比验证"),
        "archive_dir": str(root / "归档" / "已处理PDF"),
        "log_dir": str(root / "_logs"),
        "next_step": "Put source PDFs in input_dir or pass explicit source paths.",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Create gymnastics extraction workspace folders.")
    parser.add_argument(
        "--workspace",
        default=None,
        help="Workspace root. Defaults to $GYMNASTICS_WORKSPACE or ./gymnastics-ocr-workspace.",
    )
    parser.add_argument("--json", action="store_true", help="Print compact JSON only.")
    args = parser.parse_args()

    root = Path(args.workspace) if args.workspace else default_workspace()
    summary = init_workspace(root)

    if args.json:
        print(json.dumps(summary, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        input_dir = Path(summary["input_dir"])
        if not any(input_dir.iterdir()):
            print(f"\nNo input files yet. Add PDFs to: {input_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
