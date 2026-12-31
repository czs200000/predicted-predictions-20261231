#!/usr/bin/env python3
"""Sandbox entrypoint: copy the bind receipt to the output directory, byte for byte.

The live bot runs outside the sandbox (python/main.py); this program has no
network and no secrets, it only republishes PREDICTED.json.
"""
import os
import shutil
import sys
from pathlib import Path


def main() -> int:
    src = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot")) / "PREDICTED.json"
    out_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copyfile(src, out_dir / "PREDICTED.json")
    except OSError as exc:
        print(f"cannot copy PREDICTED.json: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
